# EXTRA-02 研究时间机器（Research Time Machine）

- 状态：进行中（远端验收待补）
- 需求映射：`EXTRA-02`。复用现有 `research_events` 追加日志与不可变版本表，只读回看，不重放、不写库、不新增后台任务。
- 本切片不实现“比较两个版本”的并排 diff，也不重建未记录的历史。事件日志即事实上限。

## 1. 问题、目标与范围

**问题**：项目页只能看最新状态和最近若干条活动，无法回答“上周二我们当时的方案是什么、这篇论文当时是第几版”。事件已经写入，但缺少按时间范围、项目、类型和成员筛选的读取界面；对象版本也散落在各自表里。

**目标**：

- workspace 级（可再按项目）按 UTC 时间范围读取 `research_events`，游标分页稳定，返回渲染所需的项目名、成员名、对象路由和中文字段标签，前端不需要逐条回查。
- 选择某条事件时，从**已记录**的不可变版本行返回该对象在该时刻的版本元数据；没有版本历史的对象明确显示“无法重建”，不根据今天的数据反推。
- 前端提供时间机器页面：日期范围、键盘可用的日期滑块、按天分组的事件流、项目/类型/成员筛选、加载更多、加载/错误/空状态，以及跳转到现有详情页。

**范围内**

- `GET /api/v1/workspaces/{workspace_id}/time-machine`：`since`、`until`、`project_id`、`kind`、`actor_id`、`cursor`、`limit`。
- `GET /api/v1/workspaces/{workspace_id}/time-machine/snapshot`：按事件或按“对象 + 时刻”返回版本快照。
- 归档项目的事件照常出现，标记为历史；时间机器本身没有任何写操作。
- 只读权限：workspace viewer、member、admin、owner 都可读；非成员 404。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 事件重放、回滚、恢复旧状态 | 时间机器只读；写入需要单独设计审计与授权 |
| 两个版本并排 diff、逐字段变化高亮 | 本切片先证明“可定位、可追溯”；diff 另写规格 |
| 为 task/note/meeting 等补建版本历史表 | 需要迁移和大量回填；本切片只展示已记录数据 |
| 包含 workspace 级事件和个人阅读标记 | 个人阅读标记不是项目共享历史；与首页动态、周报口径一致 |
| 定时快照、后台重建、导出报告 | 只做按需读取 |

## 2. 行为

### 2.1 时间范围

- 请求必须提供带时区的 `since`、`until`；服务端统一换算为 UTC。
- 过滤边界**两端都包含**：`since <= created_at <= until`。测试覆盖 since、until 正好命中以及两侧各越界 1 秒。
- `until < since` 返回 422 `invalid_time_range`。
- 范围超过 366 天返回 422 `time_range_too_large`，避免一次扫描整段历史。
- 不带时区的参数返回 422 `invalid_time_range`；不是合法 UTC 时间的输入由 FastAPI 返回 422。

### 2.2 事件流与分页

- 只返回 `project_id IS NOT NULL` 的事件：项目研究历史不含 workspace 创建事件和个人阅读标记，与现有首页动态和项目活动口径一致。
- 排序：`created_at ASC, id ASC`。相同时间戳用事件 UUID 升序兜底，保证翻页不重复、不遗漏。
- `cursor` 为不透明 base64 游标（记录上一页最后一条的 `created_at` 与 `id`）。响应 `has_more` 表示是否还有下一页；`next_cursor` 只在 `has_more=true` 时给出。
- `limit` 取 1–200，默认 50。非法游标返回 422 `invalid_cursor`。
- `kind` 是事件类型前缀（`paper` 命中 `paper.imported`、`paper.parsed` 等），只允许小写字母、数字、下划线和点，最大 64 字符。
- `project_id` 必须在当前 workspace；否则 404，不泄露其他工作区的项目是否存在。
- `actor_id` 按成员过滤；历史成员或已离开成员的旧事件仍可按 actor id 查到。

### 2.3 返回数据

每条事件包含：稳定 `id`、`event_type`、`kind`、中文 `label`、`object_type`、`object_id`、项目 id/名称/是否归档、actor id/名称、`object_route`、原始 `payload`、UTC `created_at`。

`object_route` 指向现有页面：

| 对象 | 路由 |
| --- | --- |
| paper / paper_version | `/projects/{project}/papers/{paper}` |
| milestone | `/projects/{project}?milestone=...&milestone_version=...#milestones` |
| task | `/projects/{project}#tasks` |
| note（有 paper_id） | `/projects/{project}/papers/{paper}` |
| note（项目笔记） | `/projects/{project}#notes` |
| meeting | `/projects/{project}#project-meetings` |
| submission | `/projects/{project}#project-submissions` |
| glossary_term | `/projects/{project}#glossary` |
| project | `/projects/{project}` |
| 其他 | `/projects/{project}` |

