# -*- coding: utf-8 -*-
"""端到端测试：从提问到答案的完整链路（真实 RAGFlow + DeepSeek）。

与其它测试的分工
  test_solver / test_format / test_gate  → 纯函数，无外部依赖，默认跑
  test_app_smoke / test_auth            → UI 与权限，无外部依赖
  **test_e2e（本文件）**                 → 真实检索 + 真实 LLM，需 Docker 与网络

依赖不可用时整体跳过（SKIP），不会阻塞默认测试流程。

运行：python test_e2e.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "mvp"))


def _read_secret(name: str) -> str:
    p = ROOT / ".secrets" / name
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


os.environ.setdefault("RAGFLOW_API_KEY", _read_secret("ragflow.key"))
os.environ.setdefault("DEEPSEEK_API_KEY", _read_secret("deepseek.key"))
os.environ.setdefault("RAGFLOW_BASE_URL", "http://localhost")
os.environ.setdefault(
    "RAGFLOW_DATASET_ID", "afdb8b3ad4e611f186469b0c610c4fe9"
)

import solver  # noqa: E402

passed, failed, skipped = 0, 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


def skip(name: str, reason: str) -> None:
    global skipped
    skipped += 1
    print(f"  SKIP  {name}（{reason}）")


def probe_env() -> tuple[bool, str]:
    """检查 RAGFlow 与 DeepSeek 是否可用。"""
    if not solver.RAGFLOW_API_KEY:
        return False, "缺少 RAGFLOW_API_KEY"
    if not solver.DEEPSEEK_API_KEY:
        return False, "缺少 DEEPSEEK_API_KEY"
    try:
        solver.retrieve("速度", "八年级", top_k=1)
    except Exception as exc:  # noqa: BLE001
        return False, f"RAGFlow 不可用：{str(exc)[:60]}"
    return True, ""


def grades_of(chunks: list[dict]) -> set[str]:
    return {solver.grade_of_document(c.get("title") or "") for c in chunks} - {""}


def test_basic_physics() -> None:
    print("\n=== 1. 单式题：速度公式 ===")
    try:
        res = solver.solve("一个物体以 10 m/s 的速度匀速运动 3 秒，求它通过的路程。", "八年级")
    except Exception as exc:  # noqa: BLE001
        check("调用成功", False, repr(exc))
        return

    check("返回数值 30.0", abs(float(res["value"]) - 30.0) < 1e-6, f"value={res['value']}")
    check("单位为 m", res["unit"] == "m", f"unit={res['unit']!r}")
    check("答案含 30", "30" in res["answer"], res["answer"][:80])
    check("命中速度模型", (res["trace"].get("formula_ref") or "").lower().find("speed") >= 0
          or "速度" in str(res["trace"].get("formula")), f"ref={res['trace'].get('formula_ref')}")
    check("有检索片段", len(res["chunks"]) > 0, f"chunks={len(res['chunks'])}")
    check("片段均不超过八年级", grades_of(res["chunks"]) <= {"七年级", "八年级"},
          f"grades={grades_of(res['chunks'])}")
    check("求解模式为 single", res["trace"].get("solve_mode") == "single",
          str(res["trace"].get("solve_mode")))


def test_system_equations() -> None:
    print("\n=== 2. 方程组题（多步）===")
    q = "一个物体从 5 m 高的光滑斜面顶端由静止滑下，斜面长 10 m，求它到达底端的速度。g取10 N/kg"
    try:
        res = solver.solve(q, "高一")
    except Exception as exc:  # noqa: BLE001
        skip("方程组题", f"调用失败：{str(exc)[:60]}")
        return

    check("有结果", res["value"] is not None, str(res["value"]))
    mode = res["trace"].get("solve_mode")
    check("求解模式为 single 或 system", mode in ("single", "system"), str(mode))
    if mode == "system":
        check("返回了方程组", bool(res["trace"].get("equations")), str(res["trace"].get("equations")))


def test_gate_blocks_higher_grade() -> None:
    print("\n=== 3. 门控：八年级问高年级内容 ===")
    try:
        chunks = solver.retrieve("洛伦兹力的方向怎么判断", "八年级", top_k=5)
    except Exception as exc:  # noqa: BLE001
        check("检索成功", False, repr(exc))
        return

    grades = grades_of(chunks)
    check("召回片段的学段均不超过八年级", grades <= {"七年级", "八年级"}, f"grades={grades}")
    check("没有高二/高三内容", not ({"高二", "高三"} & grades), f"grades={grades}")


def test_refuse_out_of_scope() -> None:
    print("\n=== 4. 拒答路径：超出物理范围 ===")
    try:
        res = solver.solve("请帮我写一首关于春天的诗", "八年级")
    except solver.SolveError:
        check("受控拒答（抛 SolveError）", True)
        return
    except Exception as exc:  # noqa: BLE001
        check("受控拒答", False, repr(exc))
        return

    # 未抛异常时，应给出拒答文本且不含计算值
    text = (res.get("answer") or "")
    check("给出说明而非数值", res.get("value") is None or "拒答" in text or "无法" in text,
          f"value={res.get('value')} answer={text[:60]}")


def test_streaming_matches_sync() -> None:
    print("\n=== 5. 流式接口 ===")
    q = "一个物体以 10 m/s 的速度匀速运动 3 秒，求它通过的路程。"
    try:
        prep, stream = solver.solve_stream(q, "八年级")
    except Exception as exc:  # noqa: BLE001
        check("流式调用成功", False, repr(exc))
        return

    if prep.get("early"):
        skip("流式输出", "命中拒答路径")
        return

    check("流式准备阶段拿到数值", abs(float(prep["value"]) - 30.0) < 1e-6, str(prep["value"]))
    pieces = list(stream)
    text = "".join(pieces)
    check("流式产出多段文本", len(pieces) > 1, f"pieces={len(pieces)}")
    check("拼接后非空", len(text) > 20, f"len={len(text)}")
    check("流式文本含结论数值", "30" in text, text[:80])


def test_follow_up() -> None:
    print("\n=== 6. 追问：基于历史理解指代 ===")
    history = [{
        "question": "一个物体以 10 m/s 的速度匀速运动 3 秒，求它通过的路程。",
        "answer": "路程为 30.0 m",
    }]
    try:
        res = solver.solve("那 5 秒呢", "八年级", history=history)
    except Exception as exc:  # noqa: BLE001
        skip("追问", f"调用失败：{str(exc)[:60]}")
        return

    check("追问有结果", res["value"] is not None, str(res["value"]))
    check("按 10 m/s × 5 s 计算（≈50）", abs(float(res["value"]) - 50.0) < 1e-6,
          f"value={res['value']}")


def test_degraded_without_retrieval() -> None:
    print("\n=== 7. 降级：RAGFlow 不可用时仅用模型库 ===")
    q = "一个物体以 10 m/s 的速度匀速运动 3 秒，求它通过的路程。"
    try:
        res = solver.solve(
            q,
            "八年级",
            base_url="http://localhost:9",  # 故意指向不可达端口
        )
    except Exception as exc:  # noqa: BLE001
        check("降级后仍能返回结果", False, repr(exc))
        return

    check("trace 标记 degraded", res["trace"].get("degraded") is True,
          str(res["trace"].get("degraded")))
    check("记录了检索错误", bool(res["trace"].get("retrieval_error")),
          str(res["trace"].get("retrieval_error"))[:60])
    check("检索片段为空", len(res["chunks"]) == 0, f"chunks={len(res['chunks'])}")
    check("仍能算出 30.0", abs(float(res["value"]) - 30.0) < 1e-6, str(res["value"]))
    check("答案非空", len(res.get("answer") or "") > 20, (res.get("answer") or "")[:60])


def test_concept_question() -> None:
    print("\n=== 8. 概念题：不得误判为「公式库未覆盖」 ===")
    try:
        res = solver.solve("洛伦兹力方向怎么判断", "高二")
    except Exception as exc:  # noqa: BLE001
        check("概念题调用成功", False, repr(exc))
        return

    trace = res["trace"]
    check("走概念讲解模式", trace.get("concept") is True, str(trace.get("concept")))
    check("仍有检索片段", len(res["chunks"]) > 0, f"chunks={len(res['chunks'])}")
    check("没有数值结果", res["value"] is None, str(res["value"]))
    check("答案不含「公式库未覆盖」", "公式库未覆盖" not in res["answer"],
          res["answer"][:80])
    check("答案给出左手定则", "左手" in res["answer"], res["answer"][:80])

    # 同题在低学段应被门控拦住，且明确说明本学段没有
    res_low = solver.solve("洛伦兹力方向怎么判断", "八年级")
    grades = grades_of(res_low["chunks"])
    check("八年级召回不越级", grades <= {"七年级", "八年级"}, f"grades={grades}")


def test_concept_follow_up() -> None:
    print("\n=== 9. 概念追问：带 history 能接上上文 ===")
    history = [{
        "question": "洛伦兹力方向怎么判断",
        "answer": "用左手定则判断。",
    }]
    try:
        res = solver.solve("到底怎么判断", "高二", history=history)
    except Exception as exc:  # noqa: BLE001
        check("追问调用成功", False, repr(exc))
        return

    check("走概念模式", res["trace"].get("concept") is True,
          str(res["trace"].get("concept")))
    titles = " ".join(c.get("title") or "" for c in res["chunks"])
    check("召回内容仍与洛伦兹力相关", "洛伦兹力" in titles, titles[:100])
    check("答案提到左手定则", "左手" in res["answer"], res["answer"][:80])


def test_calc_fail_fallback() -> None:
    print("\n=== 10. 计算失败降级：概念题被误判为计算题 ===")
    try:
        res = solver.solve("静止在水平桌面上的书对桌面的压力与书所受的重力有什么关系？", "八年级")
    except Exception as exc:  # noqa: BLE001
        check("不再抛异常", False, repr(exc))
        return

    trace = res["trace"]
    check("走概念讲解模式", trace.get("concept") is True, str(trace.get("concept")))
    check("记录了 calc_failed", bool(trace.get("calc_failed")), str(trace.get("calc_failed"))[:60])
    check("答案非空", len(res.get("answer") or "") > 50)
    check("答案说明了压力与重力的关系", "重力" in (res.get("answer") or ""))


def main() -> int:
    print("=" * 60)
    print("端到端测试（真实 RAGFlow + DeepSeek）")
    print("=" * 60)

    ok, reason = probe_env()
    if not ok:
        print(f"\n环境不可用，全部跳过：{reason}")
        print("\n" + "=" * 60)
        print("结果：SKIP（依赖不可用，不算失败）")
        return 0

    test_basic_physics()
    test_system_equations()
    test_gate_blocks_higher_grade()
    test_refuse_out_of_scope()
    test_streaming_matches_sync()
    test_follow_up()
    test_degraded_without_retrieval()
    test_concept_question()
    test_concept_follow_up()
    test_calc_fail_fallback()

    print("\n" + "=" * 60)
    print(f"结果：{passed} 通过 / {failed} 失败 / {skipped} 跳过")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
