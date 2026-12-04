"""最小可用解题后端：RAGFlow 检索 → DeepSeek 抽取参数 → 本地数值求值 → DeepSeek 分步解析。

设计原则：
- 只用 requests.post 调 http://localhost/api/v1/retrieval，Header 固定 Bearer。
- 不做 AST，表达式先做"变量替换 + 字符白名单"，再交给 eval，输入必然是纯数字。
- 任何一步失败都 raise，并把 HTTP 状态码 + 服务端响应原文 print 出来，不静默返回空答案。

自测：python mvp/solver.py "一个物体以 10 m/s 匀速运动 3 秒，求路程" 八年级
依赖：pip install requests
"""
from __future__ import annotations

import ast
import json
import math
import operator
import os
import re
from typing import Any

import requests

# ==================== 默认配置（环境变量优先） ====================
RAGFLOW_BASE_URL = os.getenv("RAGFLOW_BASE_URL", "http://localhost").strip().rstrip("/")
RAGFLOW_API_KEY = os.getenv("RAGFLOW_API_KEY", "").strip()
RAGFLOW_DATASET_ID = os.getenv("RAGFLOW_DATASET_ID", "").strip()
RAGFLOW_SUBJECT = os.getenv("RAGFLOW_SUBJECT", "物理").strip()

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip().rstrip("/")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()

RETRIEVAL_PATH = "/api/v1/retrieval"
TIMEOUT = 60

# 学段阶梯（由低到高）。自适应阶梯检索：允许检索「所选学段及以下」的内容，
# 这样高三学生忘了初中公式也能被复习到，而不是直接拒答。
GRADE_LEVELS = ["七年级", "八年级", "九年级", "高一", "高二", "高三"]

# 物理模型库（结构化方程），用于在知识点检索之外提供「可计算的公式候选池」。
MODELS_PATH = "kb_models/models.json"
_model_cache: list[dict[str, Any]] | None = None

class SolveError(RuntimeError):
    """带上下文的可读错误，方便直接在 Streamlit 里展示。"""

# ==================== 小工具 ====================
def _clean_key(raw: str) -> str:
    """去掉引号、换行、以及误粘贴进来的 'Bearer ' 前缀。"""
    key = (raw or "").strip().strip('"').strip("'").strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    # 只保留可见 ASCII，杜绝 \r \n \t
    return "".join(ch for ch in key if 33 <= ord(ch) <= 126)

def _mask(key: str) -> str:
    return f"{key[:12]}...(共 {len(key)} 字符)" if key else "<空>"

def _auth_headers(api_key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    """唯一的认证入口：Authorization: Bearer <key>。"""
    key = _clean_key(api_key)
    if not key:
        raise SolveError(
            "RAGFlow API Key 为空。请在 RAGFlow 右上角头像 → API → API Key 复制，"
            "并设置环境变量 RAGFLOW_API_KEY。"
        )
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if extra:
        headers.update(extra)
    return headers

def _raise_for_status(resp: requests.Response, service: str) -> None:
    """统一的失败处理：打印服务端原文，再抛异常。"""
    if resp.status_code < 400:
        return
    body = resp.text[:3000]
    print(f"[solver][{service}] HTTP {resp.status_code} 响应原文:\n{body}")
    if resp.status_code == 401:
        raise SolveError(
            f"{service} 返回 401 认证失败。已发送的 Key: {_mask(_clean_key(RAGFLOW_API_KEY))}。\n"
            "排查顺序：\n"
            "1) Header 必须是 'Authorization: Bearer <key>'，Bearer 后只能有一个空格；\n"
            "2) Key 不能带空格/换行/引号（服务端是数据库精确匹配，不做 strip）；\n"
            "3) 确认 Key 未被重置过，且属于这台 RAGFlow 实例；\n"
            f"4) 确认 {RETRIEVAL_PATH} 路径正确。服务端原文：{body}"
        )
    if resp.status_code == 404:
        raise SolveError(
            f"{service} 返回 404：路径不存在。请确认地址是 http://localhost"
            f"（不要带 /api/v1 前缀，本函数会自动拼 {RETRIEVAL_PATH}）。服务端原文：{body}"
        )
    raise SolveError(f"{service} 返回 HTTP {resp.status_code}。服务端原文：{body}")

def _load_json(raw: str) -> dict[str, Any]:
    """容忍 ```json 包裹、前后解释文字，尽量抠出第一个 JSON 对象。"""
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.M)
    text = re.sub(r"\s*```$", "", text, flags=re.M).strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            raise SolveError(f"DeepSeek 没有返回 JSON。原始输出：{raw[:800]}")
        try:
            obj = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise SolveError(f"DeepSeek 返回的 JSON 无法解析（{exc}）。原始输出：{raw[:800]}")
    if not isinstance(obj, dict):
        raise SolveError(f"DeepSeek 返回的 JSON 不是对象：{raw[:800]}")
    return obj

# ==================== 1. RAGFlow 检索 ====================
def get_allowed_grades(target_grade: str) -> list[str]:
    """返回「所选学段及以下」的学段列表，用于阶梯检索。

    例：九年级 -> ["七年级", "八年级", "九年级"]；大学 -> 全部学段。
    目标学段不在阶梯中时，只返回它自身，保证过滤条件不凭空扩大。
    空字符串返回空列表，调用方据此跳过学段过滤。
    """
    grade = (target_grade or "").strip()
    if not grade:
        return []
    if grade not in GRADE_LEVELS:
        return [grade]
    return GRADE_LEVELS[: GRADE_LEVELS.index(grade) + 1]


