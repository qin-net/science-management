# Research Pulse 风险/机会（HOME-13）

关联 [HOME-13](../ResearchOS开发文档.md)、[005](005-p0-cockpit.md)、[home-next-steps](home-next-steps.md)、[project-analytics](project-analytics.md)、[submission-deadline](submission-deadline.md)、[daily-report](daily-report.md)。

## 1. 问题、目标与范围

**问题**：首页已有总览、下一步建议、投稿倒计时和能力画像，但分散在不同面板。成员要自己把「实验连续失败」「任务/里程碑逾期」「投稿临近」「项目长期没有动静」「新建任务突然集中」联系起来，才知道哪里需要先看一眼。若让模型直接读数据库并给结论，模型可能编造次数、日期或原因，无法核对。

**目标**：在工作区首页增加一块紧凑的「Research Pulse」面板。服务端先按固定规则、固定阈值和固定窗口从活动项目计算风险信号；每条信号包含规则 ID、严重级别、纯事实计数/UTC 日期、受影响对象 ID 与链接。模型只作为可选的第二步，把一条已计算的事实转写成谨慎的中文解释（「可能与……有关」是假设），不参与事实计算。模型不可用时退回规则自己写的句子。反馈只保留在浏览器会话，不伪造服务端持久化。

**范围内**

- `GET /api/v1/workspaces/{workspace_id}/research-pulse`（viewer 可读）
- 仅活动项目；归档项目像总览一样排除
- 六条固定规则：任务逾期、里程碑逾期、窗口内重复实验失败、项目停滞、投稿临近、工作量集中
- 固定严重级别、窗口、阈值、证据上限 5、总条数上限 12、确定性排序
- `POST /api/v1/workspaces/{workspace_id}/research-pulse/explain`：对当前结果中的一条给出谨慎中文解释；无模型/失败/输出越界时回退
- 首页面板：严重级别、计算事实、证据链接、中文说明、`AI 解释` 标签、加载/失败/空状态
- 反馈控件「有帮助 / 没帮助 / 忽略」：仅 sessionStorage，客户端过滤，绝不修改接口返回的事实或隐藏接口证据
- 后端 pytest 与 Playwright 用例

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 机会识别（新方向、可投稿机会等） | 本切片只实现可从库内直接计数的事实型风险；不猜测机会，后续另立规格。 |
| 风险评分、健康总分、概率、优先级模型 | 没有可据以加权的定义；严重级别是规则常量，不按数量升级。 |
| 模型读取原始任务/实验正文或自行检索 | 解释只使用服务端拼好的 `<item>` 事实，避免模型编造；不做 RAG。 |
| 服务端持久化反馈 | 当前没有适合的反馈表，新增表/迁移被本切片禁止。UI 明确标注「仅本会话」；不伪造持久化。 |
| 跨工作区汇总、后台定时推送 | 权限仍是工作区；只读时计算，不新增任务/通知。 |
| 修改 DEVELOPMENT-DAG、task-graph、spec_graph 或数据库结构 | 本切片只新增规格、代码、测试和静态检查。 |

## 2. 用户场景与行为

### 2.1 权限与数据范围

- `require_workspace(db, user, workspace_id)`：owner/admin/member/viewer 都得到相同内容。
- 非成员或不存在的工作区返回 404。
- 只读取 `Project.status == "active"`；归档项目的任务、里程碑、实验、投稿、停滞状态都不参与。
- 响应头 `Cache-Control: private, no-store`。
- 所有判断共享同一个 `generated_at = datetime.now(UTC)` 和 `today = generated_at.date()`；不缓存。
- 项目名、任务名、里程碑名、会议名和实验名只来自本工作区；不同工作区互不出现。

### 2.2 首页面板

首页现有内容中新增 `data-testid="research-pulse"` 面板（只新增组件和一行首页引用）：

- 标题「Research Pulse」，显示规则命中的条数；被总上限截断时显示「最多显示 12 项」。
- 每条 `data-testid="pulse-item"` 带 `data-rule`、`data-severity`、`data-item-id`，显示：
  - 严重级别徽标与规则中文名；
  - 项目链接；
  - 固定中文说明；
  - `data-testid="pulse-facts"`：计算事实（计数、窗口、阈值、UTC 日期/时刻）；
  - `data-testid="pulse-evidence"`：最多 5 个证据链接，分别指向项目页 `#tasks`、`#milestones`、`#project-submissions`、`#project-experiments`；
  - `AI 解释` 按钮；成功返回模型解释时显示标签「AI 解释」，回退时显示「规则解释」并说明模型未使用/输出未通过校验；
  - 反馈按钮「有帮助 / 没帮助 / 忽略」及当前会话状态。
