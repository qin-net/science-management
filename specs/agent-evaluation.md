# Agent 执行优化与评测（AUDIT-09）

- 状态：进行中
- 需求映射：`AUDIT-09`（开发文档 §20.4 “Agent 执行优化与评测”）。
- 复用来源：实验运行/输入版本（specs/032–036）、不可变稿件版本（specs/001、S024）、组会（specs/010）、文献版本（成熟导入管线）。
- 依据：§20.4 的五类评测任务、冻结输入与确定性检查；报告保存模型、提示词、图、工具与输入版本及样本数；优化顺序为上下文裁剪/检索 → 缓存 → 模型路由 → 并行 → 有限重试；质量不得下降且成本/延迟改善才计为收益。

## 1. 问题、目标、范围

**问题**：项目已有模型调用、文献问答、矩阵写作、实验记录、组会和代码执行，但没有一个可冻结、可复核的评测集与报告。只部署 Langfuse/MLflow 并保存轨迹不能证明评测完成；若让 API 自行生成“观测结果”，报告就会包含伪造数据。

**目标**：

- 项目级评测数据集按任务类型分五类：`retrieval_qa`、`matrix_writing`、`experiment_repro`、`ppt_meeting`、`agent_flow`。
- 数据集内容以不可变修订保存；每个用例冻结输入引用（文献版本、稿件版本、实验运行、组会、数据版本、问题/提纲/目标文本）与期望证据、期望数值/字段、预算和 `no_answer` 标记。
- 每个用例和每个数据集修订都有确定性的 `input_sha256`；编辑必须创建新修订，旧运行仍绑定旧修订。
- 评测运行绑定一个冻结修订与候选配置（模型、提示词版本、图版本、工具版本、优化步骤顺序、样本数），状态为 `running/completed/failed/unavailable`。
- 运行结果只接受调用方**逐用例显式提交**；服务端不生成、不补造观测值，按 case key 幂等。
- 报告只包含服务端计算的确定性指标、每用例结果和版本信息；没有综合质量分或验收概率。
- 在同一冻结修订、相同样本数和相同已提交用例集合上比较基线/候选，并按文档门槛给出结论。
- Langfuse/MLflow 轨迹导出有真实适配器；未配置时报告明确 `configured_not_sent`，只有 2xx 成功才标记 `sent`，失败绝不伪造。
- viewer 只读，member 及以上写入；非成员 404；归档项目只读；所有响应 `private, no-store`。

**非目标**：

| 不做 | 原因 |
| --- | --- |
| 调用模型执行 Agent 或生成结果 | 结果必须由调用方提交；服务端只评分 |
| 语义评分、综合质量分、验收概率、接受率预测 | §20.4 要求关键项程序校验；单一分数会掩盖不可验证项 |
| 伪造或模拟轨迹后端、把失败报告为已导出 | 没有真实 Langfuse/MLflow 部署时返回 `configured_not_sent`；只有 2xx 成功才标记 `sent` |
| 自动决定用例是否完成 | `completed` 是显式提交的布尔值；缺失结果标为不可验证 |
| 跨修订比较、补齐缺失结果后比较 | 冻结样本必须一致，缺失结果不推断 |
| 执行实验、训练、检索或浏览器操作 | 属于其他能力；本切片只登记评测 |

## 2. 用户场景与行为

1. 成员在项目页“Agent 执行优化与评测”面板选择任务类型并创建数据集；界面给出该类型的用例 JSON 模板。
2. 服务端解析每个用例：校验引用对象属于本项目且版本存在，校验冻结来源、期望证据、重复项与任务类型必填字段；写入修订 v1 和逐用例 SHA-256。
3. 成员创建评测运行，填写模型、提示词版本、图版本、工具版本、优化步骤顺序；样本数必须等于该修订的冻结用例数。
4. 调用方对每个用例提交显式结果：观察输出、引用 `source_id + quote`、数值、字段、产物、工具调用/错误、重试、延迟、Token、费用、是否声称无答案、任务是否完成。
5. 相同 case key 的完全相同请求返回原记录（`created=false`）；不同内容返回 409，要求新建运行。
6. 成员结束运行为 `completed/failed/unavailable`；结束后不再接受结果。
7. 任何成员可查看报告：逐指标聚合、逐用例检查、不可验证项、模型/提示词/图/工具/输入版本、样本数、轨迹导出状态。
8. 成员选择基线/候选运行比较；界面显示结论、质量指标差值与成本/延迟变化。
9. viewer 只读；归档项目全部写入 409；非成员统一 404。

