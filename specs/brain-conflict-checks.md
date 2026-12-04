# BRAIN-11/12/13/14：稿件数据一致性、引用证据、实验冲突与跨论文矛盾候选

关联 `BRAIN-11`、`BRAIN-12`、`BRAIN-13`、`BRAIN-14`、`WRITE-10`，部分复用 `MATRIX-05`。本切片只读、按请求计算，不迁移表结构、不落库任何发现或候选。BRAIN-12/13/14 是确定性规则；BRAIN-11 只让现有模型网关提出候选，服务端逐字核对引文，候选永远不是事实。

## 1. 问题、目标、范围与非目标

研究生需要同时核对三类容易出错的信息：稿件里的数字是否和已登记实验一致、稿件的断言是否有可用证据、同一项目里两条实验是否在相同条件下给出矛盾结果。跨论文的“结论矛盾”只能作为候选，不能由模型直接判定。

目标：

- 在一个项目级只读接口内返回 BRAIN-13、BRAIN-14、BRAIN-12 的确定性发现，按类型分组，带精确位置、来源 ID、严重度和“为什么不确定”。
- 提供一个显式选择论文的模型候选接口（BRAIN-11）。每条候选必须引用两篇不同论文中真实文本块的逐字引文，服务端核对失败即丢弃并计数。
- 有界输入与结果，空状态显式，UTC 时刻，项目内 viewer 可读、非成员 404、归档项目仍可读，响应 `Cache-Control: private, no-store`。

非目标：

- 不判断论断语义是否真的被引文支持；只判断引用/证据是否可用，语义支持仍需人工核查。
- 不执行实验、不推算缺失值、不运行外部执行器、不调用付费真实 API。
- 不新增持久化表、迁移或后台任务；发现和候选都在请求内计算。
- 不把模型候选提升为事实，也不提供“已确认”状态。

## 2. 用户场景与行为

项目页新增“矛盾与证据检查”面板。面板加载后读取确定性发现，按“稿件与数据 / 引用与证据 / 实验之间”分组显示。每条发现显示严重度、类型、位置、来源和“为什么不确定”。成员可额外选择 2–10 篇已解析论文，点击“提出矛盾候选”，结果逐条标“待人工确认 / 候选，不是事实”。

状态：

- 加载中：显示“加载中…”。
- 错误：显示服务端错误与重试按钮。
- 空：按原因显示“项目还没有稿件”“还没有实验记录”“没有可核对的数字”“没有发现需要人工核查的问题”等，不伪造发现。
- 有发现：列表 + 各类型计数。
- 模型候选：未选择足够论文时按钮禁用；模型未配置、上游失败或输出不合法时显示对应错误；成功但无有效候选时显示空状态。
- 归档项目：仍可查看确定性发现；模型候选沿用成员写权限，归档时不可调用。

角色权限：

- viewer：读取确定性发现与历史候选结果（候选按请求计算，不存历史）；不能调用模型候选。
- member/admin/owner：读取；活跃项目可调用模型候选。
- 非工作区成员：404，与不存在不区分。

## 3. 数据与接口

### 3.1 确定性发现接口

`GET /api/v1/projects/{project_id}/conflicts`，查询参数 `question_id`（可选 UUID）。只读，viewer 可用，`Cache-Control: private, no-store`，返回 UTC `generated_at`。

稿件范围：项目中每份研究问题的最新稿件版本；指定 `question_id` 时只取该问题。最多 10 份稿件，按 `created_at, id` 排序。

实验范围：项目最近 200 条实验运行，按 `created_at desc, id desc` 排序。只用 `outcome=completed` 的运行参与数值匹配与冲突比较。

发现上限 50 条，提取断言/数字上限 200 条，论文/运行选择另有上限。超限时 `truncated=true`，不静默丢弃；`empty_reasons` 列出为空的原因。

响应字段（要点）：

- `findings[]`：`id`、`category`（`manuscript_data|citation|experiment_run`）、`type`、`status`、`severity`、`message`、`why_uncertain`、`manuscript`、`location`、`claim`、`recorded[]`、`source_ids[]`、`reasons[]`。
- `counts`：总数与各 category/status 计数。
- `bounds`：`max_papers=10`、`max_claims=200`、`max_findings=50`、`max_runs=200`。
- `rounding`：`method=half_up`、`basis=claim_decimal_places`。
- `claims_extracted`、`runs_considered`、`manuscripts[]`。

确定性排序：先 category（稿件数据、引用、实验），再 type、稿件版本、文本偏移、来源 ID。相同输入总返回相同顺序。

### 3.2 BRAIN-13：稿件数字与实验数据

从当前稿件版本的 `outline` 和 `draft` 提取：

- 指标断言：项目已登记实验指标名后的最近数字，如 `准确率 87.5%`、`F1 = 0.81`。只识别项目实验里真实出现过的指标名；未登记的名字不猜。数字取指标名后 40 字符内最近数字，否则取前 40 字符内最近数字。
- 样本量：`样本数 1000`、`n = 1000`、`1000 个样本`，与登记名 `n/sample_size/samples/样本数/样本量` 的指标比较。
- 图表引用：`表 2`、`Table 2`、`图 3`、`Figure 3`。平台没有图表来源登记，因此一律 `unverifiable`，原因写明，不猜内容。

