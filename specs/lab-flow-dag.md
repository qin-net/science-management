# P2/P3：实验流程 DAG、数字孪生与有界自动循环（LAB-18/19/20/22）

- 状态：已实现，本地静态检查通过；远端 PostgreSQL/Chromium 验收待补（见第 7 节）
- 需求映射：`LAB-18` 自动实验循环、`LAB-19` 实验数字孪生节点图、`LAB-20` 节点输入输出/资源/耗时/失败原因、`LAB-22` 拖拽节点配置实验流程
- 依赖：[032](./032-p2-experiment-runs.md)（外部实验运行记录）、[033](./033-p2-experiment-input-versions.md)（数据与环境版本）、开发文档第 6 节与 20.2「实验图编辑」；React Flow `@xyflow/react` 13.0.0（已安装）

## 1. 问题、目标、范围

**问题**：实验流程目前只以文字和外部记录存在。团队成员无法在页面上拖拽出 Dataset→预处理→训练→评价→统计→图表的结构，无法在运行前发现环路、端口类型不匹配或缺少参数，也无法从运行记录中看出每个节点到底执行到哪一步、输入输出是什么、用了多少资源、为什么失败。若用前端动画或默认成功色表示运行，会把「没有证据」伪装成「已经成功」。

**目标**：

1. 用 React Flow 提供拖拽、连线、改参数的 DAG 编辑器；服务端按固定节点模板校验环路、端口、数据类型、必填参数与大小上限，保存不可变版本并支持乐观并发。
2. 把合法版本编译为 `researchos.runner.job.v1` 的 Runner job 描述。当前部署没有实验执行器，适配器显式返回 `unavailable`，绝不返回成功；编译产物不含 shell 命令或任意可执行路径。
3. 运行视图（数字孪生）只读取 `experiment_flow_runs` / `experiment_flow_run_nodes` 的真实记录。节点状态、输入输出、资源、耗时、失败原因和证据 ID 都来自这些行；未执行的节点显示「未执行」。
4. 失败节点可按依赖重试，重试时下游节点标记为阻塞；有界自动循环在次数/预算上限内重复提交，遇到失败或执行器不可用即停止并写明原因。

**范围内**

- 迁移 `0053`（`down_revision = "0052"`）：版本、节点、边、校验结果、运行尝试、每节点状态六类表。
- 服务端 DAG Schema、校验、编译、运行事件、重试、有界自动循环和只读数字孪生 API。
- 项目页「实验流程 DAG」编辑器与「实验数字孪生」面板；member+ 写入、viewer 读取、归档只读。
- 浏览器用例：拖拽/点击添加节点、编辑参数、连接端口、保存版本、重开一致、环路拒绝、编译后显式 unavailable 与数字孪生状态。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 真实运行容器、GPU 调度、Docker/K8s 执行 | 没有部署执行器和资源配额；本轮只定义 job 契约并显式返回 unavailable，见 LAB-09/11 |
| 自研图渲染器或画布 | 严格使用 React Flow，遵守开发文档 20.2 与开源复用表 |
| 任意命令、脚本或代码执行 | 编译只生成结构化描述；参数限定为字符串/数字/布尔 |
| 猜测或补全节点结果 | 没有 Runner 事件时节点是 `not_executed`，不生成指标、耗时或成功状态 |
| MLflow 指标写入、Optuna 超参搜索、LangGraph 自动科研决策 | LAB-12/14/18 的后续集成；本轮 LAB-18 只实现有界提交循环 |
| 删除/回滚已运行版本 | 版本不可变，运行绑定 `flow_version_id` |

## 2. 用户场景与行为

### 2.1 权限与只读状态

- 读取：项目 workspace 的 viewer 及以上。非成员和别的项目返回 404，不泄露存在性。
- 写入：member 及以上；viewer 403。归档项目一切写入返回 409 `project_archived`，读取和数字孪生仍可用。
- 所有响应带 `Cache-Control: private, no-store`；时间统一 UTC 返回。