## 3. 数据与接口

### 3.1 迁移 `0061`（`down_revision = "0060"`）

| 表 | 关键列与约束 |
| --- | --- |
| `agent_eval_datasets` | `project_id`、`created_by`、`name`(1–200)、`task_kind` 五类、`description`、`latest_revision`≥1；同一项目名称唯一 |
| `agent_eval_dataset_revisions` | `dataset_id`、`revision_no`≥1、`case_count`(1–100)、`input_sha256`(64)、`note`≤500、`created_at`；`(dataset_id, revision_no)` 唯一 |
| `agent_eval_cases` | `revision_id`、`case_key`(1–64)、`position`(0–99)、`task_kind`、`input`/`expected_evidence`/`expected_numbers`/`expected_fields`/`limits` JSONB、`input_sha256`、`no_answer`；修订内 case key/位置唯一 |
| `agent_eval_runs` | `dataset_id`、`revision_id`、`created_by`、`model_name`、`prompt_version`、`graph_version`、`tool_versions` JSONB、`optimization_steps` JSONB、`sample_count`(1–100)、`input_sha256`、`status`、错误字段、时间戳 |
| `agent_eval_results` | `run_id`、`case_id`、`case_key`、`submitted_by`、观察输出≤20000、引用/数值/字段/产物 JSONB、两个布尔、调用/错误/重试/延迟/Token/费用非负、`payload_sha256`；`(run_id, case_key)` 唯一 |

模型定义追加在 `backend/researchos/models.py` 末尾；响应模型追加在 `schemas.py` 末尾。评审与评分纯函数在 `backend/researchos/agent_eval.py`。

### 3.2 用例冻结内容

```json
{
  "case_key": "q1",
  "paper_version_id": "uuid|null",
  "manuscript_version_id": "uuid|null",
  "experiment_run_ids": ["uuid"],
  "meeting_id": "uuid|null",
  "dataset_version_id": "uuid|null",
  "question": "…|null",
  "outline": "…|null",
  "goal": "…|null",
  "frozen_sources": [{"source_id": "s1", "text": "冻结原文"}],
  "expected_evidence": [{"source_id": "s1", "quote": "原文逐字子串"}],
  "expected_numbers": [{"name": "accuracy", "value": 0.71, "tolerance": 0.005}],
  "expected_fields": [{"name": "dataset", "value": "v2"}],
  "no_answer": false,
  "limits": {
    "max_retries": 1,
    "max_tool_errors": 0,
    "max_latency_ms": 60000,
    "max_tokens": 4096,
    "max_cost": 0.1,
    "required_artifacts": ["metrics.json"]
  }
}
```

校验：

- 每类任务必填：`retrieval_qa` 需要 question；`matrix_writing` 需要 outline 或 manuscript version；`experiment_repro` 需要至少一条实验运行；`ppt_meeting` 需要 meeting；`agent_flow` 需要 goal。
- 可回答的 `retrieval_qa` 至少一条期望证据。
- 引用对象缺失或跨项目一律 404，不泄露存在性；期望证据的 `source_id` 必须在 `frozen_sources` 中，`quote` 必须是该来源文本的逐字子串。
- 修订内 case key 唯一；冻结 source id、期望证据、期望数值名称、期望字段名称均不得重复。
- 用例 SHA-256 覆盖引用解析结果（含版本号/版本名/SHA）、文本、冻结来源、期望值、`no_answer` 与预算；修订 SHA-256 覆盖任务类型与按位置排列的 `(case_key, input_sha256)`。