比较规则：

- 指标名与单位先做 NFKC、去首尾空白、`casefold`。`%`、`％`、`percent`、`百分比` 规约为 `percent`。
- 只与 `completed` 运行比较。断言单位非空时必须与运行单位规约后相等；断言未写单位时，若同一指标存在多个非空单位，标 `unverifiable/unit_ambiguous`，不猜。
- 舍入：按断言小数位数，对记录值使用 `ROUND_HALF_UP` 舍入后再比较。整数断言按 0 位小数。
- 任一 completed 运行的记录值舍入后相等 → `match`（info）。存在记录但全部不等 → `mismatch`（high），`recorded[]` 给出最多 5 条对比值。没有可用记录 → `unverifiable`（warning），绝不补值。
- `source_ids` 含所引用运行 ID；`recorded[]` 含 run_id、title、metric、unit、value、outcome。

### 3.3 BRAIN-14：断言引用与证据

逐句扫描稿件 `outline` 和 `draft`，跳过 Markdown 标题行和引用条目行。断言句需长度 ≥12，含断言词（如 优于/高于/低于/显著/表明/证明/显示/提升/降低/达到/支持/outperform/improve/significant/show/suggest 等）。上限 200 条断言。

对每个断言句：

- `[[cite:key]]`：
  - 键不在版本保存的 citations 中 → `unsupported_citation`，`nonexistent_reference`，high。
  - 键存在但状态不是 `current`（换版、重解析、来源删除）→ `unsupported_citation`，`stale_source`，warning。
  - 键存在且 `current`，但被引论文存在矩阵单元格且所有单元格都没有 `source` → `unsupported_citation`，`matrix_cell_without_evidence`，warning。
  - 其余视为有可用引用关联；关系存在不等于语义支持。
- 数字引用如 `[12]`：稿件内容没有可解析的参考文献表，无法定位 → `unsupported_citation`，`numbered_marker_unresolved`，warning。
- 完全没有引用标记 → `missing_citation`（无引用），info。

“有引用但证据不足”与“无引用”用不同 `type/status` 区分。每句最多一条发现，`reasons[]` 汇总所有问题。

### 3.4 BRAIN-12：实验之间结果冲突

候选运行对：两条 `completed` 运行至少共享一个同名同单位指标。数据集身份按以下规则判断：

- 两侧都有 `dataset_input_id` 时，必须相等。
- 否则比较规范化后的 `dataset_version` 文本（去首尾空白、`casefold`）；任一为空视为无法确认。

配对后：

- 数据集不同或无法确认，或协议字段（`commit`、`environment`、`environment_input_id`、`parameters`）有差异 → `run_incomparable`（info），`reasons[]` 列出 `dataset` 或差异字段。未绑定环境版本也列入差异。
- 数据集与协议一致且指标值不同 → `run_conflict`（warning）。
- 协议一致且指标值不同 → `run_conflict`（warning）。比较前对数值按 6 位有效数字舍入（`ROUND_HALF_UP`）；舍入后相等视为一致，不报冲突。种子可以不同，记录在 `recorded[]` 供人工判断。
- 指标值为有限数；非有限或缺失不参与比较，不补值。

`source_ids` 为两条运行 ID。比较只说明“相同登记条件下记录值不一致”，不代表复现失败或优劣。

### 3.5 BRAIN-11：跨论文矛盾候选

`POST /api/v1/projects/{project_id}/conflict-candidates`，请求：

```json
{"paper_ids": ["<uuid>", "<uuid>"]}
```

- 2–10 个不重复论文 ID；必须属于该项目当前有解析文本的版本，否则 404；少于 2 篇可用论文返回空状态且不调用模型。member 及以上可用；viewer 403；归档项目 409。
- 服务端只用数据库里的当前解析块、矩阵单元格构建语料，绝不接受客户端语料。语料有界（单篇 6000 字符、总量不超过上下文限制）。
- 模型系统提示要求只提出候选，每条候选是两篇不同论文、主题和“为什么不确定”；每条断言必须带该论文 `<excerpt>` 中的逐字引文。
- 服务端验证：论文 ID 必须在语料中；引文去掉首尾空白后必须是该论文某个真实文本块的子串（允许空白折叠）。两个断言必须来自不同论文。任一引文核对失败 → 丢弃该候选并累计 `dropped_quotes`；两断言同论文 → 丢弃并累计 `dropped_candidates`。
- 每条输出候选固定：`certainty="candidate"`、`confirmation_status="pending_review"`、`severity="warning"`，`why_uncertain` 由模型给出（缺失时用服务端固定说明），不得写成结论。
- 模型未配置 → 503 `model_not_configured`；上游超时/不可用/繁忙/拒绝/非法 JSON → 对应既有错误码；调用计入 `model_calls`，沿用 `summary` 类型（无迁移）。
- 成功但无有效候选 → `status="completed"`、`empty_reason="no_valid_candidates"`，并给出丢弃计数。

