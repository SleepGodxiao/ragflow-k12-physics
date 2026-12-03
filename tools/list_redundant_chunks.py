# -*- coding: utf-8 -*-
"""生成「可删除的冗余教材块」候选清单（CSV，Excel 可直接打开）。

判据：无公式、无例题、无实验、无习题 —— 这类块纯叙述，与知识点重叠最高。
输出：kb_textbook/_redundancy_candidates.csv
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path("kb_textbook")
OUT = ROOT / "_redundancy_candidates.csv"


def main() -> None:
    rows = []
    for m in sorted(ROOT.rglob("*.meta.json")):
        if m.name.startswith("_"):
            continue
        d = json.loads(m.read_text(encoding="utf-8"))
        md = m.with_suffix("").with_suffix(".md")
        if not md.exists():
            continue
        text = md.read_text(encoding="utf-8")

        has_formula = bool(re.search(r"[=＝]", text))
        has_example = bool(re.search(r"例\s*题|^\s*解\s", text, re.M))
        has_experiment = bool(re.search(r"实验|探究|演示|做一做", text))
        has_exercise = bool(re.search(r"练习与应用|练习|习题", text))
        pure = not (has_formula or has_example or has_experiment or has_exercise)
        if not pure:
            continue

        preview = " ".join(text.split())[:120]
        rows.append({
            "序号": len(rows) + 1,
            "学段": d.get("grade", ""),
            "教材": d.get("book", ""),
            "章": d.get("chapter", ""),
            "节": d.get("section", ""),
            "字数": len(text),
            "内容预览": preview,
            "文件名": md.name,
            "建议": "删除",
        })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print(f"候选 {len(rows)} 条 → {OUT}")
    print(f"平均字数: {sum(r['字数'] for r in rows)//max(len(rows),1)}")
    print("\n各教材分布:")
    for book, n in Counter(r["教材"] for r in rows).most_common():
        print(f"  {book}: {n}")
    print("\n操作：用 Excel 打开，把「建议」列改成「保留」即可排除该条；")
    print("      确认后运行 python tools/delete_redundant_chunks.py")


if __name__ == "__main__":
    main()