### 3.3 API（`/api/v1/projects/{project_id}/agent-evaluation`）

| 方法与路径 | 权限 | 说明 |
| --- | --- | --- |
| `GET /datasets` | viewer | 最近数据集摘要（最新修订、用例数、输入 SHA-256） |
| `POST /datasets` | member | 创建数据集与不可变修订 v1 |
| `GET /datasets/{dataset_id}` | viewer | 数据集、修订列表、最新修订与用例 |
| `POST /datasets/{dataset_id}/revisions` | member | 从完整用例列表创建新修订；旧运行不改绑 |
| `GET /datasets/{dataset_id}/revisions/{revision_id}` | viewer | 读取指定修订 |
| `GET /runs?dataset_id=&offset=&limit=` | viewer | 运行列表与已提交数 |
| `POST /runs` | member | 绑定修订与候选配置；`sample_count == case_count` |
| `GET /runs/{run_id}` | viewer | 运行详情与缺失结果数 |
| `GET /runs/{run_id}/results` | viewer | 已显式提交的结果 |
| `POST /runs/{run_id}/results` | member | 逐用例提交；按 case key 幂等 |
| `POST /runs/{run_id}/finish` | member | `completed/failed/unavailable` |
| `GET /runs/{run_id}/report` | viewer | 确定性报告 |
| `POST /compare` | viewer | 同一修订、相同样本数与已提交用例集合 |

错误码（前端中文在 `web/src/lib/api.ts`）：`agent_eval_dataset_exists`(409)、`agent_eval_case_invalid`(422)、`agent_eval_sample_mismatch`(422)、`agent_eval_run_finished`(409)、`agent_eval_result_conflict`(409)、`agent_eval_not_comparable`(422)；其余复用 `not_found`、`forbidden`、`project_archived`、`validation_error`。

### 3.4 确定性指标

| 指标 | 计算 | 方向 |
| --- | --- | --- |
| `citation_locatability` | 引用 `source_id` 命中冻结来源且 quote 非空的提交引用 / 全部提交引用；无提交引用时不可验证 | 越高越好 |
| `quote_verbatim_rate` | 引用 quote 为对应冻结来源逐字子串的提交引用 / 全部提交引用 | 越高越好 |
| `evidence_recall` | 被同 `source_id` 且逐字 quote 命中的期望证据 / 全部期望证据；无期望证据时不可验证 | 越高越好 |
| `unsupported_claim_rate` | (提交引用 − 逐字可验证引用) / 提交引用 | 越低越好 |
| `no_answer_accuracy` | 仅 `no_answer=true` 用例：提交 `no_answer_claimed=true` 为 1，否则 0 | 越高越好 |
| `numeric_accuracy` | 期望数值逐项按名称匹配，`abs(观测−期望) ≤ tolerance`（无 tolerance 为精确）；无期望数值不可验证 | 越高越好 |
| `field_accuracy` | 期望字段逐项按名称精确匹配；无期望字段不可验证 | 越高越好 |
| `artifact_presence` | 必需产物中已提交的比例；未配置必需产物不可验证 | 越高越好 |
| `task_completion_rate` | 显式提交的 `completed` 布尔；缺失结果为不可验证，不按 0 或 1 计算 | 越高越好 |
| `tool_errors_within_budget` 等五项预算 | 提交值 ≤ 用例预算为 1，否则 0；未配置该预算不可验证 | 越高越好 |

报告另给出 `avg_latency_ms`、`max_latency_ms`、`total_tokens`、`total_cost`、`total_tool_calls`、`total_tool_errors`、`total_retries` 与 `measured_cases`。报告不输出综合质量分、验收概率或任何模型语义判断。

### 3.5 前后比较门槛

