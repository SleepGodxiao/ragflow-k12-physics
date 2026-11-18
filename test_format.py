"""normalize_latex 单元测试：验证 LaTeX 分隔符规范化。

背景：Streamlit 的 st.markdown 只认 `$...$` 与独占一行的 `$$...$$`，
不认 `\(...\)` / `\[...\]`；而大模型习惯输出后者，导致公式被当成普通文本。

运行：python test_format.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "mvp"))
from solver import format_value, normalize_latex, strip_internal_refs  # noqa: E402

passed, failed = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


print("=== 1. 行内公式 \\\\( ... \\\\) -> $...$ ===")
raw = r"速度 \(v = 10\ \text{m/s}\)，时间 \(t = 3\ \text{s}\)。"
out = normalize_latex(raw)
check("转成 $...$", "$v = 10\\ \\text{m/s}$" in out, repr(out))
check("不再含 \\(", "\\(" not in out, repr(out))
check("两处都转换", out.count("$") == 4, repr(out))
check("正文保留", "速度" in out and "时间" in out, repr(out))

print("\n=== 2. 块级公式 \\\\[ ... \\\\] -> 独占行的 $$...$$ ===")
raw = r"公式：\[ mgh = \frac{1}{2}mv^2 \] 完毕。"
out = normalize_latex(raw)
check("含 $$", "$$" in out, repr(out))
check("$$ 前后有换行", "\n$$\n" in out and "\n$$\n" in out, repr(out))
check("不再含 \\[", "\\[" not in out, repr(out))
check("内容保留", "mgh" in out and "frac{1}{2}" in out, repr(out))

print("\n=== 3. 混合场景 ===")
raw = r"先看 \(a=1\)，再代入 \[ b=2a \] 得到结果。"
out = normalize_latex(raw)
check("行内已转换", "$a=1$" in out, repr(out))
check("块级已转换", "\n$$\n" in out, repr(out))
check("无残留原生分隔符", "\\(" not in out and "\\[" not in out, repr(out))

print("\n=== 4. 无公式文本保持不变 ===")
raw = "这是一段普通文本，没有任何公式。"
check("原样返回", normalize_latex(raw) == raw)

print("\n=== 5. 未闭合分隔符不吞文本 ===")
raw = r"这里只有 \( 没有闭合，后面还有文字。"
out = normalize_latex(raw)
check("未闭合保持原样", out == raw, repr(out))

print("\n=== 6. 已经是 $...$ 的不被破坏 ===")
raw = r"速度 $v = 10\ \text{m/s}$ 保持不变。"
check("原样返回", normalize_latex(raw) == raw, repr(normalize_latex(raw)))

print("\n=== 7. 多行块级公式 ===")
raw = "推导：\n\\[\nmgh = \\frac{1}{2}mv^2\n\\]\n所以 v = sqrt(2gh)。"
out = normalize_latex(raw)
check("多行块级已转换", "\\[" not in out, repr(out))
check("内容完整", "mgh" in out and "sqrt(2gh)" in out, repr(out))

print("\n=== 8. 空值与非字符串 ===")
check("空字符串", normalize_latex("") == "")
check("None 安全", normalize_latex(None) is None)


print("\n=== 9. 内部标识清理（doc_id / model_id） ===")
cases = [
    ("全角括号", "根据速度公式（doc_id：speed）：", "根据速度公式："),
    ("半角括号", "[1] 匀速 (doc_id: 327602a0) 的公式", "[1] 匀速 的公式"),
    ("model_id", "公式（model_id：mech-energy）如下", "公式如下"),
    ("等号裸写", "参考 doc_id=speed 的方程", "参考 的方程"),
    ("正常文本不变", "这是一段正常文本。", "这是一段正常文本。"),
    ("名称式来源保留", "根据八年级·速度公式", "根据八年级·速度公式"),
    ("公式内容保留", "公式 $s = vt$（doc_id：speed）", "公式 $s = vt$"),
]
for name, raw, expect in cases:
    got = strip_internal_refs(raw)
    check(name, expect in got, f"得到 {got!r}，期望包含 {expect!r}")

check("清理后无 doc_id", "doc_id" not in strip_internal_refs("（doc_id：x）"))
check("清理后无 model_id", "model_id" not in strip_internal_refs("（model_id：y）"))
check("空值安全", strip_internal_refs("") == "")


print("\n=== 10. 数值格式化（4 位有效数字） ===")
num_cases = [
    ("长浮点", 0.8333333333333334, 0.8333),
    ("无理数结果", 3.4641016151377544, 3.464),
    ("整数保持", 30.0, 30.0),
    ("四位数整数", 1100.0, 1100.0),
    ("小数值", 0.01, 0.01),
    ("零", 0.0, 0.0),
    ("负数", -2.5, -2.5),
]
for name, raw, expect in num_cases:
    got = format_value(raw)
    check(name, abs(got - expect) < 1e-9, f"{raw!r} -> {got!r}，期望 {expect!r}")

check("整数不出现小数点后冗余", format_value(30.0) == 30.0)
check("None 安全", format_value(None) is None)
check("字符串安全", format_value("abc") == "abc")
check("inf 安全", format_value(float("inf")) == float("inf"))

print(f"\n{'=' * 46}")
print(f"结果：{passed} 通过 / {failed} 失败")
if failed:
    raise SystemExit(1)
