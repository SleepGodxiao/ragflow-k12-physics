# -*- coding: utf-8 -*-
"""教材入库后的检索验证（不调 LLM，秒级完成）。

验证两件事
  1. 教材文档能否被检索到（source_type=textbook）
  2. 教材是否「挤占」了原有知识点文档的召回位

用法
  python tools/verify_textbook_retrieval.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mvp"))
import solver  # noqa: E402

# 教材书名前缀，用于判断召回来源
BOOK_PREFIXES = (
    "八年级上册_", "八年级下册_", "九年级（全）_",
    "高中必修第一册_", "高中必修第二册_", "高中必修第三册_",
    "选择性必修1_", "选择性必修2_", "选择性必修3_",
)

# 只有教材才可能覆盖的问题（知识点库偏概念，教材有推导与例题）
CASES = [
    ("液体压强怎么算", "八年级", "p = ρgh"),
    ("阿基米德原理是什么", "八年级", "F浮 = ρ液gV排"),
    ("杠杆的平衡条件", "八年级", "F1L1 = F2L2"),
    ("机械效率怎么求", "八年级", "η = W有用/W总"),
    ("牛顿第一定律的内容", "八年级", "惯性"),
    ("平抛运动的规律", "高一", "水平方向匀速"),
    ("向心力公式", "高一", "F = mv²/r"),
    ("机械能守恒的条件", "高一", "只有重力做功"),
    ("闭合电路欧姆定律", "高二", "I = ε/(R+r)"),
    ("洛伦兹力的方向判断", "高二", "左手定则"),
    ("法拉第电磁感应定律", "高二", "ε = nΔΦ/Δt"),
    ("光电效应方程", "高三", "Ek = hν - W"),
]


def is_textbook(title: str) -> bool:
    return any(title.startswith(p) for p in BOOK_PREFIXES)


def main() -> int:
    print(f"{'问题':<22} {'学段':<5} {'命中教材':<8} {'教材条数':<8} 前 3 条标题")
    print("-" * 100)

    hit = 0
    total_textbook_chunks = 0
    total_chunks = 0

    for q, grade, note in CASES:
        try:
            chunks = solver.retrieve(q, grade, top_k=5)
        except Exception as exc:  # noqa: BLE001
            print(f"{q:<22} {grade:<5} 检索失败: {exc}")
            continue

        titles = [c.get("title") or "" for c in chunks]
        tb = [t for t in titles if is_textbook(t)]
        total_chunks += len(titles)
        total_textbook_chunks += len(tb)
        if tb:
            hit += 1

        flag = "✓" if tb else "✗"
        print(f"{q:<22} {grade:<5} {flag:<8} {len(tb):<8} {' / '.join(t[:22] for t in titles[:3])}")

    print("-" * 100)
    print(f"教材命中率：{hit}/{len(CASES)}")
    if total_chunks:
        print(f"教材占召回位：{total_textbook_chunks}/{total_chunks} "
              f"（{total_textbook_chunks / total_chunks:.0%}）")
    print("\n说明：教材占位 30%~60% 属于正常（两层语料竞争）；"
          "\n      若 >80% 说明教材把知识点挤掉了，需要按 source_type 分流。")
    return 0 if hit else 1


if __name__ == "__main__":
    raise SystemExit(main())
