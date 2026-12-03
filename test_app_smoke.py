"""app.py 冒烟测试：用 Streamlit AppTest 在无头环境验证登录门禁与分级视图。

验证点：
  1. 未登录：不渲染提问按钮，只显示登录/注册
  2. 普通用户：有提问按钮，无「用户管理」视图
  3. 普通管理员：有「用户管理」视图，可看列表，但无增删改按钮
  4. 最高管理员：有「新建用户」「删除用户」等操作入口

运行：python test_app_smoke.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="k12app_")
os.environ["K12_USERS_DB"] = str(Path(_TMP) / "users.db")

sys.path.insert(0, str(Path(__file__).resolve().parent / "mvp"))

import auth  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

passed, failed = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


# 预置三个角色
stu_id = auth.register("alice", "pass1234", "八年级")
adm_id = auth.register("viewer", "viewpass1", "八年级", role="admin")
root_id = auth.register("root", "rootpass1", "高三", role="super_admin")


def make_app(
    role: str, user_id: int, username: str, grade: str, session_version: int = 0
) -> AppTest:
    at = AppTest.from_file("mvp/app.py", default_timeout=90)
    at.session_state["authenticated"] = True
    at.session_state["user_id"] = user_id
    at.session_state["username"] = username
    at.session_state["grade"] = grade
    at.session_state["role"] = role
    at.session_state["session_version"] = session_version
    at.run()
    return at


print("=== 1. 未登录状态 ===")
at0 = AppTest.from_file("mvp/app.py", default_timeout=90)
at0.run()
check("脚本执行无异常", not at0.exception, str(at0.exception[0]) if at0.exception else "")
labels0 = [b.label for b in at0.button]
check("未渲染聊天输入框（未登录）", len(at0.chat_input) == 0, f"chat_input={len(at0.chat_input)}")
check("存在登录/注册输入框", len(at0.text_input) >= 2, f"text_input={len(at0.text_input)}")

print("\n=== 2. 普通用户 ===")
at1 = make_app("user", stu_id, "alice", "八年级")
check("执行无异常", not at1.exception, str(at1.exception[0]) if at1.exception else "")
labels1 = [b.label for b in at1.button]
check("有底部聊天输入框", len(at1.chat_input) >= 1, f"chat_input={len(at1.chat_input)}")
check("有「退出登录」按钮", "退出登录" in labels1)
seg1 = [s.label for s in at1.segmented_control]
check("无视图切换（普通用户无管理入口）", not seg1, f"segmented={seg1}")

print("\n=== 3. 普通管理员 ===")
at2 = make_app("admin", adm_id, "viewer", "八年级")
check("执行无异常", not at2.exception, str(at2.exception[0]) if at2.exception else "")
seg2 = [s.label for s in at2.segmented_control]
check("出现「视图」切换", "视图" in seg2, f"segmented={seg2}")

# 切到用户管理
at2.segmented_control[0].set_value("用户管理").run()
check("切换到用户管理无异常", not at2.exception, str(at2.exception[0]) if at2.exception else "")
check("渲染用户表格", len(at2.dataframe) >= 1, f"dataframe={len(at2.dataframe)}")
labels2 = [b.label for b in at2.button]
check("普通管理员无「创建用户」入口", "创建用户" not in labels2, f"buttons={labels2}")
check("普通管理员无「删除用户」入口", "删除用户" not in labels2, f"buttons={labels2}")

print("\n=== 4. 最高管理员 ===")
at3 = make_app("super_admin", root_id, "root", "高三")
check("执行无异常", not at3.exception, str(at3.exception[0]) if at3.exception else "")
seg3 = [s.label for s in at3.segmented_control]
check("出现「视图」切换", "视图" in seg3, f"segmented={seg3}")

at3.segmented_control[0].set_value("用户管理").run()
check("切换到用户管理无异常", not at3.exception, str(at3.exception[0]) if at3.exception else "")
check("渲染用户表格", len(at3.dataframe) >= 1, f"dataframe={len(at3.dataframe)}")
labels3 = [b.label for b in at3.button]
check("有「创建用户」入口", "创建用户" in labels3, f"buttons={labels3}")
check("有「删除用户」入口", "删除用户" in labels3, f"buttons={labels3}")
check("有「重置密码」入口", "重置密码" in labels3, f"buttons={labels3}")


print("\n=== 5. 会话失效被强制登出 ===")
at4 = make_app("user", stu_id, "alice", "八年级", session_version=99999)
check("执行无异常", not at4.exception, str(at4.exception[0]) if at4.exception else "")
check("失效会话的 authenticated 被清除", not at4.session_state["authenticated"])
labels4 = [b.label for b in at4.button]
check("回到登录页（无聊天输入框）", len(at4.chat_input) == 0, f"chat_input={len(at4.chat_input)}")
warns = [str(w.value) for w in at4.warning]
check("显示会话失效原因", any("会话已失效" in w for w in warns), f"warnings={warns}")

print("\n=== 6. 正常会话不受影响 ===")
at5 = make_app("user", stu_id, "alice", "八年级", session_version=0)
check("正常会话保持登录", bool(at5.session_state["authenticated"]))
check("正常会话有聊天输入框", len(at5.chat_input) >= 1)

print(f"\n{'=' * 46}")
print(f"结果：{passed} 通过 / {failed} 失败")
if failed:
    raise SystemExit(1)