### 2.2 图编辑器

- 左侧节点面板拖拽或点击添加六种节点：数据集、预处理、训练、评价、统计、图表。
- 画布支持拖动节点、从输出 Handle 拖到输入 Handle 连线、Delete/Backspace 删除、点击选中。
- 右侧「连接端口」表单提供键盘可达的等价连接方式：选择源节点/源端口/目标节点/目标端口后连接。
- 参数表单按节点模板显示必填/可选字段；数字字段保存为数字，空数字存为空字符串并在必填校验时报错。
- 本地即时校验与服务端规则一致，仅用于反馈；保存和运行以服务端结果为准。
- 保存后生成新版本；草稿有未保存修改或本地校验未通过时禁用运行按钮，并说明原因。
- 版本历史可点击切换，只读展示对应版本的节点、连线与校验结果。

### 2.3 校验规则

| 规则 | 处理 |
| --- | --- |
| 节点数 1–30，连线数 0–60 | 超出返回 422 `flow_invalid`，节点计数由请求校验或 `flow_too_many_*` 给出 |
| 节点标识 `[a-z][a-z0-9_-]{0,63}`，唯一 | 非法/重复拒绝 |
| 节点类型只能是六种模板之一 | 未知类型拒绝 |
| 端口由节点类型固定，客户端不能发明端口 | 未知端口拒绝 |
| 边的源端口类型必须等于目标端口类型 | `flow_edge_type_mismatch` |
| 不能自连、不能重复边、每个输入端口最多一条入边 | 对应错误 |
| 每个输入端口（模板中的必填输入）都必须连接 | `flow_input_unconnected` |
| 有向图不能有环 | `flow_cycle`，并返回环路节点序列 |
| 模板必填参数非空 | `flow_required_param` |
| 参数键 `[a-z][a-z0-9_]{0,63}`，最多 32 个，序列化后 ≤8 KiB；值只能是字符串（≤500 字符）、整数/有限浮点（≤10^12）或布尔 | `flow_params_bounds` |
| 位置 x/y 为有限数且绝对值和 ≤100000 | `flow_position` |
| 保存后结构不可变 | 版本只能追加，不能修改 |

### 2.4 保存与乐观并发

- `POST /lab/flows` 带 `expected_version`。空项目为 0；已有版本时必须等于当前最大版本号。
- 不匹配返回 409 `flow_version_conflict`，details 含 `current_version`；客户端刷新历史后重试。
- 服务端在项目行上加锁后分配版本号，防止两个并发保存复用同一编号。
- 校验通过才创建版本；失败返回 422，不写入版本。

### 2.5 编译与运行生命周期

`POST /lab/flows/{id}/compile`：

1. 读取不可变版本的节点/边并重新校验，写一条 `experiment_flow_validations` 记录。
2. 生成 Runner job：契约、流程引用和 checksum、节点参数/输入端口/输出端口/资源、边、预算、提交者和 UTC 时间。没有命令字段。
3. 交给执行器适配器。当前适配器固定为 unavailable：创建 `experiment_flow_run`，`status=unavailable`、`runner_status=unavailable`、`runner_code=runner_unavailable`，每个节点写 `not_executed` 行，然后返回 201 和显式说明。
4. 没有执行器时不会产生 `succeeded`、指标、耗时或产物。

`POST /runs/{id}/events`：记录外部 Runner 报告的事件（running/succeeded/failed/skipped/cancelled）。失败必须带原因；失败节点的所有下游未完成节点标为 `blocked`。运行状态只由节点记录推导：任一 running→running，任一 failed→failed，全部终态→succeeded/cancelled，仍有等待且执行器不可用→unavailable。

`POST /runs/{id}/retry`：

- 只能重试 `failed` 节点；节点尝试次数 +1 并变为 `pending`，旧输入输出/资源/耗时/失败原因清空。
- 该节点的所有下游变为 `blocked`，原因写明在重试上游；直到新事件到达。
- 达到 `max_attempts` 返回 409 `flow_retry_limit`；非失败或阻塞状态返回 409 `flow_run_state`。
- 适配器仍不可用时，重试被记录但不提交，运行保持 `unavailable`。