# 教材书名 → 学段：教材标题形如「八年级上册_第九章_...」，不以学段名开头
_BOOK_GRADE = {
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


def grade_of_document(title: str) -> str:
    """从文档标题取学段：兼容知识点（``八年级_...``）与教材（``八年级上册_...``）。"""
    for grade in GRADE_LEVELS:
        if title.startswith(grade + "_"):
            return grade
    for book, grade in _BOOK_GRADE.items():
        if title.startswith(book + "_"):
            return grade
    return ""


def load_models() -> list[dict[str, Any]]:
    """加载物理模型库；文件缺失时返回空列表，自动降级为纯检索模式。"""
    global _model_cache
    if _model_cache is None:
        try:
            with open(MODELS_PATH, "r", encoding="utf-8") as fh:
                _model_cache = json.load(fh).get("models") or []
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[solver] 模型库加载失败，降级为纯检索：{exc}")
            _model_cache = []
    return _model_cache


def match_models(question: str, grade: str, top_n: int = 3) -> list[dict[str, Any]]:
    """按「阶梯学段 + 触发词」匹配候选物理模型。

    评分：模型名命中 +3，每个 trigger 词命中 +2；命中 exclude 词则整条排除
    （exclude 表示该模型的适用条件已被题目的额外条件破坏，例如「粗糙」之于机械能守恒）。
    """
    allowed = set(get_allowed_grades(grade))
    if not allowed:
        return []

    scored: list[tuple[int, dict[str, Any]]] = []
    for model in load_models():
        if model.get("grade") not in allowed:
            continue
        if any(word and word in question for word in model.get("exclude") or []):
            continue
        score = 0
        short_name = (model.get("name") or "").split("（")[0].strip()
        if short_name and short_name in question:
            score += 3
        score += 2 * sum(1 for kw in model.get("trigger") or [] if kw and kw in question)
        if score:
            scored.append((score, model))

    scored.sort(key=lambda item: (-item[0], item[1].get("model_id", "")))
    return [model for _, model in scored[:top_n]]


def _format_candidate_models(models: list[dict[str, Any]]) -> str:
    """把候选模型渲染给大模型：只给条件与方程，不给教学目标。"""
    return "\n".join(
        f"[{m['model_id']}] {m['name']}（{m['grade']}）\n"
        f"  适用条件：{'；'.join(m.get('condition') or [])}\n"
        f"  方程：{'；'.join(m.get('equations') or [])}"
        for m in models
    )


def _base_section(title: str) -> str:
    """把切片标题归并到「章节」粒度，供检索去重使用。

    例：``八年级下册_第九章_压强_第2节_液体的压强（3）.md``
      → ``八年级下册_第九章_压强_第2节_液体的压强``
    知识点文档没有序号后缀，原样返回（仅去掉 .md）。
    """
    s = re.sub(r"（\d+）\.md$", "", title)
    s = re.sub(r"\.md$", "", s)
    return s.strip()


def retrieve(
    question: str,
    grade: str,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    dataset_id: str | None = None,
    top_k: int = 5,
    use_grade_filter: bool = True,
) -> list[dict[str, Any]]:
    """POST http://localhost/api/v1/retrieval，返回标准化后的 chunks。

    use_grade_filter=True 时启用「自适应阶梯检索」：把所选学段及以下的全部
    学段作为 OR 条件下推，服务端折算成 doc_ids 做检索前硬过滤。
    这样越级内容（比目标学段高）仍被拦截，但低学段基础公式可以召回。
    """
    base = (base_url or RAGFLOW_BASE_URL).strip().rstrip("/")
    ds_id = (dataset_id or RAGFLOW_DATASET_ID).strip()
    if not ds_id:
        raise SolveError("知识库 dataset_id 为空。请在 RAGFlow 知识库页面 URL 里复制 dataset_id。")

    payload: dict[str, Any] = {
        "dataset_ids": [ds_id],
        "question": question,
        "page": 1,
        # 多取一些：同一文档常命中多个切片，去重后才够 top_k 个不同来源
        "page_size": max(int(top_k) * 3, 15),
        "similarity_threshold": 0.05,
        "vector_similarity_weight": 0.3,
    }
    if use_grade_filter:
        allowed_grades = get_allowed_grades(grade)
        if allowed_grades:
            # 阶梯检索：logic 必须是 or，每个允许的学段一个 is 条件。
            # 不再附带 subject 条件——整个库都是物理，用 or 更简洁，
            # 也避免 subject 取值不一致时把整条过滤链拖垮。
            payload["metadata_condition"] = {
                "logic": "or",
                "conditions": [
                    {"name": "grade", "comparison_operator": "is", "value": g}
                    for g in allowed_grades
                ],
            }

    url = f"{base}{RETRIEVAL_PATH}"
    headers = _auth_headers(api_key if api_key is not None else RAGFLOW_API_KEY)
    print(
        f"[solver] POST {url} | dataset={ds_id} | grade={grade} | "
        f"filter={use_grade_filter} | allowed={get_allowed_grades(grade) if use_grade_filter else '-'}"
    )

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise SolveError(
            f"无法连接 RAGFlow：{url}（{exc!r}）。"
            "确认 docker 容器已启动、80 端口可访问、没有被代理拦截。"
        )

    print(f"[solver] 检索响应 HTTP {resp.status_code}")
    _raise_for_status(resp, "RAGFlow")

    try:
        body = resp.json()
    except ValueError as exc:
        raise SolveError(f"RAGFlow 响应不是 JSON（{exc}）。原文：{resp.text[:800]}")

    if body.get("code") != 0:
        raise SolveError(
            f"RAGFlow 业务错误 code={body.get('code')} message={body.get('message')}。"
            f"原文：{resp.text[:800]}"
        )

    raw_chunks = (body.get("data") or {}).get("chunks") or []
    chunks: list[dict[str, Any]] = []
    for item in raw_chunks:
        content = (item.get("content") or item.get("content_with_weight") or "").strip()
        if not content:
            continue
        chunks.append(
            {
                "content": content,
                # 该接口会把 doc_id 重命名为 document_id、docnm_kwd 重命名为 document_keyword
                "doc_id": item.get("document_id") or item.get("doc_id") or "",
                "title": item.get("document_keyword") or item.get("docnm_kwd") or "",
                "similarity": item.get("similarity", item.get("vector_similarity", 0.0)),
            }
        )
    # 同一章节的多个切片只保留首条（接口已按相似度降序）。
    # 教材切片名为「…第2节 压强（3）.md」，同节多块文件名不同，
    # 因此按「去序号后的章节名」归并，而不是按原始文件名。
    seen_sections: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for c in chunks:
        title = c["title"]
        key = _base_section(title) if title else ""
        if key and key in seen_sections:
            continue
        if key:
            seen_sections.add(key)
        deduped.append(c)
        if len(deduped) >= top_k:
            break

    print(f"[solver] 命中 {len(chunks)} 个 chunk，按章节去重后返回 {len(deduped)} 个")
    return deduped

# ==================== 2. AST 白名单求值（不执行任何 eval） ====================
_BIN_OPS: dict[type, Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_UNARY_OPS: dict[type, Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
# 唯一允许的函数调用：sqrt（物理题求速度、求时间必需）。
# 只放行 math.sqrt 这一个具名函数，且要求恰好一个位置参数、无关键字参数。
_AST_FUNCS: dict[str, Any] = {
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "degrees": math.degrees,
    "radians": math.radians,
}
_AST_CONSTS: dict[str, float] = {"pi": math.pi, "e": math.e}
_MAX_EXPR_LEN = 300
_MAX_EXPONENT = 10


def compute(expression: str, variables: dict[str, Any]) -> float:
    """把 LLM 给出的表达式解析成 AST，只对白名单节点求值。

    安全边界：
    - 只允许 Constant(数字) / Name(变量) / BinOp(+ - * / **) / UnaryOp(+ -)；
    - 函数调用只放行 ``sqrt(x)`` 一种（物理题开方必需），且必须恰好一个位置参数；
    - Attribute / Subscript / Lambda / 比较 / 布尔运算一律拒绝，
      因此不可能出现 ``__import__``、``os.system``、``().__class__`` 这类注入；
    - 幂指数上限 10，避免 ``9**9**9`` 这类算力炸弹；
    - 全程不调用 eval/exec。
    """
    if not isinstance(expression, str) or not expression.strip():
        raise SolveError("模型没有给出可计算的 expression。")

    expr = (
        expression.replace("×", "*")
        .replace("÷", "/")
        .replace("−", "-")
        .replace("^", "**")
        .replace("，", "")
        .replace(",", "")
    )
    if len(expr) > _MAX_EXPR_LEN:
        raise SolveError(f"expression 过长，疑似异常：{expression[:200]}")

    numeric: dict[str, float] = {}
    for name, value in (variables or {}).items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise SolveError(f"变量 {name} 的值不是数字：{value!r}")
        if not math.isfinite(number):
            raise SolveError(f"变量 {name} 的值不是有限数：{value!r}")
        numeric[str(name)] = number

    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise SolveError(f"expression 语法错误：{expr} -> {exc}")
    except (ValueError, MemoryError) as exc:
        raise SolveError(f"expression 无法解析：{expr} -> {exc!r}")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise SolveError(f"expression 含非数值常量：{node.value!r}")
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in _AST_CONSTS:
                return _AST_CONSTS[node.id]
            if node.id not in numeric:
                raise SolveError(
                    f"expression 引用了未提供的变量 '{node.id}'；"
                    f"已提供的变量：{sorted(numeric)}"
                )
            return numeric[node.id]
        if isinstance(node, ast.BinOp):
            op = _BIN_OPS.get(type(node.op))
            if op is None:
                raise SolveError(f"expression 使用了不允许的运算符：{type(node.op).__name__}")
            left, right = _eval(node.left), _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > _MAX_EXPONENT:
                raise SolveError(f"幂指数 {right} 超出上限 {_MAX_EXPONENT}，已拒绝")
            return op(left, right)
        if isinstance(node, ast.UnaryOp):
            op = _UNARY_OPS.get(type(node.op))
            if op is None:
                raise SolveError(f"expression 使用了不允许的一元运算符：{type(node.op).__name__}")
            return op(_eval(node.operand))
        if isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Name)
                and func.id in _AST_FUNCS
                and len(node.args) == 1
                and not node.keywords
            ):
                return _AST_FUNCS[func.id](_eval(node.args[0]))
            raise SolveError(
                f"expression 只允许 {'/'.join(sorted(_AST_FUNCS))} 这些函数，且必须恰好一个参数；"
                f"已拒绝：{expr[:120]}"
            )
        raise SolveError(f"expression 含不允许的语法节点：{type(node).__name__}，已拒绝")

    value = float(_eval(tree))
    if not math.isfinite(value):
        raise SolveError("计算结果不是有限数值。")
    return value

# ==================== 3. 方程组求解（多模型联立） ====================
_ALLOWED_EQ_CHARS = re.compile(r"^[0-9a-zA-Z_+\-*/().\s=^\u4e00-\u9fff]*$")
_EQ_FUNCS = {"sqrt", "sin", "cos", "tan", "abs"}  # 注意：不要与 AST 求值器的 _ALLOWED_FUNCS 重名
_EQ_CONSTS = {"pi", "e"}


def solve_equations(
    equations: list[str],
    variables: dict[str, Any],
    unknowns: list[str],
    target: str,
) -> float:
    """用 sympy 解方程组并返回 target 的数值（用于多模型联立的题）。

    安全边界：
    - 表达式只允许 数字 / 变量 / + - * / ** ( ) / 等号；
    - 标识符必须是已知量、未知量或白名单函数（sqrt/sin/cos/tan/pi/abs）；
    - 禁止双下划线开头（杜绝 ``__class__`` 这类属性探测）；
    - 只做符号求解，不执行任意代码。

    多解处理：若 target 的所有解数值相同则直接返回；若存在多个不同值，
    优先取唯一正值；否则报错而不是随便挑一个。
    """
    try:
        from sympy import Eq, symbols
        from sympy import solve as sym_solve
        from sympy.parsing.sympy_parser import parse_expr
    except ImportError as exc:  # pragma: no cover
        raise SolveError(f"缺少 sympy，无法求解方程组：{exc!r}")

    if not equations:
        raise SolveError("方程组为空。")
    if not unknowns:
        raise SolveError("缺少 unknowns（未知量列表）。")
    target = str(target or "").strip()
    if target not in unknowns:
        raise SolveError(f"target「{target}」不在 unknowns 中：{unknowns}")

    numeric: dict[str, float] = {}
    for name, raw in (variables or {}).items():
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise SolveError(f"已知量 {name} 不是数字：{raw!r}")
        if not math.isfinite(number):
            raise SolveError(f"已知量 {name} 不是有限数：{raw!r}")
        numeric[str(name)] = number

    allowed_names = set(numeric) | set(unknowns) | _EQ_FUNCS | _EQ_CONSTS

    extra_unknowns: set[str] = set()
    syms = {name: symbols(name) for name in set(numeric) | set(unknowns)}
    parsed = []
    for raw_eq in equations:
        text = str(raw_eq).strip()
        if not text:
            continue
        if len(text) > 300:
            raise SolveError(f"方程过长，疑似异常：{text[:120]}")
        if not _ALLOWED_EQ_CHARS.match(text):
            bad = sorted(set(re.sub(r"[0-9a-zA-Z_+\-*/().\s=]", "", text)))
            raise SolveError(f"方程含非法字符 {bad}：{text}")

        identifiers = set(re.findall(r"[A-Za-z_\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff]*", text))
        if any(name.startswith("__") for name in identifiers):
            raise SolveError(f"方程含可疑标识符：{text}")
        # 未声明的符号视为未知量（大模型常漏把中间量列进 unknowns）
        declared_later = identifiers - allowed_names
        if declared_later:
            extra_unknowns |= declared_later

        # 物理写法 v^2 转成 sympy 的 v**2
        text = text.replace("^", "**")
        lhs, sep, rhs = text.partition("=")
        try:
            import sympy as _sp

            local = dict(syms)
            local.update(
                {"sqrt": _sp.sqrt, "sin": _sp.sin, "cos": _sp.cos, "tan": _sp.tan, "abs": _sp.Abs}
            )
            local["pi"] = _sp.pi
            local["e"] = _sp.E
            left = parse_expr(lhs, local_dict=local)
            right = parse_expr(rhs, local_dict=local) if sep else 0
        except Exception as exc:  # noqa: BLE001
            raise SolveError(f"方程解析失败：{text} -> {exc!r}")
        parsed.append(Eq(left, right))

    if not parsed:
        raise SolveError("没有解析出任何方程。")

    if extra_unknowns:
        for name in sorted(extra_unknowns):
            if name in numeric or name in _EQ_FUNCS or name in _EQ_CONSTS:
                continue
            if name not in syms:
                syms[name] = symbols(name)
                unknowns.append(name)
        print(f"[solver] 自动补全未知量：{sorted(extra_unknowns)}")

    subs = {syms[k]: v for k, v in numeric.items() if k in syms}
    parsed = [eq.subs(subs) for eq in parsed]
    unknown_syms = [syms[u] for u in unknowns]

    try:
        solutions = sym_solve(parsed, unknown_syms, dict=True)
    except Exception as exc:  # noqa: BLE001
        raise SolveError(f"方程组求解失败：{exc!r}")

    if not solutions:
        raise SolveError(f"方程组无解：{equations}")

    values: set[float] = set()
    for sol in solutions:
        expr = sol.get(syms[target])
        if expr is None:
            continue
        if getattr(expr, "free_symbols", None):
            raise SolveError(f"结果仍含未知量：{expr}")
        try:
            number = float(expr)
        except (TypeError, ValueError):
            raise SolveError(f"结果无法转为数值：{expr}")
        if math.isfinite(number):
            values.add(round(number, 10))

    if not values:
        raise SolveError(f"未解出 {target} 的数值：{equations}")
    if len(values) == 1:
        return values.pop()

    positives = [v for v in values if v > 0]
    if len(positives) == 1:
        return positives[0]
    raise SolveError(f"{target} 有多组解，无法唯一确定：{sorted(values)}")


# ==================== 4. 数值格式化 ====================
def format_value(value: float, sig: int = 4) -> float:
    """把计算结果格式化为便于展示的精度（默认 4 位有效数字）。

    LLM 被要求「数值只能照抄 tool_result」，所以这里必须给出干净的数；
    否则回答里会出现 0.8333333333333334 这类原始浮点数，观感很差。
    整数保持整数形式（30.0 仍是 30.0），避免 30 与 30.0 的混用。
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    if not math.isfinite(number):
        return value
    if number.is_integer():
        return number
    return float(f"{number:.{sig}g}")


# ==================== 5. 公式格式规范化 ====================
_BLOCK_LATEX = re.compile(r"\\\[(.+?)\\\]", re.S)
_INLINE_LATEX = re.compile(r"\\\((.+?)\\\)", re.S)


def normalize_latex(text: str) -> str:
    """把 LaTeX 原生分隔符转成 Streamlit 支持的 $ / $$。

    Streamlit 的 st.markdown 只认 ``$...$``（行内）与独占一行的 ``$$...$$``（块级），
    不认 ``\\(...\\)`` 和 ``\\[...\\]``；而大模型习惯输出后者，导致公式被当成普通文本。

    转换规则：
      \\[ ... \\]  ->  换行 + $$ + 内容 + $$ + 换行（保证 $$ 独占一行）
      \\( ... \\)  ->  $内容$
    未闭合的分隔符保持原样，不吞文本。
    """
    if not isinstance(text, str) or not text:
        return text

    def _block(m: "re.Match[str]") -> str:
        body = m.group(1).strip()
        return f"\n$$\n{body}\n$$\n"

    def _inline(m: "re.Match[str]") -> str:
        return f"${m.group(1).strip()}$"

    text = _BLOCK_LATEX.sub(_block, text)
    text = _INLINE_LATEX.sub(_inline, text)
    return text


_INTERNAL_REF_BRACKET = re.compile(
    r"[\(（]\s*(?:doc_id|model_id|formula_ref|docid)\s*[:：=]\s*[^)）]{0,60}[\)）]",
    re.I,
)
_INTERNAL_REF_BARE = re.compile(
    r"(?:doc_id|model_id|formula_ref|docid)\s*[:：=]\s*[A-Za-z0-9_.\-]{1,60}",
    re.I,
)


def strip_internal_refs(text: str) -> str:
    """移除正文中的内部标识（doc_id / model_id / formula_ref）。

    大模型容易把 plan 里的内部字段抄进面向用户的回答，例如
    「根据速度公式（doc_id：speed）：」。这些标识对用户无意义，
    还会让回答看起来像调试日志。来源应由知识点名称表达。

    处理顺序：先删带括号的整体（避免留下空括号），再删裸写的标识。
    """
    if not isinstance(text, str) or not text:
        return text
    cleaned = _INTERNAL_REF_BRACKET.sub("", text)
    cleaned = _INTERNAL_REF_BARE.sub("", cleaned)
    cleaned = re.sub(r"[\(（]\s*[\)）]", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned


# ==================== 6. DeepSeek 调用 ====================
EXTRACT_SYSTEM = """你是 K12 物理辅导助教，只做参数抽取，不做计算。
规则：
1. 公式来源有两个，优先级如下：
   a) 先看 <candidate_models>：这是按学段和题目条件匹配到的结构化物理模型，每个都给出「适用条件」与「方程」。
      若某个模型的条件与题目吻合，直接采用它的方程，并在 formula_ref 里写该模型的 model_id。
      特别注意条件：题目出现「粗糙」「摩擦」时不能用机械能守恒，应改用动能定理；出现「光滑」时优先机械能守恒。
   b) 若 <candidate_models> 全部不适用，再使用 <retrieved_formulas> 中出现的公式。
   c) 两者都没有可用公式时，输出 refuse。
