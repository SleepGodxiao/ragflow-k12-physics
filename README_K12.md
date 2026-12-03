# K12 物理自适应辅导系统（RAGFlow 二次开发）

> **命名说明**：项目聚焦 **K12（七年级至高三）** 物理辅导，以补习机构课后辅导为典型场景，但不局限于此。
> 2026-11-11 曾因语料包含大学物理而更名为 K-16；2026-11-12 因业务范围收缩（大学物理缺乏明确的课后辅导场景、且超出 K12 教学与评估口径）**裁剪大学模块，命名回退为 K12**。
> Gitee 仓库名 `ragflow-k12-physics` 与 RAGFlow 数据集名 `K12_Physics_All_Grades` 一直未变，无需调整。

在 [RAGFlow](https://github.com/infiniflow/ragflow) 通用 RAG 系统之上做的垂直化改造：为 K12 物理学科检索增加**学段门控（阶梯式）**，并补建**结构化物理模型库**与**数值确定性解题链路**。

一句话定位：**内容不越级、公式可计算、结论可溯源。**

> 本项目是 RAGFlow 的分支扩展，上游通用能力（通用问答、检索、Agent、解析等）保持原样，**上游改造仅集中在 3 个业务文件**；解题链路、模型库与评估体系以独立模块形式新增。

---

## 1. 项目介绍

| 项目 | 说明 |
| --- | --- |
| 基座 | RAGFlow（**Quart** 异步 ASGI + Peewee + ES/Infinity 检索引擎） |
| 垂直场景 | K12（七年级至高三）物理学科检索与解题 |
| 上游改造 | 文档级 `grade` / `subject` 元数据 + 检索前硬过滤（push-down） |
| 注入点 | `api/db/services/dialog_service.py::async_ask` |
| 改动规模 | **3 个业务文件、45 行新增、0 行检索引擎改动** |
| 知识库规模 | **2037 文档 / 3147 chunks**（知识点 1267 + 教材 770） |
| ├ 知识点层 | 1267 文档 / 1270 chunks（七 2 / 八 351 / 九 360 / 高一 161 / 高二 183 / 高三 210） |
| └ 教材层 | 770 文档 / 1877 chunks（八上 79 / 八下 72 / 九全 112 / 必修一二三 248 / 选必一二三 259） |
| 模型库 | **79 个结构化物理模型**（覆盖七至高三主干公式） |
| 解题链路 | 检索 + 模型匹配 → DeepSeek 抽参 → **AST 白名单求值** → 五步解析 |
| 评估方式 | **真实检索接口**：102 题评测集（24 题 held-out），三项指标 + 四类失败归因 |

### 上游改造的三个文件

- [dialog_service.py](api/db/services/dialog_service.py) —— 新增 `_build_subject_grade_gate()`，在 `async_ask` 中串联门控
- [search_api.py](api/apps/restful_apis/search_api.py) —— 检索接口透传请求级 `grade` / `subject`
- [bot_api.py](api/apps/restful_apis/bot_api.py) —— 对话接口透传请求级 `grade` / `subject`

### 新增模块

| 路径 | 作用 |
| --- | --- |
| `mvp/solver.py` | 阶梯检索 + 模型匹配 + 抽参 + AST 求值 + 分步解析 |
| `mvp/app.py` | Streamlit 演示前端 |
| `kb_models/models.json` | 79 个物理模型（条件 / 方程 / 变量 / 先修 / 不适用条件 / 触发词） |
| `kb_models/eval_set.json` | 102 题分层评测集（含 24 题 held-out） |
| `kb_models/coverage_snapshot.md` | 1267 个知识点文档的公式覆盖盘点 |
| `prepare_physics_kb_v2.py` | 从 `aliases` / `annotations` 生成带公式正文的知识点文档 |
| `rebuild_kb.py` / `wait_and_verify.py` | 知识库重建（删→传→补元数据→解析）与解析校验 |
| `eval_real.py` | 真实检索评估脚本 |

---

## 2. 痛点：跨年级课程泄漏

通用 RAG 的检索是**纯语义相似度**驱动，而 K12 物理的知识点在跨学段上高度同构：

- 「电流与电压、电阻的关系」在八年级是定性观察，在九年级是欧姆定律定量计算；
- 「热量」在八年级是热学概念，在九年级是焦耳定律；
- 「力」「运动」「能量」等词在初高中教材中反复出现，向量空间里天然邻近。

结果：八年级学生提问「电流和电压是什么关系」，系统会召回九年级的欧姆定律、焦耳定律，甚至高中内容。答案语法通顺、引经据典，但**超出学段**——对自学者是误导，对教学场景是硬伤。

这类问题无法靠调 `similarity_threshold` 或换 embedding 模型解决：泄漏片段的语义相似度本来就高，**问题不在排序，而在候选集**。

### 第二个痛点：知识点库回答不了应用题

实测发现：1267 个知识点文档中**仅 13.4%（170 个）**的 `aliases` 含公式线索。30 个教材主干模型里有 **4 个「有概念无公式」**（机械能守恒 13 条匹配、0 条含公式）。

因此「光滑斜面下滑求速度」这类题会出现：**检索命中了，但片段里没有可计算的公式**，模型只能按约束拒答。

→ 这就是**模型库**存在的理由：把公式从"教学描述"里剥离出来，组织成结构化、可计算的方程。

---

## 3. 方案与架构

### 3.1 设计原则

1. **先收窄，再检索**：把学段约束表达成候选集约束（`doc_ids`），而不是检索后的重排序或 prompt 约束。
2. **零侵入检索引擎**：不碰向量库 schema、不改编排器、不改 `retriever.retrieval()` 签名，复用 RAGFlow 已有的元数据过滤设施。
3. **数值与生成分离**：大模型只负责抽参与表达，**数值唯一来源是本地 AST 求值器**。
4. **可降级**：没有年级信息时行为与上游完全一致，通用问答不受影响。

### 3.2 数据流

```mermaid
flowchart TD
    A[请求: question + grade] --> B{_build_subject_grade_gate}
    B -->|无年级| C[返回 None · 不门控]
    B -->|有年级| D[manual filter<br/>logic=or, grade in 阶梯学段]
    E[已有 meta_data_filter<br/>auto / semi_auto / manual] --> F[apply_meta_data_filter]
    D --> G[apply_meta_data_filter<br/>学段门控]
    F -->|base_doc_ids| G
    G --> H[元数据索引 push-down<br/>ES / Infinity / GaussDB]
    H -->|不支持则回退| I[内存 meta_filter 精确过滤]
    H --> J[doc_ids 交集收窄]
    I --> J
    J --> K[retriever.retrieval doc_ids=...]
    C --> K
    K --> L[召回片段]
    L --> M[模型库匹配<br/>学段 + trigger/exclude]
    M --> N[候选模型方程]
    L --> O[抽参 Prompt]
    N --> O
    O --> P[DeepSeek 输出 JSON]
    P --> Q[AST 白名单求值]
    Q --> R[DeepSeek 生成五步解析]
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

五个值得说明的工程决策：

**① 串联而非合并 filter 列表。**
最直接的做法是把 `grade` 条件塞进已有的 `meta_data_filter["manual"]`。但上游的 `method` 可能是 `auto` / `semi_auto`，这两种模式下 `manual` 列表根本不会被消费，条件会**静默失效**（不报错、不生效，最难排查的一类 bug）。因此改为顺序调用两次 `apply_meta_data_filter`，第二次以上一次输出的 `doc_ids` 作为 `base_doc_ids`。

**② 收窄语义，而不是并集。**
`apply_meta_data_filter` 内部用 `_constrain()` 把过滤命中集与调用方已有的 `base_doc_ids` 求**交集**：元数据过滤只能缩小检索范围，不能放大。

**③ 空结果哨兵 `-999`。**
当学段条件在知识库中不存在时，manual 过滤命中 0 条返回 `["-999"]` 而非空列表。这样检索层拿到的仍是一个合法 `doc_ids` 参数，会稳定命中 0 条，而不是因为 `[]` / `None` 的语义差异退化成「不过滤」——**宁可零召回，不可全召回**。

**④ 阶梯检索（`logic: "or"`）。**
「只允许本学段」在产品上是错的：高三学生忘了初中公式，直接拒答不合理。因此过滤条件改为 **OR 多学段**，允许「所选学段及以下」——高学段仍拦截，低学段可复习。实现见 `mvp/solver.py::get_allowed_grades()`。

> 代价说清楚：这让「防越级」的定义变窄了，从"只允许本学段"变成"只拦更高学段"。代码与文档口径已同步。

**⑤ 上传接口不消费 `meta_fields`（真实踩坑）。**
最初以为上传文档时带 `meta_fields` 就会写入元数据，结果 1059 个文档的 `meta_fields` 全是 `{}`，门控直接返回 0 条。读 `api/apps/restful_apis/document_api.py` 才确认：**上传接口只读 `request.files`**，只有「更新文档」接口才消费 `meta_fields`。正确做法是上传后调 `PATCH /api/v1/datasets/{id}/documents/metadatas` 批量补写。

### 3.4 三级回退与学段策略

| 优先级 | 来源 | 行为 |
| --- | --- | --- |
| 1 | 请求级 `search_config["grade"]` | 按用户所选学段（含更低学段）过滤 |
| 2 | 应用/助手配置 `default_grade` | 按应用默认学段过滤 |
| 3 | 两者皆无 | 返回 `None`，走上游通用检索 |

学科（`subject`）为可选项，独立叠加，缺省时不参与过滤。

### 3.5 解题链路：数值不由大模型产生

大模型是 token 概率模型，算术对它不是"计算"而是"生成"，数值必然不可靠。因此链路被拆成三段：

1. **抽参**：把题目 + 检索片段 + **模型库候选方程**一起给 DeepSeek，要求只输出 JSON（选哪个模型/公式、变量、表达式、单位）。
2. **求值**：`expression` + `variables` 交给本地 `compute()`，用 **AST 白名单**求值——只允许 `Constant` / `Name` / `BinOp(+ - * / **)` / `UnaryOp`，函数调用**只放行 `sqrt`**，其余一律拒绝，全程不调用 `eval`。
3. **表达**：把 plan 与 `tool_result` 回填，让模型写五步解析，且**数值只能照抄 `tool_result`**。

即使第三段失败，也会降级为模板输出，数值仍取自本地——保证「算不出来」不会变成「编一个数出来」。

---

### 3.6 分学段讲解（动态 Prompt）

**问题**：系统解决了「检索不越级」，但讲解层之前是「一句话对所有学段说」。八年级学生看到「题干出现『匀速』即加速度为零」，高三学生看到「骑车时每秒骑 10 米」，都不合适。

**做法**：把 System Prompt 拆成「公共硬约束 + 分学段人设」两层。

| 学段 | 人设档 | 讲解风格 |
|---|---|---|
| 七 / 八年级 | `junior_low` | 口语化、生活类比、逐步解释「为什么」、不出现高中术语 |
| 九年级 | `junior_high` | 中考视角、强调公式适用条件与单位换算、串并联判断 |
| 高一 / 高二 | `senior` | 符号推导、物理图像、可省略代数中间步骤 |
| 高三 | `senior_exam` | 模型识别路径、易错点、高考题型对照、不赘述基础概念 |

**公共约束（所有学段都保留）**：数值只能照抄 `tool_result`、公式必须用 `$...$`/`$$...$$`、禁止出现 `doc_id`/`model_id`、每次输出知识回顾。

**同一道题的差异**（题目：一个物体以 10 m/s 的速度匀速运动 3 秒，求它通过的路程）：

| 环节 | 八年级 | 高三 |
|---|---|---|
| 已知量 | 「每 1 秒走 10 米，快慢一直不变」 | 「物体做匀速直线运动」 |
| 公式解释 | 「骑车时每秒骑 10 米，骑 3 秒就是三份」 | 「题干出现『匀速』即加速度为零，不涉及其他公式」 |
| 收尾 | 「秒和秒约掉，单位写 m 就对啦」 | 「高考中此类匀速段常作为多过程问题的第一段」 |

**为什么这不是话术包装**：讲解深度直接影响理解路径。给八年级讲「加速度为零」是无效信息，给高三讲「骑车类比」是浪费时间。分学段是教学法要求，不是语气装饰。

**实现**：`mvp/solver.py::build_explain_system()`；测试见 `test_solver.py` 第 5 节。

### 3.7 教材入库管线（第二层语料）

**为什么加这一层**

现有 1267 个知识点是**精炼摘要**（每个 300~800 字，含学习目标与误区），适合概念解释，但缺三样东西：**例题、公式推导过程、实验步骤**。

教材原文正好补这块。两层并存，用 `source_type` 区分（`textbook` vs `kp`），检索时可按需过滤。

**管线四步**

```
教材 PDF（9 本，1287 页）
  ↓ ① 目录解析：拿到「章 / 节 / 印刷页码」
  ↓ ② 偏移校准：印刷页 + offset = PDF 物理页（逐本不同，+3 ~ +7）
  ↓ ③ 切片清洗：按节取正文，去页眉页脚与矢量图乱码，按内容标记再切
  ↓ ④ 增量入库：上传 → 写元数据（grade/book/source_type）→ 触发解析
```

**产出规模**

| 教材 | 节 | 文档 | 字数 |
|---|---|---|---|
| 八年级上册 | 26 | 79 | 70,179 |
| 八年级下册 | 23 | 72 | 56,038 |
| 九年级（全） | 31 | 112 | 96,094 |
| 必修第一册 | 19 | 77 | 78,719 |
| 必修第二册 | 18 | 76 | 73,882 |
| 必修第三册 | 23 | 95 | 90,583 |
| 选择性必修 1 | 23 | 81 | 74,091 |
| 选择性必修 2 | 19 | 79 | 73,236 |
| 选择性必修 3 | 23 | 99 | 95,876 |
| **合计** | **205** | **770** | **708,698** |

**四个排版坑（都踩过）**

| 坑 | 现象 | 解法 |
|---|---|---|
| ① 页码被拆到别的文本块 | `get_text()` 输出成「标题一堆、页码一堆」 | 改用 `get_text("dict")` 的视觉行 |
| ② 标题与页码粘成一个 token | 初中 `力………………1` 不是纯数字 | 正则提取行尾数字 |
| ③ 页码掉到下一行 | y 差 6pt，被切成两行 | 行内提不到就看相邻行 |
| ④ 整行横跨标题+页码 | 行的 x 中心落在页码区，被误判 | **自适应**：先试行内提取，失败才分列配对 |

第 ④ 个最难发现——八年级下册的目录行从 x=245 一直延伸到 x=458（标题和页码在同一行），行的 x 中心算出 356.7，刚好越过分列阈值 354.7，整行被当成「页码」。

**另一个隐蔽 bug**

「目 录」这行标题会占用一个页码配额，导致后续所有章节页码偏 1（「第一章 → 11」应为 10）。修完 9 本偏移全部 +1，验证后才对齐。

**已知不足**

| 问题 | 说明 |
|---|---|
| 例题识别率低 | 教材写「例　题」（中间全角空格），正则漏匹配；`content_type=example` 只有 4 条 |
| 分式被拆行 | `p = F/S` 提取成两行；关键公式在结论处有完整版本，可接受 |
| 上下标丢失 | `1×10³` 提取成 `1×10` + `3`，影响复杂数值公式 |

**复现命令**

```bash
python tools/survey_textbooks_v5.py              # 体检：解析目录 + 校准偏移
python tools/build_textbook_chunks.py --all      # 切片：产出 kb_textbook/
python tools/upload_textbook_kb.py               # 入库：增量上传 + 打标 + 解析
python tools/upload_textbook_kb.py --limit 5     # 先传 5 个验证流程
```

## 4. 快速开始

### 4.1 环境

```bash
uv sync --python 3.13 --all-extras
docker compose -f docker/docker-compose.base.yml up -d   # MySQL / Redis / MinIO / ES(或 Infinity)
export PYTHONPATH=$(pwd)
```

### 4.2 构建知识库（数据管线）

```bash
# 1) 从 aliases/annotations 生成带公式正文的文档（output: kb_physics_v2/）
python prepare_physics_kb_v2.py

# 2) 重建知识库：删除旧文档 → 并发上传 → 按学段补元数据 → 触发解析
python rebuild_kb.py <RAGFLOW_API_KEY>

# 3) 等待解析并做分学段检索验证
python wait_and_verify.py <RAGFLOW_API_KEY>
```

> 注意：`prepare_physics_kb_v2.py` 读取的 `summary` 字段在该数据集中**100% 为空**，因此正文改用 `aliases`（含公式）+ `annotations`（学习目标/先修/误区）+ `textbooks`（教材出处）组装。这是第一版最大的坑——按 `summary` 生成的 1059 个文档全是空壳。

### 4.3 为知识库文档打元数据

门控依赖文档级元数据，两个字段必须**精确匹配**（`op = "="`）：

| 字段 | 示例值 | 是否必填 |
| --- | --- | --- |
| `grade` | `八年级` / `九年级` / `高三` | 开启门控时必填 |
| `subject` | `物理` | 建议填写 |

**必须注意**：上传接口不消费 `meta_fields`，需在上传后调用批量更新接口：

```bash
curl -X PATCH "http://localhost/api/v1/datasets/<DATASET_ID>/documents/metadatas" \
  -H "Authorization: Bearer <API_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"selector":{"document_ids":["<DOC_ID>"]},
       "updates":[{"key":"grade","value":"八年级"},{"key":"subject","value":"物理"}]}'
