# 项目进度统计与风险检测

关联 `PROJ-05`、`PROJ-08`，接续 [005](005-p0-cockpit.md)、[046](046-p0-task-dependencies.md)、[home-metrics-contract](home-metrics-contract.md)、[submission-deadline](submission-deadline.md)。

## 1. 问题、目标与范围

**问题**：项目页有任务、里程碑、投稿和实验记录，但成员要在多个面板之间自己对照，才知道项目是否落后、哪些事项有风险。工作区首页只有按项目的汇总，项目页没有一处口径明确、与首页一致的进度说明。

**目标**：为单个项目提供一个只读接口和一块「进度与风险」面板。所有数字来自数据库事实，使用与工作区总览相同的任务进度、逾期、前置等待和里程碑定义；风险规则有稳定 ID、固定严重级别、证据数量和最多 5 个示例。响应只有一个服务端 `generated_at` 时刻和由它派生的 UTC 日期，没有缓存，不调用模型。

**范围内**

- `GET /api/v1/projects/{project_id}/analytics`（viewer 可读）
- 任务状态计数、未完成数、逾期数、受阻数、完成/有效分母/百分比、等待前置数、前置已取消数
- 当前版本里程碑按状态计数和逾期待验收数
- 项目内最近一次未过期投稿及 `days_left`
- 项目内全部实验运行按结果的计数和最近记录（窗口与上限见 3.4）
- 7 条固定风险规则，按严重级别再按 ID 排序
- 项目页「进度与风险」面板：统计、口径行、风险列表、加载/失败/空状态、归档只读提示
- 后端真实 PostgreSQL 用例与 Chromium E2E

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 重复研究/相似度检测 | `PROJ-08` 余项。需要向量与语义判断，本切片只做可从库中直接计数的事实；不猜测相似。 |
| 资源不足、缺实验等需要外部预算或运行环境的判断 | 库里没有资源配额、排队或运行时长事实，无法计算；不伪造。 |
| 风险评分、健康总分、趋势图 | 没有可据以加权的定义；只给计数和规则命中，不合成评分。 |
| AI 建议、解释或优先级排序 | 不调用模型。严重级别是固定规则，不是模型判断。 |
| 新数据库表或迁移 | 全部读时计算。 |
| 跨项目或跨工作区汇总 | 权限边界仍是工作区；非成员和跨工作区项目一律 404。 |

## 2. 用户场景与行为

### 2.1 权限

- `require_project(db, user, project_id, "viewer")`：工作区任何角色（含 viewer）可读，内容相同。
- 非成员、跨工作区或不存在的项目返回 404，不泄露项目是否存在。
- 归档项目仍可读，统计与风险照常计算；响应和面板标注只读，不提供写操作。
- 响应头 `Cache-Control: private, no-store`。

### 2.2 页面

项目页新增 `data-testid="project-analytics"` 面板，位于项目资料下方：

- 标题「进度与风险」；归档项目显示「已归档，只读」。
- 统计区：任务各状态、完成/有效分母/百分比、等待前置、逾期、受阻；里程碑待验收/已验收/已归档/逾期；下一次投稿与剩余天数；实验完成/失败次数。
- 口径行 `data-testid="analytics-basis"`：写明 UTC 日期、`generated_at`（本地时间显示）、逾期、等待前置、里程碑、投稿和实验窗口的定义。
- 风险列表按服务端顺序显示（严重级别再 ID）；每条有 `data-testid="analytics-risk"`、`data-rule`、`data-severity`，显示中文说明、数量和最多 5 个示例。
- 示例链接：任务到项目页 `#tasks`，里程碑到 `#milestones`，投稿到 `#project-submissions`，实验到 `#project-experiments`；只显示 ID 与名称，不展开正文。
- 空状态：没有任务、没有里程碑、没有投稿、没有实验、没有风险分别显示明确中文说明，不显示 NaN/undefined。
- 加载显示 `Loading`，失败显示 `ErrorNotice` 并可重试；viewer 同样可见。

## 3. 数据与接口

不新增表、不新增迁移。一个请求内所有字段共享同一 `generated_at`（`datetime.now(UTC)`）和 `today = generated_at.date()`，不做缓存。

### 3.1 `GET /api/v1/projects/{project_id}/analytics`

```json
{
  "project_id": "…",
  "project_status": "active",
  "read_only": false,
  "generated_at": "2026-12-03T08:00:00Z",
  "today": "2026-12-03",
  "tasks": {
    "todo": 2, "doing": 1, "blocked": 1, "done": 3, "cancelled": 1,
    "open": 4, "overdue": 1, "blocked_count": 1,
    "waiting_prerequisite": 2, "cancelled_prerequisite": 1,
    "completed_tasks": 3, "eligible_tasks": 7, "percent": 42,
    "empty_reason": null
  },
  "milestones": {
    "planned": 2, "accepted": 1, "archived": 0, "overdue": 1,
    "empty_reason": null
  },
  "submission": {
    "upcoming": {
      "id": "…", "venue": "…", "deadline_at": "2026-12-10T15:59:00Z",
      "days_left": 7, "timezone": "Asia/Shanghai", "date_source": "…"
    },
    "empty_reason": null
  },
  "experiments": {
    "completed": 4, "failed": 2, "total": 6,
    "window": "all_recorded", "example_limit": 5,
    "latest": [{"id": "…", "name": "…", "outcome": "failed", "created_at": "…"}],
    "empty_reason": null
  },
  "risks": [
    {"id": "waiting_on_cancelled_prerequisite", "severity": "critical", "count": 1,
     "message_zh": "有 1 个未完成任务的前置任务已取消，依赖仍不满足。",
     "examples": [{"id": "…", "name": "…"}]}
  ],
  "risks_empty_reason": null
}
```