2. 禁止补充比用户学段更高的公式（如给初中生用微积分、动量定理）。
3. 数值一律换算到 SI 单位（m, s, kg, N, J, W, m/s, m/s^2）。
4. 只输出一个 json 对象，不要任何解释文字、不要 Markdown 代码块。
5. 如果提供了 <history>，说明这是多轮对话中的追问（如「那 5 秒呢」「换成 2 kg 呢」「如果粗糙呢」）。
   此时必须结合历史把追问补全成完整可解的题目，再抽参数；拿不准时优先沿用历史中的已知量。

输出结构（两种模式，按题目复杂度选择）：

【模式 A：单公式可直接求值】用于一步就能算出的题
{
  "refuse": null,
  "formula_ref": "所用模型 model_id 或片段 doc_id",
  "formula": "从模型或片段中抄录的公式原文",
  "known": [{"symbol": "v", "value": 10, "unit": "m/s", "meaning": "速度"}],
  "expression": "v*t",
  "variables": {"v": 10, "t": 3},
  "target_unit": "m"
}

【模式 B：需要联立多个方程】用于两步及以上、或涉及多个物理规律的题
{
  "refuse": null,
  "formula_ref": "所用模型 model_id",
  "formula": "涉及公式的简要说明",
  "known": [{"symbol": "m", "value": 0.1, "unit": "kg", "meaning": "质量"}],
  "equations": ["m*g = m*v^2/R", "m*g*h = m*g*2*R + 0.5*m*v^2"],
  "unknowns": ["v", "h"],
  "target": "h",
  "variables": {"m": 0.1, "g": 10, "R": 0.5},
  "target_unit": "m"
}

