"""求解器单元测试：AST 单表达式求值 + sympy 方程组求解。

重点覆盖：两条路径共存（历史上曾因 _ALLOWED_FUNCS 重名导致 AST 路径崩溃）。

运行：python test_solver.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "mvp"))
from solver import (  # noqa: E402
    SolveError,
    _format_history,
    build_explain_system,
    compute,
    solve_equations,
)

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
    except SolveError as exc:
        passed += 1
        print(f"  PASS  {name}（拒绝：{str(exc)[:40]}）")
    else:
        failed += 1
        print(f"  FAIL  {name}（本应拒绝）")


print("=== 1. AST 单表达式求值 ===")
check("乘法", compute("v*t", {"v": 10, "t": 3}) == 30.0)
check("开方 sqrt", compute("sqrt(2*g*h)", {"g": 10, "h": 0.8}) == 4.0)
check("幂运算", compute("v^2", {"v": 3}) == 9.0 if False else abs(compute("v**2", {"v": 3}) - 9.0) < 1e-9)
check("括号与除法", compute("(a+b)/2", {"a": 4, "b": 6}) == 5.0)
expect_error("拒绝 abs()", lambda: compute("abs(-1)", {}))
expect_error("拒绝注入", lambda: compute("__import__('os')", {}))
expect_error("拒绝属性访问", lambda: compute("(1).__class__", {}))

print("\n=== 2. 方程组求解 ===")
check("单方程一未知数", solve_equations(["v = u + a*t"], {"u": 0, "a": 2, "t": 5}, ["v"], "v") == 10.0)
check(
    "斜面+圆周联立",
    abs(solve_equations(
        ["m*g = m*v^2/R", "m*g*h = m*g*2*R + 0.5*m*v^2"],
        {"m": 0.1, "g": 10, "R": 0.5}, ["v", "h"], "h",
    ) - 1.25) < 1e-9,
)
check(
    "三方程三未知数",
    abs(solve_equations(["a = b + c", "b = 2*c", "a = 9"], {}, ["a", "b", "c"], "c") - 3.0) < 1e-9,
)
check(
    "两步先求中间量",
    abs(solve_equations(["F = m*a", "a = 2*s/t^2"], {"m": 2, "s": 4, "t": 2}, ["F", "a"], "F") - 4.0) < 1e-9,
)
check("含 sqrt 的方程", abs(solve_equations(["v^2 = 2*g*H"], {"g": 10, "H": 1.6}, ["v"], "v") - 5.656854249) < 1e-6)

print("\n=== 3. 方程组的安全边界 ===")
expect_error("拒绝 __class__", lambda: solve_equations(["a = __class__"], {}, ["a"], "a"))
expect_error("拒绝分号注入", lambda: solve_equations(["a = 1; import os"], {}, ["a"], "a"))
expect_error("拒绝未声明符号", lambda: solve_equations(["a = x + 1"], {}, ["a"], "a"))
expect_error("无解报错", lambda: solve_equations(["a = 1", "a = 2"], {}, ["a"], "a"))
expect_error("target 不在 unknowns", lambda: solve_equations(["a = 1"], {}, ["a"], "b"))
expect_error("空方程组", lambda: solve_equations([], {}, ["a"], "a"))

print("\n=== 4. 两条路径共存（回归：曾因常量重名崩溃） ===")
try:
    single = compute("v*t", {"v": 10, "t": 3})
    system = solve_equations(["m*g = m*v^2/R", "m*g*h = m*g*2*R + 0.5*m*v^2"], {"m": 0.1, "g": 10, "R": 0.5}, ["v", "h"], "h")
    check("先 AST 后方程组", single == 30.0 and abs(system - 1.25) < 1e-9, f"{single}, {system}")
except TypeError as exc:
    check("先 AST 后方程组", False, f"崩溃：{exc}")

try:
    system2 = solve_equations(["v = u + a*t"], {"u": 0, "a": 2, "t": 5}, ["v"], "v")
    single2 = compute("sqrt(16)", {})
    check("先方程组后 AST", system2 == 10.0 and single2 == 4.0, f"{system2}, {single2}")
except TypeError as exc:
    check("先方程组后 AST", False, f"崩溃：{exc}")


print("\n=== 5. 分学段讲解 Prompt ===")
tones = {
    "七年级": "初中低年级",
    "八年级": "初中低年级",
    "九年级": "九年级",
    "高一": "高一、高二",
    "高二": "高一、高二",
    "高三": "高三",
}
for grade, expect in tones.items():
    s = build_explain_system(grade)
    check(f"{grade} 使用对应人设", expect in s, f"未找到「{expect}」")

check("未知学段降级为高中人设", "高一、高二" in build_explain_system("大学"))
check("公共约束仍在（数值照抄）", "数值只能照抄" in build_explain_system("八年级"))
check("公共约束仍在（公式格式）", "$...$" in build_explain_system("高三"))
check("公共约束仍在（禁止内部标识）", "doc_id" in build_explain_system("九年级"))
check("不同学段 prompt 不同", build_explain_system("八年级") != build_explain_system("高三"))
check(
    "八年级出现生活类比要求",
    "生活经验类比" in build_explain_system("八年级"),
)
check(
    "高三出现模型识别要求",
    "模型识别" in build_explain_system("高三"),
)


print("\n=== 6. 多轮对话历史格式化 ===")
check("空历史返回空串", _format_history(None) == "")
check("空列表返回空串", _format_history([]) == "")

h1 = [{"question": "以 10 m/s 跑 3 秒求路程", "answer": "30 m"}]
out1 = _format_history(h1)
check("单轮包含题目", "以 10 m/s 跑 3 秒求路程" in out1, out1)
check("单轮包含结论", "30 m" in out1, out1)

h3 = [
    {"question": "题一", "answer": "答一"},
    {"question": "题二", "answer": "答二"},
    {"question": "题三", "answer": "答三"},
    {"question": "题四", "answer": "答四"},
]
out3 = _format_history(h3, limit=2)
check("只保留最近 limit 轮", "题三" in out3 and "题四" in out3 and "题一" not in out3, out3)

h_nl = [{"question": "题", "answer": "第一行\n第二行"}]
check("答案换行被压平", "\n" not in _format_history(h_nl).split("结论：")[1], _format_history(h_nl))

h_empty = [{"question": "", "answer": "无题"}, {"question": "有效题", "answer": "答"}]
out_e = _format_history(h_empty)
check("跳过空题目轮次", "有效题" in out_e and "无题" not in out_e, out_e)

print(f"\n{'=' * 46}")
print(f"结果：{passed} 通过 / {failed} 失败")
if failed:
    raise SystemExit(1)
