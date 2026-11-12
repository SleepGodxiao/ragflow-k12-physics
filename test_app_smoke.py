"""app.py 冒烟测试：用 Streamlit AppTest 在无头环境验证登录门禁。

验证点：
  1. 未登录时脚本能正常执行（不抛异常）
  2. 未登录时不渲染「开始解题」按钮（st.stop 生效）
  3. 登录界面存在（有登录表单的输入框）
  4. 注册后能进入主界面，且学段从会话读取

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


print("=== 1. 未登录状态 ===")
at = AppTest.from_file("mvp/app.py", default_timeout=60)
at.run()

check("脚本执行无异常", not at.exception, str(at.exception[0]) if at.exception else "")
labels = [b.label for b in at.button]
check("未渲染「开始解题」按钮", "开始解题" not in labels, f"buttons={labels}")
check("未渲染「退出登录」按钮", "退出登录" not in labels, f"buttons={labels}")
check("存在登录/注册表单输入框", len(at.text_input) >= 2, f"text_input={len(at.text_input)}")

print("\n=== 2. 注册后进入主界面 ===")
# 通过直接写会话状态模拟已登录，避免依赖表单交互细节
at.session_state["authenticated"] = True
at.session_state["user_id"] = 1
at.session_state["username"] = "smoke_user"
at.session_state["grade"] = "八年级"
at.run()

check("已登录时执行无异常", not at.exception, str(at.exception[0]) if at.exception else "")
labels2 = [b.label for b in at.button]
check("出现「开始解题」按钮", "开始解题" in labels2, f"buttons={labels2}")
check("出现「退出登录」按钮", "退出登录" in labels2, f"buttons={labels2}")

# 主界面里不应再有「年级」下拉（学段来自会话）
select_labels = [s.label for s in at.selectbox]
check("主界面无「年级」下拉框", "年级" not in select_labels, f"selectbox={select_labels}")
check(
    "主界面有「切换学段」下拉",
    any("目标学段" in s for s in select_labels),
    f"selectbox={select_labels}",
)

print(f"\n{'=' * 46}")
print(f"结果：{passed} 通过 / {failed} 失败")
if failed:
    raise SystemExit(1)
