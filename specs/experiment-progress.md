# 实验进度监控（HOME-05）

- 状态：进行中（远端验收待补，见第 7 节）
- 需求映射：`HOME-05`（实验进度监控：按真实运行状态与指标展示，禁止猜测进度）
- 依赖：[032](./032-p2-experiment-runs.md)（外部实验运行登记）、[036](./036-p2-experiment-metrics.md)（结构化指标）、[005](./005-p0-cockpit.md)（工作区总览与活跃项目口径）、[experiment-statistics](./experiment-statistics.md)（失败记录不参与统计的既有约定）

## 1. 问题、目标、范围

**问题**：实验只能逐个项目打开“实验运行记录”查看。首页的总览、下一步建议和能力画像都没有把工作区里已经登记的外部实验运行汇总起来，成员无法快速判断哪些活跃项目有进展、哪个项目最近一次运行失败、最近哪些失败需要关注。

**目标**：服务端在一次只读请求里聚合工作区**活跃项目**的真实实验运行：按结果计数（已完成/失败）、每个项目最近一次运行、最近一次带指标的运行快照，以及最近窗口内的失败。首页新增一个紧凑面板，按固定顺序展示这些证据并链接到项目的实验运行区域。全部数字来自已登记记录；不猜测运行中、不生成指标、不调用模型。

**范围内**

- 新接口 `GET /api/v1/workspaces/{id}/experiment-progress`
- 首页“实验进度监控”面板：加载、错误重试、空工作区、无实验记录、失败高亮
- 每个项目的运行计数、最近运行、最近指标快照；最近失败列表与截断标记
- 后端 pytest 与 Playwright 用例、规格、README 与需求映射更新

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 运行中/排队/进度百分比 | 登记表只存 `completed` 或 `failed`，没有运行状态字段；不推断（规格与响应显式说明） |
| 接入 MLflow/Runner 或轮询外部系统 | 本切片只读已登记数据；接入另立规格，且不得伪造实时数据 |
| 新表、迁移、后台任务、事件写入 | 全部来自现有 `experiment_runs` 与 `projects` |
| 模型生成结论、异常原因或优先级解释 | 只做确定性聚合，避免幻觉 |
| 图表、趋势线或跨项目统计检验 | 指标只按原值展示；统计检验仍在项目页（`experiment-statistics`） |
| 已归档项目的监控 | 归档是只读历史，与总览的活跃项目口径一致 |

## 2. 用户场景与行为

### 2.1 角色、隔离与缓存

- 工作区成员（owner/admin/member/viewer）都能读取；非成员 404 `not_found`，不泄露工作区是否存在。
- 只读取请求工作区的活跃项目及其运行；其他工作区的项目、运行、指标和失败说明不会出现。
- 已归档项目完全排除：它的运行不计入计数、最近运行、指标或失败列表。
- 响应头 `Cache-Control: private, no-store`；不写数据库、不写事件、不调用模型。

### 2.2 聚合口径

所有时间以服务器 UTC 时刻为准，响应中的时刻都带 UTC 时区。

| 指标 | 规则 |
| --- | --- |
| 活跃项目 | `Project.workspace_id = 请求工作区` 且 `Project.status = 'active'`，与总览的活跃集合一致 |
| 计数 | 每个活跃项目按登记结果 `completed` / `failed` 计数；`runs = completed + failed` |
| 最近一次运行 | 项目内 `created_at` 最晚的一条；同一时刻按 `id` 降序确定 |
| 最近指标快照 | 项目内**最近一次存放了非空指标数组**的运行。展示前逐项校验：`value` 必须是有限数字，字符串、布尔、空值和旧记录中的非有限值被跳过，不输出 NaN；若该数组没有有效值则 `latest_metrics = null`，不回退到更早运行 |
| 最近失败 | 结果为 `failed`，且 `created_at` 落在 UTC 日历窗口 `[今天 − 6 天的 00:00, 服务器当前时刻]`（两端含）。窗口固定 7 天，响应给出 `recent_failure_since` 供界面说明 |
| 运行中 | 登记表没有该状态。响应固定 `running_supported = false`、`recorded_statuses = ["completed","failed"]`，界面说明不推断运行中 |

### 2.3 排序、上限与截断

1. 有实验记录的项目在前，按最近一次运行时间降序；没有记录的项目在后，按项目名称、ID 升序。所有比较都使用服务器返回的数据，保证同样数据每次顺序一致。
2. 每个项目内部的计数、最近运行和指标快照由服务端计算；界面不重排、不补值。
3. 项目列表最多 10 条，超出时 `projects_truncated = true`；计数仍覆盖全部活跃项目。
4. 失败列表按 `created_at` 降序、`id` 降序，最多 5 条，超出时 `failures_truncated = true`；每个项目的 `recent_failures` 计数仍覆盖整个窗口。

