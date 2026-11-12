"""轻量用户体系：SQLite + PBKDF2 加盐哈希 + 三级角色权限。

设计约束：
- **刻意不 import streamlit**，保证可以在纯 Python 环境下单测；
- 学段绑定在用户记录上（不是浏览器 session），因此同一账号重新登录能恢复上次学段；
- 密码存储为 `pbkdf2_hmac('sha256', password, salt, 200_000)` 的十六进制串 + 独立随机盐，
  库中不出现明文，也不使用单次 MD5/SHA；
- **管理员也无法查看用户原密码**，只能重置——这是不可逆哈希的必然结果，也是安全底线。

角色模型：
- `user`        普通用户：只能提问、只能改自己的学段
- `admin`       普通管理员：可**查看**全部用户，不能增删改
- `super_admin` 最高管理员：可增删改用户、分配角色、重置密码、启用/禁用

所有写操作都会**回库校验操作者的真实角色**（不信任前端会话），防止伪造身份。

数据库路径可用环境变量 `K12_USERS_DB` 覆盖（单测依赖此机制隔离数据）。
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(os.getenv("K12_USERS_DB", "mvp/users.db"))

# 与 solver.GRADE_LEVELS 保持一致（K12：七年级至高三）
GRADES = ["七年级", "八年级", "九年级", "高一", "高二", "高三"]

ROLES = ["user", "admin", "super_admin"]
ROLE_LABELS = {
    "user": "普通用户",
    "admin": "普通管理员",
    "super_admin": "最高管理员",
}

PBKDF2_ITERATIONS = 200_000
SALT_BYTES = 16
MIN_PASSWORD_LEN = 6
MAX_USERNAME_LEN = 32

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    salt          TEXT NOT NULL,
    grade         TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user',
    is_active     INTEGER NOT NULL DEFAULT 1,
    session_version INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    last_login_at TEXT
)
"""


class AuthError(ValueError):
    """可直接展示给用户的认证错误。"""


# ---------------- 连接与建表 ----------------
def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """为早期版本的库补齐新增列（幂等，可重复执行）。"""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
    if "role" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")
    if "is_active" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
    if "last_login_at" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN last_login_at TEXT")
    if "session_version" not in cols:
        conn.execute(
            "ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0"
        )


def init_db() -> None:
    conn = _connect()
    try:
        with conn:
            conn.execute(_SCHEMA)
            _migrate(conn)
    finally:
        conn.close()


# ---------------- 密码 ----------------
def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    """返回 (hash_hex, salt_hex)。同一密码配不同盐会得到不同哈希。"""
    if not password:
        raise AuthError("密码不能为空。")
    salt = salt or secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return digest.hex(), salt.hex()


def verify_password(password: str, hash_hex: str, salt_hex: str) -> bool:
    """恒定时间比较，避免时序侧信道。"""
    digest = hashlib.pbkdf2_hmac(
        "sha256", (password or "").encode("utf-8"), bytes.fromhex(salt_hex), PBKDF2_ITERATIONS
    )
    return secrets.compare_digest(digest.hex(), hash_hex)


# ---------------- 查询 ----------------
def get_user(user_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def get_user_by_name(username: str) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", ((username or "").strip(),)
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def count_users() -> int:
    init_db()
    conn = _connect()
    try:
        return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    finally:
        conn.close()


def count_super_admins() -> int:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'super_admin' AND is_active = 1"
        ).fetchone()
    finally:
        conn.close()
    return int(row[0])


# ---------------- 权限校验 ----------------
def _require(actor_id: int | None, allowed: tuple[str, ...]) -> dict:
    """回库校验操作者的真实角色；不信任任何前端传入的角色。"""
    if actor_id is None:
        raise AuthError("未登录，无法执行该操作。")
    actor = get_user(actor_id)
    if actor is None:
        raise AuthError("操作者账号不存在。")
    if not actor.get("is_active", 1):
        raise AuthError("操作者账号已被禁用。")
    if actor["role"] not in allowed:
        raise AuthError(f"权限不足：该操作需要 {' 或 '.join(ROLE_LABELS[r] for r in allowed)}。")
    return actor


