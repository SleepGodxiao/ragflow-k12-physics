# -*- coding: utf-8 -*-
"""等待教材解析完成，然后自动跑检索验证。

流程
  1. 轮询 RAGFlow，直到 770 个教材文档全部 DONE/FAIL（最长 25 分钟）
  2. 跑 verify_textbook_retrieval 的 12 个用例
  3. 输出汇总，供后续跑 eval_real 对比
"""
from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mvp"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import solver  # noqa: E402

KEY = Path(".secrets/ragflow.key").read_text(encoding="utf-8").strip()
DS = "afdb8b3ad4e611f186469b0c610c4fe9"
BOOK_PREFIXES = (
    "八年级上册_", "八年级下册_", "九年级（全）_",
    "高中必修第一册_", "高中必修第二册_", "高中必修第三册_",
    "选择性必修1_", "选择性必修2_", "选择性必修3_",
)

CASES = [
    ("液体压强怎么算", "八年级"),
    ("阿基米德原理是什么", "八年级"),
    ("杠杆的平衡条件", "八年级"),
    ("机械效率怎么求", "八年级"),
    ("牛顿第一定律的内容", "八年级"),
    ("平抛运动的规律", "高一"),
    ("向心力公式", "高一"),
    ("机械能守恒的条件", "高一"),
    ("闭合电路欧姆定律", "高二"),
    ("洛伦兹力的方向判断", "高二"),
    ("法拉第电磁感应定律", "高二"),
    ("光电效应方程", "高三"),
]


def fetch_textbook_docs(c: httpx.Client) -> list[dict]:
    out, page = [], 1
    while page <= 30:
        body = c.get(f"/api/v1/datasets/{DS}/documents",
                     params={"page": page, "page_size": 100}).json()
        docs = (body.get("data") or {}).get("docs") or []
        if not docs:
            break
        for d in docs:
            if any((d.get("name") or "").startswith(p) for p in BOOK_PREFIXES):
                out.append(d)
        page += 1
    return out


def wait_for_parse(c: httpx.Client, timeout_s: int = 1500) -> Counter:
    start = time.time()
    last = None
    while True:
        docs = fetch_textbook_docs(c)
        runs = Counter(d.get("run") for d in docs)
        if runs != last:
            print(f"[{int(time.time()-start):>4}s] {dict(runs)}  共 {len(docs)} 个", flush=True)
            last = runs
        if runs.get("RUNNING", 0) == 0 and runs.get("UNSTART", 0) == 0:
            return runs
        if time.time() - start > timeout_s:
            print("  轮询超时，按当前状态继续", flush=True)
            return runs
        time.sleep(15)


def is_textbook(title: str) -> bool:
    return any(title.startswith(p) for p in BOOK_PREFIXES)


def run_retrieval_checks() -> None:
    print("\n" + "=" * 92)
    print("检索验证（12 个教材专属问题）")
    print("=" * 92)
    print(f"{'问题':<24} {'学段':<6} {'教材条数':<8} 前 3 条标题")
    print("-" * 92)

    hit = tb_total = chunk_total = 0
    for q, grade in CASES:
        try:
            chunks = solver.retrieve(q, grade, top_k=5)
        except Exception as exc:  # noqa: BLE001
            print(f"{q:<24} {grade:<6} 失败: {exc}")
            continue
        titles = [c.get("title") or "" for c in chunks]
        tb = [t for t in titles if is_textbook(t)]
        hit += bool(tb)
        tb_total += len(tb)
        chunk_total += len(titles)
        mark = "✓" if tb else "✗"
        print(f"{q:<24} {grade:<6} {mark} {len(tb):<6} {' / '.join(t[:20] for t in titles[:3])}")

    print("-" * 92)
    print(f"教材命中率：{hit}/{len(CASES)}")
    if chunk_total:
        ratio = tb_total / chunk_total
        print(f"教材占召回位：{tb_total}/{chunk_total}（{ratio:.0%}）")
        if ratio > 0.8:
            print("  ⚠️ 教材挤占明显，建议检索时按 source_type 分流")
        elif ratio < 0.2:
            print("  ⚠️ 教材召回偏弱，检查 embedding 或切片质量")
        else:
            print("  ✓ 两层语料占比正常")


def main() -> int:
    with httpx.Client(base_url="http://localhost",
                      headers={"Authorization": f"Bearer {KEY}"}, timeout=90) as c:
        print("等待教材解析完成…", flush=True)
        runs = wait_for_parse(c)
        done = runs.get("DONE", 0)
        fail = runs.get("FAIL", 0)
        print(f"\n解析结束：DONE={done}  FAIL={fail}")

    run_retrieval_checks()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