### 3.6 有界与时间

- 论文选择 ≤10；确定性稿件 ≤10；断言/数字 ≤200；发现/候选 ≤50；运行 ≤200。
- 所有返回时刻为带 UTC 时区的 ISO 8601；`generated_at` 在请求内生成。
- 不使用客户端提供的数字、引文或结论。

## 4. 验收标准

- Given 稿件写“准确率 87.5%”且已完成运行准确率为 87.5%，When 读取发现，Then 有 `numeric_claim/match`，位置含章节、句偏移和来源运行 ID。
- Given 记录值 90.0，Then 出现 `mismatch` 并列出对比值；Given 无已完成记录，Then `unverifiable` 且 `recorded=[]`，不出现猜测值。
- Given 断言“方法显著优于基线”且无引用标记，Then `missing_citation`；Given `[[cite:key]]` 指向不存在键，Then `nonexistent_reference`；Given 键存在但论文矩阵单元格无 source，Then `matrix_cell_without_evidence`；Given 来源已删除/换版，Then `stale_source`。
- Given 两条完整运行同协议、同数据、同指标，值 0.8 与 0.8001，Then `run_conflict`；值 0.8 与 0.8000001（6 位有效数字舍入相等），Then 不报冲突；Given 参数或环境不同，Then `run_incomparable` 且列出差异；Given 数据集不同或无法确认，Then `run_incomparable` 且 `reasons` 含 `dataset`。
- Given 模型返回一条真实引文和一条伪造引文，Then 只返回真实候选，`dropped_quotes=1`，候选状态为 `pending_review`。Given 模型输出非法 JSON 或上游 500，Then 502；Given 529，Then 503。
- Given 新稿件版本，Then 发现绑定新版本 ID/版本号；旧版本不被改写。
- Given viewer、outsider、跨项目论文，Then viewer 可读、outsider 404、跨项目 404；模型候选 viewer 403 且不调用模型。
- Given 超过 10 篇选择、超过 200 条数字，Then 422 或 `truncated=true`，不静默截断。
- 响应 `Cache-Control: private, no-store`；所有时刻带 UTC 时区。

## 5. 技术决策与风险

- 不新增表：发现/候选按请求计算，避免迁移和过期事实；代价是无法保存人工确认结果。
- BRAIN-13 只识别项目已登记指标名，避免把年份、页码、引用号误报为数据不一致；代价是未登记指标无法核对，显式标 unknown 而不是 mismatch。
- BRAIN-14 是引用可用性检查，不做语义蕴含判断；矩阵证据检查是启发式，UI 必须展示“为什么不确定”。
- BRAIN-12 的“协议一致”使用登记字段，不推断真实实验等价；不同种子仍提示人工判断。
- BRAIN-11 使用现有模型网关和假夹具；没有付费调用。逐字引文只证明文字存在，不证明两篇论文真的矛盾。
- 风险：中文数字/单位表达多样，首版只覆盖文中列出的模式；后续需标注集评估误报率。

## 6. 实施计划与完成定义

1. 新只读模块和路由：确定性提取、比较、排序、边界与空状态。
2. 模型候选：语料构建、提示、服务端引文核对、丢弃计数和错误映射。
3. 前端面板：分组、证据链接、严重度、“为什么不确定”、候选选择与状态。
4. 后端 pytest：数字匹配/不一致/不可核对、缺失引用与证据不足、运行冲突/不可比、引文校验/丢弃/异常、版本绑定、权限隔离、边界/UTC/不伪造。
5. Playwright e2e：不一致稿件+运行显示 mismatch；缺引用显示发现；候选显示“待人工确认”；空/错误状态。
6. 更新 `specs/README.md`、`specs/REQUIREMENTS.md`，填静态检查证据。

完成定义：本地 `compileall`、`check_requirements`、`npx tsc --noEmit` 通过；测试与 e2e 已编写但不要求本地运行；无迁移、无持久化、无真实付费模型调用。

## 7. 验收证据

- 2026-12-03 本地静态检查通过：`python -m compileall -q backend scripts/e2e.py`；`python scripts/check_requirements.py` 输出 `requirements: 152 ids, 152 rows, 0 problems`；`web && npx tsc --noEmit` 无错误。`scripts/spec_graph.py --check` 仍报告既有的 `047` 未入图与 HOME-07 未完成提示，与本次改动无关。
- 新增 `backend/tests/test_conflicts.py`（数字匹配/不一致/不可核对、样本量、图表引用、版本绑定、缺失/不支持引用、运行冲突/不可比/舍入、引文校验与丢弃、模型非法输出与上游异常、权限隔离、边界与 UTC）和 `web/e2e/conflicts.spec.ts`（不一致稿件+运行、缺引用、候选不确定性标签、空/错误状态）。
- 后端 pytest 与本机 Playwright 按任务约定未在本地运行；远端 PostgreSQL、Chromium 与假模型验收待补。