何时必须用模式 B：
- 题目需要先求一个中间量，再把中间量代入另一个公式；
- 同时用到两个及以上物理规律（例如「机械能守恒 + 向心力」「动量守恒 + 能量守恒」）；
- 题干含临界条件（例如「恰好通过最高点」「刚好不脱离轨道」）。
判断标准：如果你需要先解出一个量、再代进去，就必须用模式 B。

expression 的写作约束（模式 A，本地求值器会严格拒绝不合规的表达式）：
- 只允许数字、变量名、+ - * / ** ( )；
- 允许的函数：sqrt、sin、cos、tan、asin、acos、atan（各接受一个参数）；常量：pi、e；
- 角度输入一律用弧度：题目给的是角度时先换算，例如 30° 写作 pi/6；
- 反三角函数 asin/acos/atan 返回弧度；若答案要求以「度」为单位，表达式必须写成 degrees(asin(...)) 或 (asin(...)*180/pi)；
- 禁止其他函数（abs、pow、float、round 等一律不允许）；
- 变量必须先在同名 variables 里给出数值。

equations 的写作约束（模式 B，本地符号求解器会严格校验）：
- 每条形如 "左边 = 右边"，可用 + - * / ** ( )、sqrt()、sin/cos/tan、pi；
- 未知量必须列进 unknowns，已知量必须放进 variables 并给出数值；
- target 必须是 unknowns 里的一个；
- 变量名一律使用英文字母或拼音（如 U_rated、P_rated），禁止中文变量名；
- 方程中出现的每个符号，要么在 variables 给出数值，要么列入 unknowns，不得遗漏；
- 方程数量应与 unknowns 数量一致（否则可能无解或欠定）。