- 必须同一 `dataset_revision_id`、相同 `sample_count`、相同已提交 case key 集合；否则 422 `agent_eval_not_comparable`。
- 对每个在两次报告中都有数值的质量指标计算差值；`unsupported_claim_rate` 越低越好，其余越高越好。
- `improved`：没有任何质量指标下降，且平均延迟或总费用下降。
- `quality_regressed`：任一质量指标下降（即使成本更低）。
- `no_quality_gain`：质量未下降，但延迟与费用都未改善；只降低 Token 不算收益。
- `inconclusive`：没有任何可比较的质量指标数值。
- 返回每指标 baseline/candidate/delta、成本差值、回归列表与中文理由；不输出单一结论分数。

### 3.6 轨迹导出接缝

`researchos/trace_export.py: export(report, artifacts, settings)` 由 `agent_eval.trace_export_state` 调用，读取 `AGENT_EVAL_TRACE_ADAPTER`（`langfuse`/`mlflow`/空）、`AGENT_EVAL_TRACE_URL` 与 `AGENT_EVAL_TRACE_TOKEN`：

- 未选择适配器、缺少 URL/token、MLflow 未启用或 SDK 不可用 → `configured_not_sent`、`uploaded=false`，并给出 `reason`（如 `adapter_not_configured`、`missing_token`、`mlflow_not_installed`）。
- Langfuse：一次 POST 到 `<url>/api/public/ingestion`，批量事件为 `trace-create` + `span-create`；仅 HTTP 2xx → `status="sent"`、`uploaded=true`。
- MLflow：惰性导入 SDK，记录报告/产物 JSON 与数值指标；成功 → `sent`。
- 4xx/5xx、超时或连接错误 → `status="failed"`、`uploaded=false`，`detail` 只含状态码或异常类型，绝不包含 token、URL 或响应体，不伪造已发送。
- 载荷按深度/条数/字符/总字节上限截断，敏感键（token、password、authorization 等）与配置的 token 子串会脱敏。

## 4. 权限、状态与缓存

| 操作 | viewer | member/admin/owner | 非成员 | 归档项目 |
| --- | --- | --- | --- | --- |
| 数据集、修订、运行、报告、比较 | ✓ | ✓ | 404 | ✓ 只读 |
| 创建数据集/修订/运行、提交结果、结束运行 | 403 | ✓ | 404 | 409 `project_archived` |

- 所有成功响应 `Cache-Control: private, no-store`；时间 UTC。
- 结果只能写入 `running` 运行；结束后返回 409。缺失结果不改变运行状态，报告中单列。

## 5. 验收标准

后端 `backend/tests/test_agent_evaluation.py`（真实 PostgreSQL，无网络）：

| 编号 | Given/When/Then | 用例 |
| --- | --- | --- |
| A1 | viewer 只读、非成员 404、归档写入 409/读取 200、响应 `private, no-store`、UTC | `test_permissions_isolation_archived_and_private_headers` |
| A2 | 引用对象（文献版本、稿件版本、实验运行、组会、数据版本）跨项目/缺失 → 404；本项目版本可冻结并进入 SHA | `test_frozen_references_hashes_and_duplicate_dataset_name`、`test_reference_validation_rejects_cross_project_and_missing` |
| A3 | 重复 case key/来源/期望名称、非逐字期望证据、未知来源 → 422；五类必填字段缺失 → 422 | `test_duplicate_cases_and_invalid_expectations_are_rejected`、`test_task_kind_required_inputs` |
| A4 | 新修订改变 SHA；旧修订与旧运行保持原绑定；`latest_revision` 递增 | `test_revisions_are_immutable_and_runs_stay_bound` |
| A5 | 相同结果重复提交幂等；不同结果 409；未知用例 404；结束后写入 409 | `test_result_submission_is_idempotent_and_conflicts` |
| A6 | 检索指标、无答案正确处理、不可验证项明确 | `test_retrieval_scoring_is_deterministic_and_marks_unverifiable` |
| A7 | 数值容差/精确、字段精确匹配与聚合 | `test_matrix_writing_numeric_tolerance_and_field_checks` |
| A8 | 实验预算、产物、显式完成布尔与成本汇总 | `test_experiment_repro_budgets_and_artifacts` |
| A9 | PPT 会议字段、Agent 流程工具错误与优化步骤顺序 | `test_ppt_meeting_and_agent_flow_checks` |
| A10 | 缺失结果标为不可验证，不推断完成；聚合只统计已提交用例 | `test_missing_results_are_unverifiable_and_never_invented` |
| A11 | 报告包含修订、样本数、模型/提示词/图/工具/输入版本、轨迹 `configured_not_sent`、无单一分数 | `test_report_versions_sample_count_and_trace_unavailable` |
| A12 | 比较四种结论与不可比较拒绝 | `test_comparison_improved_when_quality_holds_and_cost_falls`、`test_comparison_quality_regression_blocks_a_cheaper_candidate`、`test_comparison_no_quality_gain_and_inconclusive` |
| A13 | 运行/结果/报告/比较的 viewer 与外人权限 | `test_run_and_result_permissions` |

