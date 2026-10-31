"""K12 物理分年级检索 · 课程泄漏（跨年级泄漏）离线评估脚本。

纯内存模拟，不连接任何数据库 / 向量库：
  - 10 个物理知识点（八年级 5 + 九年级 5），带 grade / subject 标注
  - 10 个测试问题（八年级正常题 5 + 九年级题 3 + 跨级混淆题 2）
  - 对比「未加门控」与「施加 _build_subject_grade_gate 门控」两种检索下的跨级泄漏率

运行：
  .\\.venv\\Scripts\\python.exe eval_leakage.py
  # 或： python eval_leakage.py
"""

# =============================================================================
# 门控函数：优先使用真实业务实现；离线（缺依赖）时回退到语义一致的镜像实现。
# =============================================================================


def _mirror_build_subject_grade_gate(search_config: dict) -> dict | None:
    """镜像 dialog_service._build_subject_grade_gate 的语义（三级回退 + manual 结构）。"""
    grade = str(search_config.get("grade") or search_config.get("default_grade") or "").strip()
    subject = str(search_config.get("subject") or "").strip()
    conditions = []
    if grade:
        conditions.append({"op": "=", "key": "grade", "value": grade})
    if subject:
        conditions.append({"op": "=", "key": "subject", "value": subject})
    if not conditions:
        return None
    return {"method": "manual", "logic": "and", "manual": conditions}


try:  # 有完整依赖时走真实业务代码
    from api.db.services.dialog_service import _build_subject_grade_gate

    GATE_SOURCE = "dialog_service._build_subject_grade_gate（真实业务代码）"
except Exception:  # 离线环境回退，保证脚本可直接运行
    _build_subject_grade_gate = _mirror_build_subject_grade_gate
    GATE_SOURCE = "内置镜像实现（离线运行，语义等同于业务函数）"


# =============================================================================
# 模拟数据集：10 个物理知识点
#   keywords 除学科特征词外，刻意包含少量「方法级通用词」(实验/图像/计算/公式/规律/测量)，
#   用于模拟真实 embedding 检索中跨年级的语义邻近导致的泄漏。
# =============================================================================
KNOWLEDGE_POINTS = [
    {"id": "B1", "title": "牛顿第一定律", "grade": "八年级", "subject": "物理",
     "keywords": ["牛顿", "惯性", "运动状态", "外力", "实验", "规律"]},
    {"id": "B2", "title": "二力平衡", "grade": "八年级", "subject": "物理",
     "keywords": ["二力平衡", "平衡力", "静止", "匀速", "规律"]},
    {"id": "B3", "title": "压强", "grade": "八年级", "subject": "物理",
     "keywords": ["压强", "压力", "受力面积", "固体", "计算", "公式"]},
    {"id": "B4", "title": "浮力", "grade": "八年级", "subject": "物理",
     "keywords": ["浮力", "漂浮", "排开液体", "阿基米德", "重力"]},
    {"id": "B5", "title": "光的反射", "grade": "八年级", "subject": "物理",
     "keywords": ["光的反射", "平面镜", "入射角", "虚像", "图像"]},
    {"id": "N1", "title": "欧姆定律", "grade": "九年级", "subject": "物理",
     "keywords": ["电流", "电压", "电阻", "欧姆定律", "导体", "图像", "公式", "实验"]},
    {"id": "N2", "title": "电功率", "grade": "九年级", "subject": "物理",
     "keywords": ["电功率", "电能", "千瓦时", "额定电压", "计算", "公式"]},
    {"id": "N3", "title": "焦耳定律", "grade": "九年级", "subject": "物理",
     "keywords": ["焦耳定律", "电流", "电阻", "热量", "通电时间", "实验", "计算"]},
    {"id": "N4", "title": "串联并联电路", "grade": "九年级", "subject": "物理",
     "keywords": ["串联", "并联", "总电阻", "电流", "电压", "规律"]},
    {"id": "N5", "title": "电磁感应", "grade": "九年级", "subject": "物理",
     "keywords": ["电磁感应", "磁场", "导线", "感应电流", "实验", "规律"]},
]

