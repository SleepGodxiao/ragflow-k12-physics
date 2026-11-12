"""auth.py 单元测试：不依赖 Streamlit，也不需要 RAGFlow。

运行：python test_auth.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

# 必须在 import auth 之前指定独立数据库，避免污染真实 users.db
_TMP = tempfile.mkdtemp(prefix="k12auth_")
os.environ["K12_USERS_DB"] = str(Path(_TMP) / "users.db")

sys.path.insert(0, str(Path(__file__).resolve().parent / "mvp"))
import auth  # noqa: E402

passed, failed = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


def expect_error(name: str, fn) -> None:
    global passed, failed
    try:
        fn()
    except auth.AuthError as exc:
        passed += 1
        print(f"  PASS  {name}（拒绝：{exc}）")
    else:
        failed += 1
        print(f"  FAIL  {name}（本应拒绝，却成功了）")


print("=== 1. 注册 ===")
uid = auth.register("alice", "pass1234", "八年级")
check("注册成功并返回 user_id", isinstance(uid, int) and uid > 0, f"uid={uid}")

expect_error("重复用户名被拒", lambda: auth.register("alice", "other123", "九年级"))
expect_error("空用户名被拒", lambda: auth.register("", "pass1234", "八年级"))
expect_error("短密码被拒", lambda: auth.register("bob", "123", "八年级"))
expect_error("非法学段被拒", lambda: auth.register("carol", "pass1234", "大学"))

print("\n=== 2. 登录 ===")
user = auth.login("alice", "pass1234")
check("登录成功", user["username"] == "alice" and user["grade"] == "八年级", str(user))
expect_error("密码错误被拒", lambda: auth.login("alice", "wrongpass"))
expect_error("用户不存在被拒", lambda: auth.login("nobody", "pass1234"))

print("\n=== 3. 密码存储安全 ===")
conn = sqlite3.connect(os.environ["K12_USERS_DB"])
conn.row_factory = sqlite3.Row
row = conn.execute("SELECT * FROM users WHERE username='alice'").fetchone()
conn.close()

check("库中不存明文密码", row["password_hash"] != "pass1234")
check("哈希为 64 位十六进制（SHA256）", len(row["password_hash"]) == 64)
check("盐存在且为 32 位十六进制（16 字节）", len(row["salt"]) == 32)
check("哈希与盐不同", row["password_hash"] != row["salt"])

# 同一密码、不同用户 → 哈希不同（证明每用户独立盐）
auth.register("dave", "pass1234", "高一")
conn = sqlite3.connect(os.environ["K12_USERS_DB"])
conn.row_factory = sqlite3.Row
row2 = conn.execute("SELECT * FROM users WHERE username='dave'").fetchone()
conn.close()
check(
    "相同密码在不同用户上哈希不同（独立盐生效）",
    row2["password_hash"] != row["password_hash"] and row2["salt"] != row["salt"],
)

print("\n=== 4. 学段绑定与切换 ===")
auth.update_grade(uid, "九年级")
check("切换学段后登录返回新学段", auth.login("alice", "pass1234")["grade"] == "九年级")

auth.update_grade(uid, "高三")
check("再次切换并重新登录仍保持", auth.login("alice", "pass1234")["grade"] == "高三")
expect_error("非法学段切换被拒", lambda: auth.update_grade(uid, "大学"))
expect_error("不存在的用户切换被拒", lambda: auth.update_grade(99999, "八年级"))

print("\n=== 5. 查询与计数 ===")
u = auth.get_user(uid)
check("get_user 返回正确记录", u is not None and u["username"] == "alice")
check("count_users 统计正确", auth.count_users() == 2, f"count={auth.count_users()}")

print("\n=== 6. 哈希函数本身 ===")
h1, s1 = auth.hash_password("same-password")
h2, s2 = auth.hash_password("same-password")
check("同密码两次哈希不同（随机盐）", h1 != h2 and s1 != s2)
check("verify_password 正确", auth.verify_password("same-password", h1, s1))
check("verify_password 错误密码返回 False", not auth.verify_password("bad", h1, s1))

print(f"\n{'=' * 46}")
print(f"结果：{passed} 通过 / {failed} 失败")
if failed:
    raise SystemExit(1)
