# 可选 MLflow 评测与实验追踪（AUDIT-09 续）

- 状态：进行中
- 需求映射：`AUDIT-09`（开发文档 §20.4 “Agent 执行优化与评测”）。
- 上游规格：[agent-evaluation.md](./agent-evaluation.md)、[032-p2-experiment-runs.md](./032-p2-experiment-runs.md)、[036-p2-experiment-metrics.md](./036-p2-experiment-metrics.md)。
- 依赖：可选 extra `mlflow = ["mlflow-skinny>=2.17"]`；默认本地文件存储，不需要独立 tracking server。

## 1. 问题、目标与范围

**问题**：Agent 评测报告和实验运行记录已经落在 ResearchOS 数据库中，但此前只有未实现的轨迹导出接缝。用户要求接入真实的开源 MLflow，而不是占位或模拟。

**目标**：

- 用真实 `mlflow-skinny` SDK 写入评测与实验运行；默认 `file:` 本地存储，可选 HTTP tracking server。
- 完成 Agent 评测运行时记录参数（模型、提示词/图/工具版本、优化步骤、样本数）、确定性指标（质量聚合、延迟/Token/费用）和 JSON 产物（整份报告、逐用例结果）。
- 登记实验运行（completed/failed）时记录实验参数、`ExperimentRun` 指标与清单 JSON 产物。
- 用确定性名称与标签写入，报告通过 `MlflowClient.search_runs` 按 `researchos.eval_run_id` / `researchos.experiment_run_id` 发现已有运行，不新增数据库列。
- 未启用返回 `disabled`；SDK 缺失、初始化或写入失败返回 `unavailable`，`run_id` 为 `null`，绝不伪造运行 id。
- API 返回安全化的 tracking URI、实验名、运行 id 与可用时的产物/UI 链接；不返回凭据或密钥。
- 核心评测/实验行为不依赖 MLflow；追踪失败不影响数据库提交。

**非目标**：

| 不做 | 原因 |
| --- | --- |
| 上传原始 Agent 轨迹或 Langfuse trace | 本切片只记录参数、指标和 JSON 产物；`trace_export` 接缝保持独立 |
| 自动启动或管理 MLflow tracking server | 使用 `mlflow-skinny`；部署方可自行指向 HTTP 服务 |
| 新增运行 id 数据库列 | 用标签发现，避免迁移和双写一致性问题 |
| 由服务端生成评测观测值 | 沿用 [agent-evaluation](./agent-evaluation.md) 的显式提交规则 |
| 测试中访问网络或调用付费模型 | 测试只用 `tmp_path` 文件存储 |

## 2. 配置项

| 设置 | 默认值 | 说明 |
| --- | --- | --- |
| `MLFLOW_ENABLED` | `false` | 安全默认：不改变现有部署、不写盘。需要时显式开启 |
| `MLFLOW_TRACKING_URI` | `file:///<repo>/data/mlflow` | 本地文件存储；也可设为 `http(s)://…` 由部署方提供 tracking server |
| `MLFLOW_EXPERIMENT_NAME` | `researchos` | 评测与实验运行共用（或按项目自行改名） |

MLflow 3.x 默认拒绝文件存储；仅当 URI 为 `file:` 且未设置时，模块进程内设置 `MLFLOW_ALLOW_FILE_STORE=true`。HTTP URI 不做该设置。

## 3. 行为与映射

### 3.1 状态

`researchos/mlflow_tracking.py` 返回统一字典：

| `status` | 条件 | `run_id` | 说明 |
| --- | --- | --- | --- |
| `disabled` | `MLFLOW_ENABLED` 为 false | `null` | 不导入 SDK、不写任何文件 |
| `unavailable` | 已启用但 SDK 缺失/初始化或写入失败 | `null` | `detail` 给出原因；不伪造 id |
| `not_logged` | 已启用且可用，但尚未完成运行 | `null` | 报告可先于结束读取 |
| `logged` | 已真实创建或发现运行 | 真实 id | 含 `experiment_id`、`run_name`、`artifact_uri`、`ui_url` |

所有状态都返回 `enabled`、安全化的 `tracking_uri` 和 `experiment_name`。URI 中的用户名/密码与包含 token/secret/password/key 等字样的查询参数会被替换为 `***`。

### 3.2 Agent 评测

- 触发：`POST /runs/{run_id}/finish` 成功提交状态后；在数据库提交之后执行。
- 名称：`eval-<researchos_run_id>`。
- 标签：`researchos.kind=agent_eval`、`researchos.eval_run_id`、`researchos.project_id`、`researchos.dataset_id`、`researchos.dataset_revision_id`、`researchos.status`。
- 参数：`model_name`、`prompt_version`、`graph_version`、`sample_count`、`case_count`、`submitted_results`、`missing_results`、`dataset_revision_id`、`revision_no`、`revision_input_sha256`、`status`、`optimization_steps`、`optimization_step_count`，以及每个 `tool.<name>` 版本。
- 指标：报告中所有有数值的确定性质量指标，加上 `avg_latency_ms`、`max_latency_ms`、`total_tokens`、`total_cost`、`total_tool_calls`、`total_tool_errors`、`total_retries`、`measured_cases`。
- 产物：`researchos/report.json`（整份报告）、`researchos/per_case_results.json`（逐用例检查结果）。
- 幂等：同一 `researchos.eval_run_id` 已存在时返回已有运行，不重复创建。
- 读取：`GET /runs/{run_id}` 与 `GET /runs/{run_id}/report` 返回 `mlflow` 状态，并通过标签发现真实运行。