响应头 `Cache-Control: private, no-store`。

### 2.4 快照：重建什么、不重建什么

快照只读下列不可变/按版本追加的表，并且只取 `记录时间 <= 事件时刻` 的最新一行：

| 对象 | 可重建内容 | 来源 |
| --- | --- | --- |
| paper | 事件时刻之前最新 PDF 版本（版本号、sha256、大小、页数、记录时间） | `paper_versions` |
| paper_version | 该版本号、sha256、大小、页数、记录时间 | `paper_versions` |
| milestone | 事件时刻之前最新版本（版本号、state、期限、记录时间） | `milestone_versions` |
| manuscript / manuscript_version | 事件时刻之前最新稿件版本号与记录时间 | `manuscript_versions` |

明确**不可重建**、返回 `unavailable` 而不是猜测的对象：

- `task`、`note`、`meeting`、`submission`、`glossary_term`、`project`、`workspace`：表里只有当前 `version` 计数，没有按版本保存的历史行。
- 版本记录晚于所选事件时刻（例如事件先于版本落库）：`not_recorded_yet`。
- 文献在所选时刻还没有 PDF：`no_recorded_version`。
- 事件仍在但对象已被删除或不可见（按事件查询时）：`object_deleted`；按对象显式查询时仍返回 404，避免探测其他工作区。

快照请求二选一：

- `event_id`：必须属于当前 workspace，事件本身提供对象与 `as_of`。
- `object_type` + `object_id` + `at`：按对象和显式 UTC 时刻查询；只支持上表可重建类型，其他类型 422 `unsupported_snapshot_object`。
- 同时给 `event_id` 与对象/时刻参数，或对象模式缺参数，返回 422 `invalid_snapshot_request`。

### 2.5 前端

- 新路由 `/time-machine`，页头提供入口；工作区多于一个时可切换。
- 默认最近 14 天（UTC 日），日期输入改变即重新加载；范围非法时显示提示且不发请求。
- 日期滑块映射当前范围，可用键盘左右键移动；`aria-label="浏览日期"`、`aria-valuetext="YYYY-MM-DD（UTC）"`，并显示当前浏览日期。
- 事件按 UTC 日期分组，每天显示日期与条数；时间显示为 `HH:mm:ss UTC`，不出现 `NaN`。
- 项目/类型/成员三个筛选项；切换后从第一页重新加载，不携带旧游标。
- 空范围显示独立空状态；加载失败显示 `role="alert"` 与重试；追加分页失败保留已显示事件。
- 每条事件有指向现有页面的链接；点击“查看当时版本”在行内展示快照，快照区标注“事件时刻 … 已记录的版本（不根据今天的数据反推）”。
- 归档项目的行显示“已归档（历史）”，链接仍可进入只读项目页；时间机器没有写操作入口。

## 3. 数据与接口

- **不新增迁移、不改表结构、不写任何行。** 只新增两个 GET 路由和一个 API 模块/前端页面。
- 依赖既有索引 `ix_events_project_time`；workspace 过滤走 `research_events.workspace_id` 索引。
- 错误码：`invalid_time_range`、`time_range_too_large`、`invalid_cursor`、`invalid_snapshot_request`、`unsupported_snapshot_object`；权限沿用 `not_found` / `forbidden`。
- 不新增列表总数查询：分页响应只给 `has_more`，避免对大范围额外计数。

## 4. 验收标准

后端使用真实 PostgreSQL；前端用 Playwright 对生产构建（本分支未在本地执行，见 §7）。

**范围与序列化**

- S1 Given 事件恰好落在 since、until 以及两侧 1 秒外，When 查询该范围，Then 只返回两端包含的事件；响应时间带 UTC 偏移。
- S2 Given 未给时区、until 早于 since、范围 367 天，Then 分别 422 `invalid_time_range`、`invalid_time_range`、`time_range_too_large`。
- S3 Given 空范围，Then `items=[]`、`has_more=false`、`next_cursor=null`。

**筛选**

- S4 Given paper/note/task 事件，When `kind=paper` 或 `kind=task`，Then 只返回对应前缀；`actor_id` 只返回该成员事件；`project_id` 只返回该项目事件。
- S5 Given 另一个 workspace 的同名项目或事件，Then 当前 workspace 查询看不到；用其他 workspace 的 `project_id` 过滤返回 404；非成员读取 404。

