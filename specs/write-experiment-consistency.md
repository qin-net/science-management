# WRITE-10：实验数据一致性（排序断言、全表、跨章节数字与人工确认）

- 状态：进行中
- 需求映射：`WRITE-10`（实验数据一致性）、`BRAIN-13`（稿件与数据不一致）。
- 依赖：[024](./024-p1-writing-workspace.md)（不可变稿件版本、大纲/草稿、章节与权限）、[032](./032-p2-experiment-runs.md)（不可变实验运行与指标）、[brain-conflict-checks](./brain-conflict-checks.md)（BRAIN-13 首切片：已登记指标、样本量、图表引用的确定性核对）、[047](./047-p2-mock-review-committee.md)（模型网关、调用记账、错误契约）。
- 决策：本切片在 BRAIN-13 首切片之上补齐比较运算符与排序关系、整表一致性、跨章节数字、图表编号和人工确认工作流；所有规则按请求计算，报告不落库；确认状态只存在浏览器 `localStorage`，服务端持久化需要后续迁移，本切片不伪造持久化。

## 1. 问题、目标、范围 / 非目标

**问题**：稿件里的数字经常出现在三类互相牵连的位置：正文断言（“我们的准确率高于基线”“F1 至少 0.81”）、结果表格（方法 × 指标）和不同章节（摘要、引言、结果、结论）。只核对“某个指标名后的一个数字”会漏掉方向相反的排序断言、表格单元格抄错、摘要与结果不一致以及图表编号引用错误。作者需要一份逐条可定位、可解释、可人工确认的清单，而不是一个分数。

**目标**：

- 新增按稿件版本绑定的只读报告 `GET /projects/{project_id}/manuscripts/{manuscript_id}/experiment-consistency`，可选 `version` 查询参数；同时提供 `POST` 版本以启用一次可选模型审查。
- 解析带比较运算符的数字断言（`>`、`<`、`≥`、`≤`、`≈`、`between`、`优于/高于/低于/outperform` 等），并与同项目已登记 `completed` 运行指标比较。指标、数据集、方法能唯一确定时才比较；有歧义一律 `unverifiable`，绝不猜测。
- 解析 Markdown 管道表格，逐单元格核对列名、行名、数值、单位与声明的排序；不一致给出表序号、行列坐标和标签。
- 比较摘要、引言、结果、结论中的同一指标数值；核对图/表编号的定义、引用、重复与断号。
- 可选一次模型调用，只找确定性规则之外的定性矛盾；每条意见必须带指定章节的逐字原文；无法核对的意见丢弃并计数；不输出分数、概率或录用可能性。
- 人工确认以显式响应状态 + 客户端 triage 实现：每条发现返回稳定 ID 和 `confirmation_status="pending"`，报告声明 `confirmation.mode="client_local"`、`server_persisted=false`。服务端不保存确认结果。

**非目标**：

| 不做 | 原因与去向 |
| --- | --- |
| 新增表、迁移或后台任务 | 本任务禁止迁移；发现按请求计算，确认状态只存在客户端 |
| 从正文自动推断实验条件等价 | 只使用登记的指标、数据集标识、运行标题与协议字段；不确定就标 `unverifiable` |
| 判断定性断言在语义上是否成立 | 模型意见只是候选，必须人工确认；逐字引文只证明文字存在于该版本 |
| 输出质量分数、录用概率、排名 | 需求禁止伪精确；只给类别化严重度和可核对问题 |
| 覆盖非 Markdown 表格、图片 OCR 或复杂合并单元格 | 首版只解析 GFM 管道表格；复杂排版标记为不可核对 |
| 让客户端提供实验数值或正文语料 | 服务端只读取本项目不可变版本与运行记录 |

## 2. 用户场景与行为

### 2.1 页面流程

写作工作区在存在稿件版本时显示“实验数据一致性”面板（`data-testid="experiment-consistency-panel"`）：