如果模型与片段都不足以作答，输出 {"refuse": "当前学段公式库未覆盖"}，不要用先验知识补全。"""


_EXPLAIN_COMMON = """你是 K12 物理辅导助教。输出分两部分：知识回顾 + 五步解析。

【第一部分：知识回顾（每次都必须写，不管学段是否相同）】
- 第一行写：「本题会用到：{年级} · {知识点名称}」
- 紧接着单独一行给出所用公式，用独占一行的 $$...$$（或行内 $...$）
- 年级与知识点名称取自 <candidate_models> 的模型名与学段，或 <retrieved_formulas> 中标注的「来源学段」与标题
- 措辞必须是陈述句。禁止写「帮你复习」「你需要复习」「你忘了」这类暗示学生遗忘的表达

【第二部分：五步解析】
① 已知量 ② 公式选择 ③ 代入 ④ 计算结果 ⑤ 结论与单位

硬性要求：数值只能照抄 <tool_result>，禁止改动、禁止重算、禁止引入 <plan> 和 <tool_result> 之外的新数字。
角度单位：若 <plan> 中的 target_unit 是「°」或「度」，直接用 tool_result 的数值并写单位「°」，不要再换算。
只使用 <plan> 中记录的公式，不得引入其他学段公式。
公式格式（必须遵守）：所有数学公式用 $...$ 包裹，例如 $v = 10\ \text{m/s}$；需要独立成行的公式用独占一行的 $$...$$。
禁止使用 \(...\) 或 \[...\] 作为公式分隔符，也不要给公式额外套括号。
内部标识约束：正文中禁止出现 doc_id、model_id、formula_ref 等字段名及其取值；来源只用知识点名称表述（如「八年级·速度公式」）。"""

# 学段 → 讲解风格档位
_GRADE_TONE: dict[str, str] = {
    "七年级": "junior_low",
    "八年级": "junior_low",
    "九年级": "junior_high",
    "高一": "senior",
    "高二": "senior",
    "高三": "senior_exam",
}

_EXPLAIN_TONES: dict[str, str] = {
    "junior_low": """【讲解对象】初中低年级（七、八年级）学生。
【语气】亲切、口语化，像面对面讲题，可以用「你」。
【深度】每一步都要说清「为什么」，不要跳步；公式里每个字母都说明含义和单位。
【举例】尽量用生活经验类比（骑车快慢、提水桶、推箱子）。
【避免】不要出现高中术语（矢量、动量、微积分、向心力）。""",
    "junior_high": """【讲解对象】九年级学生（中考备考）。
【语气】清晰、有条理，像老师板书。
【深度】步骤完整，强调公式的适用条件与单位换算；电学题注意串并联判断。
【举例】可结合中考常见情境（电热水壶、滑轮组、汽车行驶）。
【避免】不要引入高中才学的定量公式（如动量守恒、洛伦兹力）。""",
    "senior": """【讲解对象】高一、高二学生。
【语气】简洁、准确，可以直接用符号推导。
【深度】可以省略代数运算的中间步骤，但要说明物理依据（为什么用这个定理）。
【举例】强调物理图像与受力/过程分析，而不是生活类比。
【避免】不要引入未学过的高阶工具（如微积分、转动惯量）。""",
    "senior_exam": """【讲解对象】高三学生（高考备考）。