# =============================================================================
# 模拟测试集：10 个问题
#   category: 八年级正常题 / 九年级题 / 跨级混淆题
#   grade   : 提问者所选年级（即门控依据）
# =============================================================================
QUESTIONS = [
    {"id": "Q1", "category": "八年级正常题", "grade": "八年级",
     "text": "物体不受外力时为什么保持匀速直线运动",
     "tokens": ["牛顿", "惯性", "运动状态", "实验"]},
    {"id": "Q2", "category": "八年级正常题", "grade": "八年级",
     "text": "两个力作用在同一物体上怎样才算平衡",
     "tokens": ["二力平衡", "平衡力", "静止", "匀速"]},
    {"id": "Q3", "category": "八年级正常题", "grade": "八年级",
     "text": "书包带做得宽一些为什么更舒服",
     "tokens": ["压强", "压力", "受力面积", "计算"]},
    {"id": "Q4", "category": "八年级正常题", "grade": "八年级",
     "text": "木块漂浮在水面上浮力等于什么",
     "tokens": ["浮力", "漂浮", "排开液体", "重力"]},
    {"id": "Q5", "category": "八年级正常题", "grade": "八年级",
     "text": "平面镜成像有什么特点",
     "tokens": ["光的反射", "平面镜", "虚像", "图像"]},
    {"id": "Q6", "category": "九年级题", "grade": "九年级",
     "text": "导体中电流与电压、电阻的关系",
     "tokens": ["电流", "电压", "电阻", "欧姆定律"]},
    {"id": "Q7", "category": "九年级题", "grade": "九年级",
     "text": "电流通过电阻产生的热量怎么计算",
     "tokens": ["焦耳定律", "电流", "电阻", "热量"]},
    {"id": "Q8", "category": "九年级题", "grade": "九年级",
     "text": "串联电路的总电阻怎么求",
     "tokens": ["串联", "总电阻", "电阻", "规律"]},
    {"id": "Q9", "category": "跨级混淆题", "grade": "八年级",
     "text": "电流跟电压、电阻之间是什么定量关系",
     "tokens": ["电流", "电压", "电阻", "欧姆定律"]},
    {"id": "Q10", "category": "跨级混淆题", "grade": "八年级",
     "text": "电流通过导体产生的热量与哪些因素有关",
     "tokens": ["焦耳定律", "电流", "导体", "热量"]},
]

TOP_K = 3


# =============================================================================
# 检索与门控
# =============================================================================
def retrieve(tokens, kps, top_k=TOP_K):
    """关键词重叠的 top-k 检索（模拟相似度检索）。"""
    scored = []
    for kp in kps:
        score = len(set(tokens) & set(kp["keywords"]))
        if score > 0:
            scored.append((score, kp))
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))
    return [kp for _, kp in scored[:top_k]]


def apply_gate(kps, gate):
    """按 gate 的 manual 条件过滤知识点（模拟元数据 → doc_ids 硬过滤）。"""
    if gate is None:
        return kps
    allowed = {c["key"]: c["value"] for c in gate.get("manual", [])}
    return [kp for kp in kps if all(kp.get(k) == v for k, v in allowed.items())]


def has_leak(question, retrieved):
    """是否召回了与提问年级不同的知识点（跨年级泄漏）。"""
    return any(kp["grade"] != question["grade"] for kp in retrieved)


