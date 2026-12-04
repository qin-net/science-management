# AI 科研日报（HOME-02）

- 状态：进行中（远端验收待补，见第 7 节）
- 需求映射：`HOME-02`（AI 科研日报）
- 依赖：[005](./005-p0-cockpit.md)（工作区总览与事件口径）、[007](./007-p0-cited-qa.md)（模型网关与用量账本）、[013](./013-p0-motivation-analysis.md)（模型输出按来源校验的写法）、[025](./025-p1-weekly-report.md)（按事件快照生成报告）

## 1. 问题、目标、范围

**问题**：工作区每天会产生导入、解析、笔记、任务、组会、里程碑等事件。首页有统计和倒计时，但没有人把这些事件整理成一段可读的当日回顾，用户要自己翻活动列表。

**目标**：`GET /api/v1/workspaces/{workspace_id}/daily-report` 由服务端从数据库聚合指定 UTC 自然日的事件，把事件列表、工作区名、项目名和日期交给现有模型网关，生成结构化中文日报。每条报告内容必须引用服务端提供的真实事件 ID；模型给出的无效来源被丢弃。没有事件时不调用模型并如实显示空状态。

**范围内**

- 工作区级日报接口：按 UTC 日期聚合 `ResearchEvent`
- 模型提示词、JSON Schema、来源 ID 校验与丢弃计数
- 首页“AI 科研日报”面板：生成/重新生成、结构化正文、来源链接、空/加载/失败状态
- 后端 pytest 用例与 Playwright 用例

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 把日报存进数据库 | 本次要求不新增持久化；每次生成都是当次快照 |
| LangGraph 多步编排 | 当前是一个摘要任务；HOME-02 文档写 LangGraph，但本切片复用现有单次模型调用网关 |
| 跨工作区或跨日合并、定时推送 | 需要调度与投递渠道，见后续 AUDIT / 通知能力 |
| 让模型直接读取客户端的活动列表 | 来源必须是服务端数据库事件，客户端不能注入 |
| 自动改写事件或生成新任务 | 日报只读，不改变任何业务数据 |

## 2. 用户场景与行为

### 2.1 角色权限

- 非工作区成员一律 `404 not_found`，不泄露工作区是否存在。
- 工作区任何角色（`viewer`、`member`、`admin`、`owner`）都可以读取并生成日报，遵循需求“任何工作区成员可读”。生成会产生一次模型调用并计入现有用户额度。
- 已归档项目的事件仍可进入日报（它们是工作区当天的真实历史），与总览“最近动态”的口径一致；日报不区分项目活跃状态。

### 2.2 接口与日期

`GET /api/v1/workspaces/{workspace_id}/daily-report`，可选 `?date=YYYY-MM-DD`：

- `date` 是 **UTC 自然日**；省略时取服务器当前 UTC 日期。
- 合法范围 1970-01-01 至 2099-12-31；越界返回 `422 invalid_report_date`，格式错误由 FastAPI 返回 `422 validation_error`。
- 只接受路径、查询参数与 Cookie；不存在“客户端提交事件列表”的入口，未知查询参数被忽略。
- 成功响应 `Cache-Control: private, no-store`，所有时间字段以 UTC 序列化。

### 2.3 成功响应结构

```json
{
  "status": "completed",
  "generated_at": "2026-11-15T03:04:05Z",
  "date": "2026-11-15",
  "reason": null,
  "truncated": false,
  "sources": [
    {
      "id": "事件 UUID",
      "event_type": "paper.imported",
      "label": "导入文献",
      "title": "文献标题或对象标题",
      "project_id": "项目 UUID",
      "project_name": "项目名",
      "actor_name": "操作者显示名或 null",
      "object_type": "paper",
      "object_id": "对象 UUID",
      "created_at": "2026-11-15T01:02:03Z"
    }
  ],
  "report": {
    "summary": "一段中文摘要",
    "sections": [
      {
        "heading": "进展",
        "items": [
          { "text": "一句话", "source_ids": ["事件 UUID"] }
        ]
      }
    ],
    "dropped_sources": 0,
    "dropped_items": 0,
    "model": "claude-sonnet-5-5",
    "usage": { "input_tokens": 10, "output_tokens": 5 }
  }
}
```

- `sources` 是服务端在区间内查到的全部事件（最多 `EVENT_LIMIT=200` 条，按时间升序），不是模型返回的列表；因此响应总是能核对真实来源。
- `title` 由服务端按 `object_type/object_id` 查对象得到；笔记正文、任务描述等长文本从不进入提示词或响应，只发送标题类字段。
- `truncated=true` 表示区间事件超过上限，提示词和 `sources` 都只含前 200 条。

### 2.4 模型输出与来源校验

提示词只包含：

- 工作区名、报告日期（UTC）
- 事件列表：事件 ID、事件类型、中文标签、项目名与项目 ID、操作者显示名、对象类型与对象 ID、UTC 时间、对象标题（若有）

模型返回：

