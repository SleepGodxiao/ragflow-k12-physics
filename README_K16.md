# K-16 物理自适应辅导系统（RAGFlow 二次开发）

> **命名说明**：项目原名「K12 物理分年级检索」。因实际语料覆盖到大学物理，超出 K12（Kindergarten–12th grade，即幼儿园至高三）范围，自 2026-11-11 起更名为 **K-16**（Kindergarten through 16th grade，即幼儿园至大学本科）。
> Gitee 仓库名仍为 `ragflow-k12-physics`，保持不变以免影响克隆地址；RAGFlow 内的数据集名 `K12_Physics_All_Grades` 亦为历史命名，未改动。

在 [RAGFlow](https://github.com/infiniflow/ragflow) 通用 RAG 系统之上做的最小侵入式垂直化改造：为 K-16 物理学科检索增加**年级 / 学科门控**，在检索前把元数据条件折算为 `doc_ids` 做硬过滤，消除「跨年级课程泄漏」。

> 本项目是 RAGFlow 的分支扩展，上游通用能力（通用问答、检索、Agent、解析等）保持原样，改造仅集中在 3 个业务文件、单一注入点。

---

## 1. 项目介绍

| 项目 | 说明 |
| --- | --- |
| 基座 | RAGFlow（Quart + Peewee + ES/Infinity 检索引擎） |
| 垂直场景 | K-16 物理学科问答（八年级 / 九年级） |
| 核心改造 | 文档级 `grade` / `subject` 元数据 + 检索前硬过滤（push-down） |
| 注入点 | `api/db/services/dialog_service.py::async_ask` |
| 改动规模 | 3 个业务文件，45 行新增，0 行底检索引擎改动 |
| 评估方式 | 纯内存离线脚本（10 知识点 × 10 问题），可复现、可回归 |

改造文件：

- [dialog_service.py](file:///s:/ai/ragflow-dev-20260916/api/db/services/dialog_service.py#L1705-L1721) —— 新增 `_build_subject_grade_gate()`，并在 `async_ask` 中串联门控
- [search_api.py](file:///s:/ai/ragflow-dev-20260916/api/apps/restful_apis/search_api.py#L219-L223) —— 检索接口透传请求级 `grade` / `subject`
- [bot_api.py](file:///s:/ai/ragflow-dev-20260916/api/apps/restful_apis/bot_api.py#L324-L328) —— 对话接口透传请求级 `grade` / `subject`

---

## 2. 痛点：跨年级课程泄漏

通用 RAG 的检索是**纯语义相似度**驱动，而 K-16 物理的知识点在跨学段上高度同构：

- 「电流与电压、电阻的关系」在八年级是定性观察，在九年级是欧姆定律定量计算；
- 「热量」在八年级是热学概念，在九年级是焦耳定律；
- 「力」「运动」「能量」等词在初高中教材中反复出现，向量空间里天然邻近。

结果：八年级学生提问「电流和电压是什么关系」，系统会召回九年级的欧姆定律、焦耳定律，甚至高中内容。答案本身语法通顺、引经据典，但**超出学段**——对自学者是误导，对教学场景是硬伤。

这类问题无法靠调 `similarity_threshold` 或换 embedding 模型解决：泄漏片段的语义相似度本来就高，**问题不在排序，而在候选集**。

---

## 3. 方案与架构

### 3.1 设计原则

1. **先收窄，再检索**：把学段约束表达成候选集约束（`doc_ids`），而不是检索后的重排序或 prompt 约束。
2. **零侵入检索引擎**：不碰向量库 schema、不改编排器、不改 `retriever.retrieval()` 签名，复用 RAGFlow 已有的元数据过滤设施。
3. **可降级**：没有年级信息时行为与上游完全一致，通用问答不受影响。

### 3.2 数据流

```mermaid
flowchart TD
    A[请求: question + grade/subject] --> B{_build_subject_grade_gate}
    B -->|无年级无学科| C[返回 None · 不门控]
    B -->|有年级/学科| D[manual 形态 meta_data_filter<br/>logic=and, grade=八年级, subject=物理]
    E[已有 meta_data_filter<br/>auto / semi_auto / manual] --> F[apply_meta_data_filter]
    D --> G[apply_meta_data_filter<br/>年级门控]
    F -->|base_doc_ids| G
    G --> H[元数据索引 push-down<br/>ES / Infinity / GaussDB]
    H -->|不支持则回退| I[内存 meta_filter 精确过滤]
    H --> J[doc_ids 交集收窄]
    I --> J
    J --> K[retriever.retrieval doc_ids=...]
    C --> K
    K --> L[召回结果只含目标学段]
```

### 3.3 关键实现

门控构造函数（纯函数，无 IO，便于单测）：

```python
def _build_subject_grade_gate(search_config: dict) -> dict | None:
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
```

三个值得说明的工程决策：

**① 串联而非合并 filter 列表。**
最直接的做法是把 `grade` 条件塞进已有的 `meta_data_filter["manual"]`。但上游的 `method` 可能是 `auto` / `semi_auto`，这两种模式下 `manual` 列表根本不会被消费，条件会**静默失效**（不报错、不生效，最难排查的一类 bug）。因此这里改为顺序调用两次 `apply_meta_data_filter`，第二次以上一次输出的 `doc_ids` 作为 `base_doc_ids`，无论原有方法是什么都能正确收窄。

**② 收窄语义，而不是并集。**
`apply_meta_data_filter` 内部用 `_constrain()` 把过滤命中集与调用方已有的 `base_doc_ids` 求**交集**：元数据过滤只能缩小检索范围，不能放大。这保证了「用户勾选某几个文档 + 选择八年级」时，不会因为元数据命中而越权召回范围外的文档。

**③ 空结果哨兵 `-999`。**
当年份条件在知识库中不存在（如传 `高三`），manual 过滤命中 0 条时返回 `["-999"]` 而非空列表。这样检索层拿到的仍是一个合法的 `doc_ids` 参数，会稳定命中 0 条，而不是因为 `[]` / `None` 的语义差异退化成「不过滤」——**宁可零召回，不可全召回**。

### 3.4 三级回退

| 优先级 | 来源 | 行为 |
| --- | --- | --- |
| 1 | 请求级 `search_config["grade"]` | 按用户当前所选年级过滤 |
| 2 | 应用/助手配置 `default_grade` | 按应用默认年级过滤 |
| 3 | 两者皆无 | 返回 `None`，走上游通用检索 |

学科（`subject`）为可选项，独立叠加，缺省时不参与过滤。

---

## 4. 快速开始

### 4.1 环境

```bash
uv sync --python 3.13 --all-extras
docker compose -f docker/docker-compose.base.yml up -d   # MySQL / Redis / MinIO / ES(或 Infinity)
export PYTHONPATH=$(pwd)
```

Windows 下建议直接使用仓库自带的 `.venv`。

### 4.2 为知识库文档打元数据

门控依赖文档级元数据，两个字段必须**精确匹配**（`op = "="`，区分大小写前的字符串相等）：

| 字段 | 示例值 | 是否必填 |
| --- | --- | --- |
| `grade` | `八年级` / `九年级` | 开启门控时必填 |
| `subject` | `物理` | 建议填写 |

在 RAGFlow 的「数据集 → 元数据管理」中批量设置，或通过文档元数据 API 写入。**未打标的文档在任何门控下都不会被召回**，这是有意的：门控开启即代表「检索范围由此元数据定义」。

### 4.3 调用

```bash
# 检索接口
curl -X POST http://localhost:9380/api/v1/search/completion \
  -H "Authorization: Bearer <API_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"search_id":"<SEARCH_ID>","question":"电流跟电压、电阻是什么关系","grade":"八年级","subject":"物理"}'
```

```bash
# 对话接口
curl -X POST http://localhost:9380/api/v1/bot/completion \
  -H "Authorization: Bearer <API_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"question":"导体中电流与电压的关系","grade":"九年级","subject":"物理"}'
```

### 4.4 验证

```bash
# 门控构造 + 元数据折算单测（4 个场景，无需 DB / ES）
python test_gate.py

# 跨年级泄漏率离线评估（纯内存，无需任何服务）
python eval_leakage.py
```

`test_gate.py` 覆盖：正常年级、无年级（门控关闭）、知识库不存在的年级（空结果哨兵）、`default_grade` 回退。它把 `kb_ids` 传空列表触发内存元数据回退，因此**不依赖任何外部服务**。

---

## 5. 评估数据

### 5.1 评测集

- **知识点**：10 个，八年级 5（牛顿第一定律、二力平衡、压强、浮力、光的反射）+ 九年级 5（欧姆定律、电功率、焦耳定律、串并联电路、电磁感应）。
- **问题**：10 个，八年级正常题 5 + 九年级题 3 + 跨级混淆题 2。跨级混淆题刻意使用「电流 / 电压 / 电阻 / 热量」等跨学段通用词，模拟真实检索中的语义邻近。
- **指标定义**：跨年级泄漏率 = 召回的 Top-3 中**存在非提问年级知识点**的问题数 / 该年级问题总数。

### 5.2 结果

| 指标 | 未门控 | 门控后 | 变化 |
| --- | --- | --- | --- |
| 八年级问题泄漏率（n=7） | **71.4%**（5/7） | **0.0%**（0/7） | −71.4 pt |
| 跨级混淆题泄漏率（n=2） | 100%（2/2） | 0%（0/2） | −100 pt |

典型样例（Top-3）：

| 问题 | 类型 | 未门控 | 门控后 | 泄漏 |
| --- | --- | --- | --- | --- |
| Q1 物体不受外力时为什么保持匀速直线运动 | 八年级 | B1, N1, N3 | B1 | 是 → 否 |
| Q3 书包带做得宽一些为什么更舒服 | 八年级 | B3, N2, N3 | B3 | 是 → 否 |
| Q5 平面镜成像有什么特点 | 八年级 | B5, N1 | B5 | 是 → 否 |
| Q9 电流跟电压、电阻之间是什么定量关系 | 跨级混淆 | N1, N3, N4 | —（0 条） | 是 → 否 |
| Q10 电流通过导体产生的热量与哪些因素有关 | 跨级混淆 | N3, N1, N4 | —（0 条） | 是 → 否 |

> `B*` = 八年级知识点，`N*` = 九年级知识点。

### 5.3 如何解读这组数字

- **泄漏率归零是必然的，不是调优出来的。** 门控把候选集限制在目标学段内，跨年级召回在结构上被排除。这份评估真正验证的是：门控确实生效、生效范围正确、且不会误伤同年级召回（八年级 5 题、九年级 3 题的 Top-3 全部保留）。
- **Q9 / Q10 门控后返回 0 条**，这是预期行为：八年级知识库中确实没有对应知识点，此时正确的产品行为是「不回答 / 提示超出当前学段」，而不是拿九年级内容顶替。
- **该脚本是仿真评估，不是端到端评测。** 检索层用关键词重叠模拟相似度，数据集规模为 10 × 10，结论用于验证机制而非给出线上指标。若要给出可对外声明的数字，需要接入真实向量库做 A/B。

---

## 6. 设计取舍与已知边界

| 取舍 | 说明 |
| --- | --- |
| 硬过滤 vs 软加权 | 硬过滤可解释、可保证下限；软加权（给跨年级结果降权）会保留少量泄漏，不适合教学场景。 |
| 前置过滤 vs 后置重排 | 前置过滤作用于候选集，成本低且不受 Top-K 截断影响；后置重排无法救回「候选集里根本没有正确答案」的情况。 |
| 复用现有元数据设施 | 不新建索引、不写新查询 DSL，直接复用 ES/Infinity/GaussDB 的元数据 push-down；后端不支持时自动走内存精确过滤。 |
| 未打标文档即不可见 | 门控开启后，无 `grade` 元数据的文档不会被召回。这是强约束，需要在入库流程中保证元数据完整性。 |
| 多值元数据 | 当前用 `=` 精确匹配。若同一文档需覆盖多个年级（如总复习资料），需要改为 `in` 或拆分为多篇文档。 |
| 召回率代价 | 门控会缩小候选池，极端情况下（元数据标错）会导致漏召回；已通过「门控关闭时行为不变」和单测覆盖来限制影响面。 |

---

## 7. 相关文件

| 文件 | 作用 |
| --- | --- |
| [dialog_service.py](file:///s:/ai/ragflow-dev-20260916/api/db/services/dialog_service.py#L1705-L1721) | 门控构造 + 串联注入 |
| [metadata_utils.py](file:///s:/ai/ragflow-dev-20260916/common/metadata_utils.py#L153-L277) | 上游元数据过滤：三模式分发、push-down、交集收窄、空结果哨兵 |
| [doc_metadata_service.py](file:///s:/ai/ragflow-dev-20260916/api/db/services/doc_metadata_service.py#L858-L901) | 元数据索引 push-down 实现（ES / Infinity / GaussDB） |
| [test_gate.py](file:///s:/ai/ragflow-dev-20260916/test_gate.py) | 门控构造与元数据折算单测（4 场景） |
| [eval_leakage.py](file:///s:/ai/ragflow-dev-20260916/eval_leakage.py) | 跨年级泄漏率离线评估 |

上游 RAGFlow 的完整能力、部署方式与 API 文档见 [README.md](file:///s:/ai/ragflow-dev-20260916/README.md) 与 `docs/`。
