"""K12 物理自适应辅导系统 —— Streamlit 前端（登录 + 学段绑定 + 分级管理）。

角色：
  user        普通用户：辅导提问、改自己的学段
  admin       普通管理员：额外可查看全部用户（只读）
  super_admin 最高管理员：可增删改用户、分配角色、重置密码、启用/禁用

运行：streamlit run mvp/app.py
"""
from __future__ import annotations

import os
import sys
import time
import uuid

import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import auth  # noqa: E402
import solver  # noqa: E402

GRADES = auth.GRADES
ROLES = auth.ROLES
ROLE_LABELS = auth.ROLE_LABELS

st.set_page_config(page_title="K12 物理自适应辅导系统", page_icon="🧪", layout="wide")

# 聊天式布局的轻量美化：内容居中限宽、气泡圆角、底部留白
st.markdown(
    """
    <style>
      .block-container { max-width: 880px; padding-top: 2.2rem; padding-bottom: 1rem; }
      h1 { font-size: 1.85rem !important; letter-spacing: -0.01em; }
      [data-testid="stChatMessage"] { border-radius: 14px; padding: 0.6rem 0.9rem; }
      [data-testid="stChatMessage"] p { margin-bottom: 0.4rem; }
      /* 气泡内的标题要小于页面主标题，避免抢层级 */
      [data-testid="stChatMessage"] h1 { font-size: 1.25rem !important; }
      [data-testid="stChatMessage"] h2 { font-size: 1.12rem !important; }
      [data-testid="stChatMessage"] h3 { font-size: 1.02rem !important; }
      header[data-testid="stHeader"] { background: transparent; }
      /* 只隐藏 Deploy 与主菜单；不能隐藏整个 toolbar——侧边栏展开按钮就在里面 */
      [data-testid="stAppDeployButton"] { display: none !important; }
      [data-testid="stMainMenu"] { display: none !important; }

      /* 移动端适配：窄屏收紧留白、压小标题，避免占两行 */
      @media (max-width: 640px) {
        .block-container {
          padding-top: 3.2rem;
          padding-left: 0.8rem;
          padding-right: 0.8rem;
          padding-bottom: 0.5rem;
        }
        h1 { font-size: 1.45rem !important; line-height: 1.3 !important; }
        h2 { font-size: 1.2rem !important; }
        h3 { font-size: 1.05rem !important; }
        [data-testid="stChatMessage"] { padding: 0.5rem 0.7rem; }
        .stCaption, [data-testid="stCaptionContainer"] { font-size: 0.8rem !important; }
      }
    </style>
    """,
    unsafe_allow_html=True,
)

def _mask_secret(value: str) -> str:
    """页面上只暴露密钥前缀与长度，避免完整密钥进入浏览器。"""
    if not value:
        return "未配置"
    return f"`{value[:6]}…`（{len(value)} 位）"


# ---------------- 会话状态 ----------------
_EMPTY = {
    "authenticated": False,
    "user_id": None,
    "username": "",
    "grade": "",
    "role": "",
    "session_version": 0,
}
_MAX_HISTORY = 6  # 最多保留最近 6 轮，避免提示词无限膨胀
for _k, _v in _EMPTY.items():
    st.session_state.setdefault(_k, _v)



_MAX_CONVERSATIONS = 20  # 会话数量上限，避免 session_state 无限增长
_TITLE_LEN = 14


def _new_cid() -> str:
    return uuid.uuid4().hex[:8]


def _make_conversation(cid: str) -> dict:
    return {"id": cid, "title": "新对话", "turns": [], "created_at": time.strftime("%H:%M")}


def _active_conversation() -> dict:
    for c in st.session_state.conversations:
        if c["id"] == st.session_state.active_cid:
            return c
    # 兜底：active_cid 失效时回到第一个
    st.session_state.active_cid = st.session_state.conversations[0]["id"]
    return st.session_state.conversations[0]


def _current_turns() -> list:
    return _active_conversation()["turns"]


def _new_conversation() -> None:
    convs = st.session_state.conversations
    if len(convs) >= _MAX_CONVERSATIONS:
        convs.pop(0)  # 淘汰最旧的
    cid = _new_cid()
    convs.append(_make_conversation(cid))
    st.session_state.active_cid = cid


def _switch_conversation(cid: str) -> None:
    st.session_state.active_cid = cid


def _clear_current() -> None:
    _active_conversation()["turns"] = []


