"""auth.py 单元测试：不依赖 Streamlit，也不需要 RAGFlow。

覆盖：注册校验 / 登录 / 密码存储安全 / 学段绑定 / 三级角色权限 / 管理员 CRUD / 保护规则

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


def db_row(username: str) -> sqlite3.Row:
    conn = sqlite3.connect(os.environ["K12_USERS_DB"])
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()
    return row


print("=== 1. 注册与参数校验 ===")
uid = auth.register("alice", "pass1234", "八年级")
check("注册成功并返回 user_id", isinstance(uid, int) and uid > 0, f"uid={uid}")
check("新用户默认角色为 user", db_row("alice")["role"] == "user")
check("新用户默认启用", db_row("alice")["is_active"] == 1)

expect_error("重复用户名被拒", lambda: auth.register("alice", "other123", "九年级"))
expect_error("空用户名被拒", lambda: auth.register("", "pass1234", "八年级"))
expect_error("短密码被拒", lambda: auth.register("bob", "123", "八年级"))
expect_error("非法学段被拒", lambda: auth.register("carol", "pass1234", "大学"))
expect_error("非法角色被拒", lambda: auth.register("dave", "pass1234", "八年级", "root"))

print("\n=== 2. 登录 ===")
user = auth.login("alice", "pass1234")
check("登录成功且返回角色", user["username"] == "alice" and user["role"] == "user", str(user))
check("登录写入 last_login_at", db_row("alice")["last_login_at"] is not None)
expect_error("密码错误被拒", lambda: auth.login("alice", "wrongpass"))
expect_error("用户不存在被拒", lambda: auth.login("nobody", "pass1234"))

print("\n=== 3. 密码存储安全 ===")
row = db_row("alice")
check("库中不存明文密码", row["password_hash"] != "pass1234")
check("哈希为 64 位十六进制（SHA256）", len(row["password_hash"]) == 64)
check("盐存在且为 32 位十六进制（16 字节）", len(row["salt"]) == 32)
check("mask_hash 只暴露前 16 位", auth.mask_hash(row["password_hash"]).endswith("…"))

auth.register("dave", "pass1234", "高一")
check("相同密码在不同用户上哈希不同（独立盐生效）", db_row("dave")["password_hash"] != row["password_hash"])

print("\n=== 4. 学段绑定与切换 ===")
auth.update_grade(uid, "九年级")
check("切换学段后登录返回新学段", auth.login("alice", "pass1234")["grade"] == "九年级")
expect_error("非法学段切换被拒", lambda: auth.update_grade(uid, "大学"))

print("\n=== 5. 自助改密码 ===")
auth.change_own_password(uid, "pass1234", "newpass99")
check("改密码后可用新密码登录", auth.login("alice", "newpass99")["username"] == "alice")
expect_error("旧密码已失效", lambda: auth.login("alice", "pass1234"))
expect_error("旧密码错误时拒绝改密", lambda: auth.change_own_password(uid, "wrong", "another99"))

print("\n=== 6. 三级角色与权限矩阵 ===")
root_id = auth.register("root", "rootpass1", "高三", role="super_admin")
admin_id = auth.register("viewer", "viewpass1", "八年级", role="admin")
stu_id = auth.register("student", "studpass1", "八年级")

check("最高管理员角色正确", db_row("root")["role"] == "super_admin")
check("普通管理员角色正确", db_row("viewer")["role"] == "admin")

# 普通用户无任何管理权限
expect_error("普通用户不能查列表", lambda: auth.list_users(stu_id))
expect_error("普通用户不能建号", lambda: auth.admin_create_user(stu_id, "x1", "xxxxxx", "八年级"))

# 普通管理员：可查，不可增删改
users = auth.list_users(admin_id)
check("普通管理员可查列表", len(users) >= 4, f"n={len(users)}")
check("列表按角色排序（超管在前）", users[0]["role"] == "super_admin")
expect_error("普通管理员不能建号", lambda: auth.admin_create_user(admin_id, "x2", "xxxxxx", "八年级"))
expect_error("普通管理员不能删号", lambda: auth.admin_delete_user(admin_id, stu_id))
expect_error("普通管理员不能改角色", lambda: auth.admin_set_role(admin_id, stu_id, "admin"))
expect_error("普通管理员不能重置密码", lambda: auth.admin_reset_password(admin_id, stu_id, "hacked123"))
expect_error("普通管理员不能禁用账号", lambda: auth.admin_set_active(admin_id, stu_id, False))

print("\n=== 7. 最高管理员的增删改查 ===")
new_id = auth.admin_create_user(root_id, "created", "created123", "高一", "user")
check("最高管理员可建号", isinstance(new_id, int) and db_row("created") is not None)

auth.admin_set_role(root_id, new_id, "admin")
check("可提升为普通管理员", db_row("created")["role"] == "admin")

auth.admin_reset_password(root_id, new_id, "reset1234")
check("重置密码后可用新密码登录", auth.login("created", "reset1234")["username"] == "created")
expect_error("重置后旧密码失效", lambda: auth.login("created", "created123"))

auth.admin_set_active(root_id, new_id, False)
check("禁用后 is_active=0", db_row("created")["is_active"] == 0)
expect_error("被禁用账号无法登录", lambda: auth.login("created", "reset1234"))
auth.admin_set_active(root_id, new_id, True)
check("重新启用后可登录", auth.login("created", "reset1234")["username"] == "created")

check("按角色筛选", all(u["role"] == "admin" for u in auth.list_users(root_id, role="admin")))
check("按学段筛选", all(u["grade"] == "高一" for u in auth.list_users(root_id, grade="高一")))
check("按关键字筛选", len(auth.list_users(root_id, keyword="cre")) == 1)

auth.admin_delete_user(root_id, new_id)
check("最高管理员可删号", db_row("created") is None)

print("\n=== 8. 保护规则 ===")
expect_error("不能删除自己", lambda: auth.admin_delete_user(root_id, root_id))
expect_error("不能取消自己的超管权限", lambda: auth.admin_set_role(root_id, root_id, "admin"))
expect_error("不能禁用自己", lambda: auth.admin_set_active(root_id, root_id, False))
expect_error("不能把自己降级为普通用户", lambda: auth.admin_set_role(root_id, root_id, "user"))

root2 = auth.register("root2", "root2pass", "高二", role="super_admin")
auth.admin_set_role(root_id, root2, "admin")
check("存在两个超管时可降级另一个超管", db_row("root2")["role"] == "admin")

print("\n=== 9. 哈希函数与计数 ===")
h1, s1 = auth.hash_password("same-password")
h2, s2 = auth.hash_password("same-password")
check("同密码两次哈希不同（随机盐）", h1 != h2 and s1 != s2)
check("verify_password 正确", auth.verify_password("same-password", h1, s1))
check("verify_password 错误密码返回 False", not auth.verify_password("bad", h1, s1))
check("count_super_admins 统计正确", auth.count_super_admins() == 1, f"n={auth.count_super_admins()}")


print("\n=== 10. 会话有效性（强制退出机制） ===")
root_login = auth.login("root", "rootpass1")
root_v = root_login["session_version"]
ok, reason = auth.check_session(root_id, root_v)
check("正常会话有效", ok, reason)

victim_id = auth.admin_create_user(root_id, "victim", "victim123", "八年级", "user")
victim_v = auth.login("victim", "victim123")["session_version"]
ok, _ = auth.check_session(victim_id, victim_v)
check("重置前会话有效", ok)

auth.admin_reset_password(root_id, victim_id, "newvictim1")
ok, reason = auth.check_session(victim_id, victim_v)
check("管理员重置密码后旧会话失效", not ok and "重置" in reason, reason)

victim_v2 = auth.login("victim", "newvictim1")["session_version"]
check("用新密码登录后版本递增", victim_v2 > victim_v, f"{victim_v} -> {victim_v2}")
ok, _ = auth.check_session(victim_id, victim_v2)
check("新会话有效", ok)

auth.admin_set_active(root_id, victim_id, False)
ok, reason = auth.check_session(victim_id, victim_v2)
check("管理员禁用账号后会话失效", not ok and "禁用" in reason, reason)

auth.admin_set_active(root_id, victim_id, True)
auth.admin_delete_user(root_id, victim_id)
ok, reason = auth.check_session(victim_id, victim_v2)
check("账号被删除后会话失效", not ok and "不存在" in reason, reason)

chg_id = auth.register("selfchg", "selfpass1", "八年级")
chg_v = auth.login("selfchg", "selfpass1")["session_version"]
auth.change_own_password(chg_id, "selfpass1", "selfpass2")
ok, _ = auth.check_session(chg_id, chg_v)
check("自己改密码后当前会话仍有效（不踢自己）", ok)

print(f"\n{'=' * 46}")
print(f"结果：{passed} 通过 / {failed} 失败")
if failed:
    raise SystemExit(1)