`POST /lab/flows/{id}/auto-loop`（LAB-18）：在 `max_attempts`（1–20）和 `budget_seconds`（60–86400）内循环提交编译后的 job。遇到失败、取消、执行器不可用、预算耗尽或次数上限即停止；`loop.stop_reason` 记录原因，`loop.stop_on_failure=true`。当前适配器在第一次提交返回 unavailable，因此循环立即停止且只记录一次尝试，不伪造成功。

### 2.6 数字孪生

- 按运行记录展示只读节点图，节点用与编辑器相同的 React Flow 自定义节点与端口。
- 每个节点显示：状态、尝试次数、输入、输出、资源、耗时、失败/阻塞原因、证据 ID（`flow_run:{run_id}`、`flow_run_node:{node_id}`）。
- 运行详情始终读取运行时绑定的 `flow_version_id`；之后保存的新草稿不改变旧运行图。
- 执行器不可用时显示「执行器不可用」与 `runner_unavailable`，节点显示「未执行」。
- 提供运行记录下拉、刷新、节点详情；失败节点在 member+ 下可重试。

### 2.7 空/加载/失败状态

- 没有版本：编辑器为空并提示从节点面板开始。
- 没有运行：数字孪生显示「这个版本还没有运行记录」。
- 加载中显示 `Loading`；API 失败显示统一 `ErrorNotice` 与重试按钮。
- 无权限/归档由统一安全层返回 403/404/409，前端使用 `api.ts` 中文错误。

## 3. 数据与接口

### 3.1 迁移与表

迁移 `backend/migrations/versions/0053_lab_flow_dag.py`，`revision="0053"`、`down_revision="0052"`，不执行 alembic。模型追加在 `models.py` 末尾。

| 表 | 关键列 | 约束 |
| --- | --- | --- |
| `experiment_flow_versions` | project_id, version, title, checksum, node_count, edge_count, created_by/at | unique(project_id, version)；1–30 节点、0–60 边、标题 ≤200 |
| `experiment_flow_nodes` | flow_version_id, node_key, node_type, label, params, input_ports, output_ports, position | unique(version,key)；六类类型；API 校验 params ≤8 KiB，数据库 JSON 约束留 2 倍余量；位置 ≤256 B |
| `experiment_flow_edges` | flow_version_id, source/target key+port | unique 全四元组；禁止自连 |
| `experiment_flow_validations` | project_id, flow_version_id, checksum, valid, errors, created_by/at | errors ≤32 KiB |
| `experiment_flow_runs` | project_id, flow_version_id, mode, status, attempt, max_attempts, budget_seconds, runner_status/code, failure_reason, compiled_job, loop | 状态/runner/mode 枚举；compiled job ≤1 MiB；loop ≤32 KiB |
| `experiment_flow_run_nodes` | run_id, node_key, node_type, status, attempt, inputs, outputs, resources, duration_ms, failure_reason, updated_at | unique(run,key)；状态枚举；API 校验 IO 各 ≤16 KiB、资源 ≤4 KiB（数据库留 2 倍余量），耗时 ≤7 天 |

### 3.2 节点模板与端口

| 类型 | 输入端口 | 输出端口 | 必填参数 |
| --- | --- | --- | --- |
| dataset | — | dataset: dataset | source |
| preprocess | data: dataset | data: dataset | method |
| train | data: dataset | model: model | model |
| evaluate | model: model, data: dataset | metrics: metrics | metric |
| statistics | metrics: metrics | report: report | test |
| chart | report: report | chart: chart | chart_type |

### 3.3 API