```

**未打标的文档在任何门控下都不会被召回**，这是有意的：门控开启即代表「检索范围由此元数据定义」。

### 4.4 调用

```bash
# 检索接口（元数据过滤走 metadata_condition）
curl -X POST http://localhost/api/v1/retrieval \
  -H "Authorization: Bearer <API_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"dataset_ids":["<DATASET_ID>"],
       "question":"一个物体以 10 m/s 匀速运动 3 秒，求路程",
       "page_size":5,
       "metadata_condition":{"logic":"or","conditions":[
         {"name":"grade","comparison_operator":"is","value":"七年级"},
         {"name":"grade","comparison_operator":"is","value":"八年级"}]}}'
```

### 4.5 运行演示前端

```powershell
$env:RAGFLOW_BASE_URL   = "http://localhost"
$env:RAGFLOW_API_KEY    = "ragflow-..."
$env:RAGFLOW_DATASET_ID = "<DATASET_ID>"
$env:DEEPSEEK_API_KEY   = "sk-..."
python -m streamlit run mvp/app.py
```

侧边栏可填 RAGFlow 地址 / Key / dataset_id / DeepSeek Key，选择学段后提问；回答下方可展开「检索片段」与「调用溯源」。

### 4.6 验证

```bash
# ---------- 单元测试（无需任何外部服务，秒级）----------
python test_gate.py        # 门控构造（直接测源码，12 断言）
python test_solver.py      # AST 求值 + sympy 方程组（40 项）
python test_format.py      # 数值格式化与 LaTeX 归一化（39 项）
python test_auth.py        # 登录 / 权限 / 会话失效（61 项）
python test_app_smoke.py   # Streamlit 界面与分级视图（26 项）