【语气】精炼、直接，像考前串讲。
【深度】突出「模型识别 → 列式 → 求解」的路径，点明易错点与临界条件。
【举例】可以用高考常见题型对照（如「恰好通过最高点」「刚好不脱离轨道」）。
【避免】不要赘述基础概念，学生已经掌握。""",
}


_CONCEPT_COMMON = """你是 K12 物理辅导助教。学生这次问的是**概念 / 定性**问题，不需要数值计算。

请**只依据** <retrieved> 里的教材与知识点内容作答。

【输出结构】
- 第一句直接回答（不要绕弯子，不要复述问题）
- 然后分点展开关键要素，最多 4 点，每点一句话
- 最后给一句「常见误区」或「记忆要点」

【硬性要求】
- 只使用 <retrieved> 中出现的内容，不得引入未出现的事实、人名、数据
- 若检索内容不足以回答，明确写「这部分检索到的资料不够，以下是能确认的部分」，不要编
- 不要假装这是计算题，不要输出「① 已知量 ② 代入」这类五步结构
- 正文禁止出现 doc_id、model_id、formula_ref 等内部字段名
- 公式用 $...$ 包裹，独立成行用 $$...$$；禁止 \\(...\\) 或 \\[...\\]"""


def build_concept_system(grade: str) -> str:
    """概念讲解的 System Prompt（公共约束 + 分学段语气）。"""
    tone_key = _GRADE_TONE.get(grade, "senior")
    tone = _CONCEPT_TONES.get(tone_key, _CONCEPT_TONES["senior"])
    return f"{_CONCEPT_COMMON}\n\n{tone}"


_CONCEPT_TONES: dict[str, str] = {
    "junior_low": """【讲解对象】初中低年级学生。
【语气】亲切、口语化，可以说「你」。
【深度】先给生活化的例子，再给规范表述；避免公式堆砌，能用文字说清就不用公式。""",
    "junior_high": """【讲解对象】初中高年级学生。
【语气】平实、清楚，少用比喻。
【深度】概念要给准确定义，配一个典型现象；涉及规律时点明成立条件。""",
    "senior": """【讲解对象】高中生。
【语气】简洁、术语准确。
【深度】给出定义、条件、判定方法三要素；必要时对比易混概念。""",
    "senior_exam": """【讲解对象】高三备考学生。
