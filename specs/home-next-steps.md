# 首页下一步科研建议（HOME-09）

- 状态：进行中（远端验收待补，见第 7 节）
- 需求映射：`HOME-09`（下一步科研建议：建议附依据、前提和接受按钮，不直接改变计划）
- 依赖：[004](./004-p0-tasks.md)（任务状态与期限）、[005](./005-p0-cockpit.md)（总览口径与里程碑进度）、[046](./046-p0-task-dependencies.md)（前置任务）、[009](./009-p0-cockpit-reading-activity.md)（阅读覆盖）、[024](./024-p1-writing-workspace.md)（稿件章节状态）、[submission-deadline](./submission-deadline.md)（投稿目标）

## 1. 问题、目标、范围

**问题**：首页已有总览计数、我的待办、组会和投稿倒计时，但成员仍要自己把逾期、受阻、里程碑、截稿、写作和阅读缺口拼成"现在该做什么"。计数是分散的，且没有可追溯的排序依据。

**目标**：服务端在一次只读请求里从工作区实时数据派生一组下一步建议。每条建议给出：类型、优先级、触发规则、中文依据、证据对象（ID/名称/状态）和应用内链接。列表按固定规则排序，同类有条数上限，同一对象的多条信号合并成一条。建议不落库、不改计划、不调用模型。

**范围内**

- 新接口 `GET /api/v1/workspaces/{id}/next-steps`
- 首页"下一步科研建议"面板（加载、错误重试、空状态）
- 任务（逾期/临近期限/前置未完成）、里程碑、投稿、写作和阅读五类规则
- 后端 pytest 与 Playwright 用例、规格与需求映射更新

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 保存建议、接受按钮或一键建任务 | 本切片要求只读且不落库；接受动作会改变计划，另行设计（见 DECISIONS） |
| 模型生成摘要或排序 | 规则已给出可核对依据，模型叙事不增加可追溯性；不调用模型网关 |
| 提醒、邮件、通知 | 需要投递渠道；见 AUDIT-08 |
| 跨项目推荐文献、分配负责人或预测完成时间 | 没有可核实数据，避免编造优先级 |
| 迁移或新表 | 全部来自现有表；没有持久化 |

## 2. 用户场景与行为

### 2.1 角色、隔离与缓存

- 工作区成员（owner/admin/member/viewer）都能读取；非成员 404 `not_found`，不泄露工作区是否存在。
- 只读取请求工作区的数据；其他工作区的任务、项目、文献和投稿不会出现。
- 阅读缺口使用调用者本人的阅读标记，个人标记不跨用户共享。
- 已归档项目完全排除：它的任务、里程碑、投稿、稿件和文献都不是待办。
- 响应头 `Cache-Control: private, no-store`。

### 2.2 规则与优先级

所有日期以服务器 UTC 时刻判定的"今天"为准，与总览一致。只有真实存在的信号才产生建议。

| 维度 | 触发规则（规则 ID） | 优先级 | 上限 |
| --- | --- | --- | --- |
| 任务 | `task.overdue`：状态为待办/进行中/受阻且 `due_date < 今天`（与总览的逾期定义相同） | high | 5 |
| 任务 | `task.due_soon`：状态未完成且 `今天 ≤ due_date ≤ 今天 + 3 天` | medium | 同上 |
| 任务 | `task.blocked`：状态未完成且至少一个前置任务状态不是 `done`（与总览"等待前置"相同；取消的前置也算未完成） | high | 同上 |
| 里程碑 | `milestone.overdue`：当前版本 `state = planned`、有目标日期且 `due_date < 今天`（与总览的逾期里程碑相同） | high | 3 |
| 里程碑 | `milestone.upcoming`：当前版本 `state = planned`、有目标日期且 `今天 ≤ due_date ≤ 今天 + 14 天` | medium | 同上 |
| 投稿 | `submission.nearest`：每个活跃项目"不早于服务器当前时刻"的最近一个投稿目标 | 剩余 ≤ 14 天 high；≤ 30 天 medium；否则 low | 3 |
| 写作 | `writing.unconfirmed_chapters`：当前稿件已记录章节，且有章节不是 `confirmed` | medium | 3 |
| 写作 | `writing.outline_only`：有稿件只有大纲、没有正文 | medium | 同上 |
| 写作 | `writing.unknown_version`：稿件当前版本无法识别写作进度 | low | 同上 |
| 阅读 | `reading.unread`：当前 PDF 版本中未标记为已读的版本数 > 0 | low | 2 |
| 阅读 | `reading.unparsed`：当前版本尚未完成解析的文献数 > 0 | medium | 同上 |

同一任务同时逾期且受阻时只产生一条 `kind = task` 的建议，`signals` 同时列出两个规则，优先级取 high。里程碑按当前版本去重；投稿每个项目只取最近的一个；写作和阅读各项目各一条，并把该项目内的多个信号合并。这样多个信号不会对同一对象重复计数。

### 2.3 排序与证据

