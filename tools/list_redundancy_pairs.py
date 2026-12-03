# -*- coding: utf-8 -*-
"""生成「教材块 ↔ 对应知识点」并排对比清单（CSV）。

与 list_redundant_chunks 的区别
  旧版：只列教材块，让用户猜"这条像不像废话"
  新版：把教材块和它对应的知识点**并排放在一行**，让用户直接对比是否重复

匹配依据：教材的「节名」去虚词后，在知识点标题里做子串匹配。
"""
from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path("kb_textbook")
OUT = ROOT / "_redundancy_pairs.csv"

# 常见虚词，用于把「液体的压强」归一成「液体压强」
STOP_CHARS = ["的", "和", "与", "及", "之", "其", "中", "对", "在", "为", "是"]


def normalize(s: str) -> str:
    s = re.sub(r"[\s\d\.．、，,（）()【】\[\]：:；;《》“”‘’\-—·]+", "", s)
    for ch in STOP_CHARS:
        s = s.replace(ch, "")
    return s


def load_kps() -> list[dict]:
    """从 kb_physics_v2 读知识点（文件名 + 正文）。"""
    kps = []
    root = Path("kb_physics_v2")
    if not root.exists():
        return kps
    for md in root.glob("*.md"):
        name = md.stem  # 形如 "八年级_液体压强公式 p=ρgh 及定量计算"
        parts = name.split("_", 1)
        title = parts[1] if len(parts) > 1 else name
        grade = parts[0] if len(parts) > 1 else ""
        kps.append({
            "file": md.name,
            "grade": grade,
            "title": title,
            "norm": normalize(title),
            "text": md.read_text(encoding="utf-8")[:200],
        })
    return kps


def extract_section_key(section: str) -> str:
    """从「第2节 液体的压强」取出核心词。"""
    s = re.sub(r"^第\s*\d+\s*节\s*", "", section).strip()
    s = re.sub(r"^\d+\s*[\.．]\s*", "", s).strip()
    return s


def main() -> None:
    kps = load_kps()
    print(f"知识点总数: {len(kps)}")
    if not kps:
        raise SystemExit("kb_physics_v2 下没有知识点文件")

    # 建反向索引：归一化关键词 → 知识点
    kp_by_key: dict[str, list[dict]] = defaultdict(list)
    for kp in kps:
        kp_by_key[kp["norm"]].append(kp)

    rows = []
    matched = unmatched = 0
    for m in sorted(ROOT.rglob("*.meta.json")):
        if m.name.startswith("_"):
            continue
        d = json.loads(m.read_text(encoding="utf-8"))
        md = m.with_suffix("").with_suffix(".md")
        if not md.exists():
            continue
        text = md.read_text(encoding="utf-8")

        section_key = extract_section_key(d.get("section", ""))
        key = normalize(section_key)
        if not key:
            continue

        # 匹配：知识点标题里包含该词，或该词包含知识点标题
        hits = []
        for kp in kps:
            if not kp["norm"]:
                continue
            if key in kp["norm"] or kp["norm"] in key:
                hits.append(kp)
            if len(hits) >= 3:
                break

        if not hits:
            unmatched += 1
            continue
        matched += 1

        rows.append({
            "序号": matched,
            "教材块": md.name,
            "教材字数": len(text),
            "教材内容预览": " ".join(text.split())[:180],
            "对应知识点": " ｜ ".join(h["file"] for h in hits),
            "知识点内容预览": " ".join(hits[0]["text"].split())[:180],
            "判断": "删除教材",
        })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print(f"教材块: {matched + unmatched} 个")
    print(f"  匹配到知识点: {matched}  ({matched/(matched+unmatched):.0%})")
    print(f"  未匹配:      {unmatched}")
    print(f"\n输出: {OUT}（{len(rows)} 行）")
    print("\n每行是一对：左边教材块，右边对应知识点，你看两边是否重复。")
    print("操作：在「判断」列填 删除教材 / 保留，然后跑 delete_redundant_chunks.py")


if __name__ == "__main__":
    main()