1. 面板挂载后自动请求当前版本（`GET .../experiment-consistency?version=N`），显示检查中、错误重试和空状态。
2. 用户可切换版本；切换后旧报告清空，重新请求新版本。报告带 `data-version`。
3. 用户可勾选“包含 AI 辅助的定性矛盾审查”（`data-testid="experiment-consistency-include-model"`），再点击“运行一致性检查”（`data-testid="experiment-consistency-run`），以 `POST` 带上 `version` 与 `include_model`。
4. 报告分组显示：数字与排序断言、表格、跨章节数字、图表编号、AI 辅助。每条显示严重度、状态、位置、原句、已登记记录、表单元格坐标或逐字证据。
5. 每条发现有一个客户端确认状态：`待确认`、`已确认`、`已忽略`（`data-testid="experiment-consistency-triage"`）；状态写入 `localStorage` 键 `researchos:experiment-consistency-triage:{manuscript_id}:{version_no}`。
6. 面板固定显示“确认状态只保存在此浏览器，不会写入服务器；跨设备持久化需要后续迁移”，不把本地状态描述为服务端状态。

状态：

- 加载中：显示“正在检查…”。
- 错误：显示服务端错误与“重试”按钮。
- 空：按 `empty_reasons` 显示“当前版本没有可核对的正文”“项目还没有已完成的实验运行”“没有可解析的表格”“没有可比较的章节数字”“未发现不一致”。
- 报告不可用（当前版本为空或版本不存在）：`available=false`、`reason` 明确，所有规则覆盖为 `not_checkable`。
- 模型：未启用时显示“只运行确定性检查”；模型失败显示中文错误；成功但无有效意见显示空状态；丢弃计数显式可见。
- 归档项目：确定性报告与模型报告都可读（模型只追加一条调用记录，不改稿件）；非成员 404。

### 2.2 角色权限

| 角色 / 状态 | 行为 |
| --- | --- |
| viewer、member、admin、owner | 可读取确定性报告；可请求可选模型报告 |
| 非工作区成员或不存在的工作区 | 404，不泄露稿件是否存在 |
| 稿件属于其他项目 | 404 |
| 项目已归档 | 可读；不修改稿件内容，仅模型调用追加审计行 |
| 当前版本大纲与草稿都为空 | 200，`available=false`，`reason` 明确；即使 `include_model=true` 也不调用模型 |

### 2.3 人工确认

- 服务端响应不保存确认状态。每条发现返回 `confirmation_status="pending"`；报告返回 `confirmation` 对象，说明模式为 `client_local`、`server_persisted=false`、允许的 triage 状态为 `pending/confirmed/ignored`。
- 客户端按发现 ID 保存 triage；同一版本重复请求得到相同稳定 ID，因此状态可复用。版本变化后使用新的 localStorage 键，旧状态不显示。
- 未来的服务端持久化需要新增确认表与迁移（例如按 `version_id + finding_id + user_id` 唯一）；本切片明确不实现，也不能用客户端状态冒充服务器状态。

## 3. 数据与接口

### 3.1 接口

- `GET /api/v1/projects/{project_id}/manuscripts/{manuscript_id}/experiment-consistency?version=N`
  - `version` 可选，1 ≤ N ≤ 2147483647；缺省使用 `manuscripts.latest_version`。指定不存在的版本返回 404；缺省且无版本行返回 200 不可用报告。
- `POST /api/v1/projects/{project_id}/manuscripts/{manuscript_id}/experiment-consistency`
  - Body：`{"version": 3, "include_model": false}`。`version` 可为 `null`；`include_model` 为严格布尔，缺省 false。多余字段或类型错误返回 422。
  - `include_model=false` 时与 GET 结果相同；`true` 时先运行全部确定性规则，再调用一次模型。
- 两个接口都只读稿件；响应头 `Cache-Control: private, no-store`；`generated_at` 为请求内生成的 UTC ISO 8601。

数据范围：

- 稿件：必须属于路径中的项目；只读取指定版本保存的 `title`、`outline`、`draft`。
- 运行：同项目最近 200 条 `experiment_runs`（`created_at desc, id desc`）。用于识别指标名时包含全部运行；数值比较只使用 `outcome=completed`。
- 方法身份：运行记录没有独立方法字段时使用 `title`（并接受首段 `:`/`：`/`-`/`—` 前的标签作为别名）；也容忍历史记录里的 `method`/`model`/`approach` 字段。
- 数据集身份：`dataset_input_id` 优先；否则规范化 `record.dataset_version`。两者都为空时视为“未知数据集”，同一未知组可比较，但仍不推断为同一次实验。

### 3.2 数字与排序断言

从 `outline` 和 `draft` 的非表格、非标题行逐句提取（跳过 Markdown 标题行、引用条目行和管道表格行）：