# 多会话：conversations 存全部会话，active_cid 指向当前
# 放在这里是因为它依赖上面定义的 _new_cid / _make_conversation
if "conversations" not in st.session_state:
    _cid0 = _new_cid()
    st.session_state.conversations = [_make_conversation(_cid0)]
    st.session_state.active_cid = _cid0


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
        role=user["role"],
        session_version=user["session_version"],
    )
    st.rerun()


def _do_logout() -> None:
    for k, v in _EMPTY.items():
        st.session_state[k] = v
    st.session_state.pop("logout_reason", None)
    st.rerun()


def _verify_session() -> None:
    """每次 rerun 校验会话是否仍然有效。

    失效条件：账号被删除 / 被禁用 / 密码被管理员重置（session_version 变化）。
    失效时清空会话，并把原因带到登录页展示。
    """
    if not st.session_state.authenticated:
        return
    ok, reason = auth.check_session(
        st.session_state.user_id, st.session_state.session_version
    )
    if ok:
        return
    for k, v in _EMPTY.items():
        st.session_state[k] = v
    st.session_state["logout_reason"] = reason
    st.rerun()


# 任何一次交互前先校验会话（被踢的会话在这里被清除）
_verify_session()

# ================= 未登录：登录 / 注册 =================
if not st.session_state.authenticated:
    _reason = st.session_state.get("logout_reason")
    if _reason:
        st.warning(f"会话已失效：{_reason}")
        st.session_state["logout_reason"] = ""

    st.title("K12 物理自适应辅导系统")
    st.caption("登录后自动使用你绑定的学段检索；首次使用请先注册（注册时选择学段）")

    st.space("small")

    card = st.container(border=True)
    tab_login, tab_register = card.tabs(["登录", "注册"], width="stretch")

    with tab_login:
        with st.form("login_form", border=False):
            login_user = st.text_input("用户名", key="login_user")
            login_pass = st.text_input("密码", type="password", key="login_pass")
            login_submit = st.form_submit_button("登录", type="primary", width="stretch")
        if login_submit:
            try:
                _do_login(login_user, login_pass)
            except auth.AuthError as exc:
                st.error(str(exc))

    with tab_register:
        with st.form("register_form", border=False):
            reg_user = st.text_input("用户名", key="reg_user")
            reg_pass = st.text_input("密码（至少 6 位）", type="password", key="reg_pass")
            reg_pass2 = st.text_input("确认密码", type="password", key="reg_pass2")
            reg_grade = st.selectbox(
                "选择你的学段（注册后绑定，可在登录后切换）",
                GRADES, index=1, key="reg_grade",
            )
            reg_submit = st.form_submit_button("注册并登录", type="primary", width="stretch")
        if reg_submit:
            try:
                if reg_pass != reg_pass2:
                    raise auth.AuthError("两次输入的密码不一致。")
                auth.register(reg_user, reg_pass, reg_grade)
                _do_login(reg_user, reg_pass)
            except auth.AuthError as exc:
                st.error(str(exc))

    st.stop()  # 未登录不渲染任何业务界面

# ================= 已登录 =================
role = st.session_state.role
is_admin = role in ("admin", "super_admin")
is_super = role == "super_admin"

st.title("K12 物理自适应辅导系统")
with st.container(horizontal=True, gap="small"):
    st.badge(st.session_state.username, icon=":material/person:", color="blue")
    st.badge(ROLE_LABELS.get(role, role), icon=":material/badge:", color="violet")
    st.badge(st.session_state.grade, icon=":material/school:", color="green")

