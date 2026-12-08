# 架构说明

> 配套代码：`mvp/solver.py`（编排与计算）、`mvp/app.py`（前端）、`api/db/services/dialog_service.py`（门控注入点）
> 返回 [README](../README.md)

---

## 1. 组件总览

```mermaid
flowchart TB
    subgraph FE["前端层"]
        ST["Streamlit<br/>mvp/app.py"]
    end

    subgraph APP["应用层"]
        SV["solver.py<br/>检索编排 / 求值 / 讲解"]
        AU["auth.py<br/>SQLite 用户与权限"]
    end

    subgraph DATA["数据层"]
        ML["模型库 models.json<br/>79 模型 / 263 方程"]
        KB["RAGFlow 知识库<br/>知识点 1267 + 教材 770"]
    end

    subgraph EXT["外部服务"]
        RF["RAGFlow<br/>Quart + Elasticsearch"]
        DS["DeepSeek API"]
    end

    ST -->|提问 / 会话| SV
    ST -->|登录 / 权限| AU
    SV -->|元数据门控检索| RF
    SV -->|模型匹配| ML
    SV -->|参数抽取 / 讲解| DS
    RF --- KB
```

---

## 2. 一次提问的完整时序

```mermaid
sequenceDiagram
    autonumber
    participant U as 学生
    participant ST as Streamlit
    participant SV as solver.py
    participant RF as RAGFlow
    participant ES as Elasticsearch
    participant ML as 模型库
    participant DS as DeepSeek
    participant LC as 本地计算器

    U->>ST: 输入问题
    ST->>SV: solve_stream(question, grade, history)

    Note over SV: ① 检索（门控在此生效）
    SV->>RF: POST /api/v1/retrieval<br/>metadata_condition: grade in 允许学段
    RF->>ES: 元数据 push-down + 向量/全文混合检索
    ES-->>RF: 候选片段（已按学段过滤）
    RF-->>SV: top-k chunks

    Note over SV: ② 模型匹配
    SV->>ML: match_models(question, grade)
    ML-->>SV: 候选模型 + 方程

    Note over SV: ③ 参数抽取
    SV->>DS: EXTRACT_SYSTEM + 题干 + 片段 + 候选模型<br/>JSON mode
    DS-->>SV: {expression | equations, variables, target}

    alt 能算出数值
        Note over SV: ④ 本地计算（大模型无权修改）
        SV->>LC: compute(expression) 或 solve_equations(...)
        LC-->>SV: value（AST 白名单 / sympy）
        Note over SV: ⑤ 生成讲解
        SV->>DS: EXPLAIN_SYSTEM(grade) + plan + tool_result
        DS-->>ST: 讲解文本（流式逐段）
    else 抽不出可计算量，但检索有内容
        Note over SV: 走「概念讲解」链路
        SV->>DS: CONCEPT_SYSTEM(grade) + 检索片段
        DS-->>ST: 概念讲解（流式逐段）
    end

    ST->>ST: 渲染数值 / 检索片段 / 调用溯源
    ST-->>U: 答案 + 可展开的溯源
```

---

## 3. 知识库构建管线

```mermaid
flowchart LR
    A["教材 PDF<br/>9 本 / 1287 页"] --> B["目录解析<br/>视觉行 + 分列配对"]
    B --> C["页码偏移校准<br/>印刷页 + offset"]
    C --> D["按节提取正文"]
    D --> E["清洗<br/>去页眉页脚 / 过滤矢量乱码"]
    E --> F["按内容标记再切<br/>例题 / 实验 / 练习"]
    F --> G["打标<br/>grade / book / chapter / section"]
    G --> H["增量入库<br/>按文件名跳过已存在"]

    K["知识点<br/>1267 文档"] --> H

    H --> I["RAGFlow DeepDoc 解析<br/>+ 智谱 embedding-3"]
    I --> J[("Elasticsearch<br/>3147 chunks")]

    J -.->|检索| L["solver.retrieve()"]
```

**关键细节**：教材 PDF 的目录排版在初中和高中完全不同——

| | 初中 | 高中 |
|---|---|---|
| 页码位置 | 内嵌在标题行（`力……………1`） | 独立右列 |
| 章名/节名 | 一行 | 分两行 |

解析器用「视觉行 + 按 x 分列 + 自适应回退」统一处理，详见 `tools/survey_textbooks_v5.py`。