- 指标值断言：项目已登记指标名后 40 字符内出现
  - 比较运算符：`>`、`<`、`≥`、`≤`、`≈`、`大于/小于/高于/低于/不少于/至多/约等于` 等；
  - 区间：`between A and B`、`介于 A 和 B 之间`、`A 到 B`；
  - 等值：`=`、`为`、`是` 或指标名后紧邻数字（如 `准确率 87.5%`）。
  - 紧随指标名的“提升/降低/增加/减少 X”视为差值陈述，不当作指标绝对值，避免误报。
- 样本量断言：`样本数 1000`、`n = 1000`、`1000 个样本`，与登记名 `n/sample_size/samples/样本数/样本量` 比较。
- 排序断言：同一句出现两个可识别的方法/数据集实体和比较词，如“我们的准确率高于基线”“Ours outperforms Baseline on F1”。
  - 实体解析：运行标题别名（规范化、去首尾空白、casefold）或明确的 `ours/our method/我们/本文/proposed` 与 `baseline/基线/对照` 指代词；无法解析为唯一方法时 `unverifiable/method_ambiguous`，不猜。
  - 指标解析：句中必须出现已登记指标名；没有指标名则不做数值比较。
  - 数据集解析：句中出现数据集标签时过滤；否则若候选运行有多个不同数据集身份则 `unverifiable/dataset_ambiguous`。
  - `优于/好于/outperform/better` 的方向由指标名语义决定：损失/错误/延迟/困惑度/时间/成本等越低越好，准确率/F1/AUC/精确率/召回率/BLEU/分数等越高越好；无法判定方向时 `unverifiable/direction_ambiguous`。`高于/大于/>` 按字面数值比较。
- 比较规则：
  - 单位先做 NFKC、去首尾空白、casefold；`%`、`％`、`percent`、`百分比` 统一为 `percent`。
  - 断言未写单位而同指标登记了多个非空单位 → `unverifiable/unit_ambiguous`。
  - 等值与区间边界按断言小数位 `ROUND_HALF_UP` 舍入后比较；`>`/`<` 等严格不等式使用原始记录值；`≈` 使用断言精度半个单位或相对 0.1% 的较大容差。
  - 所有兼容记录都满足 → `match`（info）；全部不满足 → `mismatch`（high）；部分满足 → `unverifiable/values_disagree`（warning）。没有 `completed` 记录 → `unverifiable`，不补值。
  - `recorded[]` 最多 5 条，含 `run_id`、`run_title`、`method`、`dataset`、`metric_name`、`metric_unit`、`value`、`outcome`、`seed`。
- 首切片兼容：未登记指标名不提取；图表引用仍单独由编号规则处理。

### 3.3 表格一致性

- 解析 GFM 管道表格：表头行 + 分隔行（`---`/`:---:`）+ 数据行；最多 50 张表；首列是行标签，其余列是指标列。表头可含单位，如 `准确率 (%)`、`F1`、`Latency (ms)`。
- 表标题：表格前最近的非空行匹配 `表 N` / `Table N` 时记录表号与标题；没有标题时表号为空但仍有内部序号。
- 列检查：列名规范化后必须是项目运行里出现过的指标名；未登记 → `table_column/unverifiable/column_not_registered`。
- 行检查：行标签必须唯一匹配运行标题/方法别名；不匹配 → `table_row/unverifiable/row_not_registered`。
- 单元格检查：解析数字（允许 `87.5%`、`87.5 ± 0.2` 取第一个数、`—`/`N/A` 跳过）。按行方法 + 列指标 + 统一单位找到 `completed` 运行；数据集有歧义时不猜。
  - 全部兼容记录按单元格小数位舍入后等于单元格值 → 一致，不产生发现；
  - 全部不等 → `table_cell/mismatch/value_mismatch`（high），`table` 字段给 `index/number/caption/row/column/row_label/column_label/cell_value`；
  - 部分相等 → `unverifiable/values_disagree`；无记录 → `unverifiable`。
  - 单位明确且无兼容单位 → `unverifiable/unit_mismatch`；未写单位且同指标多个单位 → `unit_ambiguous`。
- 排序检查：仅当表标题出现“按 X 升序/降序”“sorted by X asc/desc”“↑/↓”时执行。取 X 对应指标列，按记录值为每个可解析行标签排序，与稿件的行顺序比较；不一致 → `table_sorting/mismatch`（warning），给出首个不一致的行坐标。无法解析行或记录有歧义 → `unverifiable/sort_unverifiable`。
- 表格报告 `tables[]` 给出每张表的序号、表号、标题、位置、行列数、已检查单元格与不一致计数，保证“整表已检查”可见。

