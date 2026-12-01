# -*- coding: utf-8 -*-
"""教材解析试跑 · 第 1 步：结构探查（只读）。

目标：搞清三件事
  1. 目录页的文本格式（章/节/页码怎么排）
  2. 正文里章节标题长什么样（能否用标题定位章节起点）
  3. 页眉页脚里有没有印刷页码（用于建立"印刷页 ↔ PDF 物理页"的偏移）

不改数据、不写库，只打印。
"""
from __future__ import annotations

import re
from pathlib import Path

import pymupdf

PDF = Path(r"E:\物理教材pdf\【人教版】八年级下册物理电子课本.pdf")


def show(label: str, text: str, limit: int = 700) -> None:
    print(f"\n--- {label} ---")
    print(text[:limit].replace("\n", "⏎"))


def main() -> None:
    doc = pymupdf.open(str(PDF))
    n = len(doc)
    print(f"文件: {PDF.name}")
    print(f"页数: {n}")

    # 1) 找目录页：含"目录"或多条"……数字"的页
    print("\n" + "=" * 60)
    print("① 目录页定位")
    toc_pages = []
    for i in range(min(12, n)):
        t = doc[i].get_text()
        dots = len(re.findall(r"[…\.]{3,}\s*\d+", t))
        if "目录" in t or dots >= 5:
            toc_pages.append(i)
            print(f"  第 {i+1} 页（物理页索引 {i}）: 目录行数={dots}, 含'目录'={'目录' in t}")
    if not toc_pages:
        print("  未找到目录页")
        doc.close()
        return

    # 2) 目录原文
    for i in toc_pages[:2]:
        show(f"目录原文（第 {i+1} 页）", doc[i].get_text(), 1200)

    # 3) 解析章节
    print("\n" + "=" * 60)
    print("② 章节正则解析")
    all_toc = "\n".join(doc[i].get_text() for i in toc_pages)
    chapters = re.findall(r"第([一二三四五六七八九十]+)章\s*([^\n…\.]{1,30}?)\s*[…\.]{2,}\s*(\d+)", all_toc)
    sections = re.findall(r"第\s*(\d+)\s*节\s*([^\n…\.]{1,30}?)\s*[…\.]{2,}\s*(\d+)", all_toc)
    print(f"  章: {len(chapters)} 个")
    for c in chapters:
        print(f"    {c[0]}章 {c[1].strip()}  第{c[2]}页")
    print(f"  节: {len(sections)} 个")
    for s in sections:
        print(f"    第{s[0]}节 {s[1].strip()}  第{s[2]}页")

    # 4) 正文里章节标题如何出现
    print("\n" + "=" * 60)
    print("③ 正文中的章节标题（用于定位章节起点）")
    for i in range(len(toc_pages), min(len(toc_pages) + 4, n)):
        t = doc[i].get_text()
        head = t.split("\n")[:6]
        print(f"\n  第 {i+1} 页（索引 {i}）前 6 行:")
        for line in head:
            if line.strip():
                print(f"    | {line.strip()[:50]}")

    # 5) 页眉页脚
    print("\n" + "=" * 60)
    print("④ 页眉页脚（找印刷页码）")
    for i in [len(toc_pages), len(toc_pages) + 5, len(toc_pages) + 20]:
        if i >= n:
            continue
        page = doc[i]
        r = page.rect
        # 取上下 10% 区域
        top = page.get_text("text", clip=pymupdf.Rect(r.x0, r.y0, r.x1, r.y0 + r.height * 0.10))
        bottom = page.get_text("text", clip=pymupdf.Rect(r.x0, r.y1 - r.height * 0.10, r.x1, r.y1))
        print(f"  第 {i+1} 页: 页眉={top.strip()[:40]!r}  页脚={bottom.strip()[:40]!r}")

    # 6) 公式样本（看是否 LaTeX 或符号）
    print("\n" + "=" * 60)
    print("⑤ 公式抽取样本")
    found = 0
    for i in range(len(toc_pages), n):
        t = doc[i].get_text()
        # 含常见物理符号或等式的行
        for line in t.split("\n"):
            if re.search(r"[=＝]", line) and re.search(r"[a-zA-ZρμηΔ√]", line):
                print(f"    p{i+1}: {line.strip()[:80]}")
                found += 1
                if found >= 10:
                    break
        if found >= 10:
            break

    doc.close()


if __name__ == "__main__":
    main()