- 加载显示 `Loading`；失败显示 `ErrorNotice` 并可重试；viewer 同样可见。
- 空状态分两种：
  - 没有活动项目：`data-testid="pulse-empty"`「没有进行中的项目，暂无可计算的提醒。」
  - 有活动项目但无规则命中：「规则没有发现需要提醒的风险信号。」
- 全部条目被客户端忽略时显示「全部提醒已忽略（仅本会话，刷新页面数据仍会重新计算）」。
- 面板底部说明：提醒由确定性规则计算；反馈只保存在当前浏览器会话，不上传服务器，也不改变接口证据。

### 2.3 反馈（明确不落库）

- 「有帮助/没帮助」和「忽略」写入 `sessionStorage` 的 `research-pulse-feedback:<workspace_id>`，刷新同一标签页仍在，关闭会话即消失。
- 「忽略」只从当前渲染列表过滤该 `item.id`；接口响应、证据列表和事实不变。
- 不新增反馈 API，不写用户记忆、研究事件或其他表。UI 和本规格都明确标注非持久化。

## 3. 数据与接口

不新增表、不新增迁移、不新增模型调用 kind。

### 3.1 `GET /api/v1/workspaces/{workspace_id}/research-pulse`

```json
{
  "generated_at": "2026-12-03T08:00:00Z",
  "today": "2026-12-03",
  "cap": 12,
  "truncated": false,
  "items": [
    {
      "id": "repeated_experiment_failures:…",
      "rule_id": "repeated_experiment_failures",
      "severity": "warning",
      "project_id": "…",
      "project_name": "…",
      "project_link": "/projects/…",
      "message_zh": "项目在最近 14 天记录了 2 次失败实验运行（阈值 2）。",
      "count": 2,
      "window_days": 14,
      "threshold": 2,
      "today": "2026-12-03",
      "facts": {
        "failed_runs": 2, "window_days": 14, "threshold": 2,
        "latest_failed_at": "2026-12-02T10:00:00Z"
      },
      "evidence": [
        {"kind": "experiment_run", "id": "…", "name": "…", "status": "failed",
         "link": "/projects/…/#project-experiments", "at": "2026-12-02T10:00:00Z"}
      ]
    }
  ],
  "empty_reason": null
}
```

- `empty_reason`：没有活动项目为 `no_active_projects`；有活动项目但没有命中为 `no_signals`；否则 `null`。
- `facts` 只含整数、ISO UTC 字符串或 `null`；不出现 NaN、浮点评分或百分比。

### 3.2 固定规则

所有窗口以服务端 UTC 时钟为基准；日期边界用 UTC 日期。每个项目每个规则最多一条；命中数为 0 不输出。

| 规则 ID | 严重级别 | 命中 | 事实 |
| --- | --- | --- | --- |
| `overdue_tasks` | warning | 活动项目内状态为 todo/doing/blocked 且 `due_date < today` 的任务数 | 逾期数、最早期限、今天 |
| `overdue_milestones` | warning | 当前里程碑版本 `state=planned` 且 `due_date < today` 的数量 | 逾期数、最早期限、今天 |
| `repeated_experiment_failures` | warning | 最近 `14` 天 `record.outcome=failed` 的已登记运行数 ≥ `2` | 失败数、窗口、阈值、最近失败时刻 |
| `stalled_project` | warning | 项目创建已满 `14` 天，且项目、事件、任务、实验运行、投稿、里程碑版本的最新时间都早于 `now-14d` | 最近活动时刻、停滞天数、窗口 |
| `submission_due_soon` | warning | 未过期且 UTC 日期距今天 `0..14` 天的投稿数 | 临期数、最早剩余天数、最早截止时刻、窗口 |
| `workload_spike` | info | 最近 `7` 天新建的开放任务数 ≥ `5` | 新建数、窗口、阈值 |

- 阈值和严重级别是固定常量，不按数量升级。
- 示例证据每条最多 5 个：任务按期限升序，里程碑按期限升序，实验按创建时间降序，投稿按截止时间升序，工作量按创建时间降序；分页用 SQL 窗口函数，避免逐项目查询（无 N+1）。
- 排序：`critical`、`warning`、`info`；同级按 `rule_id` 字典序，再按项目名、项目 ID。
- 总条目上限 12；超过时 `truncated=true` 并截断，不静默丢弃。
- 停滞的「活动」包含事件和行更新时间；因为实验登记不写研究事件，所以把任务、实验、投稿、里程碑的最新行时间也算入，避免把刚做过实验的项目误报为停滞。