### 3.4 跨章节数字与图表编号

- 章节识别：Markdown 标题别名映射到 `abstract`（摘要/Abstract）、`introduction`（引言/Introduction）、`results`（结果/Results/Experiment/Evaluation）、`conclusion`（结论/Conclusion/Conclusions），其余为 `body`。没有标题时使用来源名。
- 对等值数字断言，按（类别、指标名、单位）分组；同一指标在至少两个上述章节出现且舍入后数值不同 → `cross_section_number/mismatch`（high）。证据列出各章节值与原句；位置取第二处。只在 `abstract/introduction/results/conclusion` 间比较，避免方法章节的普通数字误报。
- 图表编号：图/表标题（行首 `图 N`、`表 N`、`Figure N`、`Table N` 后接分隔或文字）与正文引用分开统计：
  - 重复标题号 → `duplicate_caption`（warning）；
  - 正文引用没有对应标题 → `missing_caption`（warning）；
  - 编号断号 → `numbering_gap`（info，最多展开到 200）。
  - 引用与标题均在当前版本内，不跨版本、不读取图片内容。

### 3.5 可选模型审查

- 只在 `include_model=true` 且版本有正文时调用一次模型；输入仅该版本的标题、大纲和草稿，标注版本号，不发送实验数值以外的项目数据。确定性检查已经覆盖数值/表格/编号，提示词只要求定性矛盾（例如正文声称“普遍更好”但同一稿件表格显示部分更低、结论超出所述实验条件）。
- 模型输出固定结构：

```json
{"findings": [{
  "category": "qualitative_inconsistency",
  "severity": "high",
  "reason": "结果章节的结论与同稿件表格方向相反。",
  "suggested_fix": "改写该句或补充对应实验。",
  "section_id": "draft",
  "section_title": "草稿",
  "quote": "精确复制的原文片段"
}]}
```

- 服务端逐条校验：`section_id` 只能是本版本实际发送的 `outline`/`draft`；`section_title` 必须等于服务端标题；`quote` 非空且（允许空白折叠）是该 section 原文的精确子串；`reason`/`suggested_fix` 非空；`severity` ∈ `high/medium/low`；`category` 固定。任一不满足只丢弃该条并计入 `dropped_model_findings`；被丢弃的引文不出现在响应任何字段中。同一 `(section, offset, reason)` 重复只保留一条。
- 有效意见 `source="model"`、`ai_assisted=true`、`status="unverified"`、`confirmation_status="pending"`，`evidence` 带章节、标题、逐字引文和字符区间；不输出分数、概率、排名或录用可能性。
- 模型未配置 → 503；上游失败/非法 JSON 沿用现有错误码；模型调用计入 `model_calls`，沿用 `summary` kind（本切片无迁移）。

### 3.6 上限、排序与响应

- 上限：发现 200、提取断言 200、运行 200、表格 50。超限 `truncated=true`，`total_findings` 是截断前总数；不静默丢弃。
- 排序稳定：类别 `numeric → table → cross_section → numbering → model`，再按严重度 `high → warning → info`、来源 `rule → model`、章节顺序、字符偏移、表坐标、稳定 ID。
- 稳定 ID：由版本 ID、类型、章节、字符偏移、指标/表坐标/引文位置派生 `ec-` 或 `em-` 短哈希；同一输入重复请求得到相同 ID 和顺序。
- 响应字段：