1. 先按优先级 `high → medium → low`；
2. 再按时间锚点升序：任务/里程碑用目标日期，投稿用截止时刻，均归一到 UTC；没有锚点的排在同类有日期的之后；
3. 再按类型 `task → milestone → submission → writing → reading`；
4. 最后按首条证据对象的 ID 字符串升序，保证同样数据每次返回相同顺序。

同类上限在排序后截取，不改变已确定的顺序。每条建议包含：

- `kind`、`priority`、`signals`（上面的规则 ID）；
- `title`、`rationale`（中文，写明日期、天数、章节数、前置任务名等具体信号）；
- `project_id`、`project_name`；
- `link`：应用内已存在的路由。任务和投稿指向 `/projects/{id}`；里程碑指向 `#milestones`；写作指向 `#project-questions`；阅读指向 `#project-papers`；
- `evidence`：实际被读取的对象（任务、前置任务、里程碑、投稿目标或项目聚合），含 `id`、`name`，任务和前置任务另带 `status`；
- `due_date`（任务/里程碑）或 `deadline_at`（投稿，UTC）。

### 2.4 页面状态

- 加载中：显示"加载中…"。
- 失败：显示中文错误和"重试"按钮，复用 `ApiError` → `ApiFailure` 的错误映射。
- 空：工作区没有活跃项目，或所有维度都没有真实信号时，显示"没有需要立刻处理的事项"，不显示占位行。
- 有数据：按服务端顺序显示类型、优先级徽标、项目名、日期/截止时间、依据与证据；标题链接到对应项目或锚点。
- 页面不读浏览器时钟，不重新排序。

## 3. 数据与接口

`GET /api/v1/workspaces/{workspace_id}/next-steps`（viewer 及以上）

响应 `NextSteps`：

```json
{
  "generated_at": "2026-12-03T08:00:00Z",
  "today": "2026-12-03",
  "items": [
    {
      "kind": "task",
      "priority": "high",
      "signals": ["task.overdue", "task.blocked"],
      "title": "Write the pilot report",
      "rationale": "期限 2026-12-01 早于今天 2026-12-03，已逾期 2 天；前置任务尚未完成：Collect data。",
      "project_id": "…",
      "project_name": "Pilot",
      "link": "/projects/…#project-papers",
      "evidence": [
        {"kind": "task", "id": "…", "name": "Write the pilot report", "status": "todo"},
        {"kind": "prerequisite", "id": "…", "name": "Collect data", "status": "todo"}
      ],
      "due_date": "2026-12-01",
      "deadline_at": null
    }
  ]
}
```

- `generated_at` 和 `today` 取自同一个 UTC 时钟读数；`deadline_at` 统一为 UTC。
- 空工作区返回 `items: []`，不写数据库、不调用模型。
- 错误遵循现有 `ApiError` 契约；非成员 404，数据库异常由全局处理器返回 500 `database_unavailable` 一类错误。

## 4. 验收标准

后端用例使用真实 PostgreSQL，不用 mock。

- S1 Given 新注册工作区，When 读 next-steps，Then `items = []`、`today` 为 UTC 今天、`generated_at` 为 UTC；viewer 读到同样空列表；非成员 404；响应 `private, no-store`；模型调用次数为 0。
- S2 Given 未完成任务期限为昨天、今天、今天+3、今天+4，以及已完成/已取消/无期限任务，Then 只有昨天为 `task.overdue` high，今天和今天+3 为 `task.due_soon` medium，其余不出现；逾期边界严格是"早于今天"。
- S3 Given 前置任务为待办，When 后继任务未完成，Then 产生 `task.blocked` 且证据含前置任务 ID/状态；When 前置改为完成，Then 后继不再出现；取消的前置仍算未完成，与总览一致。
- S4 Given 一个任务既逾期又有未完成前置，Then 只产生一条任务建议，`signals` 含两条规则，优先级 high。
- S5 Given 待验收里程碑目标日期为昨天、今天+10、今天+15，另有已验收里程碑和归档项目里程碑，Then 只有昨天（high）与今天+10（medium）出现，链接带 `#milestones`。
- S6 Given 活跃项目有多个未来投稿，Then 每个项目只取最近的一个；≤14 天 high、≤30 天 medium、其余 low；已过、归档项目和其他工作区的投稿不出现；`deadline_at` 为 UTC。
- S7 Given 稿件有已确认/待确认章节、仅有大纲的稿件、无法识别版本的稿件，Then 分别产生 `writing.unconfirmed_chapters`、`writing.outline_only`、`writing.unknown_version`，链接带 `#project-questions`；归档项目不出现。
- S8 Given 新上传但未解析的当前 PDF，Then 阅读建议含 `reading.unread` 和 `reading.unparsed`（medium）；解析完成后只剩 `reading.unread`（low）；标记已读后消失；其他成员仍看到自己的未读；归档项目不出现。
- S9 Given 7 个不同日期的逾期任务，Then 只返回 5 条任务建议，按期限升序；连续两次请求的 `items` 完全一致。
- S10 Given 两个工作区各有逾期任务，Then 各自只看到自己的建议；跨工作区读取 404。
- S11 Given 一个项目有逾期任务、受阻任务、里程碑和投稿后归档，Then 它不产生任何建议；活跃项目的建议不受影响。
- S12 空工作区和无模型调用由 S1 覆盖。