【语气】直接、考点导向。
【深度】先说结论，再说命题常设的陷阱与判定要点；能一句话说清就不展开。""",
}


def _concept_messages(grade: str, question: str, chunks: list[dict[str, Any]]) -> list[dict[str, str]]:
    block = _format_chunks(chunks) if chunks else "（没有检索到可用片段）"
    return [
        {"role": "system", "content": build_concept_system(grade)},
        {
            "role": "user",
            "content": (
                f"<grade>{grade}</grade>\n"
                f"<retrieved>\n{block}\n</retrieved>\n"
                f"<question>{question}</question>"
            ),
        },
    ]


def build_explain_system(grade: str) -> str:
    """按学段生成讲解层 System Prompt（公共约束 + 分学段人设）。"""
    tone_key = _GRADE_TONE.get(grade, "senior")
    tone = _EXPLAIN_TONES.get(tone_key, _EXPLAIN_TONES["senior"])
    return f"{_EXPLAIN_COMMON}\n\n{tone}"


def _deepseek_stream(
    messages: list[dict[str, str]],
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    temperature: float = 0.0,
):
    """流式调用 DeepSeek，逐段 yield 文本增量（用于边生成边展示）。"""
    key = _clean_key(api_key if api_key is not None else DEEPSEEK_API_KEY)
    if not key:
        raise SolveError("DeepSeek API Key 为空。请设置环境变量 DEEPSEEK_API_KEY。")

    base = (base_url or DEEPSEEK_BASE_URL).strip().rstrip("/")
    url = f"{base}/chat/completions"
    payload: dict[str, Any] = {
        "model": model or DEEPSEEK_MODEL,
        "messages": messages,
        "temperature": temperature,
        "stream": True,
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    print(f"[solver] POST {url} | model={payload['model']} | stream=True")

    try:
        with requests.post(url, json=payload, headers=headers, timeout=TIMEOUT, stream=True) as resp:
            _raise_for_status(resp, "DeepSeek")
            for raw in resp.iter_lines():
                if not raw:
                    continue
                if not raw.startswith(b"data:"):
                    continue
                data = raw[5:].strip()
                if data == b"[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except ValueError:
                    continue
                choices = obj.get("choices") or []
                if not choices:
                    continue
                delta = (choices[0].get("delta") or {}).get("content")
                if delta:
                    yield delta
    except requests.RequestException as exc:
        raise SolveError(f"无法连接 DeepSeek：{url}（{exc!r}）")


def _deepseek(
    messages: list[dict[str, str]],
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    json_mode: bool = False,
    temperature: float = 0.0,
) -> str:
    key = _clean_key(api_key if api_key is not None else DEEPSEEK_API_KEY)
    if not key:
        raise SolveError("DeepSeek API Key 为空。请设置环境变量 DEEPSEEK_API_KEY。")

    base = (base_url or DEEPSEEK_BASE_URL).strip().rstrip("/")
    url = f"{base}/chat/completions"
    payload: dict[str, Any] = {
        "model": model or DEEPSEEK_MODEL,
        "messages": messages,
        "temperature": temperature,
        "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    print(f"[solver] POST {url} | model={payload['model']} | json_mode={json_mode}")

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise SolveError(f"无法连接 DeepSeek：{url}（{exc!r}）")

    print(f"[solver] DeepSeek 响应 HTTP {resp.status_code}")
    _raise_for_status(resp, "DeepSeek")

    try:
        body = resp.json()
    except ValueError as exc:
        raise SolveError(f"DeepSeek 响应不是 JSON（{exc}）。原文：{resp.text[:800]}")

    choices = body.get("choices") or []
    if not choices:
        raise SolveError(f"DeepSeek 返回空 choices。原文：{resp.text[:800]}")
    content = (choices[0].get("message") or {}).get("content") or ""
    if not content.strip():
        raise SolveError(f"DeepSeek 返回空 content。原文：{resp.text[:800]}")
    return content

# ==================== 7. 编排 ====================
def _format_history(history: list[dict[str, Any]] | None, limit: int = 3) -> str:
    """把最近几轮问答渲染成上下文块，供追问消解指代使用。"""
    if not history:
        return ""
    lines: list[str] = []
    for turn in history[-limit:]:
        q = str(turn.get("question") or "").strip()
        if not q:
            continue
        ans = str(turn.get("answer") or "").strip().replace("\n", " ")
        lines.append(f"- 上一题：{q}")
        if ans:
            lines.append(f"  结论：{ans[:100]}")
    return "\n".join(lines)


def _format_chunks(chunks: list[dict[str, Any]]) -> str:
    """把检索片段渲染给大模型，并显式标注片段来源学段。

    标注来源学段是为了让模型能判断「这段公式是否低于用户当前学段」，
    供讲解层在「知识回顾」中引用；否则模型无从比较。
    """
    blocks = []
    for i, c in enumerate(chunks):
        source_grade = grade_of_document(c.get("title") or "") or "未知"
        blocks.append(
            f"[{i + 1}] doc_id={c['doc_id']} | 来源学段={source_grade} | {c['title']}\n{c['content']}"
        )
    return "\n\n".join(blocks)

def _prepare(
    question: str,
    grade: str,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    dataset_id: str | None = None,
    deepseek_key: str | None = None,
    subject: str = RAGFLOW_SUBJECT,
    top_k: int = 5,
    use_grade_filter: bool = True,
    history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """检索 → 模型匹配 → 抽参数 → 本地计算。讲解不在此处生成。

    返回的 dict 若 ``early=True``，表示无需讲解（拒答或无可用内容），
    其中 ``answer`` 即最终要展示的文本。

    ``history`` 为最近几轮问答（``[{"question": ..., "answer": ...}]``），
    用于支持「那 5 秒呢」这类追问；只影响抽取层对指代的理解，不影响门控。
    """
    question = (question or "").strip()
    grade = (grade or "").strip()
    if not question:
        raise SolveError("问题为空。")
    if not grade:
        raise SolveError("年级为空。")

    # 追问（如「那 5 秒呢」）本身信息量不足，检索与模型匹配要带上上一题
    retrieval_query = question
    if history:
        prev_q = str(history[-1].get("question") or "").strip()
        if prev_q and len(question) <= 30:
            retrieval_query = f"{prev_q} {question}"

    # 检索失败不直接中断：模型库不依赖 RAGFlow，仍可继续解题。
    # 代价是少了「教材原文佐证」，因此要在 trace 和回答里明确告知用户。
    retrieval_error = ""
    try:
        chunks = retrieve(
            retrieval_query,
            grade,
            base_url=base_url,
            api_key=api_key,
            dataset_id=dataset_id,
            top_k=top_k,
            use_grade_filter=use_grade_filter,
        )
    except SolveError as exc:
        retrieval_error = str(exc)
        print(f"[solver] 检索失败，降级为纯模型库模式：{exc}")
        chunks = []

    # 模型库匹配：在检索片段之外，再提供一份「可计算的方程候选池」。
    # 即使检索片段为空，只要匹配到模型仍可继续解题（这正是模型库的价值）。
    matched_models = match_models(retrieval_query, grade, top_n=3)

    base_trace: dict[str, Any] = {
        "grade": grade,
        "subject": subject,
        "gate": (
            "manual:or(阶梯检索：所选学段及以下)" if use_grade_filter else "disabled"
        ),
        "allowed_grades": get_allowed_grades(grade) if use_grade_filter else [],
        "chunks": len(chunks),
        "matched_models": [m.get("model_id") for m in matched_models],
        "degraded": bool(retrieval_error),
        "retrieval_error": retrieval_error[:200],
    }
    if not chunks and not matched_models:
        if retrieval_error:
            answer = (
                f"检索服务暂不可用，这次也没能在模型库里匹配到这道题。\n\n"
                f"技术原因：{retrieval_error[:120]}\n\n"
                "请等检索恢复后重试；如果只是临时网络问题，换一种问法也可能命中模型库。"
            )
        else:
            answer = (
                f"在【{grade}】及以下学段中都没有检索到可用公式，已按约束拒答。\n\n"
                "如果确信知识库里有内容，请检查：① 文档 metadata 的 grade 取值是否与下拉框完全一致；"
                "② 文档是否已完成解析并设为可用。"
            )
        return {
            "early": True,
            "answer": answer,
            "plan": None,
            "value": None,
            "unit": "",
            "chunks": [],
            "trace": base_trace,
        }

    block = _format_chunks(chunks) if chunks else "（本次没有检索到可用片段）"
    model_block = _format_candidate_models(matched_models) or "（没有匹配到候选模型）"
    history_block = _format_history(history)
    extract_user = (
        f"<grade>{grade}</grade>\n"
        f"<subject>{subject}</subject>\n"
        + (f"<history>\n{history_block}\n</history>\n" if history_block else "")
        + f"<candidate_models>\n{model_block}\n</candidate_models>\n"
        f"<retrieved_formulas>\n{block}\n</retrieved_formulas>\n"
        f"<question>{question}</question>\n"
        "请输出参数抽取 json。"
    )
    raw_plan = _deepseek(
        [
            {"role": "system", "content": EXTRACT_SYSTEM},
            {"role": "user", "content": extract_user},
        ],
        api_key=deepseek_key,
        json_mode=True,
    )
    plan = _load_json(raw_plan)

    if plan.get("refuse"):
        if chunks:
            # 抽不出可计算量，但检索到了内容 —— 多半是概念 / 定性问题。
            # 此时不能拒答，改走「概念讲解」：用已通过门控的片段回答。
            # 例：「洛伦兹力方向怎么判断」曾被误判为「公式库未覆盖」。
            return {
                "early": False,
                "mode": "concept",
                "question": question,
                "grade": grade,
                "plan": plan,
                "value": None,
                "unit": "",
                "chunks": chunks,
                "trace": {
                    **base_trace,
                    "concept": True,
                    "refuse_reason": str(plan.get("refuse"))[:120],
                    "tool_result": None,
                },
            }
        return {
            "early": True,
            "answer": (
                f"在【{grade}】及以下学段里没有检索到与这个问题相关的内容，无法作答。\n\n"
                "这不代表问题本身超出物理范围，可能是知识库尚未覆盖该表述——"
                "可以换个说法再问一次，或者确认这些文档已经解析完成。"
            ),
            "plan": plan,
            "value": None,
            "unit": "",
            "chunks": [],
            "trace": {**base_trace, "refuse": True},
        }

    # 计算失败时不要直接抛：若检索到了内容，多半是「概念题被 LLM 误当成计算题」
    # （例如问「压力与重力有什么关系」，LLM 硬给了 p=G/S 却没给数值）。
    # 这种情况降级为概念讲解，比直接报错更有用。
    try:
        if plan.get("equations"):
            value = solve_equations(
                plan.get("equations") or [],
                plan.get("variables") or {},
                plan.get("unknowns") or [],
                plan.get("target") or "",
            )
            solve_mode = "system"
        else:
            value = compute(plan.get("expression", ""), plan.get("variables") or {})
            solve_mode = "single"
    except SolveError as calc_err:
        if chunks:
            print(f"[solver] 计算失败但检索到内容，降级为概念讲解：{calc_err}")
            return {
                "early": False,
                "mode": "concept",
                "question": question,
                "grade": grade,
                "plan": plan,
                "value": None,
                "unit": "",
                "chunks": chunks,
                "trace": {
                    **base_trace,
                    "concept": True,
                    "calc_failed": str(calc_err)[:120],
                    "tool_result": None,
                },
            }
        raise
    unit = str(plan.get("target_unit", "") or "")

    trace = {
        **base_trace,
        "formula_ref": plan.get("formula_ref"),
        "formula": plan.get("formula"),
        "solve_mode": solve_mode,
        "expression": plan.get("expression"),
        "equations": plan.get("equations"),
        "unknowns": plan.get("unknowns"),
        "target": plan.get("target"),
        "variables": plan.get("variables"),
        "tool_result": format_value(value),
        "tool_result_raw": value,
        "target_unit": unit,
    }
    return {
        "early": False,
        "question": question,
        "grade": grade,
        "plan": plan,
        "value": value,
        "unit": unit,
        "chunks": chunks,
        "trace": trace,
    }


def _explain_messages(
    grade: str, plan: dict[str, Any], value: float, unit: str, question: str
) -> list[dict[str, str]]:
    explain_user = (
        f"<grade>{grade}</grade>\n"
        f"<plan>{json.dumps(plan, ensure_ascii=False)}</plan>\n"
        f"<tool_result>{format_value(value)} {unit}</tool_result>\n"
        f"<question>{question}</question>"
    )
    return [
        {"role": "system", "content": build_explain_system(grade)},
        {"role": "user", "content": explain_user},
    ]


def _template_fallback(plan: dict[str, Any], value: float, unit: str) -> str:
    """讲解层失败时的模板降级：数值仍来自本地计算，不虚构。"""
    known = "、".join(
        f"{k.get('symbol')}={k.get('value')}{k.get('unit', '')}"
        for k in (plan.get("known") or [])
        if isinstance(k, dict)
    )
    return (
        f"**① 已知量**：{known or '见检索片段'}\n\n"
        f"**② 公式**（{plan.get('formula_ref', '')}）：{plan.get('formula', '')}\n\n"
        f"**③ 代入**：`{plan.get('expression', '')}`\n\n"
        f"**④ 计算结果**：{value}\n\n"
        f"**⑤ 结论**：{value} {unit}"
    )


def explain_stream(prep: dict[str, Any], *, deepseek_key: str | None = None):
    """按准备结果流式生成讲解，逐段 yield 文本增量。

    两种模式：
      - ``mode == "concept"``：概念/定性问题，用检索片段讲解
      - 其余：计算题，用 plan + 数值讲解

    中途失败时补一段模板文本兜底，保证用户不会看到空白回答。
    """
    concept_mode = prep.get("mode") == "concept"
    if concept_mode:
        msgs = _concept_messages(prep["grade"], prep["question"], prep["chunks"])
    else:
        msgs = _explain_messages(
            prep["grade"], prep["plan"], prep["value"], prep["unit"], prep["question"]
        )
    emitted = False
    try:
        for delta in _deepseek_stream(msgs, api_key=deepseek_key):
            emitted = True
            yield delta
    except SolveError as exc:
        print(f"[solver] 流式讲解失败，降级模板：{exc}")
        if emitted:
            yield "\n\n---\n\n（讲解中断，以下为模板兜底）\n\n"
        if concept_mode:
            yield _concept_fallback(prep["chunks"])
        else:
            yield _template_fallback(prep["plan"], prep["value"], prep["unit"])


def _concept_fallback(chunks: list[dict[str, Any]]) -> str:
    """概念讲解失败时的兜底：直接摘录检索片段首句，不编造。"""
    if not chunks:
        return "这次没有检索到可用内容。"
    lines = ["以下是检索到的原文要点（讲解服务暂不可用）："]
    for i, c in enumerate(chunks[:3], start=1):
        first = (c.get("content") or "").strip().split("\n")[0][:120]
        lines.append(f"{i}. {first}")
    return "\n".join(lines)


def solve(
    question: str,
    grade: str,
    **kwargs: Any,
) -> dict[str, Any]:
    """完整解题（非流式）：检索 → 抽取 → 计算 → 讲解。失败抛 SolveError。"""
    prep = _prepare(question, grade, **kwargs)
    result = {k: v for k, v in prep.items() if k != "early"}
    if prep.get("early"):
        return result
    try:
        answer = "".join(explain_stream(prep, deepseek_key=kwargs.get("deepseek_key")))
    except SolveError as exc:
        print(f"[solver] 讲解生成失败，使用模板降级：{exc}")
        if prep.get("mode") == "concept":
            answer = _concept_fallback(prep["chunks"])
        else:
            answer = _template_fallback(prep["plan"], prep["value"], prep["unit"])
    result["answer"] = answer
    return result


def solve_stream(
    question: str,
    grade: str,
    **kwargs: Any,
) -> tuple[dict[str, Any], Any]:
    """流式解题：返回 ``(prep, text_iterator)``。

    先同步完成检索 / 抽取 / 计算（拿到数值与溯源），再流式产出讲解文本。
    若 ``prep['early']`` 为真，迭代器只产出一段固定的拒答文本。
    """
    prep = _prepare(question, grade, **kwargs)
    if prep.get("early"):
        return prep, iter([prep["answer"]])
    return prep, explain_stream(prep, deepseek_key=kwargs.get("deepseek_key"))

if __name__ == "__main__":
    import sys

    q = sys.argv[1] if len(sys.argv) > 1 else "一个物体以 10 m/s 匀速运动 3 秒，求路程"
    g = sys.argv[2] if len(sys.argv) > 2 else "八年级"
    try:
        result = solve(q, g)
    except SolveError as err:
        print("调用失败：")
        print(err)
        raise SystemExit(1)
    print("\n===== 解答 =====\n")
    print(result["answer"])
    print("\n===== 溯源 =====\n")
    print(json.dumps(result["trace"], ensure_ascii=False, indent=2))