| 方法与路径 | 作用 | 权限 |
| --- | --- | --- |
| `GET /api/v1/projects/{id}/lab/flows` | 版本历史（≤50，倒序） | viewer+ |
| `POST /api/v1/projects/{id}/lab/flows` | 保存不可变版本（`expected_version`） | member+ |
| `GET /api/v1/projects/{id}/lab/flows/{version_id}` | 版本节点、边、最新校验 | viewer+ |
| `POST /api/v1/projects/{id}/lab/flows/{version_id}/compile` | 校验、编译、创建运行尝试 | member+ |
| `POST /api/v1/projects/{id}/lab/flows/{version_id}/auto-loop` | 有界自动循环 | member+ |
| `GET /api/v1/projects/{id}/lab/runs` | 运行历史（可按版本过滤） | viewer+ |
| `GET /api/v1/projects/{id}/lab/runs/{run_id}` | 数字孪生详情与每节点记录 | viewer+ |
| `POST /api/v1/projects/{id}/lab/runs/{run_id}/events` | 记录 Runner 事件（≤50/批） | member+ |
| `POST /api/v1/projects/{id}/lab/runs/{run_id}/retry` | 重试失败节点并阻塞下游 | member+ |

### 3.4 编译产物

```json
{
  "contract": "researchos.runner.job.v1",
  "kind": "experiment_flow",
  "flow": {"project_id": "...", "flow_version_id": "...", "version": 1,
           "title": "...", "checksum": "sha256"},
  "nodes": [{"key": "train_1", "type": "train", "params": {"model": "resnet"},
             "inputs": [{"port": "data", "data_type": "dataset",
                         "from": {"node_key": "preprocess_1", "port": "data"}}],
             "outputs": [{"name": "model", "data_type": "model"}],
             "resources": {"cpu": 2, "gpu": 1, "max_seconds": 21600}}],
  "edges": [{"source": {"node_key": "preprocess_1", "port": "data"},
             "target": {"node_key": "train_1", "port": "data"}}],
  "budget": {"max_attempts": 3, "max_seconds": 3600},
  "authorization": {"submitted_by": "...", "submitted_at": "2026-12-03T00:00:00+00:00"}
}
```

适配器 `researchos/lab_runner.py` 校验契约后返回
`{"status":"unavailable","code":"runner_unavailable",...}`；它不执行命令、不访问网络、不返回成功。

## 4. 验收标准

后端 F1–F12：

| ID | Given / When / Then |
| --- | --- |
| F1 | viewer 保存 403、非成员 404；member 保存 201；读取响应 `private, no-store`，时间为 UTC；归档后写入 409、读取 200 |
| F2 | 合法六节点流程保存后版本 1，节点/边数量与 checksum 稳定；重开节点参数、端口与位置一致 |
| F3 | 两个预处理节点互相连接返回 422 `flow_invalid` 且 details 含 `flow_cycle`，不创建版本 |
| F4 | 端口不存在、端口类型不匹配、重复输入端口、必填参数为空、参数/节点超限分别被拒绝 |
| F5 | 以旧 `expected_version` 再保存返回 409 `flow_version_conflict` 与 `current_version`；旧版本内容不被新版本改变 |
| F6 | 编译合法版本返回 201，`runner.status=unavailable`、`run.status=unavailable`、`runner_code=runner_unavailable`；编译产物符合契约且无命令字段 |
| F7 | 编译后所有节点为 `not_executed`；断言响应中没有任何 `succeeded` 节点或伪造耗时 |
| F8 | 记录 Runner 事件后节点状态/输入/输出/资源/耗时/失败原因来自事件；失败节点下游为 `blocked`，运行状态为 failed |
| F9 | 重试失败节点：节点 attempt+1、状态 pending、旧输出清空；所有下游 blocked；非失败节点重试 409；达到次数上限 409 `flow_retry_limit` |
| F10 | 有界自动循环只在上限内提交；执行器不可用时 `stop_reason=runner_unavailable`、尝试 1 次、无成功节点；非法上限/预算 422 |
| F11 | 数字孪生只从真实记录构造：未运行版本无运行记录；旧运行仍绑定旧版本，保存新版本不改变其节点标签/状态 |
| F12 | 边界：>30 节点拒绝；参数 >8 KiB 拒绝；事件 IO 超限 422 `flow_event_bounds`；未知节点 422 `flow_node_unknown` |