---

## 4. 门控决策流程

```mermaid
flowchart TD
    A["请求进入<br/>dialog_service.async_ask()"] --> B{"search_config['grade']<br/>存在?"}
    B -->|是| C["用请求级 grade"]
    B -->|否| D{"存在<br/>default_grade?"}
    D -->|是| E["用 default_grade"]
    D -->|否| F["不生成门控<br/>走通用不过滤逻辑"]

    C --> G["_build_subject_grade_gate()"]
    E --> G
    G --> H["生成 manual filter<br/>logic=and<br/>[{op:=,key:grade,value:八年级},...]"]
    H --> I["串联调用<br/>apply_meta_data_filter()"]
    I --> J["元数据 → doc_ids"]
    J --> K{"doc_ids 为空?"}
    K -->|是| L["返回 ['-999'] 哨兵"]
    K -->|否| M["用 doc_ids 收窄候选集"]
    L --> N["零召回<br/>不降级为无过滤"]
    M --> O["只召回允许学段内内容"]
    F --> P["通用检索"]
```

**为什么「串联」而不是「合并进原 filter」**

> 上游的 `meta_data_filter.method` 可能是 `auto` / `semi_auto`，这两种模式下 `manual` 列表不会被消费。直接合并会静默失效，所以再调一次 `apply_meta_data_filter()`。

**为什么空结果返回 `-999`**

> 若返回空列表，下游可能理解成「没有过滤条件」而放开检索。用非法 doc_id 保证语义是「命中 0 条」——**宁可零召回，不可全召回**。

---

## 5. 两条作答链路

```mermaid
flowchart TD
    Q["问题 + 学段"] --> R["RAGFlow 检索<br/>（已门控）"]
    R --> M["模型库匹配"]
    M --> E["LLM 抽参<br/>JSON mode"]

    E --> D{"抽取出<br/>表达式/方程?"}
    D -->|"是"| C{"本地计算<br/>成功?"}
    D -->|"否<br/>（refuse）"| CON{"检索有内容?"}

    C -->|"成功"| A1["讲解数值<br/>（工具结果为准）"]
    C -->|"失败<br/>（变量缺失等）"| CON

    CON -->|"有"| A2["概念讲解<br/>（用检索片段）"]
    CON -->|"无"| R2["拒答<br/>（说明原因）"]

    A1 --> OUT["流式输出"]
    A2 --> OUT
    R2 --> OUT
```

**三条兜底**：

| 情况 | 行为 |
|---|---|
| LLM 主动说「算不了」 | 若有检索内容 → 概念讲解 |
| LLM 给了公式但变量缺失 | 若有检索内容 → 概念讲解（不报错） |
| 检索服务不可用 | 降级为纯模型库作答，UI 明确告知「缺少原文佐证」 |

---

## 6. 数据规模与指标（当前）

| 项 | 数值 | 来源 |
|---|---|---|
| 知识库 | 2037 文档 / 3147 chunks | 知识点 1267 + 教材 770 |
| 模型库 | 79 模型 / 263 方程 | `kb_models/models.json` |
| 跨年级泄漏率 | 58.8%（无门控）→ 0.0%（有门控） | `kb_models/eval_report.json` |
| 纯检索 Recall@5 | 68.9% | 同上 |
| 解题正确率 | 100%（90/90） | 同上 |
| 单题端到端 | 约 4.8s（LLM 占 ~75%） | `eval_easy.py` 实测 |

---

## 7. 代码地图

| 关注点 | 位置 |
|---|---|
| 门控注入点（唯一的上游修改） | `api/db/services/dialog_service.py::_build_subject_grade_gate` |
| 检索编排 | `mvp/solver.py::retrieve` / `_prepare` |
| AST 白名单求值 | `mvp/solver.py::compute` |
| sympy 方程组 | `mvp/solver.py::solve_equations` |
| 分学段讲解 prompt | `mvp/solver.py::build_explain_system` / `build_concept_system` |
| 流式输出 | `mvp/solver.py::explain_stream` + `mvp/app.py::render_tutor` |
| 教材解析 | `tools/survey_textbooks_v5.py` |
| 教材切片 | `tools/build_textbook_chunks.py` |
| 模型库扩充 | `tools/expand_equations.py` |
| 评估 | `eval_real.py`（102 题）/ `eval_easy.py`（101 题） |