### 2.4 页面状态

- 加载中：显示“加载中…”。
- 失败：显示中文错误和“重试”按钮，复用现有 `ApiError` → `ApiFailure` 映射。
- 空工作区（没有活跃项目）：显示“工作区还没有活跃项目，无法监控实验进度。”，不显示占位项目或假数据。
- 有活跃项目但没有实验记录：显示“活跃项目还没有登记实验记录。”，并逐项目显示“暂无实验记录”。
- 有失败：在列表上方用失败徽标和“近 7 天失败的实验需要关注”分组展示运行标题、项目名、失败说明、UTC 时刻和记录短 ID；每条链接到 `/projects/{id}#project-experiments`。
- 项目卡显示运行标题、结果、UTC 时刻和记录短 ID，以及指标名称、数值和单位，便于回到项目页核对原始记录。
- 面板包含可展开的“统计口径”，说明活跃项目口径、无运行中状态、指标缺失处理和 UTC 失败窗口。
- 响应中的时刻均为 UTC；界面沿用全站 `formatTime` 按浏览器本地时区显示，但窗口和排序由服务端 UTC 值决定，页面不使用浏览器时钟计算。

## 3. 数据与接口

`GET /api/v1/workspaces/{workspace_id}/experiment-progress`（viewer 及以上）

响应 `ExperimentProgress`：

```json
{
  "generated_at": "2026-12-03T08:00:00Z",
  "recent_failure_days": 7,
  "recent_failure_since": "2026-11-27T00:00:00Z",
  "running_supported": false,
  "recorded_statuses": ["completed", "failed"],
  "totals": {
    "active_projects": 2,
    "projects_with_runs": 2,
    "runs": 3,
    "completed": 2,
    "failed": 1
  },
  "projects": [
    {
      "id": "…",
      "name": "Pilot",
      "runs": 2,
      "completed": 1,
      "failed": 1,
      "recent_failures": 1,
      "latest_run": {
        "id": "…",
        "created_at": "2026-12-03T07:30:00Z",
        "title": "Baseline failed",
        "outcome": "failed"
      },
      "latest_metrics": {
        "run_id": "…",
        "created_at": "2026-12-02T09:00:00Z",
        "outcome": "completed",
        "metrics": [{"name": "Accuracy", "unit": "%", "value": 87.0}]
      }
    }
  ],
  "projects_truncated": false,
  "failures": [
    {
      "id": "…",
      "project_id": "…",
      "project_name": "Pilot",
      "title": "Baseline failed",
      "created_at": "2026-12-03T07:30:00Z",
      "result": "Loss diverged"
    }
  ],
  "failures_truncated": false
}
```

- `generated_at`、`recent_failure_since` 和各时刻均为 UTC。
- 没有活跃项目时返回空 `projects` 与 `failures`，计数为 0，不写数据库。
- 没有实验记录时项目卡仍返回，`runs = 0`、`latest_run = null`、`latest_metrics = null`，用于显式空状态。
- `latest_metrics` 为 `null` 表示没有可展示的有效指标（没有非空指标数组，或最近的非空数组全部被过滤），不表示 0。
- 错误遵循现有 `ApiError` 契约；数据库异常由全局处理器返回统一错误。

## 4. 验收标准

后端用例使用真实 PostgreSQL，不用 mock；界面用真实浏览器。

- S1 Given 新注册工作区，When 读接口，Then 计数全 0、`projects=[]`、`failures=[]`、`running_supported=false`、`recorded_statuses=["completed","failed"]`、`recent_failure_days=7`；viewer 与 member 可读；非成员 404；响应 `private, no-store`。
- S2 Given 两个工作区各有项目与失败运行，Then 各自只看到自己的项目、计数和失败说明；跨工作区不出现。
- S3 Given 项目内多次运行，Then 计数准确；`latest_run` 是最新一条；`latest_metrics` 取最近一次带有效指标的运行（比它更新的无指标运行不会把它覆盖）；时刻为 UTC。
- S4 Given 缺少指标、指标值是非数字/布尔/空值，Then `latest_metrics` 为 `null` 或只含有效指标，响应文本不出现 NaN。
- S5 Given 失败运行分别在窗口起点、起点前 1 秒和当前时刻附近，Then 起点（含）与当前时刻（含）的记录出现，起点前 1 秒的不出现；项目 `recent_failures` 与列表一致。
- S6 Given 项目在登记运行后归档，Then 它不进入计数、项目列表或失败列表；其他活跃项目不受影响。
- S7 Given 11 个活跃项目各有失败运行，Then 项目列表最多 10 条并 `projects_truncated=true`，失败列表最多 5 条并 `failures_truncated=true`，计数仍为 11；连续两次请求的顺序一致。
- S8 Given viewer 读取，Then 聚合结果与 owner 相同（不含每次变化的 `generated_at`）。
- S9 S1–S8 已覆盖空工作区、权限、隔离、UTC、窗口边界、归档、截断和缺失指标。

