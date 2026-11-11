"""等待 RAGFlow 解析完成，并对每个学段做检索验证。

只读 + 对失败文档重试解析，不改动任何数据内容。

用法： python wait_and_verify.py <API_KEY> [DATASET_ID]
"""
from __future__ import annotations

import collections
import sys
import time

import httpx

BASE = "http://localhost"
DEFAULT_DS = "afdb8b3ad4e611f186469b0c610c4fe9"
GRADES = ["七年级", "八年级", "九年级", "高一", "高二", "高三", "大学"]
POLL_INTERVAL = 30
MAX_WAIT = 3600


def list_docs(client: httpx.Client, ds: str) -> list[dict]:
    docs, page = [], 1
    while True:
        body = client.get(
            f"/api/v1/datasets/{ds}/documents",
            params={"page": page, "page_size": 100},
        ).json()
        batch = (body.get("data") or {}).get("docs") or []
        docs.extend(batch)
        if len(docs) >= (body.get("data") or {}).get("total", 0) or not batch:
            return docs
        page += 1


def retry_failed(client: httpx.Client, ds: str, docs: list[dict]) -> int:
    failed = [d["id"] for d in docs if d.get("run") == "FAIL"]
    if not failed:
        return 0
    for i in range(0, len(failed), 50):
        client.post(
            f"/api/v1/datasets/{ds}/documents/parse",
            json={"document_ids": failed[i:i + 50]},
        )
    return len(failed)


def verify(client: httpx.Client, ds: str, grade: str) -> None:
    payload = {
        "dataset_ids": [ds],
        "question": "一个物体以 10 m/s 的速度匀速运动 3 秒，求它通过的路程。",
        "page": 1,
        "page_size": 5,
        "similarity_threshold": 0.05,
        "vector_similarity_weight": 0.3,
        "metadata_condition": {
            "logic": "and",
            "conditions": [
                {"name": "grade", "comparison_operator": "is", "value": grade},
                {"name": "subject", "comparison_operator": "is", "value": "物理"},
            ],
        },
    }
    body = client.post("/api/v1/retrieval", json=payload).json()
    chunks = (body.get("data") or {}).get("chunks") or []
    print(f"\n[{grade}] 召回 {len(chunks)} 条", flush=True)
    for c in chunks:
        title = c.get("document_keyword") or "?"
        content = (c.get("content") or "").replace("\n", " ")[:80]
        print(f"   {title} | {content}", flush=True)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("用法: python wait_and_verify.py <API_KEY> [DATASET_ID]")
    key = sys.argv[1]
    ds = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_DS

    with httpx.Client(
        base_url=BASE,
        headers={"Authorization": f"Bearer {key}"},
        timeout=httpx.Timeout(180.0, connect=30.0),
    ) as client:
        start = time.time()
        retried = 0
        while True:
            docs = list_docs(client, ds)
            runs = collections.Counter(d.get("run") for d in docs)
            elapsed = int(time.time() - start)
            print(
                f"[{time.strftime('%H:%M:%S')}] 用时 {elapsed}s "
                f"DONE={runs.get('DONE', 0)} RUNNING={runs.get('RUNNING', 0)} "
                f"FAIL={runs.get('FAIL', 0)} / 共 {len(docs)}",
                flush=True,
            )
            if runs.get("RUNNING", 0) == 0:
                if runs.get("FAIL", 0) and retried < 2:
                    retried += 1
                    count = retry_failed(client, ds, docs)
                    print(f"  重新触发 {count} 个失败文档（第 {retried} 次）", flush=True)
                    time.sleep(POLL_INTERVAL)
                    continue
                break
            if elapsed > MAX_WAIT:
                print("  达到最长等待时间，退出轮询", flush=True)
                break
            time.sleep(POLL_INTERVAL)

        docs = list_docs(client, ds)
        per_grade = collections.defaultdict(collections.Counter)
        for d in docs:
            grade = (d.get("meta_fields") or {}).get("grade") or "?"
            per_grade[grade][d.get("run")] += 1
        print("\n=== 最终各年级状态 ===", flush=True)
        for grade in GRADES:
            c = per_grade.get(grade, {})
            print(f"  {grade:<5} DONE={c.get('DONE', 0):>4} RUNNING={c.get('RUNNING', 0):>4} FAIL={c.get('FAIL', 0)}", flush=True)

        print("\n=== 检索验证 ===", flush=True)
        for grade in ["八年级", "九年级", "高三"]:
            verify(client, ds, grade)


if __name__ == "__main__":
    main()