浏览器 `web/e2e/agent-evaluation.spec.ts`：创建检索数据集、创建 model-a 运行、提交无答案结果、查看报告与 `configured_not_sent` 轨迹状态、创建 model-b 运行并比较得到 `no_quality_gain`。

## 6. 技术决策与风险

- **D-1 服务端不评分语义**：引用只做逐字子串与来源命中；不做模型 Judge，避免把模型判断伪装成确定性指标。风险：语义正确但改写过的引用会被判不逐字，报告会显示为不可支持。
- **D-2 用例必须显式携带冻结来源文本**：`frozen_sources` 由创建者提供并入库，使引用可离线复核；不从 PDF 解析结果临时读取，避免解析版本变化影响旧修订。
- **D-3 样本数等于用例数**：每个冻结用例对应一条显式结果；重复采样需要另建数据集/修订，避免同一运行内无法区分样本。
- **D-4 修订不可变**：只追加修订；比较和报告都按修订 SHA 绑定。旧运行不会因编辑而改变输入。
- **D-5 幂等以 case key 为准**：相同 payload 的 SHA 一致返回原行；内容不同必须新建运行，避免静默覆盖历史观测。
- **D-6 轨迹导出无伪造**：未配置返回 `configured_not_sent`；Langfuse/MLflow 适配器只有收到 2xx/成功记录才返回 `sent`，任何失败都明确为 `failed`。
- **D-7 迁移链**：本分支 `0060 → 0061`；`test_foundation.py::test_models_and_migrations_do_not_drift` 通过，说明模型与迁移一致。

**风险**：人工标注集需要项目自行维护；本切片不提供标注 UI 的批量导入；引用可定位率把“来源存在但 quote 不在原文”计为可定位、仅逐字率下降，报告同时给出两个指标以避免误读；预算检查依赖调用方如实提交延迟/Token/费用。

## 7. 实施计划与完成定义

1. 迁移 `0061` 与末尾模型；`agent_eval.py` 哈希、评分、聚合、比较、轨迹状态。
2. `api/agent_evaluation.py` 数据集/修订/运行/结果/报告/比较路由；注册 `main.py`。
3. `schemas.py`、`types.ts`、`api.ts` 中文错误、`EvaluationPanel.tsx`、项目页挂载。
4. 17 个后端用例、Playwright 用例、规格与需求映射。
5. 完成定义：A1–A13 本地通过；tsc 通过；迁移漂移检查通过；工作树提交。远端 Chromium 验收待补。

## 8. 验收证据

2026-12-03 本工作树（Windows，真实 PostgreSQL `researchos_test`）：

- `python -m compileall -q researchos`：通过。
- `uv run --project ... python -c "import researchos.main"`：`APP_OK`。
- `pytest -q tests/test_agent_evaluation.py`：**17 passed**。
- `pytest -q tests/test_foundation.py::test_models_and_migrations_do_not_drift`：**1 passed**（新库执行 `alembic upgrade head`，0060 → 0061 链与模型一致）。
- `cd web && npx tsc --noEmit`：通过。
- `python scripts/check_requirements.py`：`152 ids, 152 rows, 0 problems`。
- `web/e2e/agent-evaluation.spec.ts`：已编写；本工作树未启动完整栈运行，远端 Chromium 待补。