**界面（真实浏览器）**

- V1 Given 活跃项目登记 1 条成功（带 Accuracy 指标）和 1 条失败运行，且另一个项目的运行已归档，Then 首页面板显示“登记实验 2 / 已完成 1 / 失败 1”，只显示 1 个项目卡，最近一次为失败，指标为 Accuracy 87 %，失败分组可见并链接到 `#project-experiments`；归档项目及其运行不出现；页面文字没有 NaN/undefined/null；点击项目链接进入项目页的实验运行区域。
- V2 Given 没有项目的工作区，Then 首页显示“工作区还没有活跃项目，无法监控实验进度。”，没有项目行或占位数据。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 无法得知运行中状态却猜测进度 | 登记表无该字段；响应显式 `running_supported=false`，界面与统计口径说明不推断 |
| 每项目一次查询造成 N+1 | 使用按活跃项目分组的计数、`DISTINCT ON` 的最近运行/最近指标、分组的失败计数和带上限的失败列表，查询数与项目数无关 |
| 归档项目仍被当作活跃监控对象 | 先取与总览相同的活跃项目集合，所有运行查询都用该集合过滤 |
| 旧数据或坏指标让接口输出 NaN | 只接受有限数字的 `value`，其余跳过；`latest_metrics` 可空，界面再加一层有限值保护 |
| 失败窗口边界含混 | 固定为 UTC 日历窗口 `[今天−6 00:00, 现在]` 两端含，响应给出 `recent_failure_since`，测试覆盖起点前 1 秒 |
| 大工作区响应过大 | 项目最多 10 条、失败最多 5 条，并返回截断标记；计数仍全量 |
| 排序不稳定 | 最近运行时间 → 项目名 → ID；失败时间 → ID；重复请求用例 |
| 指标被误当作可比较结论 | 只展示原始名称、数值和单位；比较与统计检验仍在项目页，失败记录不进入统计 |
| 跨工作区/归档泄漏 | 先按工作区和 `status='active'` 过滤项目，再以其 ID 过滤所有运行；非成员 404 |
| 面板与项目页口径漂移 | 最近运行、指标和失败全部直接读登记记录；“已完成/失败”与登记表单一致 |

**未验证的假设**：协调者的远端 PostgreSQL 与 Chromium 环境可用；真实浏览器时区不影响服务端 UTC 窗口。

## 6. 实施计划与完成定义

1. 规格、响应契约与聚合口径。
2. `researchos/api/experiment_progress.py`：Pydantic 模型、聚合、路由注册。
3. 首页 `ExperimentProgress` 组件与页面最小接入。
4. 后端 S1–S9、Playwright V1–V2。
5. 文档：本规格、README 索引、HOME-05 映射状态。

**完成定义**：第 4 节每条有自动化证据；本地 `compileall`、`check_requirements`、`tsc` 通过；远端 PostgreSQL、pytest 与 Chromium 验收后把 HOME-05 标为完成。本阶段只标“进行中”并注明远端验收待补。

## 7. 验收证据

记录日期 2026-12-03，Windows 工作副本 `local/home-experiment-progress`，基线 `f53e049`。**远端验收待补**：协调者负责 PostgreSQL pytest 与 Playwright；本工作副本只做本地静态验证。

### 7.1 本地已执行

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend` | 退出码 0，后端语法通过 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |
| `cd web; npx tsc --noEmit` | 退出码 0，TypeScript 通过 |

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| S1 | `backend/tests/test_experiment_progress.py::test_empty_workspace_has_explicit_zeros_and_is_private` |
| S2 | `test_other_workspaces_never_leak_in` |
| S3 | `test_counts_latest_run_and_latest_stored_metrics` |
| S4 | `test_missing_or_unusable_metrics_never_become_nan` |
| S5 | `test_recent_failure_window_is_inclusive_from_utc_midnight_six_days_back` |
| S6 | `test_archived_projects_are_not_monitored` |
| S7 | `test_project_and_failure_lists_are_capped_with_explicit_flags` |
| S8 | `test_viewers_see_the_same_aggregate_as_the_owner` |
| V1–V2 | `web/e2e/experiment-progress.spec.ts`（远端 Chromium 待跑） |

### 7.3 未验证与已知限制

- 远端 PostgreSQL 上的 `test_experiment_progress.py` 尚未运行。
- Chromium 上的 V1–V2 尚未运行。
- 没有接入 MLflow/Runner、没有实时轮询、后台任务或迁移。
- 运行中状态不显示，因为登记表只接受已完成/失败；接入真实 Runner 时需先扩展运行状态字段并改本规格。
- 指标只展示原始值，不做单位换算、聚合均值或显著性判断。