### 3.3 `POST /api/v1/workspaces/{workspace_id}/research-pulse/explain`

请求：`{"item_id": "<GET 返回的 item.id>"}`。服务端重新计算当前 Pulse，并只在该项仍在当前结果（含上限）中时继续；否则 404 `pulse_item_not_found`。viewer 可调用，非成员 404。

响应：

```json
{
  "item_id": "…",
  "rule_id": "overdue_tasks",
  "explanation": "任务期限已过，可能与近期安排有关，仍需人工核实。",
  "source": "model",
  "model": "claude-sonnet-5-5",
  "why_fallback": null
}
```

- `source="model"` 时 UI 标签为「AI 解释」；`source="fallback"` 时标签为「规则解释」。
- 模型未配置、上游失败（超时/连接/429/5xx/坏 JSON）、或输出不合格时返回 200 + 规则回退句子，并给出 `why_fallback`：`model_not_configured`、`model_failed`、`invalid_output`。
- 模型提示只包含该条目的消息、`facts` 和证据名称/类型/UTC 时刻；要求「不得新增数字/日期/项目/对象」「不得断言原因」「用可能与……有关」「不估计概率/百分比/置信度/评分」。
- 服务端校验：解释非空且 ≤500 字；拒绝 `%`、概率/可能性/置信/百分比/评分/大概率/小概率/很有可能/原因是；解释中的每个数字串必须已出现在该条目的消息、facts、阈值/计数、今天或证据时刻中。任何不满足都回退，模型输出不会替换事实。
- 模型调用沿用现有网关和 `ModelCall` 记账；为满足「不新增迁移」，沿用已有 `kind="summary"` 记账值，不新增 kind。
- 回退句子由规则消息加「这是按已存数据计算的规则提示；原因仍需人工核实。」组成，不调用模型。

## 4. 验收标准

后端用真实 PostgreSQL；模型只指向本地 fake，不访问付费 API。

- R1 Given 新工作区没有项目，Then `items=[]`、`empty_reason=no_active_projects`；Given 有活动项目但无信号，Then `empty_reason=no_signals`；`generated_at` 为 UTC、`today` 为 UTC 日期、无 NaN，且规则读取不调用模型。
- R2 Given 最近 14 天恰有 2 次失败运行，Then 命中且 `count=2`；Given 两次都在 15 天前，或一旧一新，Then 不命中。
- R3 Given 昨天、今天、已完成、已取消的任务，Then 只有昨天的开放任务计入 `overdue_tasks`，示例 ID 正确。
- R4 Given 昨天、今天、已验收、已归档、改期后的里程碑，Then 只有当前版本 `planned` 且昨天的计入；今天不算逾期。
- R5 Given 已过期、14 天内、15 天后的投稿，Then 只有 14 天内的命中，`days_left=14`。
- R6 Given 4 个和 5 个最近新建的开放任务，Then 4 不命中、5 命中；把这些任务创建时间移到 8 天前则不命中。
- R7 Given 15 天无活动、13 天无活动、20 天但刚登记实验、20 天但已归档的项目，Then 只有第一个命中停滞；归档项目不出现。
- R8 Given 归档项目和活动项目都逾期/失败，Then 只有活动项目产生条目。
- R9 Given 多条规则命中，Then 按严重级别再规则 ID 排序；证据最多 5 条；Given 超过 12 条，Then `truncated=true` 且只返回 12 条，顺序稳定。
- R10 Given viewer，Then 内容与 owner 相同；非成员 404；另一工作区标题不出现在响应中；响应无 NaN/Infinity。
- R11 Given 未配置模型，Then explain 返回 200 回退、`why_fallback=model_not_configured`，fake 模型零调用；未知 item 和非成员 404。
- R12 Given 模型返回不含编造数字且带「可能与」的解释，Then `source=model`；Given 返回 87 次或「概率/原因」措辞，Then 回退 `invalid_output` 且解释不含这些内容；提示中包含事实与约束。
- P1（Chromium）Given 项目有 2 次失败、逾期任务、逾期里程碑和临期投稿，Then 首页出现 4 条对应规则、严重级别和证据链接；点击「AI 解释」显示「AI 解释」标签与谨慎措辞；有帮助/没帮助状态在刷新后保留，忽略后条目从面板消失，但 API 仍返回 4 条与证据。
- P2（Chromium）Given 新工作区无项目，Then 面板显示「没有进行中的项目」；Given 仅一个空活动项目，Then 显示「规则没有发现…」；无 NaN。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 模型编造次数/日期/原因 | 规则先算；提示只给结构化事实；服务端数字白名单与概率措辞拒绝；失败即回退。 |
| 把「风险」误解为质量评价或概率 | 只有固定规则、计数和 UTC 时间；严重级别不按数量升级；不输出评分/概率。 |
| 停滞误报 | 除研究事件外还取任务、实验、投稿、里程碑的最新行时间；新项目在窗口内不判定停滞。 |
| 逐项目查询导致 N+1 | 规则按工作区批量查询并用窗口函数取每项目前 5 条证据；项目、事件、任务、实验等均分组聚合。 |
| 结果过多 | 总上限 12、证据上限 5、查询只取可能命中的行；`truncated` 显式。 |
| 反馈伪造持久化 | 无服务端反馈 API；sessionStorage + UI/规格明确说明；反馈不影响接口事实。 |
| 模型调用类型无对应 kind | 不新增迁移，沿用已有 `summary` 记账并记录原因；不改变限流/审计语义。 |
| 私有标题泄露 | 工作区权限先行；所有查询限定 workspace/project；用例 R10。 |
| 单请求并发写入 | 所有规则共享同一个 `generated_at`，不缓存；严格 REPEATABLE READ 快照未实现，作为已知限制。 |

