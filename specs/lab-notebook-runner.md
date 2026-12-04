# Notebook、执行 Runner 与 GPU 资源（LAB-08 / LAB-09 / LAB-11）

## 1. 问题、目标、范围

### 问题

实验研究中心需要让成员在项目里编写和保存 Jupyter Notebook 风格的代码/Markdown
单元格，并把「运行」请求交给外部 JupyterHub 或容器 Runner。ResearchOS 自身不提供
任意代码执行沙箱；Notebook 登录成功不等于执行隔离，Docker 默认配置也不能当作公开
多租户执行隔离。GPU 需要按项目登记容量，并给出确定的分配、排队和拒绝规则。

### 目标

- 项目级 Notebook 文档：有序、有界的 `code` / `markdown` 单元格。
- 不可变 Notebook 版本：每次保存追加一个版本，历史版本只读可查。
- 执行请求/结果：记录请求的版本、单元格、代码快照、Runner job id 和显式状态。
- Runner 适配器接缝：未配置 JupyterHub/容器 Runner 时明确返回 `unavailable`，绝不
  在 API 进程内执行用户代码，也不伪造成功结果。
- GPU 资源登记与分配：容量、FIFO 排队、超容量/禁用资源拒绝、取消后按队列补位。
- 权限：成员及以上可写；只读成员可读；归档项目只读；所有响应 `private, no-store`。

### 非目标

- 不实现 JupyterHub 自身、用户服务器生命周期、容器编排或 GPU 调度器。
- 不实现代码补全、变量检查、内核状态、交互式流式输出或产物回收。
- 不实现自动轮询后台 Worker；执行状态由显式 GET 刷新（见 §4.4）。
- 不做公开多租户任意代码执行的隔离认证。

### 需求映射

| ID | 范围 |
| --- | --- |
| LAB-08 | Notebook 文档、单元格、版本、执行请求和状态展示 |
| LAB-09 | 外部 Runner 适配器、超时/资源上限配置、不可用状态 |
| LAB-11 | GPU 资源记录、分配、排队、拒绝和超时释放 |

## 2. 用户场景与行为

1. 成员在项目页打开「Notebook 与运行环境」，创建 Notebook；默认生成一个空代码
   单元格。
2. 成员添加/删除/上下移动代码或 Markdown 单元格，保存后得到新版本；历史版本在
   「版本历史」中只读查看。
3. 成员点击代码单元格的「运行」。若未配置 Runner，界面显示「Runner 未配置，代码
   没有被执行」，执行记录为 `unavailable`，没有输出。若配置了 Runner，请求提交后
   状态为 `running`，刷新后变为 `succeeded` 或 `failed`。
4. 成员登记 GPU 资源（型号、显存、卡数）；发起分配时：可用容量足够且无排队则
   `granted`，容量不足则 `queued`，超过总容量或资源被禁用则 `denied`。取消后队列
   按先来先得补位。
5. 只读成员能看到 Notebook、版本、执行和 GPU 面板，但不能保存、运行或分配。
6. 项目归档后，所有写操作返回 409 `project_archived`，读取保持可用。

## 3. 数据与接口

### 3.1 表（迁移 `0051`，`down_revision = "0050"`）

- `notebooks`：`id, project_id, created_by, name, description, current_version,
  created_at, updated_at`；项目内名称唯一。
- `notebook_versions`：`id, notebook_id, version_no, created_by, created_at, cells JSONB`；
  `(notebook_id, version_no)` 唯一，只插入不更新。
- `notebook_executions`：`id, project_id, notebook_id, version_id, version_no, cell_id,
  code, status, runner_name, runner_job_id, output, error_code, error_message,
  duration_ms, requested_by, requested_at, started_at, finished_at`。
  状态仅 `unavailable|running|succeeded|failed`。
- `gpu_resources`：`id, project_id, created_by, name, gpu_model, memory_gb,
  total_count, status(active|disabled), created_at, updated_at`；项目内名称唯一。
- `gpu_allocations`：`id, project_id, resource_id, requested_by, gpu_count,
  duration_minutes, purpose, status(queued|granted|denied|cancelled|expired), reason,
  granted_at, expires_at, created_at`。

有界值：Notebook 名称 1–200 字符、描述 ≤2000；单元格 ≤100 个，每个内容 ≤20000
字符，总计 ≤200000 字符；执行代码 ≤20000 字符，输出 ≤20000 字符；GPU 名称/型号
≤100，总卡数 1–64，显存 1–1024 GiB，单次申请 1–64 张、1–1440 分钟。

### 3.2 Notebook API

前缀 `/api/v1/projects/{project_id}/notebooks`。

`GET ""` → `NotebookSummary[]`：

```json
[{"id":"uuid","name":"分析","description":"","current_version":2,
  "cell_count":3,"created_at":"2026-12-03T00:00:00Z",
  "updated_at":"2026-12-03T00:01:00Z"}]
```

`POST ""`：

```json
{"name":"分析","description":"","cells":[{"type":"code","content":"print(1)"}]}
```