with st.sidebar:
    with st.expander("切换学段", icon=":material/swap_horiz:"):
        new_grade = st.selectbox("目标学段", GRADES, index=_grade_index(), key="switch_grade")
        confirmed = st.checkbox(f"我确认切换到「{new_grade}」", key="confirm_switch")
        if st.button("确认切换", disabled=not confirmed, width="stretch"):
            try:
                auth.update_grade(st.session_state.user_id, new_grade)
                st.session_state.grade = new_grade
                st.success(f"已切换到 {new_grade}")
                st.rerun()
            except auth.AuthError as exc:
                st.error(str(exc))

    if st.button("新对话", icon=":material/add_comment:", width="stretch", key="new_chat"):
        _new_conversation()
        st.rerun()

    if st.button("清空当前对话", icon=":material/delete_sweep:", width="stretch", key="clear_chat"):
        _clear_current()
        st.rerun()

    _convs = st.session_state.conversations
    if len(_convs) > 1:
        st.caption("历史会话")
        for _conv in reversed(_convs[-8:]):
            _active = _conv["id"] == st.session_state.active_cid
            _label = ("● " if _active else "　") + _conv["title"]
            if st.button(_label, key=f"conv_{_conv['id']}", width="stretch"):
                _switch_conversation(_conv["id"])
                st.rerun()

    if st.button("退出登录", icon=":material/logout:", width="stretch"):
        _do_logout()

    view = "辅导"
    if is_admin:
        st.divider()
        view = st.segmented_control(
            "视图",
            ["辅导", "用户管理"],
            default="辅导",
            required=True,
            key="view_switch",
        ) or "辅导"

    # 运行时配置：默认全部来自环境变量 / .secrets，页面不暴露密钥
    base_url = solver.RAGFLOW_BASE_URL
    api_key = solver.RAGFLOW_API_KEY
    dataset_id = solver.RAGFLOW_DATASET_ID
    deepseek_key = solver.DEEPSEEK_API_KEY
    use_grade_filter = True
    top_k = 5

    if is_super:
        st.divider()
        with st.expander("连接配置", icon=":material/settings:"):
            st.caption(f"RAGFlow 地址：`{base_url}`")
            st.caption(f"dataset_id：`{dataset_id[:8]}…`（{len(dataset_id)} 位）")
            st.caption(f"RAGFlow Key：{_mask_secret(api_key)}")
            st.caption(f"DeepSeek Key：{_mask_secret(deepseek_key)}")
            st.caption("密钥从环境变量或 `.secrets/` 读取；更换请改文件后重启，页面不提供编辑入口。")

            use_grade_filter = st.checkbox(
                "启用学段元数据硬过滤", value=True,
                help="关闭后不再下推学段条件，仅用于排查 metadata 配置问题", key="cfg_filter",
            )
            top_k = st.slider("检索条数", min_value=1, max_value=10, value=5, key="cfg_topk")

            if st.button("测试连接", width="stretch"):
                try:
                    with st.spinner("正在请求 RAGFlow /api/v1/retrieval ..."):
                        probe = solver.retrieve(
                            "速度", st.session_state.grade,
                            base_url=base_url, api_key=api_key, dataset_id=dataset_id,
                            top_k=1, use_grade_filter=use_grade_filter,
                        )
                    st.success(f"连接正常，命中 {len(probe)} 个 chunk")
                except Exception as exc:  # noqa: BLE001
                    st.error(f"连接失败：{exc}")


# ================= 视图一：辅导 =================
def _render_trace(trace: dict) -> None:
    """把 trace 渲染成分块可读信息，而不是一整坨 JSON。"""
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**检索**")
        st.markdown(f"- 学段门控：`{trace.get('gate', '—')}`")
        allowed = trace.get("allowed_grades") or []
        st.markdown(f"- 允许学段：{'、'.join(allowed) if allowed else '（未启用过滤）'}")
        st.markdown(f"- 命中片段：{trace.get('chunks', 0)} 条")
    with c2:
        st.markdown("**求解**")
        models = trace.get("matched_models") or []
        st.markdown(f"- 匹配模型：{'、'.join(models) if models else '（无）'}")
        mode = "方程组（多模型联立）" if trace.get("solve_mode") == "system" else "单表达式"
        st.markdown(f"- 求解模式：{mode}")
        st.markdown(f"- 结果：{trace.get('tool_result')} {trace.get('target_unit') or ''}")

    if trace.get("equations"):
        st.markdown("**方程组**")
        for eq in trace["equations"]:
            st.code(eq, language="text")
    elif trace.get("expression"):
        st.markdown(f"**表达式**：`{trace['expression']}`")
        st.markdown(f"**变量**：`{trace.get('variables')}`")

    with st.expander("完整原始数据（JSON）"):
        st.json(trace)


def _render_result_extras(result: dict) -> None:
    """渲染数值结果、检索片段与调用溯源（不含讲解正文）。"""
    trace = result.get("trace") or {}
    if trace.get("tool_result") is not None:
        st.metric(
            label="本地计算结果",
            value=f"{trace['tool_result']} {result.get('unit', '')}".strip(),
            help="该数值由本地 AST / sympy 计算，大模型无权修改",
        )

    chunks = result.get("chunks") or []
    with st.expander(f"检索片段（{len(chunks)} 条）", icon=":material/search:"):
        for i, chunk in enumerate(chunks, start=1):
            src_grade = solver.grade_of_document(chunk["title"] or "") or "未知学段"
            with st.container(border=True):
                sim = chunk.get("similarity")
                sim_txt = f"{float(sim):.3f}" if isinstance(sim, (int, float)) else str(sim)
                st.markdown(
                    f"**[{i}]** :blue-badge[{src_grade}]　"
                    f":gray-badge[相似度 {sim_txt}]"
                )
                st.markdown(f"**{chunk['title'] or '未命名'}**")
                st.text(chunk["content"][:800])
                st.caption(f"doc_id: {chunk['doc_id']}")

    with st.expander("调用溯源"):
        _render_trace(trace)


