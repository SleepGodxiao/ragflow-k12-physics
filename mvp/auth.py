"""轻量用户体系：SQLite + PBKDF2 加盐哈希。

设计约束：
- **刻意不 import streamlit**，保证可以在纯 Python 环境下单测；
- 学段绑定在用户记录上（不是浏览器 session），因此同一账号重新登录能恢复上次学段；
- 密码存储为 `pbkdf2_hmac('sha256', password, salt, 200_000)` 的十六进制串 + 独立随机盐，
  库中不出现明文，也不使用单次 MD5/SHA。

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

PBKDF2_ITERATIONS = 200_000
SALT_BYTES = 16
MIN_PASSWORD_LEN = 6
MAX_USERNAME_LEN = 32


class AuthError(ValueError):
    """可直接展示给用户的认证错误。"""


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """建表（幂等）。"""
    conn = _connect()
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    username      TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    salt          TEXT NOT NULL,
                    grade         TEXT NOT NULL,
                    created_at    TEXT NOT NULL
                )
                """
            )
    finally:
        conn.close()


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


def register(username: str, password: str, grade: str) -> int:
    """注册新用户，返回 user_id；参数非法或用户名冲突抛 AuthError。"""
    username = (username or "").strip()
    if not username:
        raise AuthError("用户名不能为空。")
    if len(username) > MAX_USERNAME_LEN:
        raise AuthError(f"用户名过长（最多 {MAX_USERNAME_LEN} 个字符）。")
    if len(password or "") < MIN_PASSWORD_LEN:
        raise AuthError(f"密码至少 {MIN_PASSWORD_LEN} 位。")
    if grade not in GRADES:
        raise AuthError(f"学段必须是以下之一：{'、'.join(GRADES)}")

    init_db()
    hash_hex, salt_hex = hash_password(password)
    conn = _connect()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, salt, grade, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (username, hash_hex, salt_hex, grade, time.strftime("%Y-%m-%d %H:%M:%S")),
            )
            return int(cur.lastrowid)
    except sqlite3.IntegrityError:
        raise AuthError(f"用户名「{username}」已被注册，请换一个。") from None
    finally:
        conn.close()


def login(username: str, password: str) -> dict:
    """校验通过返回 {id, username, grade}；失败统一报"用户名或密码错误"。"""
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
    return {"id": row["id"], "username": row["username"], "grade": row["grade"]}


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


def get_user(user_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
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
