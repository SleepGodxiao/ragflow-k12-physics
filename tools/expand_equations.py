# -*- coding: utf-8 -*-
"""用 sympy 为模型库自动推导「变形式」，扩充范式覆盖（只读预览，不写入）。

思路
  模型库里 `equations` 只有正向公式（如 p = F/S），但题目常问反向（求压力 F）。
  用 sympy 对每个方程解出每个变量，就是天然的"范式"。
  纯符号推导，无模型幻觉，可 100% 复核。

用法
  python tools/expand_equations.py            # 预览
  python tools/expand_equations.py --json     # 输出拟写入的 JSON 片段
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import sympy as sp

MODELS_PATH = Path("kb_models/models.json")

# 每个模型最多补充几条变形式（控制候选规模，避免 LLM 选择困难）
MAX_PER_MODEL = 2
# 不求解这些目标（物理常数 / 个数 / 无需反解）
SKIP_TARGETS = {
    "g", "pi", "e", "n", "k", "G_const", "R_const", "h_planck",
    "c_light", "c", "T_half", "N0",
}


def normalize(expr: str) -> str:
    """把物理写法转成 sympy 可解析的表达式。"""
    s = expr.replace("^", "**")
    s = s.replace("×", "*").replace("÷", "/")
    return s.strip()


def split_eq(eq: str) -> tuple[str, str] | None:
    if "=" not in eq:
        return None
    left, right = eq.split("=", 1)
    left, right = left.strip(), right.strip()
    if not left or not right:
        return None
    return left, right


def collect_symbols(*exprs: str) -> dict[str, sp.Symbol]:
    """从表达式里收集变量名（支持 rho_liquid 这类下划线命名）。"""
    names = set()
    for e in exprs:
        for tok in re.findall(r"[A-Za-z_][A-Za-z_0-9]*", e):
            if tok in {"sqrt", "sin", "cos", "tan", "abs", "pi", "e"}:
                continue
            if tok.isdigit():
                continue
            names.add(tok)
    return {n: sp.Symbol(n) for n in names}


def derive(eq_str: str, skip: set[str] | None = None) -> tuple[list[str], str | None]:
    """对一个方程，解出其中每个变量，返回 (新表达式列表, 错误信息)。"""
    skip = skip or set()
    parts = split_eq(eq_str)
    if not parts:
        return [], "no '=' in equation"
    left, right = parts
    syms = collect_symbols(normalize(left), normalize(right))
    if not syms:
        return [], "no symbols"
    try:
        local = dict(syms)
        lhs = sp.sympify(normalize(left), locals=local)
        rhs = sp.sympify(normalize(right), locals=local)
    except Exception as exc:  # noqa: BLE001
        return [], f"parse error: {exc}"

    eq = sp.Eq(lhs, rhs)
    out: list[str] = []
    for name, sym in syms.items():
        if name in skip:
            continue
        if sym in lhs.free_symbols and sym not in rhs.free_symbols:
            continue  # 本身就是显式定义式，跳过
        try:
            sols = sp.solve(eq, sym)
        except Exception:  # noqa: BLE001
            continue
        if len(sols) != 1:
            continue
        expr = sp.simplify(sols[0])
        if expr.free_symbols - set(syms.values()):
            continue
        text = f"{name} = {expr}"
        if text not in out:
            out.append(text)
    return out, None


def canon(expr: str) -> str:
    """归一化用于去重比较：去空格、符号排序。"""
    e = expr.replace(" ", "")
    if "=" not in e:
        return e
    a, b = e.split("=", 1)
    return f"{a}={''.join(sorted(b))}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="输出拟写入 JSON")
    args = ap.parse_args()

    raw = json.loads(MODELS_PATH.read_text(encoding="utf-8"))
    models = raw["models"]

    total_before = sum(len(m.get("equations", [])) for m in models)
    total_new = 0
    errors = []
    proposals: dict[str, list[str]] = {}

    for m in models:
        existing = list(m.get("equations") or [])
        if not existing:
            continue
        seen = {canon(e) for e in existing}
        added: list[str] = []
        # 只反解「主公式」（第一个方程），且每模型最多 MAX_PER_MODEL 条
        eq = existing[0]
        derived, err = derive(eq, SKIP_TARGETS)
        if err:
            errors.append((m["model_id"], eq, err))
        else:
            for d in derived:
                if len(added) >= MAX_PER_MODEL:
                    break
                if canon(d) in seen:
                    continue
                seen.add(canon(d))
                added.append(d)
        if added:
            proposals[m["model_id"]] = added
            total_new += len(added)

    print(f"模型数: {len(models)}")
    print(f"现有方程: {total_before}")
    print(f"可自动补充: {total_new}  （补后 {total_before + total_new}）")
    print(f"推导失败: {len(errors)} 条\n")

    if args.json:
        out = []
        for mid, added in proposals.items():
            out.append({"model_id": mid, "add": added})
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    # 按补充数量排序展示
    for m in sorted(models, key=lambda x: -len(proposals.get(x["model_id"], [])))[:15]:
        added = proposals.get(m["model_id"], [])
        if not added:
            continue
        print(f"{m['model_id']}（{m['name']}，{m['grade']}）")
        print(f"  现有: {m['equations']}")
        for a in added:
            print(f"  + {a}")
        print()

    if errors:
        print("=== 推导失败 ===")
        for mid, eq, err in errors[:10]:
            print(f"  {mid}: {eq} → {err}")


if __name__ == "__main__":
    main()
