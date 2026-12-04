# -*- coding: utf-8 -*-
"""评估 easy-dataset 生成的 101 道题（验证「能不能答」，而非「门控对不对」）。

设计要点
  - 默认用「高三」作为检索学段：阶梯检索放开七~高三，任何学段的内容都能召回，
    这样才能测出系统的真实作答能力；否则低学段题目会被门控正常拦截，看起来像"答不了"
  - 计算题：统计「可解率」（能算出数值）与「答案一致性」（与 expected_answer 比）
    注意 expected_answer 本身是 solver 算的，一致性只说明可复现，不代表答案对
  - 概念题：统计「回答率」（非拒答）与「是否给出实质内容」

用法
  python eval_easy.py                    # 全部 101 题，学段固定高三
  python eval_easy.py --grade 八年级      # 换成指定学段（测门控）
  python eval_easy.py --limit 10         # 先跑 10 题
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

PROJ = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJ / "mvp"))

os.environ.setdefault("RAGFLOW_DATASET_ID", "afdb8b3ad4e611f186469b0c610c4fe9")
os.environ.setdefault("RAGFLOW_BASE_URL", "http://localhost")


def read_secret(name: str, env: str) -> str:
    p = PROJ / ".secrets" / name
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    return os.getenv(env, "").strip()


os.environ.setdefault("RAGFLOW_API_KEY", read_secret("ragflow.key", "RAGFLOW_API_KEY"))
os.environ.setdefault("DEEPSEEK_API_KEY", read_secret("deepseek.key", "DEEPSEEK_API_KEY"))

import solver  # noqa: E402

EVAL_PATH = PROJ / "kb_models" / "easy_eval_set.json"
REPORT = PROJ / "kb_models" / "easy_eval_report.md"


def same_value(a, b, tol: float = 0.02) -> bool:
    if a is None or b is None:
        return False
    a, b = float(a), float(b)
    return abs(a - b) <= max(abs(b) * tol, 0.01)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--grade", default="高三", help="检索学段（默认高三，放开全部内容）")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    items = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    if args.limit:
        items = items[: args.limit]

    print(f"评估 {len(items)} 题，检索学段固定为【{args.grade}】")
    print("=" * 66)

    records = []
    t_start = time.time()

    for idx, it in enumerate(items, 1):
        q = it["question"]
        grade = args.grade or it["grade"]
        t0 = time.time()
        rec = {
            "id": it["id"],
            "kind": it["answer_kind"],
            "orig_grade": it["grade"],
            "question": q[:60],
            "value": None,
            "unit": "",
            "refuse": False,
            "error": "",
            "chunks": 0,
            "concept": False,
            "answer_len": 0,
        }
        try:
            res = solver.solve(q, grade, top_k=5, use_grade_filter=True)
            rec["value"] = res.get("value")
            rec["unit"] = res.get("unit", "")
            rec["chunks"] = len(res.get("chunks") or [])
            rec["concept"] = bool((res.get("trace") or {}).get("concept"))
            rec["refuse"] = bool((res.get("trace") or {}).get("refuse"))
            rec["answer_len"] = len(res.get("answer") or "")
            if it["answer_kind"] == "numeric" and rec["value"] is not None:
                rec["consistent"] = same_value(rec["value"], it.get("expected_answer"))
        except solver.SolveError as exc:
            rec["error"] = str(exc)[:100]
        except Exception as exc:  # noqa: BLE001
            rec["error"] = f"unexpected: {exc!r}"[:100]
        rec["elapsed"] = round(time.time() - t0, 2)
        records.append(rec)

        if idx % 10 == 0 or idx == len(items):
            print(f"  {idx}/{len(items)}  累计 {time.time()-t_start:.0f}s")

    # ---- 汇总 ----
    numeric = [r for r in records if r["kind"] == "numeric"]
    concept = [r for r in records if r["kind"] == "concept"]

    num_ok = [r for r in numeric if r["value"] is not None]
    num_consistent = [r for r in numeric if r.get("consistent")]
    con_answered = [r for r in concept if not r["refuse"] and not r["error"] and r["answer_len"] > 50]
    con_concept_mode = [r for r in concept if r["concept"]]
    refused = [r for r in records if r["refuse"]]
    errored = [r for r in records if r["error"]]

    by_grade = defaultdict(lambda: {"n": 0, "ok": 0})
    for r in records:
        g = r["orig_grade"]
        by_grade[g]["n"] += 1
        if r["value"] is not None or (not r["refuse"] and not r["error"]):
            by_grade[g]["ok"] += 1

    total_time = time.time() - t_start

    lines = [
        "# easy-dataset 题目评估报告",
        "",
        f"> 生成：{time.strftime('%Y-%m-%d %H:%M')}",
        f"> 题数：{len(records)}　检索学段：**{args.grade}**（放开全部内容）",
        f"> 总耗时：{total_time:.0f}s　平均 {total_time/max(len(records),1):.2f}s/题",
        "",
        "## 一、计算题（验证「能不能算出数」）",
        "",
        f"- 题数：{len(numeric)}",
        f"- **可解率**：{len(num_ok)}/{len(numeric)}（{len(num_ok)/max(len(numeric),1):.0%}）",
        f"- 与 expected_answer 一致：{len(num_consistent)}/{len(numeric)}"
        f"（{len(num_consistent)/max(len(numeric),1):.0%}）",
        "",
        "> expected_answer 本身由 solver 生成，一致性只说明「可复现」，不代表答案正确。",
        "",
        "## 二、概念 / 解释题（验证「能不能答」）",
        "",
        f"- 题数：{len(concept)}",
        f"- **回答率**（非拒答且有实质内容）：{len(con_answered)}/{len(concept)}"
        f"（{len(con_answered)/max(len(concept),1):.0%}）",
        f"- 走概念讲解模式：{len(con_concept_mode)}",
        "",
        "## 三、拒答与异常",
        "",
        f"- 拒答：{len(refused)}/{len(records)}",
        f"- 异常：{len(errored)}/{len(records)}",
        "",
        "## 四、按原始学段",
        "",
        "| 学段 | 题数 | 成功作答 |",
        "|---|---|---|",
    ]
    for g, v in sorted(by_grade.items()):
        lines.append(f"| {g} | {v['n']} | {v['ok']} |")

    # 失败明细
    if refused or errored:
        lines += ["", "## 五、失败明细", ""]
        for r in records:
            if r["refuse"] or r["error"]:
                reason = r["error"] or "拒答"
                lines.append(f"- `{r['id']}` [{r['orig_grade']}] {r['question']}… → {reason[:80]}")

    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    print("\n" + "=" * 66)
    print(f"计算题可解率: {len(num_ok)}/{len(numeric)}")
    print(f"概念题回答率: {len(con_answered)}/{len(concept)}")
    print(f"拒答: {len(refused)}  异常: {len(errored)}")
    print(f"报告: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