```json
{
  "summary": "中文摘要",
  "sections": [
    { "heading": "中文小标题", "items": [ { "text": "中文正文", "source_ids": ["事件 ID"] } ] }
  ]
}
```

服务端处理规则：

1. `source_ids` 逐个解析成 UUID，并必须等于本次服务端提供的某个事件 ID；否则计入 `dropped_sources`。
2. 同一 item 内重复 ID 去重，保留首次出现的顺序。
3. item 文本去空白后为空：跳过，不计入丢弃。
4. 过滤后 item 没有任何有效来源：整条 item 丢弃并计入 `dropped_items`，不会出现在响应文本里。这样报告里的每条内容都至少绑定一个真实事件，模型编造的来源和数字没有可展示的落点。
5. 空 heading 的 section 保留为空标题或省略；没有任何 item 的 section 不输出。
6. 模型输出不是合法 JSON 或不符合 Schema：`502 model_bad_output`，不返回半成品。

### 2.5 空区间

区间内没有属于项目的 `ResearchEvent` 时：

- 返回 `200`，`status="empty"`、`reason="no_events"`、`report=null`、`sources=[]`。
- **不调用模型**，不检查模型是否配置，不写 `model_calls`，不消耗额度。

### 2.6 模型未配置或失败

有事件时才进入模型路径，沿用仓库既有错误契约：

| 情况 | HTTP | code |
| --- | --- | --- |
| 无 `ANTHROPIC_API_KEY` | 503 | `model_not_configured` |
| 上游超时 | 504 | `model_timeout` |
| 上游不可达或 5xx | 502 | `model_unavailable` |
| 上游 429/529 | 503 | `model_busy`（带 `retry_after`） |
| 输出无法解析 | 502 | `model_bad_output` |
| 用户额度用尽 | 429 | `model_rate_limited` |

失败时按现有网关写一条失败的 `model_calls`（kind 复用 `summary`，不新增数据库枚举），UI 显示中文错误并提供“重试”。

### 2.7 首页面板

- 面板标题“AI 科研日报”，说明会把当天的项目事件摘要发送给 Anthropic 模型服务。
- 初始只显示“生成今日日报”按钮，不自动调用模型。
- 生成中显示“生成中…”，按钮禁用。
- 成功后显示：报告日期、摘要、分组正文、丢弃提示、模型名与 token 用量、来源列表。
- 每条 item 的有效来源显示为指向真实路由的链接；每条来源也单独列出。
- 链接只使用实际存在的路由：文献 `object_type="paper"` → `/projects/{project_id}/papers/{object_id}`；里程碑 → `/projects/{project_id}#milestones`；其他对象和项目 → `/projects/{project_id}`。
- 空区间显示“今天没有活动，未生成日报。”并保留按钮。
- 失败显示 `ErrorNotice` 中文错误与“重试”。
- 所有正文按 React 文本渲染，不插入 HTML。

## 3. 数据与接口

不新增表、不改迁移、不改数据库结构。模型调用沿用现有 `model_calls` 账本与 `researchos.model` 网关；日报本身不落库。

读取：

- `ResearchEvent`（`workspace_id`、`project_id IS NOT NULL`、`created_at` 在 `[date 00:00 UTC, date+1 00:00 UTC)`）
- `Project`（项目名）
- `Workspace`（工作区名）
- `User`（操作者显示名）
- 标题：`Project.name`、`Paper.title`、`Task.title`、`Meeting.title`、`MilestoneVersion.title`（当前版本）、`SubmissionDeadline.venue`、`GlossaryTerm.source`、`PaperVersion → Paper.title`；笔记和未知类型不取正文。

模型路径：

- `model.require_configured(settings)`
- `model.charge(..., kind="summary", project_id=None)`，共用用户每分钟/每日额度
- `model.call(settings, system=SYSTEM_PROMPT, user_message=prompt, schema=DAILY_REPORT_SCHEMA, parse=RawDailyReport)`
- 成功/失败都 `model.finish(...)`；异常映射沿用 `ModelFailure.error`

## 4. 验收标准

后端用例使用真实 PostgreSQL 与本地 fake 模型（`tests/fake_model.py`），不联网。

- D1 权限：非成员 404；viewer 与 member 都能 200；成功响应头是 `private, no-store`。
- D2 聚合：只取本工作区、目标 UTC 日、`project_id` 非空的事件；其他工作区（含其项目）、前一天/后一天、无项目的事件不进入 `sources` 和提示词。本工作区的其他项目属于当天日报。
- D3 来源字段：`sources` 含事件 ID、类型、中文标签、项目名/ID、操作者、对象类型/ID、标题与 UTC 时间；标题来自数据库对象。
- D4 提示词：只有工作区和项目名、日期与事件列表；模型系统提示词和 JSON Schema 固定；客户端额外查询参数不能注入事件。
- D5 来源校验：有效 ID 保留并去重；无效 ID 计入 `dropped_sources`；无有效来源的 item 丢弃并计入 `dropped_items`，文本不出现在响应；`sources` 仍是服务端完整事件列表。
- D6 空区间：`status="empty"`、`report=null`、`reason="no_events"`、`sources=[]`；fake 模型 0 次调用，`model_calls` 0 行；即使模型未配置也返回 200。
- D7 未配置/失败：无密钥 503 `model_not_configured` 且不调用；上游 5xx → 502 `model_unavailable`；坏 JSON → 502 `model_bad_output`；失败各写一条失败账本。
- D8 截断：事件超过 `EVENT_LIMIT` 时 `truncated=true`，只发送/返回前 200 条。
- D9 日期：非法格式 422；越界 422 `invalid_report_date`。
- D10 时间和账本：`generated_at` 与事件时间均为 UTC；成功账本 kind 为 `summary`、`project_id` 为空。