### 3.2 任务统计

任务范围是该项目的全部任务（不因项目归档而排除）。计数与定义：

- `todo/doing/blocked/done/cancelled`：按 `Task.status` 计数，固定包含五个键。
- `open = todo + doing + blocked`（复用 `OPEN_TASK_STATUSES`）。
- `overdue`：`status in OPEN_TASK_STATUSES` 且 `due_date < today`，复用 `overdue_condition` 的同一口径；期限为今天不算逾期。
- `blocked_count`：`status = "blocked"` 的任务数。
- `completed_tasks = done`；`eligible_tasks = done + open`；`percent = completed_tasks * 100 // eligible_tasks`（向下取整）；没有有效任务时 `percent = null`。
- `empty_reason`：无任务为 `no_tasks`；有任务但 `eligible_tasks = 0`（全部取消）为 `all_cancelled`；否则 null。与总览定义一致。
- `waiting_prerequisite`：状态为 `todo/doing/blocked` 且至少有一个前置 `status != "done"` 的任务数，每任务只计一次。取消的前置仍未满足（spec 046）。
- `cancelled_prerequisite`：状态为 `todo/doing/blocked` 且至少有一个前置 `status = "cancelled"` 的任务数，每任务只计一次；是等待前置的子集。

项目归档时仍返回这些计数；工作区总览的「活跃项目才计入汇总」是工作区级规则，不是项目级统计口径。

### 3.3 里程碑统计

只读每个 `Milestone` 的当前版本（`MilestoneVersion.version == Milestone.current_version`），不读历史版本。按当前版本 `state` 计入 `planned/accepted/archived`。`overdue`：`state = "planned"` 且 `due_date < today`；目标日期为今天不算逾期，与总览一致。`empty_reason`：`planned + accepted = 0` 时为 `no_milestones`（仅有归档版本也算没有可跟踪里程碑）；否则 null。

### 3.4 投稿与实验

- 投稿：项目内 `deadline_at >= now` 中最早的一条，`days_left = (deadline_at 的 UTC 日期 - today).days`。没有时 `upcoming = null`、`empty_reason = "no_upcoming_submission"`。
- 实验：窗口为该项目全部已登记运行 `all_recorded`（记录不可变，不按时间过滤）；`completed/failed/total` 按 `record.outcome` 计数；`latest` 为 `created_at DESC, id DESC` 的最多 5 条（含结果），示例上限 `example_limit = 5`；没有运行时 `empty_reason = "no_runs"`。不评价实验质量，不做复现认证。

### 3.5 风险规则

只在该规则 `count > 0` 时输出。示例最多 5 个、按固定顺序取，只有 `id` 和 `name`（任务/里程碑/实验为标题，投稿为会议名），不含正文。

| ID | 严重级别 | count | 含义 |
| --- | --- | --- | --- |
| `overdue_tasks` | warning | 逾期任务数 | 未完成且期限早于 UTC 今天 |
| `blocked_tasks` | warning | 状态受阻的任务数 | 数据库中的 `blocked` |
| `waiting_on_cancelled_prerequisite` | critical | 等待已取消前置的未完成任务数 | 已取消的依赖永远不能满足，需要人工决定 |
| `milestone_overdue` | warning | 逾期待验收里程碑数 | 当前版本 `planned` 且目标日期早于今天 |
| `submission_due_soon` | warning | 14 天内截止的未过期投稿数 | `0 <= days_left <= 14` |
| `experiment_failures` | warning | 全部已记录失败运行数 | 窗口同 3.4，不做成功率推断 |
| `all_tasks_cancelled` | info | 已取消任务数 | 项目有任务且全部已取消 |

严重级别是固定规则，不按数量升级。输出顺序：`critical`、`warning`、`info`；同级别按 ID 字典序。没有规则命中时 `risks = []` 且 `risks_empty_reason = "no_risks"`。

## 4. 验收标准

后端用真实 PostgreSQL，不用 mock。