```json
{
  "manuscript_id": "uuid",
  "question_id": "uuid",
  "version_id": "uuid",
  "version_no": 3,
  "available": true,
  "reason": null,
  "generated_at": "2026-12-03T12:00:00+00:00",
  "ai_assisted": false,
  "model": null,
  "usage": null,
  "findings": [{
    "id": "ec-abc123",
    "source": "rule",
    "category": "numeric",
    "type": "metric_comparison",
    "status": "match",
    "severity": "info",
    "message": "「准确率」稿件断言 > 80 与已登记运行一致。",
    "why_uncertain": "只核对数值和方向，不判断实验条件是否等价。",
    "location": {
      "section": "draft", "canonical_section": "results", "path": ["草稿", "结果"],
      "paragraph": 2, "char_start": 120, "char_end": 150,
      "sentence": "我们的准确率 > 80%。"
    },
    "claim": {
      "kind": "metric", "metric_name": "准确率", "metric_unit": "percent",
      "operator": ">", "value": 80.0, "value_end": null, "precision": 0,
      "left_label": "ours", "right_label": "baseline"
    },
    "recorded": [{
      "run_id": "uuid", "run_title": "Ours", "method": "Ours", "dataset": "eval-v1",
      "metric_name": "准确率", "metric_unit": "%", "value": 87.5,
      "outcome": "completed", "seed": 0
    }],
    "table": null,
    "evidence": [],
    "source_ids": ["uuid"],
    "reasons": [],
    "suggested_fix": null,
    "confirmation_status": "pending",
    "ai_assisted": false
  }],
  "counts": {
    "total": 1, "numeric": 1, "table": 0, "cross_section": 0, "numbering": 0, "model": 0,
    "by_status": {"match": 1}, "by_type": {"metric_comparison": 1},
    "by_severity": {"info": 1}
  },
  "bounds": {"max_findings": 200, "max_claims": 200, "max_runs": 200, "max_tables": 50},
  "coverage": [{
    "rule": "numeric_comparison", "label": "数字与排序断言",
    "status": "ran", "findings": 1, "note": null
  }],
  "tables": [{
    "index": 1, "number": 1, "caption": "主要结果", "section": "draft",
    "paragraph": 4, "rows": 2, "columns": 3, "cells_checked": 2, "mismatches": 0
  }],
  "total_findings": 1,
  "truncated": false,
  "empty_reasons": [],
  "claims_extracted": 1,
  "runs_considered": 1,
  "dropped_model_findings": 0,
  "confirmation": {
    "mode": "client_local",
    "server_persisted": false,
    "triage_states": ["pending", "confirmed", "ignored"],
    "note": "确认状态只保存在浏览器 localStorage；跨设备持久化需要后续迁移。"
  }
}
```

## 4. 验收标准

- **W1 权限与隔离**：Given viewer、member、admin、owner，When 读取报告，Then 200；Given 非工作区成员或不存在项目，Then 404；Given 其他项目的稿件 ID，Then 404；Given 归档项目，Then 确定性报告 200。
- **W2 排序关系**：Given 运行 `Ours` 准确率 87.5%、`Baseline` 82.0%，稿件写“我们的准确率高于基线”，Then `metric_comparison/match`；写“低于基线”，Then `mismatch` 并列出两条记录。
- **W3 比较运算符**：Given 运行 F1 0.81，稿件写 `F1 > 0.8`，Then match；写 `F1 < 0.7`，Then mismatch；写 `F1 ≈ 0.81`，Then match；写 `F1 介于 0.8 和 0.85 之间`，Then match；`优于` 遇到无法判定方向的指标名，Then `unverifiable/direction_ambiguous`。
- **W4 歧义不猜**：Given 同指标存在两个不同数据集且稿件未写数据集，Then `unverifiable/dataset_ambiguous`，`recorded` 可展示来源但不给出单一结论；Given 两个不同方法且未写方法，Then `unverifiable/method_ambiguous`。
- **W5 全表单元格**：Given 表格 `Ours | 90.0 | 0.81` 而登记准确率 87.5、F1 0.81，Then 准确率单元格 `table_cell/mismatch`，`table.row=1`、`table.column=1`，F1 不报；未登记列 → `column_not_registered`；未登记行 → `row_not_registered`。
- **W6 表格排序**：Given 表标题“按准确率降序”但行顺序为 Baseline、Ours，而登记值 Ours 87.5 > Baseline 82.0，Then `table_sorting/mismatch` 并给首个不一致行坐标。
- **W7 跨章节数字**：Given 摘要在 `abstract` 写准确率 87.5、结果在 `results` 写 90.0，Then `cross_section_number/mismatch`（high），证据含两处原句和字符区间。
- **W8 图表编号**：Given 正文引用 `图 3` 但没有标题，Then `missing_caption`；Given 两个 `图 1` 标题，Then `duplicate_caption`；Given 缺号，Then `numbering_gap`。
- **W9 模型证据**：Given 模型返回一条真实原文引文和一条伪造引文，When `include_model=true`，Then 只保留真实意见、`dropped_model_findings=1`、意见带 `ai_assisted=true` 和精确字符区间，伪造引文不出现在响应中；Given 无有效意见，Then 空状态而不是错误。
- **W10 上限与稳定 ID**：Given 超过 200 条断言或发现，Then 返回 200 条、`truncated=true`、`total_findings` 为真实总数；同一版本重复请求得到相同 ID 序列。
- **W11 空状态**：Given 当前版本大纲和草稿为空，Then `available=false`、`reason` 明确、覆盖全部 `not_checkable`；`include_model=true` 也不调用模型。
- **W12 响应契约**：响应头 `Cache-Control: private, no-store`；`generated_at` 带 UTC 时区；不含分数、概率或录用可能性字段；每条发现 `confirmation_status="pending"`，报告声明 `server_persisted=false`。
- **W13 版本绑定**：Given 历史版本 2 和最新版本 3，When 指定 `version=2`，Then 报告只使用版本 2 内容且 `version_id/version_no` 指向 2；指定不存在版本 → 404；新版本不影响旧版本结果。