浏览器 E2E（F13–F16）：

| ID | Given / When / Then |
| --- | --- |
| F13 | 注册并创建项目，打开「实验流程 DAG」，通过节点面板添加六类节点 |
| F14 | 编辑必填参数，用端口表单连接六条边后显示「结构校验通过」；保存 v1 并刷新后仍为 6 节点 6 边 |
| F15 | 点击「编译并运行」后数字孪生显示 data-status=unavailable、执行器不可用说明和 6 个「未执行」节点；点击节点可见输入/输出/资源/耗时与证据 ID |
| F16 | 添加两个预处理节点互相连接后显示环路错误；保存被拒绝且不产生 v2 |

## 5. 技术决策与风险

- **决策**：复用 React Flow `@xyflow/react` 13.0.0，不写自研渲染器。v13 的受控变更使用 `NodeChangeset.applyTo` / `EdgeChangeset.applyTo`，不使用已移除的 `applyNodeChanges`。
- **决策**：端口由节点类型在服务端固定，客户端不能自定义端口；避免「看起来连接了但没有类型约束」。
- **决策**：只有合法结构才生成不可变版本；运行/校验再次读取数据库并复核，防止历史数据损坏。
- **决策**：执行器缺失是显式的 `unavailable` 状态，不是 HTTP 500 或成功；运行记录保留编译产物和尝试信息。
- **决策**：Runner 事件接口用于真实外部执行器回报；本仓库不内置执行器，因此 UI 不会产生假事件。
- **风险**：迁移 `0053` 依赖并行分支中的 `0052`；合并前必须确保 revision 链完整。本地无法执行 alembic 验证。
- **风险**：真实 Runner 的 job 契约可能和 `researchos.runner.job.v1` 存在字段差异；接入时需要适配器实现和契约测试，不能直接信任任意事件。
- **风险**：客户端模板与服务端模板是两份常量；若修改节点模板必须同时更新 `web/src/lib/labFlow.ts`、`backend/researchos/lab_flow.py`、迁移 CHECK 与本规格。
- **风险**：React Flow 在无头 Chromium 中的 Handle 拖拽可能因布局/缩放不稳定；E2E 使用同等的键盘可达端口表单，仍保留画布拖拽能力。

## 6. 实施计划与完成定义

1. 迁移与模型：六张表、检查约束、索引；模型追加在末尾。
2. 业务模块：模板、规范化、校验、checksum、编译、下游推导、有界循环。
3. API：版本读写、编译、自动循环、运行读取、事件、重试；接入 `main.py`。
4. 前端：类型、中文错误码、React Flow 编辑器、参数表单、版本历史、数字孪生、项目页接入、CSS。
5. 测试与证据：`backend/tests/test_lab_flow.py` 使用真实 PostgreSQL；`web/e2e/lab-flow.spec.ts`；规格、README、REQUIREMENTS 状态。
6. 完成定义：静态检查通过；远端 PostgreSQL 与 Chromium 用例通过后才可把 LAB-18/19/20/22 标为「完成」。

## 7. 验收证据

本地（静态检查，不运行 PostgreSQL/Chromium）：

- `python -m compileall -q backend/researchos backend/tests backend/migrations/versions/0053_lab_flow_dag.py` —— 通过
- `python -m pyflakes ...` —— 通过（无输出）
- `python scripts/check_requirements.py` —— 通过
- `cd web && tsc --noEmit` —— 通过
- `git diff --check` —— 通过

远端待补：

- PostgreSQL 上运行 `backend/tests/test_lab_flow.py`（F1–F12），包括迁移 0053 的 upgrade/downgrade 链。
- Chromium 上运行 `web/e2e/lab-flow.spec.ts`（F13–F16）。
- 接入真实 Runner 后验证事件映射、重试幂等与预算停止；当前只有 unavailable 适配器。