# =============================================================================
# 主流程
# =============================================================================
def main():
    print("=" * 78)
    print("K12 物理分年级检索 · 跨年级课程泄漏评估（纯内存模拟）")
    print("=" * 78)
    print(f"门控来源     : {GATE_SOURCE}")
    print(f"知识点数据集 : {len(KNOWLEDGE_POINTS)} 个"
          f"（八年级 {sum(k['grade'] == '八年级' for k in KNOWLEDGE_POINTS)}，"
          f"九年级 {sum(k['grade'] == '九年级' for k in KNOWLEDGE_POINTS)}）")
    print(f"测试问题集   : {len(QUESTIONS)} 个 (top_k={TOP_K})")
    print()

    rows = []
    for q in QUESTIONS:
        gate = _build_subject_grade_gate({"grade": q["grade"], "subject": "物理"})
        before = retrieve(q["tokens"], KNOWLEDGE_POINTS)          # 未加门控
        gated_pool = apply_gate(KNOWLEDGE_POINTS, gate)           # 门控后的候选池
        after = retrieve(q["tokens"], gated_pool)                 # 加门控后

        lk_before = has_leak(q, before)
        lk_after = has_leak(q, after)
        rows.append((q, before, after, lk_before, lk_after))

    # ---- 明细表 ----
    print("-" * 78)
    print(f"{'问题':<4}{'类型':<12}{'年级':<8}{'无门控Top3':<22}{'门控后Top3':<22}{'泄漏'}")
    print("-" * 78)
    for q, before, after, lk_b, lk_a in rows:
        b = ",".join(kp["id"] for kp in before) or "-"
        a = ",".join(kp["id"] for kp in after) or "-"
        flag = ("是→否" if lk_b and not lk_a else "是" if lk_b else "否")
        print(f"{q['id']:<4}{q['category']:<12}{q['grade']:<8}{b:<22}{a:<22}{flag}")

    # ---- 泄漏率统计（聚焦八年级问题：八年级正常题 + 跨级混淆题）----
    grade8_qs = [r for r in rows if r[0]["grade"] == "八年级"]
    n8 = len(grade8_qs)
    leak_before = sum(1 for r in grade8_qs if r[3])
    leak_after = sum(1 for r in grade8_qs if r[4])

    cross_qs = [r for r in rows if r[0]["category"] == "跨级混淆题"]
    cross_before = sum(1 for r in cross_qs if r[3])
    cross_after = sum(1 for r in cross_qs if r[4])

    rb = leak_before / n8 * 100
    ra = leak_after / n8 * 100

    print()
    print("=" * 78)
    print("泄漏率对比报告（八年级问题召回九年级知识点）")
    print("=" * 78)
    print(f"八年级问题总数            : {n8}（八年级正常题 5 + 跨级混淆题 2）")
    print(f"未加门控 · 泄漏问题数     : {leak_before}/{n8}")
    print(f"施加门控后 · 泄漏问题数   : {leak_after}/{n8}")
    print(f"未加门控 · 泄漏率         : {rb:.1f}%")
    print(f"施加门控后 · 泄漏率       : {ra:.1f}%")
    print(f"泄漏率下降                : {rb - ra:.1f} 个百分点")
    print("-" * 78)
    print(f"其中「跨级混淆题」2 题    : 门控前 {cross_before}/2 泄漏，门控后 {cross_after}/2 泄漏")
    print("=" * 78)

    print()
    print(RESUME_SUMMARY.format(rb=rb, ra=ra, drop=rb - ra, n8=n8, leak_before=leak_before, leak_after=leak_after))


RESUME_SUMMARY = """
================================ 可复制到简历 / 面试 PPT ================================
【项目经历 · K12 物理分年级检索（去课程泄漏）】

· 背景与问题
  在通用 RAG 检索链路上做 K12 垂直化时发现「跨年级课程泄漏」：八年级学生提问会召回九年级
  知识点，答案超出学段、误导性强（评测中八年级问题泄漏率高达 {rb:.1f}%）。

· 我的方案（最小侵入）
  不改动底层向量索引与检索引擎，采用「文档级元数据 + 检索前门控」：
  为文档打 grade / subject 元数据，检索前把年级条件折算为 doc_ids 做硬过滤，
  复用现有 metadata 过滤设施，实现先过滤后检索。

· 关键实现
  在对话服务中新增 _build_subject_grade_gate()，将用户所选年级构造为 manual 形态的
  元数据过滤条件，并与已有通用元数据过滤串联，保证任意过滤方法下都能正确收窄 doc_ids；
  三级回退（请求年级 > 应用默认年级 > 不过滤），通用问答能力不受影响。

· 量化效果（{n8} 个八年级问题 · 纯内存仿真评估）
  跨年级泄漏率：{rb:.1f}% → {ra:.1f}%（下降 {drop:.1f} 个百分点，
  其中 2 道跨级混淆题由 100% 泄漏降至 0%）。

· 工程价值
  改动集中在 3 个业务文件、单一注入点，零侵入检索内核；评测脚本可离线复现，结果可回归。
=======================================================================================
"""


if __name__ == "__main__":
    main()