## 5. 技术决策与风险

- **确定性优先，模型只补充定性线索。** 数值、表格和编号可以机械核对，交给规则；模型只处理“文字之间说不通”的情况，并用逐字证据校验降低幻觉。
- **歧义即不可核对。** 方法、数据集或单位不能唯一确定时返回 `unverifiable` 而不是选一个最接近的运行，避免把猜测包装成结论。
- **表格只支持 GFM 管道表格。** 复杂合并单元格、图片表格和 Excel 粘贴格式可能解析失败；报告中显式记录表数量与单元格检查数，无法解析时覆盖为 `not_checkable`，不假装检查过。
- **不使用分数。** 严重度只有 `high/warning/info`，模型也只有 `high/medium/low`；这避免伪精确和排名误导。
- **不新增迁移。** 发现按请求计算，确认状态落在客户端。后续若需要跨设备确认，需要新增确认表和 API，并迁移；本切片明确不做。
- **模型调用有成本。** 只有显式 `include_model=true` 才调用一次；失败按既有错误契约暴露，不重试、不展示半成品。
- **风险：正则启发式误报。** 中文数字、范围表达和方法名称写法多样，首版只覆盖规格列出的模式；需要在真实稿件标注集上评估误报率，并允许通过 `why_uncertain` 与 triage 人工降噪。
- **风险：运行 title 不是可靠方法名。** 若作者把标题写成日期或实验编号，实体排序断言会落入 `method_ambiguous`；这是保守选择，后续可在实验记录中增加结构化方法字段（需要迁移）。

## 6. 实施计划与完成定义

1. 写本规格并登记 `specs/README.md`；更新 `specs/REQUIREMENTS.md` 的 WRITE-10 证据（保留 BRAIN-13 首切片说明）。
2. 实现纯函数引擎 `backend/researchos/manuscript_experiment.py`：句子/章节/表格/编号解析、比较与排序规则、跨章节检查、模型意见校验、稳定 ID、排序与上限。
3. 新增 `backend/researchos/api/experiment_consistency.py`：版本绑定、运行快照、GET/POST、模型调用、权限、UTC 与 `private, no-store`；在 `main.py` 注册路由。
4. 新增 `web/src/components/ExperimentConsistencyPanel.tsx`，挂载到写作工作区；类型追加到 `types.ts`，中文错误文案追加到 `api.ts`。
5. 新增 `backend/tests/test_write_experiment_consistency.py`（真实 PostgreSQL + 本地假模型）和 `web/e2e/write-experiment-consistency.spec.ts`。
6. 本地静态检查：`compileall`、`pyflakes`、`check_requirements`、`tsc --noEmit`、`git diff --check`。远端 pytest/Playwright 待协调者执行。

完成定义：本地静态检查通过；规格、接口、面板和测试一致；未运行远端数据库或浏览器套件时在验收证据中明确标注，WRITE-10 只标“进行中”。

## 7. 验收证据

2026-12-03：在 BRAIN-13 首切片语义之上新增版本级只读一致性报告、确定性引擎、可选模型审查与客户端确认工作流。

本地实际命令与结果：

- `python -m compileall -q backend` → 退出码 0。
- `python -m pyflakes backend/researchos/manuscript_experiment.py backend/researchos/api/experiment_consistency.py backend/tests/test_write_experiment_consistency.py` → 退出码 0。
- `python scripts/check_requirements.py` → `requirements: 152 ids, 152 rows, 0 problems`。
- `cd web && ./node_modules/.bin/tsc --noEmit` → 退出码 0（经由本机既有 node_modules，未改动仓库）。
- `git diff --check` → 退出码 0。

**远端 PostgreSQL pytest 与 Playwright 尚待协调者在 PostgreSQL/Chromium 环境执行；在获得通过记录前 WRITE-10 只标“进行中”。**
