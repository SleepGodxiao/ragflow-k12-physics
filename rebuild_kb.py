"""用 kb_physics_v2 重建 RAGFlow 知识库（原地替换空壳文档）。

背景：v1 上传的 1059 个文档正文为空（数据集 summary 字段全空），检索只能匹配标题，
LLM 拿不到公式必然拒答。本脚本用 prepare_physics_kb_v2.py 生成的带正文文档重建。

步骤：
  1. 删除数据集里现有全部文档（旧文档是空壳，可随时从 kb_physics_v2 重建）
  2. 并发上传 kb_physics_v2/*.md（httpx 原生支持中文文件名）
  3. 按文件名年级前缀批量写入 grade/subject 元数据
  4. 分触发解析并轮询进度

用法：
  python rebuild_kb.py <RAGFLOW_API_KEY> [DATASET_ID]
"""
from __future__ import annotations

import collections
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx

BASE = "http://localhost"
DIR = "kb_physics_v2"
SUBJECT = "物理"
GRADES = ["七年级", "八年级", "九年级", "高一", "高二", "高三", "大学"]
UPLOAD_WORKERS = 6
META_BATCH = 25
PARSE_BATCH = 100


def make_client(key: str) -> httpx.Client:
    return httpx.Client(
        base_url=BASE,
        headers={"Authorization": f"Bearer {key}"},
        timeout=httpx.Timeout(120.0, connect=30.0),
        limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
    )


def grade_of(filename: str) -> str | None:
    return next((g for g in GRADES if filename.startswith(g + "_")), None)


def list_docs(client: httpx.Client, ds: str) -> list[dict]:
    docs, page = [], 1
    while True:
        r = client.get(f"/api/v1/datasets/{ds}/documents", params={"page": page, "page_size": 100})
        body = r.json()
        batch = (body.get("data") or {}).get("docs") or []
        docs.extend(batch)
        if len(docs) >= (body.get("data") or {}).get("total", 0) or not batch:
            return docs
        page += 1


def delete_all(client: httpx.Client, ds: str) -> int:
    docs = list_docs(client, ds)
    ids = [d["id"] for d in docs]
    print(f"[1/4] 待删除旧文档 {len(ids)} 个", flush=True)
    deleted = 0
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        r = client.request("DELETE", f"/api/v1/datasets/{ds}/documents", json={"ids": chunk})
        body = r.json()
        if body.get("code") == 0:
            deleted += len(chunk)
        else:
            print(f"  删除失败 code={body.get('code')} {body.get('message')}", flush=True)
        print(f"  已删除 {deleted}/{len(ids)}", flush=True)
    return deleted


def upload_one(client: httpx.Client, ds: str, path: str) -> tuple[str, str | None]:
    name = os.path.basename(path)
    with open(path, "rb") as fh:
        r = client.post(
            f"/api/v1/datasets/{ds}/documents",
            files={"file": (name, fh, "text/markdown")},
        )
    body = r.json()
    if body.get("code") != 0:
        return name, None
    data = body.get("data") or []
    return name, (data[0].get("id") if data else None)


def upload_all(client: httpx.Client, ds: str) -> dict[str, str]:
    files = sorted(
        os.path.join(DIR, f) for f in os.listdir(DIR)
        if f.endswith(".md")
    )
    print(f"[2/4] 上传 {len(files)} 个文档（并发 {UPLOAD_WORKERS}）", flush=True)

    mapping: dict[str, str] = {}
    failed = 0
    with ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as pool:
        futures = {pool.submit(upload_one, client, ds, p): p for p in files}
        for idx, fut in enumerate(as_completed(futures), 1):
            try:
                name, doc_id = fut.result()
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"  异常 {os.path.basename(futures[fut])}: {exc!r}", flush=True)
                continue
            if doc_id:
                mapping[doc_id] = name
            else:
                failed += 1
            if idx % 100 == 0 or idx == len(files):
                print(f"  上传进度 {idx}/{len(files)} 失败={failed}", flush=True)
    print(f"  上传完成：成功 {len(mapping)}，失败 {failed}", flush=True)
    return mapping


def write_metadata(client: httpx.Client, ds: str, mapping: dict[str, str]) -> None:
    groups: dict[str, list[str]] = collections.defaultdict(list)
    for doc_id, name in mapping.items():
        grade = grade_of(name)
        if grade:
            groups[grade].append(doc_id)

    print(f"[3/4] 写入元数据（{len(mapping)} 个文档）", flush=True)
    for grade in GRADES:
        ids = groups.get(grade, [])
        if not ids:
            continue
        ok = 0
        for i in range(0, len(ids), META_BATCH):
            batch = ids[i:i + META_BATCH]
            payload = {
                "selector": {"document_ids": batch},
                "updates": [{"key": "grade", "value": grade}, {"key": "subject", "value": SUBJECT}],
            }
            for attempt in range(1, 4):
                try:
                    body = client.patch(
                        f"/api/v1/datasets/{ds}/documents/metadatas", json=payload
                    ).json()
                    if body.get("code") == 0:
                        ok += (body.get("data") or {}).get("updated", 0)
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"  [{grade}] 第{attempt}次异常 {type(exc).__name__}", flush=True)
                    time.sleep(2)
        print(f"  [{grade}] 元数据 {ok}/{len(ids)}", flush=True)


def trigger_parse(client: httpx.Client, ds: str, mapping: dict[str, str]) -> None:
    ids = list(mapping)
    print(f"[4/4] 触发解析 {len(ids)} 个文档", flush=True)
    for i in range(0, len(ids), PARSE_BATCH):
        batch = ids[i:i + PARSE_BATCH]
        body = client.post(
            f"/api/v1/datasets/{ds}/documents/parse", json={"document_ids": batch}
        ).json()
        if body.get("code") != 0:
            print(f"  解析触发失败 code={body.get('code')} {body.get('message')}", flush=True)
        print(f"  已触发 {min(i + PARSE_BATCH, len(ids))}/{len(ids)}", flush=True)


def poll_progress(client: httpx.Client, ds: str, total: int, timeout_s: int = 2400) -> None:
    start = time.time()
    while True:
        docs = list_docs(client, ds)
        done = sum(1 for d in docs if d.get("run") == "DONE")
        failed = sum(1 for d in docs if d.get("run") == "FAIL")
        elapsed = int(time.time() - start)
        print(f"  解析进度 DONE={done}/{total} FAIL={failed} 用时={elapsed}s", flush=True)
        if done + failed >= total or elapsed > timeout_s:
            print("  轮询结束", flush=True)
            return
        time.sleep(20)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("用法: python rebuild_kb.py <API_KEY> [DATASET_ID]")
    key = sys.argv[1]
    ds = sys.argv[2] if len(sys.argv) > 2 else "afdb8b3ad4e611f186469b0c610c4fe9"

    with make_client(key) as client:
        deleted = delete_all(client, ds)
        print(f"  共删除 {deleted} 个旧文档", flush=True)

        mapping = upload_all(client, ds)
        if not mapping:
            raise SystemExit("上传全部失败，中止")

        write_metadata(client, ds, mapping)
        trigger_parse(client, ds, mapping)
        poll_progress(client, ds, len(mapping))


if __name__ == "__main__":
    main()
