# -*- coding: utf-8 -*-
"""按 CSV 清单删除冗余教材块（RAGFlow 文档 + 本地文件）。

用法
  python tools/delete_redundant_chunks.py --dry-run    # 只显示将删什么
  python tools/delete_redundant_chunks.py              # 真正删除

清单：kb_textbook/_redundancy_candidates.csv（「建议」列为「删除」的才会删）
"""
from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path

import httpx

BASE_URL = os.getenv("RAGFLOW_BASE_URL", "http://localhost").rstrip("/")
DATASET_ID = os.getenv("RAGFLOW_DATASET_ID", "afdb8b3ad4e611f186469b0c610c4fe9")
KEY_FILE = Path(".secrets/ragflow.key")
CSV_PATH = Path("kb_textbook/_redundancy_candidates.csv")
KB_ROOT = Path("kb_textbook")

DELETE_BATCH = 32


def load_key() -> str:
    env = os.getenv("RAGFLOW_API_KEY", "").strip()
    if env:
        return env
    return KEY_FILE.read_text(encoding="utf-8").strip()


def read_targets() -> list[str]:
    if not CSV_PATH.exists():
        raise SystemExit(f"找不到清单：{CSV_PATH}（先跑 tools/list_redundant_chunks.py）")
    names = []
    with CSV_PATH.open(encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            if (row.get("建议") or "").strip() == "删除":
                n = (row.get("文件名") or "").strip()
                if n:
                    names.append(n)
    return names


def fetch_name_to_id(client: httpx.Client) -> dict[str, str]:
    out, page = {}, 1
    while page <= 40:
        body = client.get(
            f"/api/v1/datasets/{DATASET_ID}/documents",
            params={"page": page, "page_size": 100},
        ).json()
        docs = (body.get("data") or {}).get("docs") or []
        if not docs:
            break
        for d in docs:
            nm = d.get("name")
            if nm:
                out[nm] = d.get("id")
        page += 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-local", action="store_true", help="只删 RAGFlow，不删本地文件")
    args = ap.parse_args()

    targets = read_targets()
    print(f"清单中标记为「删除」：{len(targets)} 条")
    if not targets:
        print("没有要删的")
        return 0

    client = httpx.Client(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {load_key()}"},
        timeout=httpx.Timeout(120.0, connect=15.0),
    )
    print("拉取 RAGFlow 文档列表…", flush=True)
    name2id = fetch_name_to_id(client)

    hit = [(n, name2id[n]) for n in targets if n in name2id]
    miss = [n for n in targets if n not in name2id]
    print(f"  匹配到 {len(hit)} 条，未找到 {len(miss)} 条")
    if miss:
        for n in miss[:5]:
            print(f"    未找到: {n}")

    if args.dry_run:
        print("\n[dry-run] 将删除以下文档的前 10 条：")
        for n, _ in hit[:10]:
            print(f"  - {n}")
        print(f"\n[dry-run] 共 {len(hit)} 条；本地文件保留 {args.keep_local}")
        return 0

    ids = [i for _, i in hit]
    deleted = 0
    for i in range(0, len(ids), DELETE_BATCH):
        batch = ids[i:i + DELETE_BATCH]
        body = client.request(
            "DELETE",
            f"/api/v1/datasets/{DATASET_ID}/documents",
            json={"ids": batch},
        ).json()
        if body.get("code") == 0:
            deleted += len(batch)
        else:
            print(f"  批次删除失败: {body.get('message')}")
        print(f"  已删 {min(i + DELETE_BATCH, len(ids))}/{len(ids)}", flush=True)

    print(f"\nRAGFlow 已删除 {deleted} 个文档")

    if not args.keep_local:
        removed = 0
        for name in targets:
            stem = Path(name).stem
            for p in KB_ROOT.rglob(f"{stem}.md"):
                p.unlink(missing_ok=True)
                removed += 1
            for p in KB_ROOT.rglob(f"{stem}.meta.json"):
                p.unlink(missing_ok=True)
                removed += 1
        print(f"本地文件已删除 {removed} 个")

    print("\n完成。建议跑一次 tools/verify_textbook_retrieval.py 确认召回未受明显影响。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