### 3.3 实验运行

- 触发：`POST /experiment-runs` 成功登记 completed/failed 运行后；在数据库提交之后执行。
- 名称：`experiment-<experiment_run_id>`。
- 标签：`researchos.kind=experiment_run`、`researchos.experiment_run_id`、`researchos.project_id`、`researchos.outcome`。
- 参数：`title`、`commit`、`seed`、`outcome`、`dataset_version`、`environment`、`parameters`、`result`，以及可选输入版本 id。
- 指标：`ExperimentRun.record.metrics` 中的每个 `(name, unit)`；名称中的不安全字符替换为 `_`，有单位时写作 `<name> [<unit>]`。
- 产物：`researchos/manifest.json`（项目、运行 id 与完整记录）。
- 幂等：同一 `researchos.experiment_run_id` 已存在时返回已有运行。
- 读取：`POST`、`GET /{run_id}` 与 `GET /compare` 返回 `mlflow` 状态。

### 3.4 API 响应

`AgentEvalReport`、`AgentEvalRunOut` 与 `RunOut` 新增 `mlflow` 字段；字段内容只包含上述状态和安全化的 URI，不含 `MLFLOW_TRACKING_URI` 中的秘密。HTTP tracking server 下 `ui_url` 为 `…/#/experiments/<experiment_id>/runs/<run_id>`；文件存储没有 UI，因此只给 `artifact_uri`。

## 4. 验收标准

真实 PostgreSQL、`tmp_path` 文件存储、无网络、无付费模型调用：

| 编号 | Given/When/Then | 用例 |
| --- | --- | --- |
| M1 | 启用后完成评测运行，MLflow 中可查到标签、参数、确定性指标和两个 JSON 产物，数值与报告一致；重复结束不重复创建 | `test_completed_eval_run_is_logged_with_params_metrics_and_artifacts` |
| M2 | completed/failed 实验运行均写入标签、参数、`ExperimentRun` 指标与 manifest；单次读取返回同一追踪状态 | `test_completed_and_failed_experiment_runs_are_logged` |
| M3 | 未启用时 API 报告 `disabled`、`run_id=null`，且不创建存储目录 | `test_disabled_mode_is_explicit_and_writes_nothing` |
| M4 | SDK 导入失败时 API 报告 `unavailable`、`run_id=null`，评测与实验都返回明确原因 | `test_import_failure_reports_unavailable_and_no_run_id` |
| M5 | 原有 17 个评测用例与实验运行/统计/进度用例继续通过 | `tests/test_agent_evaluation.py`、`tests/test_experiment_runs.py`、`tests/test_experiment_stats.py`、`tests/test_experiment_progress.py` |

## 5. 技术决策与风险

- **D-1 默认关闭**：可选依赖不应改变默认部署或产生隐式写盘；需要追踪的部署显式设置 `MLFLOW_ENABLED=true`。
- **D-2 标签发现而非数据库列**：运行 id 只存在于 MLflow；通过标签搜索可重建关联，避免迁移和双写不一致。
- **D-3 数据库先提交**：追踪在提交之后执行；MLflow 失败只改变响应中的追踪状态，不丢实验/评测记录。
- **D-4 不伪造 id**：只有 SDK 真实返回的 `run_id` 才写入响应；`disabled`/`unavailable` 一律 `null`。
- **D-5 文件存储兼容**：MLflow 3.x 对文件存储要求显式开关，仅在 `file:` URI 时进程内开启，HTTP 服务保持默认。
- **D-6 秘密边界**：API 只返回安全化 URI；异常文本会移除配置的 tracking URI 并截断。

**风险**：进程内的 MLflow fluent API 使用全局 tracking URI，适合当前同步 API 调用；若未来并发写入多个存储，应改为显式 `MlflowClient` 写入。文本参数截断到 500 字符，超长环境描述不会完整进入 MLflow。

## 6. 实施计划与完成定义

1. `mlflow_tracking.py`：状态、发现、评测与实验写入。
2. 配置项、评测/实验 API 挂钩、响应模型字段。
3. `pyproject.toml` extra 与 `uv.lock`。
4. `tests/test_mlflow_tracking.py` 真实文件存储用例。
5. 完成定义：M1–M5 本地通过；`import researchos.main` 通过；Ruff 通过。

## 7. 验收证据

2026-12-04 本工作树（Windows，真实 PostgreSQL `researchos_test`，MLflow `mlflow-skinny==3.18.0`）：

- `uv sync --extra mlflow`（`dev` 是 uv dependency-group，不是 optional extra）：成功。
- `RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short -p no:cacheprovider tests/test_agent_evaluation.py tests/test_mlflow_tracking.py`：**21 passed**。
- 追加 `tests/test_experiment_runs.py tests/test_experiment_stats.py tests/test_experiment_progress.py`：合计 **51 passed**。
- `uv run python -c "import researchos.main"`：`APP_OK`。
- `uv run ruff check`（改动文件）：通过。

## 8. 如何配置真实 MLflow server

```bash
MLFLOW_ENABLED=true \
MLFLOW_TRACKING_URI=http://mlflow.internal:5000 \
MLFLOW_EXPERIMENT_NAME=researchos
```

服务端需具备 `mlflow` extra（或安装 `mlflow-skinny>=2.17`）。API 响应中的 `mlflow.ui_url` 可直接打开对应运行；文件存储模式只有 `artifact_uri`。本仓库不在测试中启动或轮询任何 tracking server。