→ 201 `NotebookDetail`：

```json
{"id":"uuid","project_id":"uuid","name":"分析","description":"",
 "current_version":1,"version_id":"uuid",
 "cells":[{"id":"uuid","index":0,"type":"code","content":"print(1)"}],
 "created_at":"...","updated_at":"...","created_by":"uuid"}
```

`GET "/{notebook_id}"` → `NotebookDetail`（当前版本）。

`PUT "/{notebook_id}"`：

```json
{"expected_version":1,"name":"分析","description":"",
 "cells":[{"type":"markdown","content":"# 结果"},{"type":"code","content":"print(2)"}]}
```

→ 200 新 `NotebookDetail`；`expected_version` 与当前版本不一致时 409
`notebook_version_conflict`；同名 409 `notebook_name_exists`。

`GET "/{notebook_id}/versions?limit=20"` → 版本摘要数组，按 `version_no` 降序。

`GET "/{notebook_id}/versions/{version_no}"` → 不可变快照：

```json
{"version_no":1,"version_id":"uuid","notebook_id":"uuid",
 "created_at":"...","created_by":"uuid",
 "cells":[{"id":"uuid","index":0,"type":"code","content":"print(1)"}]}
```

### 3.3 执行 API

`POST "/{notebook_id}/executions"`：

```json
{"version_id":"uuid","cell_id":"uuid"}
```

→ 201 `ExecutionOut`：

```json
{"id":"uuid","notebook_id":"uuid","version_id":"uuid","version_no":1,
 "cell_id":"uuid","status":"unavailable","runner_name":null,
 "runner_job_id":null,"output":null,"error_code":"runner_unavailable",
 "error_message":"No notebook runner endpoint is configured; code was not executed.",
 "duration_ms":null,"requested_at":"...","started_at":null,"finished_at":null}
```

`GET "/{notebook_id}/executions?limit=20"` → `ExecutionOut[]`（不触发轮询）。

`GET "/{notebook_id}/executions/{execution_id}"` → `ExecutionOut`；若状态为
`running` 且 Runner 可用，则向适配器查询一次并持久化 `succeeded` / `failed`。

### 3.4 执行生命周期

```text
POST
 ├─ 未配置 NOTEBOOK_RUNNER_URL ─────────────→ unavailable (runner_unavailable)
 └─ 已配置 ─ adapter.submit ─→ running (runner_job_id)
                                 │ GET
                                 ├─ poll→running      保持 running
                                 ├─ poll→succeeded    写 output / finished_at
                                 └─ poll→failed       写 error_code / error_message
```

`unavailable` 是终态且不会生成输出。任何异常都不会把用户代码放到 API 进程内执行。

### 3.5 GPU API

前缀 `/api/v1/projects/{project_id}`。

- `GET /gpu-resources` → 资源及容量摘要：
  `{id,name,gpu_model,memory_gb,total_count,status,active_grants,queued_requests,available}`。
- `POST /gpu-resources` → 201 资源；重复名称 409 `gpu_resource_exists`。
- `PATCH /gpu-resources/{resource_id}` body `{"status":"disabled"}` → 200。
- `POST /gpu-allocations` body
  `{"resource_id":"uuid","gpu_count":2,"duration_minutes":60,"purpose":"训练"}` → 201
  `AllocationOut`。
- `GET /gpu-allocations?limit=50[&resource_id=uuid]` → `AllocationOut[]`。
- `POST /gpu-allocations/{allocation_id}/cancel` → 200 `AllocationOut`；终态再次取消
  409 `gpu_allocation_closed`。

分配规则（写操作先锁资源行）：

1. 资源 `disabled` → `denied`，原因 `gpu_resource_disabled`。
2. `gpu_count > total_count` → `denied`，原因 `gpu_capacity_exceeded`。
3. 已过期 `granted` 先标记 `expired`；随后按 FIFO 补位。
4. 若已有排队或空闲容量不足 → `queued`。
5. 否则 → `granted`，`expires_at = now + duration_minutes`。
6. 取消 granted 后，释放容量并按 FIFO 提升能放下且排在最前的请求。

### 3.6 Runner 接缝配置

| 变量 | 含义 |
| --- | --- |
| `NOTEBOOK_RUNNER_URL` | Runner bridge 基地址；为空即 `unavailable`。 |
| `NOTEBOOK_RUNNER_TOKEN` | 可选 Bearer token，仅从环境读取，不返回前端。 |
| `NOTEBOOK_RUNNER_NAME` | 记录到执行行的 Runner 名称，默认 `container-runner`。 |
| `NOTEBOOK_RUNNER_TIMEOUT_SECONDS` | HTTP 提交/轮询超时，默认 15 秒。 |
| `JUPYTERHUB_URL` | 部署侧的 JupyterHub 地址，供运维和文档标识；本切片不直接调用。 |

Bridge 契约（由外部实现，可代理 JupyterHub 或容器 Runner）：

