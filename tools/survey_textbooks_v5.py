# -*- coding: utf-8 -*-
"""教材体检 v5：目录解析 · dict 行 + 分列配对（只读）。

v3 用 get_text("dict") 的 lines（pymupdf 已分好视觉行），但按纯 y 排序，
页码列 y 偏差会导致"页码跑到下一条标题前面"。
v4 改为词级聚类 + 分列，但聚类容差过小，初中同一行被拆开。

v5 = v3 的行分组 + v4 的分列配对：
  1. 取 dict 的每条 line（自然视觉行），记录 bbox 与文本
  2. 按 bbox 中心 x 分「标题列 / 页码列」
  3. 两列各自按 y 排序
  4. 标题逐条配对：行内尾数字优先，否则按顺序取页码列
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pymupdf

SRC = Path(r"E:\物理教材pdf")
OUT = Path("kb_models/textbook_survey.md")

BOOK_ORDER = [
    ("八年级上册", "八年级", 1),
    ("八年级下册", "八年级", 2),
    ("九年级", "九年级", 3),
    ("必修第一册", "高一", 4),
    ("必修第二册", "高一", 5),
    ("必修第三册", "高二", 6),
    ("选择性必修1", "高二", 7),
    ("选择性必修2", "高三", 8),
    ("选择性必修3", "高三", 9),
]

CH_RE = re.compile(r"^第\s*([一二三四五六七八九十百]+)\s*章\s*(.*)$")
SEC_RE_CN = re.compile(r"^第\s*(\d+)\s*节\s*(.*)$")
SEC_RE_NUM = re.compile(r"^(\d+)\s*[\.．]\s*(.*)$")
TAIL_NUM = re.compile(r"^(.*?)[\s…\.·]*(\d{1,3})\s*$")


def match_book(name: str):
    for key, grade, order in BOOK_ORDER:
        if key in name:
            return grade, order
    return None, None


def dict_lines(page):
    """返回 [(x_center, y0, text)]，来自 pymupdf 的自然行。"""
    out = []
    d = page.get_text("dict")
    for block in d.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            spans.sort(key=lambda s: s["bbox"][0])
            text = "".join(s["text"] for s in spans).strip()
            if not text:
                continue
            x0, y0, x1, y1 = line["bbox"]
            out.append(((x0 + x1) / 2, y0, text))
    return out


def split_tail_number(text: str):
    text = text.strip()
    m = TAIL_NUM.match(text)
    if not m:
        return text, None
    title = re.sub(r"[…\.·\s]+$", "", m.group(1)).strip()
    if not title:
        return text, None
    return title, int(m.group(2))


def parse_toc_page(page) -> list[tuple[str, str, int]]:
    width = page.rect.width
    split_x = width * 0.68
    lines = dict_lines(page)

    # 自适应：若多数行自带尾数字（初中写法），直接按行解析；
    # 否则视为「标题列 + 页码列」（高中写法）。
    inline_hits = sum(1 for _, _, t in lines if split_tail_number(t)[1] is not None)
    use_inline = inline_hits >= max(3, len(lines) // 2)

    if use_inline:
        left = sorted([(y, t) for _, y, t in lines], key=lambda p: p[0])
        page_nums = []
    else:
        left = sorted([(y, t) for x, y, t in lines if x < split_x], key=lambda p: p[0])
        right = sorted([(y, t) for x, y, t in lines if x >= split_x], key=lambda p: p[0])
        page_nums = []
        for _, t in right:
            t = t.strip()
            if t.isdigit():
                page_nums.append(int(t))

    out = []
    used = 0
    for _, raw in left:
        # 「目 录」自身不是章节，不能占用页码配额
        if re.fullmatch(r"目\s*录", raw.strip()):
            continue
        title, inline = split_tail_number(raw)
        if not title:
            continue
        if inline is None:
            if used >= len(page_nums):
                continue
            inline = page_nums[used]
            used += 1

        m = CH_RE.match(title)
        if m and m.group(2).strip():
            ch_tail = re.sub(r"[…\.·\s]+$", "", m.group(2)).strip()
            name = "第" + m.group(1) + "章 " + ch_tail
            out.append(("chapter", name.strip(), inline))
            continue
        m = SEC_RE_CN.match(title)
        if m:
            out.append(("section", f"第{m.group(1)}节 {m.group(2).strip()}".strip(), inline))
            continue
        m = SEC_RE_NUM.match(title)
        if m and len(m.group(2).strip()) >= 2:
            out.append(("section", f"{m.group(1)}. {m.group(2).strip()}".strip(), inline))
    return out


def find_toc_pages(doc, limit: int = 16) -> list[int]:
    pages = []
    for i in range(min(limit, len(doc))):
        joined = "".join(w[4] for w in doc[i].get_text("words"))
        if "目录" in joined:
            pages.append(i)
            continue
        if len(re.findall(r"[…\.]{3,}", doc[i].get_text())) >= 5:
            pages.append(i)
    return pages


def calibrate_offset(doc, toc_pages, first_title: str, print_page: int):
    core = re.sub(r"^第[一二三四五六七八九十百]+章\s*", "", first_title).strip()
    core = re.sub(r"[…\.·\s]+$", "", core)
    if not core:
        return None
    start = max(toc_pages) + 1 if toc_pages else 0
    for i in range(start, min(len(doc), start + 40)):
        if core in doc[i].get_text():
            return (i + 1) - print_page
    return None


def survey_one(pdf: Path) -> dict:
    doc = pymupdf.open(str(pdf))
    info = {"file": pdf.name, "pages": len(doc), "toc_pages": [], "chapters": [],
            "sections": [], "offset": None, "error": None}
    try:
        toc = find_toc_pages(doc)
        info["toc_pages"] = [p + 1 for p in toc]
        entries = []
        for p in toc:
            entries.extend(parse_toc_page(doc[p]))
        info["chapters"] = [(n, g) for k, n, g in entries if k == "chapter"]
        info["sections"] = [(n, g) for k, n, g in entries if k == "section"]
        if info["chapters"]:
            t, pg = info["chapters"][0]
            info["offset"] = calibrate_offset(doc, toc, t, pg)
    except Exception as exc:  # noqa: BLE001
        info["error"] = repr(exc)
    finally:
        doc.close()
    return info


def main() -> None:
    pdfs = sorted(SRC.glob("*.pdf"))
    rows = []
    for pdf in pdfs:
        grade, order = match_book(pdf.name)
        r = survey_one(pdf)
        r["grade"], r["order"] = grade, order
        rows.append(r)
        print(f"{pdf.name}")
        print(f"  页数={r['pages']} 章={len(r['chapters'])} 节={len(r['sections'])} 偏移={r['offset']}")
        for nm, pg in r["chapters"]:
            print(f"    {nm}  → 印刷页 {pg}")
        if r["error"]:
            print(f"  !! {r['error']}")
        print()

    rows.sort(key=lambda x: (x["order"] or 99))
    tp = sum(r["pages"] for r in rows)
    tc = sum(len(r["chapters"]) for r in rows)
    ts = sum(len(r["sections"]) for r in rows)

    lines = [
        "# 教材体检报告（v5）",
        "",
        f"> 生成：{datetime.now():%Y-%m-%d %H:%M}　来源：`{SRC}`",
        f"> {len(pdfs)} 本 / {tp} 页 / {tc} 章 / {ts} 节",
        "",
        "| 教材 | 学段 | 序 | 页数 | 章 | 节 | 偏移 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(f"| {r['file']} | {r['grade'] or '?'} | {r['order'] or '?'} | {r['pages']} | "
                     f"{len(r['chapters'])} | {len(r['sections'])} | {r['offset'] if r['offset'] is not None else '—'} |")
    lines += ["", "## 逐本章节", ""]
    for r in rows:
        lines.append(f"### {r['file']}")
        lines.append("")
        for nm, pg in r["chapters"]:
            lines.append(f"- **{nm}**（印刷页 {pg}）")
        lines.append("")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"报告：{OUT}")
    print(f"合计 {tp} 页 / {tc} 章 / {ts} 节")


if __name__ == "__main__":
    main()