# ---------------- 注册与登录 ----------------
def register(username: str, password: str, grade: str, role: str = "user") -> int:
    """注册新用户，返回 user_id。role 仅在管理员创建账号时由内部传入。"""
    username = (username or "").strip()
    if not username:
        raise AuthError("用户名不能为空。")
    if len(username) > MAX_USERNAME_LEN:
        raise AuthError(f"用户名过长（最多 {MAX_USERNAME_LEN} 个字符）。")
    if len(password or "") < MIN_PASSWORD_LEN:
        raise AuthError(f"密码至少 {MIN_PASSWORD_LEN} 位。")
    if grade not in GRADES:
        raise AuthError(f"学段必须是以下之一：{'、'.join(GRADES)}")
    if role not in ROLES:
        raise AuthError(f"角色必须是以下之一：{'、'.join(ROLES)}")

    init_db()
    hash_hex, salt_hex = hash_password(password)
    conn = _connect()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, salt, grade, role, is_active, created_at)"
                " VALUES (?, ?, ?, ?, ?, 1, ?)",
                (username, hash_hex, salt_hex, grade, role, time.strftime("%Y-%m-%d %H:%M:%S")),
            )
            return int(cur.lastrowid)
    except sqlite3.IntegrityError:
        raise AuthError(f"用户名「{username}」已被注册，请换一个。") from None
    finally:
        conn.close()


def login(username: str, password: str) -> dict:
    """校验通过返回 {id, username, grade, role}；失败统一报"用户名或密码错误"。"""
    username = (username or "").strip()
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
    finally:
        conn.close()

    # 不区分"用户不存在"与"密码错误"，避免用户名枚举
    if row is None or not verify_password(password, row["password_hash"], row["salt"]):
        raise AuthError("用户名或密码错误。")
    if not row["is_active"]:
        raise AuthError("该账号已被禁用，请联系管理员。")

    conn = _connect()
    try:
        with conn:
            conn.execute(
                "UPDATE users SET last_login_at = ? WHERE id = ?",
                (time.strftime("%Y-%m-%d %H:%M:%S"), row["id"]),
            )
    finally:
        conn.close()

    return {
        "id": row["id"],
        "username": row["username"],
        "grade": row["grade"],
        "role": row["role"],
        "session_version": row["session_version"],
    }


# ---------------- 用户自助 ----------------
def update_grade(user_id: int, grade: str) -> None:
    """切换学段（写入用户记录，下次登录自动恢复）。"""
    if grade not in GRADES:
        raise AuthError(f"学段必须是以下之一：{'、'.join(GRADES)}")
    conn = _connect()
    try:
        with conn:
            cur = conn.execute("UPDATE users SET grade = ? WHERE id = ?", (grade, user_id))
            if cur.rowcount == 0:
                raise AuthError(f"用户不存在：{user_id}")
    finally:
        conn.close()


def change_own_password(user_id: int, old_password: str, new_password: str) -> None:
    """用户自己改密码，需校验旧密码。"""
    user = get_user(user_id)
    if user is None:
        raise AuthError("用户不存在。")
    if not verify_password(old_password, user["password_hash"], user["salt"]):
        raise AuthError("原密码错误。")
    if len(new_password or "") < MIN_PASSWORD_LEN:
        raise AuthError(f"新密码至少 {MIN_PASSWORD_LEN} 位。")
    # 自己改密码不递增版本：当前会话继续有效，避免"改完立刻被踢"
    _write_password(user_id, new_password, bump_version=False)


# ---------------- 管理员操作 ----------------
def list_users(
    actor_id: int,
    keyword: str = "",
    role: str = "",
    grade: str = "",
) -> list[dict]:
    """查询用户列表。普通管理员与最高管理员都可查。"""
    _require(actor_id, ("admin", "super_admin"))
    sql = "SELECT * FROM users WHERE 1 = 1"
    params: list = []
    if keyword.strip():
        sql += " AND username LIKE ?"
        params.append(f"%{keyword.strip()}%")
    if role:
        sql += " AND role = ?"
        params.append(role)
    if grade:
        sql += " AND grade = ?"
        params.append(grade)
    sql += " ORDER BY CASE role WHEN 'super_admin' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, id ASC"

    conn = _connect()
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def admin_create_user(
    actor_id: int,
    username: str,
    password: str,
    grade: str,
    role: str = "user",
) -> int:
    _require(actor_id, ("super_admin",))
    return register(username, password, grade, role)


def admin_delete_user(actor_id: int, user_id: int) -> None:
    actor = _require(actor_id, ("super_admin",))
    if user_id == actor["id"]:
        raise AuthError("不能删除自己的账号。")
    target = get_user(user_id)
    if target is None:
        raise AuthError("目标用户不存在。")
    if target["role"] == "super_admin" and count_super_admins() <= 1:
        raise AuthError("不能删除最后一个最高管理员。")

    conn = _connect()
    try:
        with conn:
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    finally:
        conn.close()