```text
POST {NOTEBOOK_RUNNER_URL}/jobs
Authorization: Bearer <token>            # 若配置
{"kind":"notebook_cell","project_id":..., "notebook_id":..., "version_id":...,
 "cell_id":..., "code":"...", "limits":{"timeout_seconds":...}}
→ 202 {"job_id":"..."}

GET {NOTEBOOK_RUNNER_URL}/jobs/{job_id}
→ 200 {"status":"running|succeeded|failed","output":"...",
       "error_code":"...","error_message":"...","duration_ms":123}
```

非 2xx、超时、连接失败或响应不合法统一记为 `unavailable`（未执行），不伪造结果。

## 4. 验收标准

| 编号 | Given/When/Then | 证据 |
| --- | --- | --- |
| N1 | 成员可创建/读取/保存项目 Notebook；viewer 只读；外部用户 404；归档后写 409；响应 `private, no-store`。 | `test_lab_notebook.py::test_notebook_permissions_and_archived_readonly` |
| N2 | 保存追加不可变版本；旧版本内容不变；`expected_version` 冲突 409；版本快照可读。 | `test_notebook_versions_are_immutable_and_conflict` |
| N3 | 单元格按请求顺序保存；类型只能是 code/markdown；超过 100 个或单个 >20000 字符被拒绝。 | `test_notebook_cell_order_types_and_bounds` |
| N4 | 未配置 Runner 时执行请求为 `unavailable`，无输出、无 job id，且不执行代码（副作用文件不存在）。 | `test_execution_is_unavailable_without_runner_and_never_runs_in_process` |
| N5 | 注入 fake adapter 后，提交记录 job id 为 `running`，GET 轮询后为 `succeeded` 或 `failed`；只允许运行代码单元格；跨项目/Notebook 404。 | `test_execution_lifecycle_with_injected_adapter` |
| N6 | GPU 资源容量：空容量 grant；不足 queue；超总容量或禁用 deny；取消 granted 后 FIFO 补位；viewer 不可写；归档写 409。 | `test_gpu_capacity_queue_and_deny_rules` |
| N7 | 时间戳为 UTC（带 Z/offset），所有响应私有缓存，payload 有界。 | 上述测试断言 |
| N8 | 页面可创建 Notebook、编辑/排序单元格、保存、看到版本历史；运行按钮显示 Runner 未配置；GPU 资源可登记并显示分配结果。 | `web/e2e/lab-notebook.spec.ts` |

## 5. 技术决策与风险

- 复用 JupyterHub/容器 Runner，不在 ResearchOS 内自研执行沙箱；Runner URL 是唯一
  执行出口。
- 版本保存采用「当前版本号 + 期望版本号」乐观并发；不提供版本修改/删除。
- 执行状态不引入后台 Worker，避免在无 Runner 的离线构建里伪造异步结果；真实部署
  应由 Runner 回调或 Worker 轮询补齐（风险：当前 GET 轮询需用户刷新）。
- GPU 分配是项目级记录与静态规则，不是集群调度器；多机 GPU 仍需 Kubernetes +
  NVIDIA device plugin 接入。当前规则不支持抢占、优先级和跨项目共享。
- `JUPYTERHUB_URL` 单独配置不会让执行变为可用；必须提供符合 §3.6 契约的 bridge，
  以避免把 JupyterHub 登录态误当作执行隔离。
- 不保存用户代码执行产生的 environment / 内核状态；只保存代码快照和 Runner 返回的
  有界文本输出。

## 6. 实施计划与完成定义

1. 迁移 `0051` 与 `models.py` 末尾五个模型。
2. `researchos/runner.py` 适配器接口与 HTTP bridge；配置项。
3. `api/lab_notebook.py`：Notebook/版本/执行/GPU 路由，注册到 `main.py`。
4. `web/src/lib/types.ts`、`components/LabNotebook.tsx`、项目页挂载、中文错误映射。
5. 后端 pytest、Playwright e2e、静态检查。

完成定义：N1–N8 有对应测试文件与静态检查记录；不使用真实付费网络；不运行任意
用户代码；工作树干净。

## 7. 验收证据

- 后端 pytest：`uv run pytest tests/test_lab_notebook.py -q` → `6 passed`（真实嵌入式
  PostgreSQL；执行用注入 fake adapter，无外部网络）。
- `python -m compileall backend`、`python -m pyflakes`（改动文件）→ 通过。
- `python scripts/check_requirements.py` → `152 ids, 152 rows, 0 problems`。
- `npx tsc --noEmit` → 通过；`git diff --check` → 通过。
- Playwright e2e 已编写 `web/e2e/lab-notebook.spec.ts`，本任务只做静态检查，未启动全栈
  运行。
- 迁移编号按协调分配固定为 `0051`，其 `down_revision = "0050"`；本分支当前基线只
  包含到 `0044`，本地 pytest 用未提交的临时 `0050` 空迁移打通后运行。远端集成链补
  齐 `0050` 后应重新执行 `alembic upgrade head` 与 pytest。