**分页**

- S6 Given 7 条完全相同时间戳的事件，When `limit=2` 连续翻页，Then 7 条各出现一次、无重复；相同时间戳按 id 稳定排序；非法游标 422。

**归档与只读**

- S7 Given 项目已归档，Then 其事件仍在历史中且 `project_archived=true`，路由可打开只读项目页；时间机器路由只接受 GET。

**快照**

- S8 Given 上传后的文献及其 `paper.imported` 事件，When 请求该事件快照，Then 返回版本号 1、`version_key`、sha256，与创建的版本一致。
- S9 Given 里程碑创建事件，Then 快照返回 v1、state 为 planned；task 事件快照返回 `unavailable` 且原因 `version_history_not_recorded`；不存在的 workspace 外事件返回 404。
- S10 Given 对象模式：paper 在版本创建前返回 `no_recorded_version`，版本创建后返回 v1；跨 workspace 404；不支持的 task 对象 422。

**前端**

- S11 多天事件 → 按 UTC 日分组、条数正确；日期滑块键盘可移动且有可读标签。
- S12 类型/项目筛选收窄结果；点击事件跳转到现有对象路由；里程碑快照显示“版本 v1 / 计划中”。
- S13 空范围显示空状态；页面不出现 `NaN`；加载失败可重试。

## 5. 决策、取舍与风险

- **只读优先**：不引入事件重放或写接口，避免把“查看历史”变成可能改数据的入口。时间机器不提供恢复/回滚。
- **口径与现有页面一致**：排除 `project_id IS NULL` 的事件，避免 viewer 看到他人的个人阅读标记；代价是 workspace 级事件不出现在时间机器中。
- **快照只读版本表**：paper/milestone/manuscript 有真实版本行；task/note 等没有历史记录，明确标为不可重建。没有可靠的逐字段历史，因此不做“当时任务标题”等推断。
- **时间一律 UTC**：项目事件和版本记录本来以 UTC 落库；前端按 UTC 日分组，避免浏览器时区让同一天折算不一致。日期输入明确标注 UTC。
- **分页不返回总数**：大范围计数成本高且会随并发写入漂移；只给 `has_more`。
- **风险**：按事件时刻查“最新版本”依赖版本行事务时间不晚于事件；同一事务内版本先 flush、事件后写，正常满足。若未来出现版本与事件乱序写入，会返回 `not_recorded_yet` 而不是错误历史。
- **风险**：366 天上限在事件量极大时仍可能较慢；后续若需要更宽范围，应改为按日聚合或离线索引。

## 6. 实施计划

1. 写本规格、目录行与需求状态。
2. 后端：`researchos/api/time_machine.py`、schemas、路由注册；真实 PostgreSQL 测试。
3. 前端：`/time-machine` 页面、`TimeMachine` 组件、类型与错误文案、现有页面锚点。
4. Playwright：多日分组、筛选、对象链接、快照、空范围、无 NaN。
5. 静态检查与证据记录；远端/CI 复验后再改“完成”。

## 7. 验收证据

本节只记录实际执行过的命令与结果。按任务约定，本分支**不本地运行 pytest 或 Playwright**，远端验收待补。

### 7.1 已执行

- `python -m compileall -q backend/researchos backend/tests scripts/e2e.py`：通过。
- `python scripts/check_requirements.py`：`152 ids, 152 rows, 0 problems`。
- `cd web && npm run typecheck`（`tsc --noEmit`）：通过。

### 7.2 新增但未本地运行

- 后端 `backend/tests/test_time_machine.py`：覆盖 S1–S10（范围两端、UTC、非法参数、kind/actor/project 筛选、跨 workspace、归档只读、同时间戳游标、快照可重建与不可重建）。
- 浏览器 `web/e2e/time-machine.spec.ts`：覆盖 S11–S13（多日分组与条数、滑块键盘、类型/项目筛选、里程碑事件链接、快照 v1/计划中、空范围、无 NaN）。测试通过 e2e 控制端点 `/shift-event` 把已由 API 写入的事件移到不同 UTC 日，不伪造事件内容。

### 7.3 未完成与已知限制

- 远端/CI 尚未运行后端与浏览器用例，因此状态保持“进行中（远端验收待补）”。
- 未实现两个版本的并排 diff；未为 task/note 等补建历史；workspace 级事件和个人阅读标记不在事件流中。
- 前端最多按 100 条一页追加；超过范围需继续点击“加载更多”。
