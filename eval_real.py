"""真实检索评估（P0-2 ③）。

对 kb_models/eval_set.json 的每道题跑两组检索并对比：

  A 组：**不传**元数据过滤 —— 用于量化「不加门控时的泄漏」
  B 组：**传**阶梯过滤（所选学段及以下）—— 用于量化「加门控后的泄漏 / 召回 / 正确率」

指标：
  泄漏率       Top-3 中含「高于目标学段」文档的题数 / 参与统计的题数
  Recall@5     Top-5 中命中 expected_models 对应文档的题数 / 有期望模型的题数
  解题正确率   答案落入 expected_answer 容差的题数 / numeric 题数
  陷阱通过率   leakage_trap 题未召回 forbidden 模型、也未召回更高学段的比例

失败归因（四类）：
  retrieval_miss  检索 0 条
  no_formula      有片段但模型判定「公式库未覆盖」而拒答
  extract_fail    参数抽取失败（JSON 解析 / 变量缺失）
  compute_fail    本地求值失败

用法：
  python eval_real.py --limit 3      # 试跑前 3 题（校准 token / 验证判定）
  python eval_real.py                # 全量
  python eval_real.py --no-llm       # 只跑检索指标，不消耗 LLM
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, "mvp")
import solver  # noqa: E402

GRADES = solver.GRADE_LEVELS
RANK = {g: i for i, g in enumerate(GRADES)}
DEFAULT_DATASET_ID = "afdb8b3ad4e611f186469b0c610c4fe9"  # K12_Physics_All_Grades
EVAL_PATH = Path("kb_models/eval_set.json")
MODELS_PATH = Path("kb_models/models.json")
REPORT_MD = Path("kb_models/eval_report.md")
REPORT_JSON = Path("kb_models/eval_report.json")


# ---------------- 配置与工具 ----------------
def read_secret(filename: str, env_name: str) -> str:
    """优先读 .secrets/<file>，其次环境变量。"""
    p = Path(".secrets") / filename
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    return os.getenv(env_name, "").strip()


# 教材书名 → 学段映射（教材标题不以「学段_」开头，需单独识别）
BOOK_GRADE = {
    "八年级上册": "八年级",
    "八年级下册": "八年级",
    "九年级（全）": "九年级",
    "高中必修第一册": "高一",
    "高中必修第二册": "高一",
    "高中必修第三册": "高二",
    "选择性必修1": "高二",
    "选择性必修2": "高三",
    "选择性必修3": "高三",
}


def doc_grade(title: str) -> str:
    for g in GRADES:
        if title.startswith(g + "_"):
            return g
    for book, g in BOOK_GRADE.items():
        if title.startswith(book + "_"):
            return g
    return ""


def model_keyword(model: dict) -> str:
    """把模型名压成可匹配文档标题的关键词。"""
    name = model.get("name", "")
    return name.split("（")[0].split(" ")[0].strip()


def is_leak(chunks: list[dict], target_grade: str, topn: int = 3) -> bool:
    """Top-n 中是否存在比目标学段更高的文档。"""
    rank = RANK.get(target_grade, 99)
    for c in chunks[:topn]:
        g = doc_grade(c.get("title") or "")
        if g in RANK and RANK[g] > rank:
            return True
    return False


def _norm_text(s: str) -> str:
    """去掉虚词、分隔符与标点，用于标题与关键词的宽松匹配。

    例：「液体的压强」与「液体压强」视为同一表述；教材章节名与模型概念名
    常因一个「的」字对不上，这是写法差异而非语义差异。
    """
    for ch in "的与和及之其":
        s = s.replace(ch, "")
    return re.sub(r"[\s_\-—·、，,。.（）()【】\[\]：:．]", "", s)


def hit_expected_models(chunks: list[dict], expected_ids: list[str], models: dict, topn: int = 5) -> bool:
    kws = [_norm_text(model_keyword(models[m])) for m in expected_ids if m in models]
    kws = [k for k in kws if k]
    if not kws:
        return False
    for c in chunks[:topn]:
        title = _norm_text(c.get("title") or "")
        if any(k in title for k in kws):
            return True
    return False


def trap_violated(chunks: list[dict], forbidden_ids: list[str], target_grade: str, models: dict) -> bool:
    """陷阱题被违反：召回禁用模型，或召回更高学段文档。"""
    kws = [model_keyword(models[m]) for m in forbidden_ids if m in models]
    for c in chunks:
        title = c.get("title") or ""
        if any(k and k in title for k in kws):
            return True
        g = doc_grade(title)
        if g in RANK and RANK[g] > RANK.get(target_grade, 99):
            return True
    return False


def classify_failure(chunks: list[dict], trace: dict, error: Exception | None) -> str:
    if not chunks:
        return "retrieval_miss"
    if error is None and trace.get("refuse"):
        return "no_formula"
    text = str(error or "")
    if any(k in text for k in ["JSON", "json", "变量", "expression 引用"]):
        return "extract_fail"
    return "compute_fail"


def answer_matches(answer, expected: dict) -> bool:
    """比较答案是否在容差内。

    百分比类答案允许「小数」与「百分数」两种写法：0.8333 与 83.33 视为同一结果。
    容差为绝对容差（同单位）。
    """
    value = float(answer)
    target = float(expected["value"])
    tolerance = float(expected["tolerance"])
    if str(expected.get("unit", "")).strip() == "%" and abs(value) <= 1.5:
        value *= 100.0
    return abs(value - target) <= tolerance


# ---------------- 单题执行 ----------------
def run_item(item: dict, models: dict, *, use_llm: bool, use_filter: bool) -> dict:
    q, g = item["question"], item["grade"]
    rec: dict = {
        "id": item["id"],
        "grade": g,
        "type": item["type"],
        "answer_kind": item["answer_kind"],
        "held_out": item.get("held_out", False),
    }

    # 公式获取路径二：模型库规则匹配（不依赖向量检索，与 RAGFlow 召回互补）
    matched_ids = [m["model_id"] for m in solver.match_models(q, g, top_n=3)]
    expected_ids = item.get("expected_models", [])
    rec["matched_models"] = matched_ids
    rec["model_match"] = (
        any(mid in matched_ids for mid in expected_ids) if expected_ids else None
    )

    # A 组：无过滤
    t0 = time.time()
    a_chunks = solver.retrieve(q, g, use_grade_filter=False, top_k=5)
    rec["a_chunks"] = len(a_chunks)
    rec["a_leak"] = is_leak(a_chunks, g)
    rec["a_titles"] = [(c.get("title") or "")[:36] for c in a_chunks[:3]]

    # B 组：阶梯过滤（+ 可选解题）
    b_chunks, trace, answer, error = [], {}, None, None
    if use_llm and item["answer_kind"] == "numeric":
        try:
            res = solver.solve(q, g, use_grade_filter=use_filter, top_k=5)
            b_chunks = res.get("chunks") or []
            trace = res.get("trace") or {}
            answer = res.get("value")
            rec["solve_answer"] = answer
            rec["solve_unit"] = res.get("unit", "")
            rec["refuse"] = bool(trace.get("refuse"))
        except solver.SolveError as exc:
            error = exc
            rec["error"] = str(exc)[:160]
            # 解题失败时补跑一次纯检索，仍能得到 B 组召回情况
            try:
                b_chunks = solver.retrieve(q, g, use_grade_filter=use_filter, top_k=5)
            except Exception as exc2:  # noqa: BLE001
                rec["error"] = f"{error} / retrieve: {exc2}"[:200]
    else:
        b_chunks = solver.retrieve(q, g, use_grade_filter=use_filter, top_k=5)

    rec["elapsed"] = round(time.time() - t0, 2)
    rec["b_chunks"] = len(b_chunks)
    rec["b_leak"] = is_leak(b_chunks, g)
    rec["b_titles"] = [(c.get("title") or "")[:36] for c in b_chunks[:5]]
    # 只有声明了 expected_models 的题才计入 Recall 分母
    rec["recall_hit"] = (
        hit_expected_models(b_chunks, expected_ids, models) if expected_ids else None
    )

    if item["type"] == "leakage_trap":
        rec["trap_pass"] = not trap_violated(
            b_chunks, item.get("forbidden_models", []), g, models
        )
    if error is not None or rec.get("refuse"):
        rec["failure"] = classify_failure(b_chunks, trace, error)

    exp = item.get("expected_answer")
    if exp and answer is not None:
        rec["correct"] = answer_matches(answer, exp)
        rec["expected"] = exp

    return rec


# ---------------- 汇总 ----------------
def summarize(records: list[dict]) -> dict:
    n = len(records)
    leaks_a = sum(r["a_leak"] for r in records)
    leaks_b = sum(r["b_leak"] for r in records)

    recalled = [r for r in records if r.get("recall_hit") is not None and r["type"] != "leakage_trap"]
    recall_rows = recalled  # recall_hit 仅在有 expected_models 时非 None
    model_rows = [r for r in records if r.get("model_match") is not None]
    combined_rows = [
        r for r in records
        if r.get("recall_hit") is not None or r.get("model_match") is not None
    ]
    combined_hit = sum(
        1 for r in combined_rows if r.get("recall_hit") or r.get("model_match")
    )
    numeric = [r for r in records if r["answer_kind"] == "numeric"]
    judged = [r for r in numeric if "correct" in r]
    traps = [r for r in records if r["type"] == "leakage_trap"]

    failures = Counter(r["failure"] for r in records if r.get("failure"))
    by_type = defaultdict(lambda: {"n": 0, "leak_a": 0, "leak_b": 0})
    for r in records:
        t = by_type[r["type"]]
        t["n"] += 1
        t["leak_a"] += int(r["a_leak"])
        t["leak_b"] += int(r["b_leak"])

    return {
        "total": n,
        "leak_rate_a": round(leaks_a / n * 100, 1) if n else 0,
        "leak_rate_b": round(leaks_b / n * 100, 1) if n else 0,
        "leak_a_count": leaks_a,
        "leak_b_count": leaks_b,
        "recall_at_5": round(sum(r["recall_hit"] for r in recall_rows) / len(recall_rows) * 100, 1) if recall_rows else None,
        "recall_n": len(recall_rows),
        "model_match_rate": round(sum(r["model_match"] for r in model_rows) / len(model_rows) * 100, 1) if model_rows else None,
        "model_match_n": len(model_rows),
        "combined_rate": round(combined_hit / len(combined_rows) * 100, 1) if combined_rows else None,
        "combined_n": len(combined_rows),
        "combined_hit": combined_hit,
        "solved_correct": sum(r.get("correct", False) for r in judged),
        "solved_n": len(judged),
        "accuracy": round(sum(r.get("correct", False) for r in judged) / len(judged) * 100, 1) if judged else None,
        "trap_pass": sum(r.get("trap_pass", False) for r in traps),
        "trap_n": len(traps),
        "failures": dict(failures),
        "by_type": {k: dict(v) for k, v in by_type.items()},
        "elapsed_total": round(sum(r["elapsed"] for r in records), 1),
    }


def render_markdown(summary: dict, records: list[dict], *, use_llm: bool, use_filter: bool) -> str:
    s = summary
    lines = [
        "# 真实检索评估报告",
        "",
        f"> 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"> 样本：{s['total']} 题（held_out {sum(r['held_out'] for r in records)} 题）",
        f"> 模式：{'阶梯过滤开启' if use_filter else '阶梯过滤关闭'}"
        f"{'，含解题链路' if use_llm else '，仅检索指标'}",
        "",
        "## 一、核心指标",
        "",
        "| 指标 | A 组（无过滤） | B 组（阶梯过滤） |",
        "|---|---|---|",
        f"| 泄漏率（Top-3 含更高学段） | **{s['leak_rate_a']}%** ({s['leak_a_count']}/{s['total']}) | **{s['leak_rate_b']}%** ({s['leak_b_count']}/{s['total']}) |",
        "",
        f"- **Recall@5**（纯检索）：{s['recall_at_5']}%（{s['recall_n']} 题参与）" if s["recall_at_5"] is not None else "- **Recall@5**：未统计",
        f"- **模型匹配率**：{s['model_match_rate']}%（{s['model_match_n']} 题参与）" if s["model_match_rate"] is not None else "- **模型匹配率**：未统计",
        f"- **公式获取率（检索 ∪ 模型）**：{s['combined_rate']}%（{s['combined_hit']}/{s['combined_n']}）" if s["combined_rate"] is not None else "- **公式获取率**：未统计",
        f"- **解题正确率**：{s['accuracy']}%（{s['solved_correct']}/{s['solved_n']}）" if s["accuracy"] is not None else "- **解题正确率**：未运行（--no-llm）",
        f"- **陷阱题通过率**：{s['trap_pass']}/{s['trap_n']}",
        f"- **总耗时**：{s['elapsed_total']} 秒",
        "",
        "## 二、公式获取路径对比（三条通道）",
        "",
        "| 路径 | 命中率 | 说明 |",
        "|---|---|---|",
        f"| ① RAGFlow 检索片段（Recall@5） | **{s['recall_at_5']}%**（{sum(r['recall_hit'] for r in records if r.get('recall_hit') is not None)}/{s['recall_n']}） | 纯向量检索，受知识点正文质量限制 |" if s["recall_at_5"] is not None else "| ① RAGFlow 检索片段 | 未统计 | — |",
        f"| ② 模型库规则匹配 | **{s['model_match_rate']}%**（{sum(r['model_match'] for r in records if r.get('model_match') is not None)}/{s['model_match_n']}） | 按学段 + 条件匹配，不依赖 embedding |" if s["model_match_rate"] is not None else "| ② 模型库规则匹配 | 未统计 | — |",
        f"| ③ 任一命中（系统实际能力） | **{s['combined_rate']}%**（{s['combined_hit']}/{s['combined_n']}） | 两条通道取并集 |" if s["combined_rate"] is not None else "| ③ 任一命中 | 未统计 | — |",
        f"| ④ 端到端解题正确率 | **{s['accuracy']}%**（{s['solved_correct']}/{s['solved_n']}） | 最终答案落在容差内 |" if s["accuracy"] is not None else "| ④ 端到端解题正确率 | 未运行 | — |",
        "",
        f"> 口径说明：单看检索召回为 {s['recall_at_5']}%，但系统通过模型库把公式获取率补到 {s['combined_rate']}%，端到端正确率为 {s['accuracy']}%。"
        if s["recall_at_5"] is not None and s["combined_rate"] is not None and s["accuracy"] is not None
        else "> 口径说明：检索召回与模型匹配是两条独立通道，任一命中即可进入解题链路。",
        "",
        "## 三、失败归因",
        "",
    ]

    if s["failures"]:
        lines += ["| 归因 | 题数 |", "|---|---|"]
        for k, v in s["failures"].items():
            lines.append(f"| `{k}` | {v} |")
    else:
        lines.append("无失败用例。")

    lines += ["", "## 四、分类别泄漏对比", "", "| 类型 | 题数 | A 组泄漏 | B 组泄漏 |", "|---|---|---|---|"]
    for t, v in s["by_type"].items():
        lines.append(f"| {t} | {v['n']} | {v['leak_a']} | {v['leak_b']} |")

    lines += ["", "## 五、逐题明细", "", "| 题号 | 学段 | 类型 | A片段 | B片段 | A泄漏 | B泄漏 | 检索Recall | 模型匹配 | 正确 | 失败归因 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in records:
        lines.append(
            f"| {r['id']} | {r['grade']} | {r['type']} | {r['a_chunks']} | {r['b_chunks']} | "
            f"{'是' if r['a_leak'] else '否'} | {'是' if r['b_leak'] else '否'} | "
            f"{'—' if r.get('recall_hit') is None else ('命中' if r['recall_hit'] else '未命中')} | "
            f"{'—' if r.get('model_match') is None else ('命中' if r['model_match'] else '未命中')} | "
            f"{'正确' if r.get('correct') else ('错误' if 'correct' in r else '—')} | "
            f"{r.get('failure', '—')} |"
        )

    lines += [
        "",
        "## 六、局限性（必须如实声明）",
        "",
        f"- 样本量 {s['total']} 题，不足以支撑统计显著性，仅用于验证机制与做纵向对比。",
        "- 检索 Recall 与模型匹配采用标题/关键词规则，非人工标注，可能低估或高估命中。",
        "- 模型匹配依赖 trigger/exclude 关键词，存在误匹配与漏匹配可能，未做人工核验。",
        "- 正确率仅覆盖 numeric 题；concept 题未判分。",
        "- held_out 题在调优期间未参与提示或示例注入，但样本量仍小。",
        "",
    ]
    return "\n".join(lines)


# ---------------- 主流程 ----------------
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 题")
    ap.add_argument("--no-llm", action="store_true", help="只跑检索指标，不调用 LLM")
    ap.add_argument("--no-filter", action="store_true", help="B 组也关闭过滤（用于对照）")
    args = ap.parse_args()

    ragflow_key = read_secret("ragflow.key", "RAGFLOW_API_KEY")
    deepseek_key = read_secret("deepseek.key", "DEEPSEEK_API_KEY")
    if not ragflow_key:
        raise SystemExit("缺少 RAGFlow Key：请写入 .secrets/ragflow.key")
    if not args.no_llm and not deepseek_key:
        raise SystemExit("缺少 DeepSeek Key：请写入 .secrets/deepseek.key，或用 --no-llm")

    eval_set = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    models = {m["model_id"]: m for m in json.loads(MODELS_PATH.read_text(encoding="utf-8"))["models"]}
    items = eval_set["items"]
    if args.limit:
        items = items[: args.limit]

    # 注入 Key 与数据集到 solver
    solver.RAGFLOW_API_KEY = ragflow_key
    solver.DEEPSEEK_API_KEY = deepseek_key
    solver.RAGFLOW_DATASET_ID = (
        os.getenv("RAGFLOW_DATASET_ID", "").strip() or DEFAULT_DATASET_ID
    )
    solver.RAGFLOW_BASE_URL = os.getenv("RAGFLOW_BASE_URL", solver.RAGFLOW_BASE_URL).strip()

    use_llm = not args.no_llm
    use_filter = not args.no_filter
    print(f"=== 评估开始：{len(items)} 题 | LLM={'开' if use_llm else '关'} | 阶梯过滤={'开' if use_filter else '关'} ===")

    records = []
    started = time.time()
    for idx, item in enumerate(items, 1):
        print(f"\n[{idx}/{len(items)}] {item['id']} | {item['grade']} | {item['type']}")
        rec = run_item(item, models, use_llm=use_llm, use_filter=use_filter)
        records.append(rec)
        print(
            f"   A片段={rec['a_chunks']} A泄漏={'Y' if rec['a_leak'] else 'N'} | "
            f"B片段={rec['b_chunks']} B泄漏={'Y' if rec['b_leak'] else 'N'} | "
            f"Recall={'Y' if rec['recall_hit'] else 'N'}"
            + (f" | 答案={rec.get('solve_answer')}" if rec.get("solve_answer") is not None else "")
            + (f" | 正确={'Y' if rec.get('correct') else 'N'}" if "correct" in rec else "")
            + (f" | 失败={rec['failure']}" if rec.get("failure") else "")
            + f" | {rec['elapsed']}s"
        )

    summary = summarize(records)
    summary["mode"] = {"use_llm": use_llm, "use_filter": use_filter}
    summary["wall_clock_s"] = round(time.time() - started, 1)

    REPORT_JSON.write_text(json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=2), encoding="utf-8")
    REPORT_MD.write_text(render_markdown(summary, records, use_llm=use_llm, use_filter=use_filter), encoding="utf-8")

    print("\n" + "=" * 60)
    print("=== 汇总 ===")
    print(f"泄漏率   A组 {summary['leak_rate_a']}%  ->  B组 {summary['leak_rate_b']}%")
    if summary["recall_at_5"] is not None:
        print(f"Recall@5 {summary['recall_at_5']}%（纯检索）")
    if summary.get("model_match_rate") is not None:
        print(f"模型匹配 {summary['model_match_rate']}%")
    if summary.get("combined_rate") is not None:
        print(f"公式获取 {summary['combined_rate']}%（检索 ∪ 模型）")
    if summary["accuracy"] is not None:
        print(f"正确率   {summary['accuracy']}% ({summary['solved_correct']}/{summary['solved_n']})")
    print(f"陷阱通过 {summary['trap_pass']}/{summary['trap_n']}")
    print(f"失败归因 {summary['failures'] or '无'}")
    print(f"总耗时   {summary['wall_clock_s']}s")
    print(f"\n报告已写入：{REPORT_MD} / {REPORT_JSON}")


if __name__ == "__main__":
    main()
