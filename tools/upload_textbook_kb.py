# -*- coding: utf-8 -*-
"""把 kb_textbook/ 下的教材文档增量入库到 RAGFlow（不动现有知识点文档）。

与 rebuild_kb.py 的区别
  - **不删**任何现有文档：只上传新文件
  - 元数据从 .meta.json 读，而不是从文件名猜
  - 按 (grade, book) 分组批量写，减少 API 调用

用法
  python tools/upload_textbook_kb.py --limit 10      # 先传 10 个验证流程
  python tools/upload_textbook_kb.py                 # 全量
  python tools/upload_textbook_kb.py --dry-run       # 只看统计
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

BASE_URL = os.getenv("RAGFLOW_BASE_URL", "http://localhost").rstrip("/")
DATASET_ID = os.getenv("RAGFLOW_DATASET_ID", "afdb8b3ad4e611f186469b0c610c4fe9")
KEY_FILE = Path(".secrets/ragflow.key")
KB_DIR = Path("kb_textbook")

UPLOAD_WORKERS = 6
META_BATCH = 40
PARSE_BATCH = 32


def load_key() -> str:
    env = os.getenv("RAGFLOW_API_KEY", "").strip()
    if env:
        return env
    if KEY_FILE.exists():
        return KEY_FILE.read_text(encoding="utf-8").strip()
    raise SystemExit("缺少 RAGFlow API Key（.secrets/ragflow.key 或 RAGFLOW_API_KEY）")


def make_client(key: str) -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {key}"},
        timeout=httpx.Timeout(120.0, connect=15.0),
    )


def collect_docs() -> list[tuple[Path, dict]]:
    """返回 [(md_path, metadata)]。"""
    out = []
    for md in sorted(KB_DIR.rglob("*.md")):
        meta_path = md.with_suffix(".meta.json")
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        out.append((md, meta))
    return out


def upload_one(client: httpx.Client, path: Path) -> tuple[str, str | None]:
    name = path.name
    try:
        with path.open("rb") as fh:
            r = client.post(
                f"/api/v1/datasets/{DATASET_ID}/documents",
                files={"file": (name, fh, "text/markdown")},
            )
        body = r.json()
        if body.get("code") != 0:
            print(f"  上传失败 {name}: {body.get('message')}", flush=True)
            return name, None
        data = body.get("data") or []
        return name, (data[0].get("id") if data else None)
    except Exception as exc:  # noqa: BLE001
        print(f"  上传异常 {name}: {exc!r}", flush=True)
        return name, None


def write_metadata(client: httpx.Client, docs: list[tuple[str, dict]]) -> None:
    """按 (grade, book) 分组批量写元数据。"""
    groups: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for doc_id, meta in docs:
        groups[(meta.get("grade", ""), meta.get("book", ""))].append(doc_id)

    total = sum(len(v) for v in groups.values())
    print(f"[3/4] 写元数据：{total} 个文档，{len(groups)} 组", flush=True)
    done = 0
    for (grade, book), ids in groups.items():
        for i in range(0, len(ids), META_BATCH):
            batch = ids[i:i + META_BATCH]
            payload = {
                "selector": {"document_ids": batch},
                "updates": [
                    {"key": "grade", "value": grade},
                    {"key": "subject", "value": "物理"},
                    {"key": "source_type", "value": "textbook"},
                    {"key": "book", "value": book},
                ],
            }
            body = client.patch(
                f"/api/v1/datasets/{DATASET_ID}/documents/metadatas", json=payload
            ).json()
            if body.get("code") != 0:
                print(f"  元数据写入失败 {grade}/{book}: {body.get('message')}", flush=True)
            done += len(batch)
        print(f"  {grade}/{book}: {len(ids)} 个 → 累计 {done}/{total}", flush=True)


def trigger_parse(client: httpx.Client, ids: list[str]) -> None:
    print(f"[4/4] 触发解析：{len(ids)} 个文档", flush=True)
    for i in range(0, len(ids), PARSE_BATCH):
        batch = ids[i:i + PARSE_BATCH]
        body = client.post(
            f"/api/v1/datasets/{DATASET_ID}/documents/parse",
            json={"document_ids": batch},
        ).json()
        if body.get("code") != 0:
            print(f"  解析触发失败: {body.get('message')}", flush=True)
        print(f"  已触发 {min(i + PARSE_BATCH, len(ids))}/{len(ids)}", flush=True)


def poll_progress(client: httpx.Client, ids: list[str], timeout_s: int = 3600) -> None:
    want = set(ids)
    start = time.time()
    while True:
        page = 1
        docs = []
        while True:
            r = client.get(
                f"/api/v1/datasets/{DATASET_ID}/documents",
                params={"page": page, "page_size": 100},
            )
            body = r.json()
            batch = (body.get("data") or {}).get("docs") or []
            if not batch:
                break
            docs.extend(d for d in batch if d.get("id") in want)
            page += 1
            if page > 30:
                break
        done = sum(1 for d in docs if d.get("run") == "DONE")
        failed = sum(1 for d in docs if d.get("run") == "FAIL")
        print(f"  解析进度 {done}/{len(want)}（失败 {failed}），{int(time.time()-start)}s", flush=True)
        if done + failed >= len(want):
            return
        if time.time() - start > timeout_s:
            print("  轮询超时", flush=True)
            return
        time.sleep(10)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只传前 N 个（验证流程）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-parse", action="store_true")
    args = ap.parse_args()

    docs = collect_docs()
    if not docs:
        print(f"{KB_DIR} 下没有找到 .md + .meta.json 配对")
        return 1
    if args.limit:
        docs = docs[: args.limit]

    print(f"待入库：{len(docs)} 个文档")
    grades = collections.Counter(m.get("grade", "") for _, m in docs)
    books = collections.Counter(m.get("book", "") for _, m in docs)
    print(f"  grade: {dict(grades)}")
    print(f"  book: {dict(books)}")

    if args.dry_run:
        return 0

    key = load_key()
    client = make_client(key)

    # 拉现有文档名，跳过已上传的
    print("拉取现有文档列表…", flush=True)
    existing: set[str] = set()
    page = 1
    while page <= 40:
        body = client.get(
            f"/api/v1/datasets/{DATASET_ID}/documents",
            params={"page": page, "page_size": 100},
        ).json()
        batch = (body.get("data") or {}).get("docs") or []
        if not batch:
            break
        for d in batch:
            nm = d.get("name")
            if nm:
                existing.add(nm)
        page += 1
    before = len(docs)
    docs = [(p, m) for p, m in docs if p.name not in existing]
    print(f"现有文档 {len(existing)} 个；待传 {before} → 跳过已存在后剩 {len(docs)} 个", flush=True)
    if not docs:
        print("全部已存在，无需上传")
        return 0

    print(f"[2/4] 上传 {len(docs)} 个文档（并发 {UPLOAD_WORKERS}）", flush=True)
    mapping: list[tuple[str, dict]] = []
    failed = 0
    with ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as pool:
        futures = {pool.submit(upload_one, client, p): (p, m) for p, m in docs}
        for idx, fut in enumerate(as_completed(futures), 1):
            path, meta = futures[fut]
            name, doc_id = fut.result()
            if doc_id:
                mapping.append((doc_id, meta))
            else:
                failed += 1
            if idx % 20 == 0 or idx == len(docs):
                print(f"  {idx}/{len(docs)}（失败 {failed}）", flush=True)

    print(f"  上传完成：成功 {len(mapping)}，失败 {failed}", flush=True)
    if not mapping:
        return 1

    write_metadata(client, mapping)

    ids = [doc_id for doc_id, _ in mapping]
    if not args.skip_parse:
        trigger_parse(client, ids)
        poll_progress(client, ids)

    print("\n完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