# ---------- 端到端测试（需 RAGFlow + DeepSeek，约 60 秒）----------
python test_e2e.py
#   覆盖：单式题 / 方程组 / 门控拦截 / 拒答 / 流式 / 追问
#   依赖不可用时自动 SKIP，不会误报失败

# ---------- 评估 ----------
python eval_leakage.py              # 离线镜像（纯内存，无需服务）
python eval_real.py                 # 真实检索评估，全量 102 题
python eval_real.py --limit 3       # 试跑 3 题
python eval_real.py --no-llm        # 只跑检索指标，不消耗 LLM
```

`eval_real.py` 从 `.secrets/ragflow.key` 与 `.secrets/deepseek.key` 读取密钥（也支持环境变量），密钥目录已在 `.gitignore` 中排除。

---

## 5. 评估数据（真实检索，非仿真）

### 5.1 评测集

- **规模**：102 题，学段分布 七 4 / 八 24 / 九 21 / 高一 21 / 高二 22 / 高三 10；覆盖全部 79 个模型。
- **题型**：`normal` 10 / `leakage_trap` 5 / `structure_change` 5。
- **held-out**：**6 题（30%）**，调优期禁用、仅在最终评估运行。
- **字段**：每题引用模型库 `model_id`（`expected_models` / `forbidden_models`），数值题给出 `expected_answer{value, unit, tolerance}`。
- **指标定义**：
  - 泄漏率 = Top-3 中含**高于**目标学段文档的题数 / 参与统计题数
  - Recall@5 = Top-5 中命中 `expected_models` 对应文档的题数 / 有期望模型的题数
  - 模型匹配率 = `match_models()` 命中 `expected_models` 的题数 / 有期望模型的题数
  - 解题正确率 = 最终答案落在容差内的题数 / 数值题数

### 5.2 结果

| 指标 | 未门控（A 组） | 阶梯门控（B 组） |
| --- | --- | --- |
| 泄漏率（Top-3 含更高学段） | **58.8%**（60/102） | **0.0%**（0/102） |
| 陷阱题通过率 | — | **11/11** |

三种题型分别看：

| 类型 | 题数 | A 组泄漏 | B 组泄漏 |
| --- | --- | --- | --- |
| normal | 76 | 31 | **0** |
| leakage_trap | 11 | **10** | **0** |
| structure_change | 14 | 10 | **0** |
| system | 1 | 0 | **0** |

**教材入库前后对比（同一套 102 题）**

| 指标 | 仅知识点（1267） | 加教材（2037） | 变化 |
|---|---|---|---|
| A 组泄漏率（无门控） | 39.2% | **50.0%** | ⬆️ 教材语料更丰富，无门控时越级召回更严重 |
| B 组泄漏率（阶梯门控） | 0.0% | **0.0%** | ➡️ **门控在更大语料上依然 100% 拦截** |
| Recall@5 | 50.0% | **56.7%** | ⬆️ 教材表述更贴近自然语言提问 |
| 解题正确率 | 100% (90/90) | **100% (90/90)** | ➡️ 教材未干扰解题链路 |
| 单轮耗时 | 485s | 714s | ⬆️ chunk 翻倍，检索变慢约 47% |
| **章节去重 + 虚词归一化后** | — | **泄漏 58.8% / Recall 68.9% / 466s** | ⬆️ 覆盖更多来源，检索反降至 0.53s |

> **A 组升高是好事**：它证明泄漏问题在真实语料下更严重，而门控仍能压到 0。
> 如果 A 组也低，反而说明语料太干净、测不出问题。

### 5.3 公式获取路径（三条通道）

| 路径 | 命中率 | 说明 |
| --- | --- | --- |
| ① RAGFlow 检索片段（Recall@5） | **68.9%**（62/90） | 纯向量检索，按章节去重后覆盖更多来源 |
| ② 模型库规则匹配 | **100.0%**（90/90） | 按学段 + 条件匹配，不依赖 embedding |
| ③ 任一命中（系统实际能力） | **100.0%**（90/90） | 两条通道取并集 |
| ④ 端到端解题正确率 | **100.0%**（90/90） | 最终答案落在容差内 |

### 5.4 如何解读这组数字

- **泄漏率归零是结构性结果，不是调优出来的。** 门控把候选集限制在目标学段及以下，跨学段召回在结构上被排除。A 组 58.8% 的泄漏率证明问题真实存在，B 组 0% 证明门控有效。
- **陷阱题 A 组泄漏 10/11**，说明这 11 道题设计得准——它们在无过滤时确实会召回高学段内容，而门控全部拦住。
- **单看检索召回只有 68.9%，但系统实际公式获取率是 100%。** 原因是检索片段多为教学描述、常缺公式本体；模型库作为第二条独立通道补上了这部分。**这是本项目「检索 + 模型」双通道架构的直接证据。**
- **structure_change 类题 14/14 通过**，说明系统能处理"同一物理模型、条件变化后需换模型"的情况（如粗糙斜面不能用机械能守恒，应改用动能定理）。
- **支持多模型联立**：当题目需要先求中间量再代入（如「斜面＋竖直圆轨道」），系统会用 sympy 解方程组而不是硬套单公式。

### 5.5 局限性（必须如实声明）

- 样本量 102 题，覆盖全部模型，但仍**不足以支撑统计显著性**，仅用于验证机制与做纵向对比。
- 检索 Recall 与模型匹配采用标题/关键词规则，**非人工标注**，可能低估或高估命中。
- 模型匹配依赖 `trigger` / `exclude` 关键词，存在误匹配与漏匹配可能，未做人工核验。
- 正确率仅覆盖 numerical 题；concept 题（如七年级概念题）未判分。
- held-out 题在调优期间未参与提示或示例注入，但样本量仍小。
- **早期 `eval_leakage.py` 的 71.4% → 0% 是纯内存仿真（10×10）**，仅验证门控构造逻辑；对外声明的数据以本章的真实检索结果为准。

---

## 6. 设计取舍与已知边界

| 取舍 | 说明 |
| --- | --- |
| 硬过滤 vs 软加权 | 硬过滤可解释、可保证下限；软加权（给跨学段结果降权）会保留少量泄漏，不适合教学场景。 |
| 前置过滤 vs 后置重排 | 前置过滤作用于候选集，成本低且不受 Top-K 截断影响；后置重排无法救回「候选集里根本没有正确答案」的情况。 |
| 检索 vs 模型库 | 检索覆盖表述多样性，模型库保证公式可计算；两者互补而非替代。**题库被刻意排除在能力层之外**——题目空间无限、公式空间有限，用有限索引无限必然失败。 |
| 复用现有元数据设施 | 不新建索引、不写新查询 DSL，直接复用 ES/Infinity/GaussDB 的元数据 push-down；后端不支持时自动走内存精确过滤。 |
| 未打标文档即不可见 | 门控开启后，无 `grade` 元数据的文档不会被召回。强约束，需在入库流程中保证元数据完整性。 |
| 多值元数据 | 当前用 `=` 精确匹配 + OR 组合。若同一文档需覆盖多个年级，应由入库流程拆分或使用多值。 |
| 召回率代价 | 门控会缩小候选池，极端情况下（元数据标错）会导致漏召回；已通过「门控关闭时行为不变」和单测覆盖来限制影响面。 |
| 不做并发承诺 | 单机 Docker 部署，未做压测。已知瓶颈：embedding 为外部 API（约 5 s/篇）、LLM 调用为延迟大头、`doc_ids` 上千时会形成大 terms 查询。 |

---

## 7. 相关文件

| 文件 | 作用 |
| --- | --- |
| [dialog_service.py](api/db/services/dialog_service.py) | 门控构造 + 串联注入 |
| [metadata_utils.py](common/metadata_utils.py) | 上游元数据过滤：三模式分发、push-down、交集收窄、空结果哨兵 |
| [doc_metadata_service.py](api/db/services/doc_metadata_service.py) | 元数据索引 push-down 实现（ES / Infinity / GaussDB） |
| [mvp/solver.py](mvp/solver.py) | 阶梯检索 + 模型匹配 + AST 求值 + 分步解析 |
| [mvp/app.py](mvp/app.py) | Streamlit 演示前端 |
| [kb_models/models.json](kb_models/models.json) | 79 个物理模型（条件/方程/变量/先修/不适用/触发词） |
| [kb_models/eval_set.json](kb_models/eval_set.json) | 102 题分层评测集 |
| [kb_models/coverage_snapshot.md](kb_models/coverage_snapshot.md) | 1267 个知识点文档的公式覆盖盘点 |
| [eval_real.py](eval_real.py) | 真实检索评估（三条通道 + 四类归因） |
| [test_gate.py](test_gate.py) | 门控构造单测（用 AST 提取源码，免装后端依赖，12 断言） |
| [test_e2e.py](test_e2e.py) | 端到端链路：单式题 / 方程组 / 门控 / 拒答 / 流式 / 追问 / 降级（23 项） |
| [eval_leakage.py](eval_leakage.py) | 离线镜像评估（纯内存，仅验证机制） |

上游 RAGFlow 的完整能力、部署方式与 API 文档见 [README.md](README.md) 与 `docs/`。
