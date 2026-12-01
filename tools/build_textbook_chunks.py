# -*- coding: utf-8 -*-
"""把教材 PDF 切成知识库文档（.md + .meta.json），供 rebuild 流程入库。

设计要点
  1. 复用 survey_textbooks_v5 的章节解析（视觉行 + 分列配对）
  2. 按「节」定位 PDF 页码范围，用校准出的偏移换算
  3. 清理页眉页脚与矢量图乱码
  4. 按内容标记（例题/实验/练习）切块，过长再按段落拆
  5. 元数据与现有 1267 文档同构，另加 book / chapter / section / content_type / source_type

用法
  python tools/build_textbook_chunks.py --book 八年级下册          # 试产一本
  python tools/build_textbook_chunks.py --all                      # 全量
  python tools/build_textbook_chunks.py --book 八年级下册 --dry-run # 只统计不落盘
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from survey_textbooks_v5 import (  # noqa: E402
    BOOK_ORDER,
    find_toc_pages,
    match_book,
    parse_toc_page,
)

SRC = Path(r"E:\物理教材pdf")
OUT_ROOT = Path("kb_textbook")

# 单块目标长度（字符）
MIN_CHARS = 120
MAX_CHARS = 1600

# 页眉页脚特征
FOOTER_CH = re.compile(r"^第\s*[一二三四五六七八九十百]+\s*章\s+\S+\s+\d{1,3}$")
FOOTER_BOOK = re.compile(r"^\d{1,3}\s+物理\s+.{0,12}$")
FOOTER_HS = re.compile(r"^\d{1,3}\s+高中物理\s*.{0,20}$")
BARE_NUM = re.compile(r"^\d{1,3}$")

# 内容块标记
BLOCK_MARKERS = [
    ("example", re.compile(r"^例\s*题")),
    ("experiment", re.compile(r"^(实\s*验|探究|演示|做一做)")),
    ("exercise", re.compile(r"^(练习与应用|练习|习题|课后练习)")),
    ("concept", re.compile(r"^(想想议议|科学世界|方法点拨|拓展|思考)")),
]


@dataclass
class Chunk:
    title: str
    text: str
    metadata: dict = field(default_factory=dict)


def is_garbage(line: str) -> bool:
    """判断是否为矢量图渲染出的乱码行。"""
    s = line.strip()
    if not s:
        return True
    good = len(re.findall(r"[\u4e00-\u9fff0-9A-Za-z，。、；：（）《》“”‘’—…·．,.;:%()\[\]<>+=/\\-]", s))
    return good / len(s) < 0.55


def clean_text(raw: str, book_name: str) -> str:
    """去页眉页脚、空行、乱码行。"""
    out = []
    for line in raw.split("\n"):
        s = line.strip()
        if not s:
            out.append("")
            continue
        if FOOTER_CH.match(s) or FOOTER_BOOK.match(s) or FOOTER_HS.match(s):
            continue
        if BARE_NUM.match(s):
            continue
        if book_name and s == book_name:
            continue
        # 页眉/页脚变体：「物理  八年级下册」「八年级下册  物理」
        if len(s) <= 15 and (book_name in s or s.startswith("物理")):
            continue
        if is_garbage(s):
            continue
        out.append(s)
    # 压缩多余空行
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()
    # 正文开头常重复一次节标题（如「第2节  液体的压强」），去掉
    text = re.sub(r"^第\s*\d+\s*节\s*[^\n]{1,20}\n+", "", text, count=1)
    return text.strip()


def detect_type(text: str) -> str:
    head = text.lstrip()[:40]
    for name, pat in BLOCK_MARKERS:
        if pat.match(head):
            return name
    lines = [l for l in text.split("\n") if l.strip()]
    if lines:
        eq_lines = [l for l in lines if re.search(r"[=＝]", l) and len(l) < 60]
        if len(eq_lines) / len(lines) >= 0.20:
            return "formula"
    if re.search(r"^\s*解\s", text, re.M):
        return "example"
    return "concept"


def split_blocks(text: str) -> list[tuple[str, str]]:
    """按内容标记切块，返回 [(content_type, text)]。"""
    lines = text.split("\n")
    blocks: list[tuple[str, str]] = []
    cur_type = "concept"
    cur: list[str] = []

    def flush():
        if cur:
            body = "\n".join(cur).strip()
            if len(body) >= MIN_CHARS:
                blocks.append((cur_type, body))

    for line in lines:
        s = line.strip()
        new_type = None
        for name, pat in BLOCK_MARKERS:
            if pat.match(s):
                new_type = name
                break
        if new_type and new_type != cur_type:
            flush()
            cur = []
            cur_type = new_type
        cur.append(line)
    flush()
    return blocks


def split_long(text: str, max_chars: int = MAX_CHARS) -> list[str]:
    """过长块按段落拆。"""
    if len(text) <= max_chars:
        return [text]
    paras = [p for p in text.split("\n\n") if p.strip()]
    out, buf = [], ""
    for p in paras:
        if len(buf) + len(p) + 2 <= max_chars:
            buf = (buf + "\n\n" + p).strip()
        else:
            if buf:
                out.append(buf)
            buf = p
    if buf:
        out.append(buf)
    return out


def safe_name(s: str, limit: int = 80) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n]', "_", s)
    s = re.sub(r"\s+", "_", s).strip("_")
    return s[:limit]


def build_for_book(pdf: Path, dry_run: bool = False) -> dict:
    grade, order = match_book(pdf.name)
    if grade is None:
        return {"file": pdf.name, "error": "无法匹配教材序列", "docs": 0}

    doc = pymupdf.open(str(pdf))
    toc = find_toc_pages(doc)
    entries = []
    for p in toc:
        entries.extend(parse_toc_page(doc[p]))

    chapters = [(n, g) for k, n, g in entries if k == "chapter"]
    sections = [(n, g) for k, n, g in entries if k == "section"]
    if not chapters or not sections:
        doc.close()
        return {"file": pdf.name, "error": "目录解析为空", "docs": 0}

    # 校准偏移：用首章标题在正文中定位
    from survey_textbooks_v5 import calibrate_offset  # 局部导入避免循环

    offset = calibrate_offset(doc, toc, chapters[0][0], chapters[0][1])
    if offset is None:
        doc.close()
        return {"file": pdf.name, "error": "偏移校准失败", "docs": 0}

    book_name = pdf.stem.replace("【人教版】", "").replace("物理电子课本", "").replace("人教版 高中物理 ", "")
    out_dir = OUT_ROOT / safe_name(book_name)

    # 每个节：起点到下一节起点（或下一章起点）
    bounds = sections + [(f"__END__{i}", chapters[0][1] + 9999) for i in range(1)]
    all_chunks: list[Chunk] = []
    for idx, (sec_name, print_page) in enumerate(sections):
        end_page = bounds[idx + 1][1] if idx + 1 < len(bounds) else print_page + 8
        start_idx = print_page + offset - 1
        end_idx = end_page + offset - 1
        start_idx = max(0, min(start_idx, len(doc) - 1))
        end_idx = max(start_idx + 1, min(end_idx, len(doc)))

        raw = "\n".join(doc[i].get_text() for i in range(start_idx, end_idx))
        text = clean_text(raw, book_name)
        if len(text) < MIN_CHARS:
            continue

        # 归属章节：取该节之前最近的章
        chapter_name = chapters[0][0]
        for ch_name, ch_page in chapters:
            if ch_page <= print_page:
                chapter_name = ch_name

        for ctype, body in split_blocks(text):
            for piece in split_long(body):
                if len(piece) < MIN_CHARS:
                    continue
                all_chunks.append(
                    Chunk(
                        title=f"{book_name} {chapter_name} {sec_name}",
                        text=piece,
                        metadata={
                            "grade": grade,
                            "subject": "物理",
                            "source_type": "textbook",
                            "book": book_name,
                            "book_order": order,
                            "chapter": chapter_name,
                            "section": sec_name,
                            "content_type": ctype,
                        },
                    )
                )

    # 同名冲突加序号
    seen: dict[str, int] = {}
    for c in all_chunks:
        base = safe_name(c.title)
        seen[base] = seen.get(base, 0) + 1
        if seen[base] > 1:
            c.title = f"{c.title}（{seen[base]}）"

    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        for c in all_chunks:
            fname = safe_name(c.title)
            (out_dir / f"{fname}.md").write_text(c.text, encoding="utf-8", newline="\n")
            (out_dir / f"{fname}.meta.json").write_text(
                json.dumps(c.metadata, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8", newline="\n",
            )

    doc.close()
    return {
        "file": pdf.name,
        "book": book_name,
        "grade": grade,
        "sections": len(sections),
        "docs": len(all_chunks),
        "chars": sum(len(c.text) for c in all_chunks),
        "out_dir": str(out_dir) if not dry_run else "(dry-run)",
        "error": None,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", help="只跑指定教材（模糊匹配文件名）")
    ap.add_argument("--all", action="store_true", help="跑全部 9 本")
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写文件")
    args = ap.parse_args()

    pdfs = sorted(SRC.glob("*.pdf"))
    if args.book:
        pdfs = [p for p in pdfs if args.book in p.name]
        if not pdfs:
            print(f"未匹配到教材：{args.book}")
            return 1
    elif not args.all:
        print("请指定 --book 或 --all")
        return 1

    results = []
    for pdf in pdfs:
        r = build_for_book(pdf, dry_run=args.dry_run)
        results.append(r)
        print(f"{pdf.name}")
        if r.get("error"):
            print(f"  !! {r['error']}")
        else:
            print(f"  {r['book']} / {r['grade']}：{r['sections']} 节 → {r['docs']} 个文档，"
                  f"共 {r['chars']:,} 字")
            if r["docs"]:
                print(f"  平均每篇 {r['chars']//r['docs']} 字")
            if not args.dry_run:
                print(f"  输出：{r['out_dir']}")

    ok = [r for r in results if not r.get("error")]
    total = sum(r["docs"] for r in ok)
    print(f"\n合计 {len(ok)}/{len(results)} 本成功，产出 {total} 个文档")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