def _render_answer_block(result: dict) -> None:
    """渲染一轮回答（解析 + 溯源），历史回放用。"""
    display = solver.strip_internal_refs(solver.normalize_latex(result["answer"]))
    st.markdown(display)
    _render_result_extras(result)


def render_tutor() -> None:
    """辅导视图：对话在上、输入固定在底部。"""

    st.caption(
        f"当前学段 **{st.session_state.grade}** ｜ 阶梯检索（所选学段及以下）"
        " ｜ 支持追问，例如「那 5 秒呢」"
    )

    # chat_input 视觉固定在页面底部，与调用位置无关；
    # 先调用是为了让下面的对话区能把它当作「本轮新提问」来渲染。
    prompt = st.chat_input("输入物理题…")

    # 对话区：固定高度 + autoscroll，保证新内容与流式输出始终可见
    # border=False：固定高度默认会画边框，聊天区不需要
    with st.container(height=480, autoscroll=True, border=False, key="chat_area"):
        # 历史对话
        for turn in _current_turns():
            with st.chat_message("user", avatar="🧑‍🎓"):
                st.markdown(turn["question"])
            with st.chat_message("assistant", avatar="🧪"):
                _render_answer_block(turn["result"])

        # 空状态引导
        if not _current_turns() and not prompt:
            with st.chat_message("assistant", avatar="🧪"):
                st.markdown("你好，我是 K12 物理辅导助教。把题目贴进来就行。")
                with st.container(border=True):
                    st.markdown(
                        "- 只检索**你所在学段及以下**的内容，不会越级\n"
                        "- 先回顾本题用到的公式，再分步解析\n"
                        "- 数值由本地计算器算出，大模型只负责讲解"
                    )
                st.caption("试试：一个物体以 10 m/s 的速度匀速运动 3 秒，求它通过的路程。")

        if not prompt:
            return

        with st.chat_message("user", avatar="🧑‍🎓"):
            st.markdown(prompt)

        with st.chat_message("assistant", avatar="🧪"):
            history = [
                {"question": turn["question"], "answer": turn["result"].get("answer", "")}
                for turn in _current_turns()
            ]
            try:
                with st.spinner("检索公式 → 抽取参数 → 精确计算…"):
                    prep, stream = solver.solve_stream(
                        prompt,
                        st.session_state.grade,
                        base_url=base_url,
                        api_key=api_key,
                        dataset_id=dataset_id,
                        deepseek_key=deepseek_key,
                        top_k=top_k,
                        use_grade_filter=use_grade_filter,
                        history=history[-_MAX_HISTORY:],
                    )
            except solver.SolveError as exc:
                st.error("调用失败，错误详情如下：")
                st.exception(exc)
                return
            except Exception as exc:  # noqa: BLE001
                st.error("未预期的异常：")
                st.exception(exc)
                return

            if (prep.get("trace") or {}).get("degraded"):
                st.warning(
                    "检索服务暂不可用，本次仅用模型库作答（缺少教材原文佐证）。",
                    icon=":material/cloud_off:",
                )

            if prep.get("early"):
                answer_text = prep["answer"]
                st.markdown(solver.strip_internal_refs(solver.normalize_latex(answer_text)))
            else:
                answer_text = st.write_stream(stream)

            _render_result_extras(prep)

    result = {k: v for k, v in prep.items() if k != "early"}
    result["answer"] = answer_text

    _conv = _active_conversation()
    _conv["turns"].append({"question": prompt, "result": result})
    # 首次提问时用题目自动生成会话标题
    if _conv["title"] == "新对话":
        _conv["title"] = prompt[:_TITLE_LEN] + ("…" if len(prompt) > _TITLE_LEN else "")


