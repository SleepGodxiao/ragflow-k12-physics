# K12 物理自适应辅导系统

> 面向初中到高中的物理 RAG 辅导系统。
> 两个硬约束：**不让八年级学生看到高中内容**，**数值不交给大模型算**。

本项目是 [RAGFlow](https://github.com/infiniflow/ragflow) 的垂直二开版本：复用其文档解析、向量化、混合检索与元数据 push-down 能力，在对话主链路上做 **45 行侵入式修改**实现学段门控，其余能力自研（模型库、求解引擎、分学段讲解、评估体系）。

---

## 它解决什么问题

| 问题 | 通用 RAG 的表现 | 本项目的解法 |
|---|---|---|
| **跨年级知识泄漏** | 八年级学生问「压强」，可能召回高三的「气体压强」 | 文档级元数据 + **检索前硬过滤**：越级内容进不了候选集，不是靠 rerank 降权 |
| **大模型算错数** | LLM 可能把 `10 × 3` 算成 `31` | LLM **只输出表达式与参数**，数值由本地 AST 白名单求值 / sympy 解方程组，结果可复现、可审计 |

---

## 架构

```mermaid
flowchart TD
    Q[学生提问] --> G{学段选择}
    G -->|元数据前置硬过滤| R[RAGFlow 混合检索]
    R --> C[候选片段<br/>只含所选学段及以下]
    C --> M[模型库匹配<br/>79 模型 / 263 方程]
    M --> E[LLM 抽取参数<br/>JSON mode]
    E --> L[本地计算<br/>AST 白名单 / sympy]
    L --> A[LLM 分学段讲解]
    C -.->|概念 / 定性题| A
    A --> O[流式输出]
```

---

## 两条作答链路

| 链路 | 触发条件 | 流程 |
|---|---|---|
| **计算题** | 能抽取出表达式或方程组 | 检索 → 匹配模型 → LLM 抽参 → **本地计算** → 讲解数值 |
| **概念 / 定性题** | 抽不出可计算量，但检索有内容 | 检索 → **用检索片段直接讲解** |

两条链路都有降级兜底：
- 检索服务不可用 → 降级为纯模型库作答，并在界面明确告知「缺少教材原文佐证」
- 计算失败但检索有内容 → 降级为概念讲解，而不是报错

---

## 评估数据（真实检索，非仿真）

**评估集**：102 题人工设计 + 101 题 LLM 生成交叉验证。

### 102 题人工评估集

| 指标 | 结果 |
|---|---|
| 跨年级泄漏率（无门控 / 有门控） | **58.8% → 0.0%** |
| 纯检索 Recall@5 | **68.9%** |
| 模型库匹配率 | **100%**（90/90） |
| 公式获取率（检索 ∪ 模型库） | **100%**（90/90） |
| 端到端解题正确率 | **100%**（90/90） |
| 陷阱题通过 | 11/11 |

> **口径说明**：泄漏率 0% 是结构性结果——门控把候选集限制在目标学段及以下，跨学段召回在结构上被排除，不是调优出来的。
> Recall 68.9% 是**纯检索**指标；系统靠模型库作为第二条独立通道，把公式获取率补到 100%。

### 101 题交叉验证（用「高三」跑，放开全部内容）

| 指标 | 结果 |
|---|---|
| 计算题可解率 | **67/67（100%）** |
| 概念题回答率 | **34/34（100%）** |
| 拒答 / 异常 | 0 / 0 |

> 计算题的参考答案由本系统求解器生成（`answer_source: solver`），因此这组数据只用于验证**可解性**，不计入正确率——避免循环论证。

---

## 关键技术点

**① 门控在检索层，不在生成层**

在 RAGFlow 的 `async_ask()` 里新增 `_build_subject_grade_gate()`，把 `grade` / `subject` 折成 `manual` 形态的元数据过滤条件，并**串联**一次 `apply_meta_data_filter()`。

> 为什么串联而不是合并进原有 filter：当上游的 `meta_data_filter.method` 为 `auto` / `semi_auto` 时，`manual` 列表不会被消费，直接合并会静默失效。

**② 阶梯检索**

`get_allowed_grades("九年级")` → `["七年级", "八年级", "九年级"]`，payload 用 `logic: "or"`，每个允许学段一个条件。

**③ 空结果用非法哨兵**

元数据过滤命中 0 条时返回 `["-999"]`，保证语义不退化成「无过滤」——**宁可零召回，不可全召回**。

**④ 本地计算的双引擎**

- 单表达式：AST 白名单求值（只允许 `Constant` / `Name` / `BinOp(+ - * / **)` / `UnaryOp` / 白名单函数，拒绝 `Attribute` / `Subscript` / `Lambda`，幂指数上限 10，**从不调用 `eval`**）
- 多步题：sympy 解方程组（自动补全未声明符号，多解时优先取唯一正值）

**⑤ 模型库含「范式」**

79 个物理模型、263 个方程。除主公式外，用 sympy **自动反解**出变形式（如 `p = F/S` → `F = Sp`、`S = F/p`），减少 LLM 抽取时的心算负担。

---

## 项目结构

```
mvp/            核心实现：solver.py（检索/求值/编排）、app.py（Streamlit 前端）、auth.py（权限）
kb_models/      模型库 models.json、评估集 eval_set.json、评估报告
tools/          数据管线与验证脚本（教材体检、切片、入库、检索验证）
docs/           决策日志与设计说明
api/ rag/ web/  RAGFlow 上游代码（保持原样，仅 dialog_service.py 有 45 行修改）
```

---

## 快速开始

```bash
# 1) 启动 RAGFlow（仓库自带 compose）
cd docker && docker compose -f docker-compose.yml up -d

# 2) 准备密钥
mkdir -p .secrets
echo "ragflow-xxxx" > .secrets/ragflow.key
echo "sk-xxxx"      > .secrets/deepseek.key

# 3) 启动前端
streamlit run mvp/app.py
```

**语料说明**：教材与知识点原文**不随仓库分发**（版权原因）。若需复现知识库，用 `tools/` 下的脚本处理自己的教材 PDF：

```bash
python tools/survey_textbooks_v5.py        # 解析目录、校准页码偏移
python tools/build_textbook_chunks.py --all # 切分为知识库文档
python tools/upload_textbook_kb.py          # 增量入库
```

---

## 测试

```bash
# 单元测试（零外部依赖，秒级）
python test_gate.py / test_solver.py / test_format.py / test_auth.py / test_app_smoke.py

# 端到端测试（需 RAGFlow + DeepSeek，约 60 秒）
python test_e2e.py

# 评估
python eval_real.py    # 102 题人工集
python eval_easy.py    # 101 题交叉验证集
```

当前：**214 个断言**全通过（178 单元 + 36 端到端）。

---

## 已知边界

1. **评估样本小**：102 题 / held-out 24 题，只够验证机制，不足以支撑统计显著性。
2. **Recall 68.9% 是纯检索指标**，不是系统能力上限——公式获取靠模型库补到 100%。
3. **教材版权**：教材原文不入库，公开仓库仅含代码、模型库与评估数据。
4. **单机演示定位**：未做并发压测；单题端到端约 4.8 秒（其中 LLM 生成占约 75%）。

---

## 文档

| 文件 | 内容 |
|---|---|
| [README_K12.md](README_K12.md) | 完整技术文档：设计原则、数据流、三级回退、分学段讲解 |
| [docs/architecture.md](docs/architecture.md) | 架构说明：时序图、知识库构建管线、门控决策流程 |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 决策日志：做过的取舍、放弃的方案、踩过的坑 |
| [kb_models/eval_report.md](kb_models/eval_report.md) | 102 题评估报告 |
| [kb_models/easy_eval_report.md](kb_models/easy_eval_report.md) | 101 题交叉验证报告 |

---

## 致谢

底层检索能力来自 [RAGFlow](https://github.com/infiniflow/ragflow)（Apache 2.0）。本仓库保留了上游的 `LICENSE` 与完整代码，仅对 `api/db/services/dialog_service.py` 等 3 个文件做了 45 行修改。