**未验证的假设**：单个工作区的活动项目、任务、实验与投稿数量按千级以内设计；未做大数据量性能测量。模型解释的语义质量只由提示约束和服务端数字/措辞校验把关，不做事实之外的语义核对。

## 6. 实施计划与完成定义

1. 新增 `backend/researchos/api/research_pulse.py`，注册到 `main.py`；响应模型同文件。
2. 新增 `backend/tests/test_research_pulse.py` 覆盖 R1–R12。
3. 新增 `web/src/components/ResearchPulse.tsx`，首页 `page.tsx` 只加一行引用。
4. 新增 `web/e2e/research-pulse.spec.ts` 覆盖 P1–P2；`scripts/e2e.py` 增加 fake 模型 `pulse` 模式。
5. 新增本规格、README 一行、REQUIREMENTS 的 HOME-13 行。
6. 本地静态检查：`python -m compileall -q backend`、`python scripts/check_requirements.py`、`cd web; npx tsc --noEmit`；按协调要求不本地运行 pytest/Playwright。

**完成定义**：第 4 节每条有对应用例；静态检查通过；`HOME-13` 标「进行中」并注明远端验收待补；机会识别明确不在本切片。

## 7. 验收证据

记录日期 2026-12-03，本地 Windows 工作副本；远端 PostgreSQL/Chromium 验收待协调者执行。

### 7.1 本地自动检查

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend` | 退出码 0 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems`，退出码 0 |
| `cd web; npx tsc --noEmit` | 退出码 0（含 `e2e/**/*.ts`） |

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| R1 | `test_r1_empty_states_are_explicit_and_no_model_is_called` |
| R2 | `test_r2_repeated_failures_need_two_runs_inside_the_fourteen_day_window` |
| R3 | `test_r3_only_open_tasks_due_before_today_are_overdue` |
| R4 | `test_r4_only_current_planned_milestones_due_before_today_are_overdue` |
| R5 | `test_r5_submission_deadlines_include_fourteen_days_but_not_fifteen` |
| R6 | `test_r6_workload_spike_needs_five_recent_open_tasks` |
| R7 | `test_r7_stalled_projects_use_the_latest_real_activity` |
| R8 | `test_r8_archived_projects_are_excluded_like_the_overview` |
| R9 | `test_r9_items_are_ordered_capped_and_evidence_is_bounded`、`test_r9b_the_total_cap_is_twelve_and_truncation_is_explicit` |
| R10 | `test_r10_viewers_read_strangers_do_not_and_titles_do_not_leak` |
| R11 | `test_r11_explanation_falls_back_without_a_model` |
| R12 | `test_r12_model_explanations_must_stay_inside_the_computed_facts` |
| P1–P2 | `web/e2e/research-pulse.spec.ts` |

### 7.3 未验证与已知限制

- 远端真实 PostgreSQL 运行、迁移漂移与 Chromium 运行待补。
- 跨查询严格快照未实现，并发写入时的原子性未测试。
- 机会识别、后台通知、反馈服务端持久化不在本切片。
