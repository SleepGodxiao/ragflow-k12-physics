"""极简 Streamlit 前端：选年级 → 输入题目 → 调用 solver.solve。

运行：streamlit run mvp/app.py
依赖：pip install streamlit requests
"""
from __future__ import annotations

import os
import sys

import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import solver  # noqa: E402

# 必须与知识库文档 metadata 里的 grade 取值完全一致
GRADES = ["七年级", "八年级", "九年级", "高一", "高二", "高三", "大学"]

st.set_page_config(page_title="K-16 物理自适应辅导系统", page_icon="🧪", layout="centered")
st.title("K-16 物理自适应辅导系统")
st.caption("阶梯式学段检索（所选学段及以下）→ DeepSeek 抽参数 → 本地 AST 精确计算 → 分步解析")

with st.sidebar:
    st.header("连接配置")
    base_url = st.text_input("RAGFlow 地址", value=solver.RAGFLOW_BASE_URL)
    api_key = st.text_input(
        "RAGFlow API Key",
        value=solver.RAGFLOW_API_KEY,
        type="password",
        help="以 ragflow- 开头；粘贴后不要带空格或换行",
    )
    dataset_id = st.text_input("知识库 dataset_id", value=solver.RAGFLOW_DATASET_ID)
    deepseek_key = st.text_input(
        "DeepSeek API Key", value=solver.DEEPSEEK_API_KEY, type="password"
    )

    st.divider()
    grade = st.selectbox("年级", GRADES, index=1)
    use_grade_filter = st.checkbox(
        "启用学段元数据硬过滤",
        value=True,
        help="关闭后不再下推 grade/subject 条件，仅用于排查 metadata 配置问题",
    )
    top_k = st.slider("检索条数", min_value=1, max_value=10, value=5)

    if st.button("测试连接", use_container_width=True):
        try:
            with st.spinner("正在请求 RAGFlow /api/v1/retrieval ..."):
                probe = solver.retrieve(
                    "速度",
                    grade,
                    base_url=base_url,
                    api_key=api_key,
                    dataset_id=dataset_id,
                    top_k=1,
                    use_grade_filter=use_grade_filter,
                )
            st.success(f"连接正常，命中 {len(probe)} 个 chunk")
        except Exception as exc:  # noqa: BLE001
            st.error(f"连接失败：{exc}")

question = st.text_area(
    "题目",
    value="一个物体以 10 m/s 的速度匀速运动 3 秒，求它通过的路程。",
    height=120,
    placeholder="把完整题干贴进来，包含已知量和所求量",
)

if st.button("开始解题", type="primary", use_container_width=True):
    if not question.strip():
        st.warning("请先输入题目。")
    else:
        try:
            with st.spinner("检索公式 → 抽取参数 → 精确计算 → 生成解析…"):
                result = solver.solve(
                    question,
                    grade,
                    base_url=base_url,
                    api_key=api_key,
                    dataset_id=dataset_id,
                    deepseek_key=deepseek_key,
                    top_k=top_k,
                    use_grade_filter=use_grade_filter,
                )
        except solver.SolveError as exc:
            st.error("调用失败，错误详情如下：")
            st.exception(exc)
        except Exception as exc:  # noqa: BLE001
            st.error("未预期的异常：")
            st.exception(exc)
        else:
            st.markdown(result["answer"])

            if result.get("trace", {}).get("tool_result") is not None:
                st.metric(
                    label="本地计算结果",
                    value=f"{result['trace']['tool_result']} {result.get('unit', '')}".strip(),
                )

            with st.expander(f"检索片段（{len(result['chunks'])} 条）"):
                for i, chunk in enumerate(result["chunks"], start=1):
                    st.markdown(
                        f"**[{i}] {chunk['title'] or '未命名'}**  "
                        f"`doc_id={chunk['doc_id']}`  "
                        f"similarity={chunk['similarity']}"
                    )
                    st.text(chunk["content"][:1200])

            with st.expander("调用溯源"):
                st.json(result["trace"])