def admin_set_role(actor_id: int, user_id: int, role: str) -> None:
    actor = _require(actor_id, ("super_admin",))
    if role not in ROLES:
        raise AuthError(f"角色必须是以下之一：{'、'.join(ROLES)}")
    if user_id == actor["id"] and role != "super_admin":
        raise AuthError("不能取消自己的最高管理员权限。")
    target = get_user(user_id)
    if target is None:
        raise AuthError("目标用户不存在。")
    if (
        target["role"] == "super_admin"
        and role != "super_admin"
        and count_super_admins() <= 1
    ):
        raise AuthError("不能降级最后一个最高管理员。")

    conn = _connect()
    try:
        with conn:
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
    finally:
        conn.close()


def admin_reset_password(actor_id: int, user_id: int, new_password: str) -> None:
    """重置密码（管理员无法查看原密码，只能直接设新密码）。"""
    _require(actor_id, ("super_admin",))
    if len(new_password or "") < MIN_PASSWORD_LEN:
        raise AuthError(f"新密码至少 {MIN_PASSWORD_LEN} 位。")
    if get_user(user_id) is None:
        raise AuthError("目标用户不存在。")
    _write_password(user_id, new_password)


def admin_set_active(actor_id: int, user_id: int, active: bool) -> None:
    actor = _require(actor_id, ("super_admin",))
    if user_id == actor["id"] and not active:
        raise AuthError("不能禁用自己的账号。")
    if get_user(user_id) is None:
        raise AuthError("目标用户不存在。")
    conn = _connect()
    try:
        with conn:
            # 禁用时同时递增 session_version，让该用户已登录的会话立即失效
            conn.execute(
                "UPDATE users SET is_active = ?,"
                " session_version = session_version + ? WHERE id = ?",
                (1 if active else 0, 0 if active else 1, user_id),
            )
    finally:
        conn.close()


def _write_password(user_id: int, new_password: str, bump_version: bool = True) -> None:
    """写入新密码。

    bump_version=True 时递增 session_version，使该用户所有已登录会话在下次交互时失效
    （管理员重置密码走这条路径）。
    """
    hash_hex, salt_hex = hash_password(new_password)
    sql = "UPDATE users SET password_hash = ?, salt = ?"
    params: list = [hash_hex, salt_hex]
    if bump_version:
        sql += ", session_version = session_version + 1"
    sql += " WHERE id = ?"
    params.append(user_id)

    conn = _connect()
    try:
        with conn:
            conn.execute(sql, params)
    finally:
        conn.close()


# ---------------- 首个超管引导（仅 CLI） ----------------
def bootstrap_super_admin(username: str, password: str) -> int:
    """创建最高管理员；若用户名已存在则提升为超管并重置密码。

    **仅供本地 CLI 调用**（创建第一个超管时没有操作者可供校验），
    不在任何界面暴露，避免被用于提权。
    """
    existing = get_user_by_name(username)
    if existing:
        _write_password(existing["id"], password)
        conn = _connect()
        try:
            with conn:
                conn.execute(
                    "UPDATE users SET role = 'super_admin', is_active = 1 WHERE id = ?",
                    (existing["id"],),
                )
        finally:
            conn.close()
        return int(existing["id"])
    return register(username, password, GRADES[-1], role="super_admin")


# ---------------- 会话有效性校验 ----------------
def check_session(user_id: int | None, expected_version: int | None) -> tuple[bool, str]:
    """校验已登录会话是否仍然有效。返回 (是否有效, 失效原因)。

    失效条件：账号被删除 / 被禁用 / session_version 变化（管理员重置过密码）。
    前端应在每次 rerun 时调用，失效即强制登出。
    """
    if user_id is None:
        return False, "未登录。"
    user = get_user(user_id)
    if user is None:
        return False, "账号不存在。"
    if not user.get("is_active", 1):
        return False, "你的账号已被管理员禁用，请联系管理员。"
    if expected_version is not None and user["session_version"] != expected_version:
        return False, "密码已被管理员重置，请使用新密码重新登录。"
    return True, ""


# ---------------- 展示辅助 ----------------
def mask_hash(password_hash: str, keep: int = 16) -> str:
    """用于界面展示的哈希前缀；证明"密码已加密且不可逆"，但不足以还原。"""
    if not password_hash:
        return "—"
    return password_hash[:keep] + "…"