# ================= 视图二：用户管理 =================
def render_admin() -> None:
    st.subheader("用户管理")
    if not is_super:
        st.info("你是普通管理员：可以查看全部用户，但不能新增、修改或删除。")

    c1, c2, c3 = st.columns(3)
    kw = c1.text_input("用户名关键字", key="adm_kw")
    role_sel = c2.selectbox("角色", ["全部"] + ROLES, format_func=lambda r: "全部" if r == "全部" else ROLE_LABELS[r], key="adm_role")
    grade_sel = c3.selectbox("学段", ["全部"] + GRADES, key="adm_grade")

    try:
        users = auth.list_users(
            st.session_state.user_id,
            keyword=kw,
            role="" if role_sel == "全部" else role_sel,
            grade="" if grade_sel == "全部" else grade_sel,
        )
    except auth.AuthError as exc:
        st.error(str(exc))
        return

    st.caption(f"共 {len(users)} 个用户")
    st.dataframe(
        [
            {
                "ID": u["id"],
                "用户名": u["username"],
                "角色": ROLE_LABELS.get(u["role"], u["role"]),
                "学段": u["grade"],
                "状态": "启用" if u["is_active"] else "已禁用",
                "创建时间": u["created_at"],
                "最后登录": u["last_login_at"] or "—",
                "密码哈希（前16位）": auth.mask_hash(u["password_hash"]),
            }
            for u in users
        ],
        width="stretch",
        hide_index=True,
    )
    st.caption(
        "密码列为 PBKDF2 单向哈希前缀：**管理员也无法查看用户原密码**，只能重置。"
        "这是不可逆哈希的必然结果，也是安全底线。"
    )

    if not is_super:
        return

    st.divider()
    tab_create, tab_edit, tab_delete = st.tabs(["新建用户", "修改用户", "删除用户"])

    # ---- 新建 ----
    with tab_create:
        with st.form("create_user_form"):
            nu = st.text_input("用户名", key="new_u")
            npw = st.text_input("初始密码（至少 6 位）", type="password", key="new_p")
            ng = st.selectbox("学段", GRADES, index=1, key="new_g")
            nr = st.selectbox("角色", ROLES, index=0, format_func=lambda r: ROLE_LABELS[r], key="new_r")
            created = st.form_submit_button("创建用户", type="primary")
        if created:
            try:
                auth.admin_create_user(st.session_state.user_id, nu, npw, ng, nr)
                st.success(f"已创建用户「{nu}」（{ROLE_LABELS[nr]}）")
                st.rerun()
            except auth.AuthError as exc:
                st.error(str(exc))

    # ---- 修改 ----
    with tab_edit:
        options = {f"{u['id']} · {u['username']}": u for u in users}
        if not options:
            st.info("没有可修改的用户。")
        else:
            picked = st.selectbox("选择用户", list(options), key="edit_sel")
            target = options[picked]

            e1, e2 = st.columns(2)
            new_role = e1.selectbox(
                "角色", ROLES,
                index=ROLES.index(target["role"]) if target["role"] in ROLES else 0,
                format_func=lambda r: ROLE_LABELS[r], key="edit_role",
            )
            new_active = e2.checkbox("账号启用", value=bool(target["is_active"]), key="edit_active")
            if st.button("保存角色与状态", key="edit_save"):
                try:
                    if new_role != target["role"]:
                        auth.admin_set_role(st.session_state.user_id, target["id"], new_role)
                    if bool(new_active) != bool(target["is_active"]):
                        auth.admin_set_active(st.session_state.user_id, target["id"], bool(new_active))
                    st.success("已保存")
                    st.rerun()
                except auth.AuthError as exc:
                    st.error(str(exc))

            st.divider()
            st.caption("重置密码：不显示原密码，直接设置新密码。")
            reset_pw = st.text_input("新密码（至少 6 位）", type="password", key="edit_pw")
            confirm_reset = st.checkbox(f"我确认重置「{target['username']}」的密码", key="edit_confirm")
            if st.button("重置密码", disabled=not confirm_reset, key="edit_reset"):
                try:
                    auth.admin_reset_password(st.session_state.user_id, target["id"], reset_pw)
                    st.success("密码已重置，请通知该用户使用新密码登录。")
                except auth.AuthError as exc:
                    st.error(str(exc))

    # ---- 删除 ----
    with tab_delete:
        deletable = [u for u in users if u["id"] != st.session_state.user_id]
        d_options = {f"{u['id']} · {u['username']}": u for u in deletable}
        if not d_options:
            st.info("没有可删除的用户（不能删除自己）。")
        else:
            dpick = st.selectbox("选择要删除的用户", list(d_options), key="del_sel")
            dtarget = d_options[dpick]
            ok_del = st.checkbox(
                f"我确认删除「{dtarget['username']}」，此操作不可恢复", key="del_confirm"
            )
            if st.button("删除用户", type="secondary", disabled=not ok_del, key="del_btn"):
                try:
                    auth.admin_delete_user(st.session_state.user_id, dtarget["id"])
                    st.success(f"已删除用户「{dtarget['username']}」")
                    st.rerun()
                except auth.AuthError as exc:
                    st.error(str(exc))


if view == "用户管理" and is_admin:
    render_admin()
else:
    render_tutor()
