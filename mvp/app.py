"""K12 物理自适应辅导系统 —— Streamlit 前端（登录 + 学段绑定）。

流程：
  未登录 → 登录 / 注册（注册时必选学段，写入用户记录）
  已登录 → 提问时自动使用绑定学段，侧边栏可切换学段 / 退出登录

运行：streamlit run mvp/app.py
"""
from __future__ import annotations

import os
import sys

import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth  # noqa: E402
import solver  # noqa: E402

GRADES = auth.GRADES  # 与知识库 metadata 的 grade 取值一致

st.set_page_config(page_title="K12 物理自适应辅导系统", page_icon="🧪", layout="centered")

# ---------------- 会话状态 ----------------
_EMPTY = {"authenticated": False, "user_id": None, "username": "", "grade": ""}
for _k, _v in _EMPTY.items():
    st.session_state.setdefault(_k, _v)


def _grade_index() -> int:
    grade = st.session_state.grade
    return GRADES.index(grade) if grade in GRADES else 1


def _do_login(username: str, password: str) -> None:
    user = auth.login(username, password)
    st.session_state.update(
        authenticated=True,
        user_id=user["id"],
        username=user["username"],
        grade=user["grade"],
    )
    st.rerun()


def _do_logout() -> None:
    for k, v in _EMPTY.items():
        st.session_state[k] = v
    st.rerun()


# ================= 未登录：登录 / 注册 =================
if not st.session_state.authenticated:
    st.title("K12 物理自适应辅导系统")
    st.caption("登录后自动使用你绑定的学段检索；首次使用请先注册（注册时选择学段）")

    tab_login, tab_register = st.tabs(["登录", "注册"])

    with tab_login:
        with st.form("login_form", clear_on_submit=False):
            login_user = st.text_input("用户名", key="login_user")
            login_pass = st.text_input("密码", type="password", key="login_pass")
            login_submit = st.form_submit_button("登录", type="primary", use_container_width=True)
        if login_submit:
            try:
                _do_login(login_user, login_pass)
            except auth.AuthError as exc:
                st.error(str(exc))

    with tab_register:
        with st.form("register_form", clear_on_submit=False):
            reg_user = st.text_input("用户名", key="reg_user")
            reg_pass = st.text_input("密码（至少 6 位）", type="password", key="reg_pass")
            reg_pass2 = st.text_input("确认密码", type="password", key="reg_pass2")
            reg_grade = st.selectbox(
                "选择你的学段（注册后绑定，可在登录后切换）",
                GRADES,
                index=1,
                key="reg_grade",
            )
            reg_submit = st.form_submit_button("注册并登录", type="primary", use_container_width=True)
        if reg_submit:
            try:
                if reg_pass != reg_pass2:
                    raise auth.AuthError("两次输入的密码不一致。")
                auth.register(reg_user, reg_pass, reg_grade)
                _do_login(reg_user, reg_pass)
            except auth.AuthError as exc:
                st.error(str(exc))

    st.stop()  # 未登录不渲染提问界面

# ================= 已登录：主界面 =================
st.title("K12 物理自适应辅导系统")
st.caption(
    f"当前用户：**{st.session_state.username}** ｜ 学段：**{st.session_state.grade}** ｜ "
    "阶梯式检索（所选学段及以下）→ 抽参数 → 本地 AST 计算 → 分步解析"
)

with st.sidebar:
    st.header("当前会话")
    st.write(f"用户：`{st.session_state.username}`")
    st.write(f"学段：`{st.session_state.grade}`")

    with st.expander("切换学段"):
        new_grade = st.selectbox("目标学段", GRADES, index=_grade_index(), key="switch_grade")
        confirmed = st.checkbox(f"我确认切换到「{new_grade}」", key="confirm_switch")
        if st.button("确认切换", disabled=not confirmed, use_container_width=True):
            try:
                auth.update_grade(st.session_state.user_id, new_grade)
                st.session_state.grade = new_grade
                st.success(f"已切换到 {new_grade}")
                st.rerun()
            except auth.AuthError as exc:
                st.error(str(exc))

    if st.button("退出登录", use_container_width=True):
        _do_logout()

    st.divider()
    st.header("连接配置")
    base_url = st.text_input("RAGFlow 地址", value=solver.RAGFLOW_BASE_URL, key="cfg_base")
    api_key = st.text_input(
        "RAGFlow API Key",
        value=solver.RAGFLOW_API_KEY,
        type="password",
        help="以 ragflow- 开头；粘贴后不要带空格或换行",
        key="cfg_key",
    )
    dataset_id = st.text_input("知识库 dataset_id", value=solver.RAGFLOW_DATASET_ID, key="cfg_ds")
    deepseek_key = st.text_input(
        "DeepSeek API Key", value=solver.DEEPSEEK_API_KEY, type="password", key="cfg_ds_key"
    )

    st.divider()
    use_grade_filter = st.checkbox(
        "启用学段元数据硬过滤",
        value=True,
        help="关闭后不再下推学段条件，仅用于排查 metadata 配置问题",
        key="cfg_filter",
    )
    top_k = st.slider("检索条数", min_value=1, max_value=10, value=5, key="cfg_topk")

    if st.button("测试连接", use_container_width=True):
        try:
            with st.spinner("正在请求 RAGFlow /api/v1/retrieval ..."):
                probe = solver.retrieve(
                    "速度",
                    st.session_state.grade,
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
    key="question_input",
)

if st.button("开始解题", type="primary", use_container_width=True):
    if not question.strip():
        st.warning("请先输入题目。")
    else:
        try:
            with st.spinner("检索公式 → 抽取参数 → 精确计算 → 生成解析…"):
                result = solver.solve(
                    question,
                    st.session_state.grade,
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