- A1 Given 新项目没有任何任务/里程碑/投稿/实验，Then 所有计数为 0、`percent` 与 `upcoming` 为 null、`empty_reason` 正确、`risks` 为空且 `risks_empty_reason = "no_risks"`。
- A2 Given 期限为昨天和今天的未完成任务，Then 只有昨天的计入 `overdue` 和 `overdue_tasks`。
- A3 Given 一个未完成任务的前置已取消、另一个的前置已完成，Then 两者都不满足依赖时只计前者；`cancelled_prerequisite` 和 critical 规则只含前者。
- A4 Given 里程碑先验收再编辑产生新版本，以及历史版本逾期，Then 只按当前版本计数；目标日期为今天不计逾期，昨天计逾期。
- A5 Given 归档项目，Then owner、member、viewer 仍可读且内容一致，`read_only = true`；非成员和跨工作区项目 404。
- A6 Given 7 天内、20 天后和已过期的投稿，Then `upcoming` 是最早未过期的一条、`days_left` 按 UTC 日期算；只有 7 天内的命中 `submission_due_soon`。
- A7 Given 2 次完成、7 次失败实验，Then 计数正确，`latest` 最多 5 条，`experiment_failures` 的示例最多 5 条。
- A8 Given 另一工作区有同名任务/里程碑，Then 本接口 404 或内容只含本项目，任何私有标题都不跨工作区出现。
- A9 Given 多条规则同时命中，Then `risks` 按严重级别再 ID 排序。

**界面（Chromium）**

- N1 Given 项目有逾期任务、受阻任务、逾期里程碑、临期投稿和失败实验，Then 面板显示统计数字，风险项带对应 `data-rule`，按服务端顺序。
- N2 Given 空项目，Then 面板显示各空状态，无 NaN/undefined。
- N3 Given 归档项目和 viewer，Then 面板可读并标注只读。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 统计口径与首页不一致 | 逾期复用 `overdue_condition`；任务进度和等待前置沿用总览公式；里程碑只读当前版本。 |
| 一个请求内多次查询被并发写插入 | 所有日期判断共用一个 `generated_at/today`；读取不缓存。跨查询的严格 REPEATABLE READ 快照未实现，作为已知限制记录。 |
| 项目任务/运行很多时一次读全部行 | 任务行仅取 id/title/status/due_date/created_at；实验计数用 SQL 聚合，示例单独 LIMIT 5。未做大数据量性能测量。 |
| 风险被理解为质量评价 | 规则只输出计数和固定 ID；不评分、不做相似度或语义判断。 |
| 私有内容泄露 | 项目权限先行；示例只含 ID 和名称，且限定在本项目；用例 A5、A8。 |

**未验证的假设**：单个项目任务数在数千以内；跨查询并发写入的严格快照未测试。

## 6. 实施计划与完成定义

1. 新增 `backend/researchos/api/analytics.py`，注册路由；响应模型同文件。
2. `backend/tests/test_project_analytics.py` 覆盖 A1–A9。
3. 前端 `ProjectAnalytics.tsx`、类型、项目页接入；任务面板补 `id="tasks"` 锚点。
4. `web/e2e/project-risk.spec.ts` 覆盖 N1–N3。
5. 文档：本规格、README 注册、REQUIREMENTS 仅改 PROJ-05 与 PROJ-08。

**完成定义**：第 4 节每条有自动化用例；类型检查、`compileall`、需求映射检查通过；远端 PostgreSQL/Chromium 由协调者执行。`PROJ-05`、`PROJ-08` 标「进行中」，注明重复研究检测不在本切片。

## 7. 验收证据

记录日期 2026-12-03，本地 Windows 工作副本；远端 PostgreSQL 与 Chromium 验收待协调者执行。

### 7.1 本地自动检查

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend` | 退出码 0 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems`，退出码 0 |
| `cd web; npm run typecheck` | 退出码 0（含 `e2e/**/*.ts`） |

按协调要求，本地不启动 PostgreSQL、不运行 pytest、不运行 Playwright；这些由远端执行。

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| A1 | `test_a1_empty_project_has_explicit_zeros` |
| A2 | `test_a2_overdue_boundary_uses_the_utc_date` |
| A3 | `test_a3_cancelled_prerequisites_are_still_waiting` |
| A4 | `test_a4_milestones_use_only_the_current_version` |
| A5 | `test_a5_archived_projects_are_readable_and_outsiders_get_404` |
| A6 | `test_a6_submission_days_left_and_due_soon_window` |
| A7 | `test_a7_experiment_counts_and_examples` |
| A8 | `test_a8_private_titles_never_leak_across_workspaces` |
| A9 | `test_a9_risks_are_ordered_and_the_cancelled_project_is_info` |
| N1–N2 | `web/e2e/project-risk.spec.ts`。N3 的归档只读部分并入 N1；viewer 可见性由后端 A5 覆盖 |

### 7.3 未验证与已知限制

- 远端真实 PostgreSQL 运行、迁移漂移和 Chromium 运行待补。
- 多个查询在同一个请求内无缓存，共享一个 `generated_at`；跨查询的严格 REPEATABLE READ 快照未实现，并发写入时的原子性未测试。
- 单项目任务数按数千以内设计，未做大数据量性能测量。
- `PROJ-08` 的重复研究相似度检测不在本切片；资源不足因库内没有配额/排队事实未实现。