**界面（真实浏览器）**

- V1 Given 种入逾期任务、受阻任务、待验收里程碑和未来投稿，Then 首页显示 4 条建议，第一条为 high 的逾期任务，包含四类标题，优先级顺序为 high/high/high/medium；所有链接以 `/projects/` 开头且包含合法锚点；页面文字没有 NaN/undefined/null；点击标题进入项目页。
- V2 Given 没有项目的工作区，Then 首页显示"没有需要立刻处理的事项"，没有建议行，也没有 NaN/undefined/null。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 建议与总览口径漂移 | 逾期、等待前置、里程碑逾期直接复用总览相同定义（`due_date < today`、`status != done`、`state = planned`）；新增阈值只用于"临近"，写在规格和代码常量里 |
| 排序不稳定 | 使用优先级 → UTC 锚点 → 类型 → 证据 ID 的全序，测试连续请求结果一致 |
| 同一对象重复出现 | 任务按任务合并信号；里程碑按当前版本；投稿每项目只取最近；写作/阅读每项目一条 |
| 归档项目仍被建议 | 所有查询先限定活跃项目集合，再按工作区过滤 |
| 个人阅读数据泄露 | 阅读覆盖按调用者 ID 计算，响应标记 `private, no-store`；不写公共事件 |
| 规则给出的建议被误当作系统决策 | 面板明示"规则计算、不改计划、不保存"，每条带规则 ID 和证据，不提供接受按钮 |
| 无数据时出现占位或模型幻觉 | 空列表即空状态；接口不调用模型；不持久化 |
| 日期/时区显示错一天 | 任务和里程碑只有日期；投稿存绝对时刻并统一为 UTC；前端只在服务端返回值上格式化 |
| 大工作区一次查询过多 | 每类有上限，任务只在"临近或受阻"时读取；查询按工作区与活跃项目过滤，未新增 N+1 查询 |

**未验证的假设**：协调者的远端数据库和 Chromium 环境可用；时区跨日和夏令时边界没有专门测试。

## 6. 实施计划与完成定义

1. 规格、数据契约与规则表。
2. 新路由 `next_steps.py`、Pydantic 模型、总览同口径复用、路由注册。
3. 首页 `NextSteps` 组件与页面最小接入。
4. 后端 S1–S11、Playwright V1–V2。
5. 文档：本规格、README 索引、HOME-09 映射状态。

**完成定义**：第 4 节每条有自动化证据；本地 `compileall`、`check_requirements`、`tsc` 通过；远端 PostgreSQL、pytest 与 Chromium 验收后把 HOME-09 标为完成。本阶段只标"进行中"并注明远端验收待补。

## 7. 验收证据

记录日期 2026-12-03，Windows 工作副本 `local/home-next-steps`，基线 `444127f`。**远端验收待补**：协调者负责 PostgreSQL pytest 与 Playwright；本工作副本只做本地静态验证。

### 7.1 本地已执行

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend` | 退出码 0，后端语法通过 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |
| `cd web; npm run typecheck` | 退出码 0，TypeScript 通过 |

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| S1 | `backend/tests/test_next_steps.py::test_s1_viewers_read_strangers_do_not_and_an_empty_workspace_is_explicit` |
| S2 | `test_s2_overdue_and_due_soon_follow_the_overview_boundary` |
| S3 | `test_s3_blocked_counts_only_unfinished_prerequisites` |
| S4 | `test_s4_one_task_with_overdue_and_blocked_is_deduplicated` |
| S5 | `test_s5_milestone_due_dates_only_include_planned_near_revisions` |
| S6 | `test_s6_the_nearest_future_submission_per_active_project_is_ranked` |
| S7 | `test_s7_unconfirmed_chapters_and_missing_progress_are_reported` |
| S8 | `test_s8_reading_gaps_are_personal_and_clear_when_resolved` |
| S9 | `test_s9_kind_caps_and_order_are_deterministic` |
| S10 | `test_s10_other_workspaces_never_appear` |
| S11 | `test_s11_archived_projects_are_excluded_from_every_rule` |
| S12 | `test_s1_...`（空工作区与 `model_api.calls == []`） |
| V1–V2 | `web/e2e/home-next-steps.spec.ts`（远端 Chromium 待跑） |

### 7.3 未验证与已知限制

- 远端 PostgreSQL 上的 `test_next_steps.py` 尚未运行。
- Chromium 上的 V1–V2 尚未运行。
- 没有接受按钮、提醒、模型叙事、持久化和迁移。
- 里程碑"临近"窗口为 14 天，任务"临近"窗口为 3 天，均为此规格定义的展示阈值。
- 投稿按项目只取最近一个，且不做人工核实提醒；仍以 `date_source`/`verified_at` 为准。