**界面（真实浏览器）**

- R1 有事件时生成日报：正文显示摘要与来源；来源链接指向真实 seeded 事件对应的项目/对象；伪造来源的正文不出现，并显示丢弃提示。
- R2 空区间：显示“今天没有活动，未生成日报。”，fake 模型调用数不变，页面无 NaN/undefined/null。
- R3 模型失败：显示中文错误“模型服务暂时不可用”和重试按钮，不显示正文。
- R4 viewer 也能看到面板并生成。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 模型编造活动来源或数量 | 提示词只给真实事件 ID；服务端丢弃所有不在列表中的 ID；无有效来源的 item 整条丢弃；响应 `sources` 独立来自数据库 |
| GET 触发付费调用被缓存或重放 | 响应 `private, no-store`；显式按钮生成；账本与限额照常记录每次调用 |
| 提示词过长 | 事件上限 200，`truncated` 明示；只发标题类字段，不发正文 |
| 标题泄露隐私 | 只发工作区成员本来可读的标题/名称；笔记正文、任务描述、批注内容一律不取 |
| 日期时区歧义 | `date` 明确是 UTC 自然日；显示时单独格式化为 UTC 日期，不做浏览器本地日期推断 |
| 数据库枚举被扩建 | 不新增 `model_calls.kind`；复用现有 `summary`，避免迁移 |
| 模型输出里的数字仍可能不准确 | 只能保证每条内容绑定真实事件；正文是模型生成，界面明确标注，需以来源列表核对 |

## 6. 实施计划与完成定义

1. 规格、README 索引、REQUIREMENTS 状态。
2. 后端 `api/daily_reports.py`、路由注册、提示词与校验。
3. 后端用例 D1–D10。
4. 前端类型、`DailyReport` 面板、首页接线、错误码文案。
5. Playwright R1–R4 与 fake 模型 `daily_report` 模式。
6. 本地静态检查：`python -m compileall` 与 `npx tsc --noEmit`。

**完成定义**：第 4 节每条有自动化证据；本地静态检查通过；远端 PostgreSQL pytest 与 Chromium 通过后把 HOME-02 标为完成。本阶段标“进行中”并注明远端验收待补。

## 7. 验收证据

记录日期 2026-12-03，工作副本 `local/home-daily-report`，基线 `c92068f`。**远端验收待补**：协调者负责 PostgreSQL pytest 与 Playwright；本工作副本只做本地静态验证。

### 7.1 本地已执行

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend/researchos/api/daily_reports.py backend/researchos/main.py backend/tests/test_daily_reports.py scripts/e2e.py` | 退出码 0，语法通过 |
| `cd web; npx tsc --noEmit` | 退出码 0，TypeScript 通过（含新组件与 e2e 规格） |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| D1 | `backend/tests/test_daily_reports.py::test_d1_roles_and_private_headers` |
| D2 | `test_d2_only_this_workspace_and_day_are_aggregated` |
| D3 | `test_d3_source_events_carry_database_titles_and_utc_times` |
| D4 | `test_d4_the_prompt_holds_only_server_events_and_the_date` |
| D5 | `test_d5_invalid_source_ids_are_dropped_and_items_without_sources_disappear` |
| D6 | `test_d6_an_empty_period_returns_no_events_and_never_calls_the_model` |
| D7 | `test_d7_a_missing_key_or_upstream_failure_follows_the_error_contract` |
| D8 | `test_d8_too_many_events_are_truncated_and_marked` |
| D9 | `test_d9_dates_are_utc_and_bounded` |
| D10 | `test_d10_generated_at_and_ledger_are_utc_and_summary` |
| R1–R4 | `web/e2e/daily-report.spec.ts`（远端 Chromium 待跑） |

### 7.3 未验证与已知限制

- 远端 PostgreSQL 上的 pytest 与 Chromium 用例尚未运行。
- 日报不落库，每次生成都重新调用模型；没有“昨天/指定日期”选择器，接口支持 `?date`。
- 模型正文中的数字无法做语义核验；只能保证每条保留内容都有真实事件来源，并由界面提示核对。
- 事件超过 200 条时只取前 200 条，`truncated` 明示。
- 标题解析按对象类型批查；笔记不显示标题，避免把正文带出。
