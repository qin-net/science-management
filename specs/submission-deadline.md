# 投稿倒计时（HOME-11）

- 状态：进行中（远端验收待补，见第 7 节）
- 需求映射：`HOME-11`（投稿倒计时）
- 依赖：[001](./001-p0-workspace-paper-import.md)（成员、角色、项目归档）、[005](./005-p0-cockpit.md)（工作区总览）、[010](./010-p0-meetings.md)（组会倒计时的实现与接口风格）

## 1. 问题、目标、范围

**问题**：截稿日期散落在邮件、会议和网页里，团队临近才想起核对；首页只有组会倒计时，没有"下一次投稿"。

**目标**：成员在项目里手工登记投稿目标（会议/期刊名、绝对截止时刻、用于显示的 IANA 时区、日期来源、核实时间）。首页显示工作区内活跃项目最近的下一次投稿和剩余时间；项目页可以新建、编辑、删除，并按目标时区显示当地时间。所有目标由人维护，系统不抓取外部会议日期。

**范围内**

- 项目下的投稿目标：新建、列表、编辑、删除
- 总览接口增加 `next_submission`
- 首页"下一次投稿"面板；项目页"投稿计划"面板
- 迁移 0042、模型、Pydantic 校验、ResearchEvent 事件

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 自动抓取会议/期刊官网日期或 CFP | 需要来源适配、许可与离线缓存；本切片只记录人工来源 |
| 提醒通知、邮件或日历导入导出 | 需要投递渠道；见 AUDIT-08 |
| 投稿进度、稿件与目标的关联 | 稿件版本和投稿流程属于 WRITE-14 / WRITE-16 |
| 页面每秒走动的倒计时 | 与组会一致：只用服务端返回的秒数，加载后不走 |
| 修改时区后自动改写绝对时刻 | 绝对时刻与显示时区分开维护；改时区只改变显示与输入解释 |

## 2. 用户场景与行为

### 2.1 角色权限

与组会一致：非成员 404；viewer 可读；member 可新建、编辑、删除任何投稿目标。归档项目可读，写操作 409 `project_archived`。响应的 `editable` / `deletable` 同时反映角色与项目是否活跃。

### 2.2 字段与校验

| 字段 | 规则 |
| --- | --- |
| `venue` | 去首尾空白后 1–200 字符，不含控制字符，必填 |
| `deadline_at` | 带时区偏移的 ISO 8601 绝对时刻（`+08:00` 或 `Z`）；不带偏移 422；UTC 年份 2000–2100。存为 UTC |
| `timezone` | 1–128 字符的 IANA 名称，用于页面显示与输入解释；拒绝 `localtime`、`posixrules`、`posix/*`、`right/*` 与未知名称 |
| `date_source` | 官方 URL 或说明文字，去首尾空白后 1–2000 字符，不含控制字符（换行和制表符允许） |
| `verified_at` | 可空；带偏移的绝对时刻，UTC 年份 2000–2100。表示这条日期最近一次人工核实的时间 |
| `version` | 乐观并发；PATCH 必须带 `expected_version`，不一致 409 `version_conflict` 并带 `current_version` |

客户端不能提交 `created_by`、`version`、`editable`、`deletable`、`seconds_until`、`past` 等字段（422）。空串 `venue` / `date_source` 拒绝，而不是存成 null。

### 2.3 列表与计算字段

`GET` 返回最多 200 条，按 `deadline_at` 倒序（最新的在前），同刻按创建时间和 ID。每条带服务端同一时刻计算的 `seconds_until`（向下取整、≥0）与 `past`（截止时刻早于服务端当前时刻）。响应里的 `deadline_at` 统一为 UTC。

### 2.4 总览里的下一次投稿

`next_submission`：工作区内**活跃**项目的投稿目标中，截止时刻不早于服务器当前时刻、最早的一个；并列按创建时间、再按 ID。没有则为 `null`。字段：`id`、`venue`、`deadline_at`、`project_id`、`project_name`、`seconds_until`、`timezone`、`date_source`、`verified_at`。已过的、归档项目的、其他工作区的目标都不进入倒计时。

### 2.5 页面

- 项目页新增"投稿计划"面板：列表按最新截止时间在前；显示名称、按目标时区格式化的当地时间（含偏移与 IANA 名称）、日期来源、核实时间，过去的标"已截止"。有写权限时可新建、编辑、删除；没有写权限时只读。
- 首页在"下一次组会"旁显示"下一次投稿"卡片：名称、项目名、本地时间、剩余时间（复用组会 `countdown()` 的措辞）、日期来源与核实时间；点击名称进入项目。没有时写"没有登记投稿"。
- 统计口径增加一条：下一次投稿只含活跃项目中还没截止的目标；倒计时按页面加载时刻由服务端算一次，刷新才更新。

## 3. 数据与接口

新表 `submission_deadlines`：`id`、`workspace_id`、`project_id`、`venue`、`deadline_at`（timestamptz）、`timezone`、`date_source`（text）、`verified_at`（timestamptz，可空）、`version`、`created_by`、`created_at`、`updated_at`。CHECK：`venue` 长度 1–200、`date_source` 长度 1–2000、`timezone` 长度 1–128、`version >= 1`。索引：`workspace_id`、`project_id`。迁移 0042，`down_revision = 0041`。

接口（`/api/v1/projects/{project_id}/submissions`）：

- `GET ""`（viewer）→ `{items, total}`
- `POST ""`（member，201）→ 单条
- `PATCH "/{submission_id}"`（member，`expected_version`）
- `DELETE "/{submission_id}"`（member，204）

每次写入在同一事务内增加 `version`，并写一条 `ResearchEvent`：`submission.create`、`submission.update`、`submission.delete`。载荷只有变化的字段名（创建时列出提交的字段名），不含 `venue`、`date_source` 等文字。没有变化时 PATCH 不升版本、不写事件。

`GET /api/v1/workspaces/{id}/overview` 增加 `next_submission`，结构与 2.4 相同。

## 4. 验收标准

后端用例使用真实 PostgreSQL，不用 mock。

- S1 权限：非成员 GET/POST 404；viewer 读 200、写 403；member 新建 201、编辑 200、删除 204；归档项目读 200，新建/编辑/删除都 409 `project_archived` 且 `editable` / `deletable` 为假。
- S2 校验：空名称、超长名称、控制字符、空/超长来源、无偏移时间、年份越界、非法/禁止的时区（`localtime`、`posix/...`、未知名称）、未知字段都 422；边界 200/2000 字符可用；名称与来源原样存取；空串不落库。
- S3 持久与时刻：`+08:00` 与 `Z` 两种写法得到同一 UTC 时刻；新会话能读到；响应为 UTC。
- S4 列表：按截止时刻倒序；`past` 与服务端当前时刻一致；`seconds_until` 向下取整且非负。
- S5 编辑：旧 `expected_version` 409 并带 `current_version`；只改发送字段；`verified_at: null` 可清空；无变化不升版本；必填字段置空 422。
- S6 事件：创建、修改、删除各写一条，类型为 `submission.create|update|delete`，载荷只有字段名，不含名称或来源文字。
- S7 跨项目：通过自己的项目路径访问别的项目的投稿 ID 得到 404。
- S8 数据库自身拒绝空名称、超长名称、空来源、超长来源和 `version < 1`。
- S9 `next_submission`：选最早未来目标；忽略已过、归档项目和其他工作区的；并列稳定；没有时为 null；`seconds_until` 与服务端手算相差 < 5 秒。
- S10 viewer 也能看到 `next_submission`。
- S11 活动统计不新增分类（投稿事件按前缀 `submission` 不计入现有五类），最近动态仍只显示类型，不泄露文字。

**界面（真实浏览器）**

- V1 Given member 在项目页新建 3 天 2 小时 30 分后的投稿目标，Then 列表显示名称、当地时间、来源和核实时间；首页"下一次投稿"显示"还有 3 天 2 小时"、来源文字和项目链接，刷新后保持。
- V2 Given 编辑名称并刷新，Then 项目页与首页都显示新名称。
- V3 Given 删除后，Then 项目页显示空状态，首页显示"没有登记投稿"。
- V4 Given 新工作区，Then 首页空状态，页面文字没有 NaN / undefined / null。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 截稿日期显示错一天 | 只存绝对时刻；显示时按目标 IANA 时区格式化；输入按所选时区解释后再转成绝对时刻；非法时区拒绝 |
| 浏览器时钟影响倒计时 | 秒数只由服务端算一次；页面不读本机时钟 |
| 来源文字被当成链接或脚本 | 纯文本存储与 React 文本渲染；不自动生成链接 |
| 归档项目仍出现在首页 | 总览只在活跃项目集合内查询，与组会、任务一致 |
| 手工维护的日期过期 | 记录 `date_source` 与 `verified_at`，让用户自己判断新鲜度；不自动改动日期 |

**未验证的假设**：用户填写的 IANA 时区正确，浏览器能解析该时区；夏令时切换日的显示没有专门测试。

## 6. 实施计划与完成定义

1. 迁移 0042、模型、Pydantic 校验、接口、总览扩展。
2. 后端用例 S1–S11。
3. 前端：首页"下一次投稿"、项目页"投稿计划"、统计口径。
4. Playwright V1–V4。
5. 文档：本规格、README 索引、HOME-11 状态。

**完成定义**：第 4 节每条有自动化证据；本地 typecheck、compileall 与迁移漂移检查通过；远端 PostgreSQL、pytest 与 Chromium 验收后把 HOME-11 标为完成。本阶段只标"进行中"并注明远端验收待补。

## 7. 验收证据

记录日期 2026-12-03，Windows 工作副本 `local/submission-deadline`，基线 `ad860c3`。**远端验收待补**：协调者负责 PostgreSQL pytest 与 Playwright；本工作副本只做本地静态验证。

### 7.1 本地已执行

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend` | 退出码 0，后端语法通过 |
| `cd web; npm run typecheck` | 退出码 0，TypeScript 通过 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |
| `python -m alembic check`（需要 PostgreSQL，本地未启动） | 未执行；迁移与模型按 0007/0041 风格对齐，等待远端漂移检查 |

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| S1 | `backend/tests/test_submissions.py::test_s1_roles`、`test_s1_an_archived_project_is_readable_and_not_writable` |
| S2 | `test_s2_invalid_bodies_are_refused`（参数化）、`test_s2_limits_and_text_are_kept_verbatim` |
| S3 | `test_s3_the_instant_is_kept_whatever_offset_it_was_sent_in` |
| S4 | `test_s4_listing_is_newest_first_with_server_flags` |
| S5 | `test_s5_editing_is_versioned_partial_and_idempotent` |
| S6 | `test_s6_events_name_fields_and_hold_no_words` |
| S7 | `test_s7_a_submission_is_not_reachable_through_another_project` |
| S8 | `test_s8_the_database_refuses_what_the_api_would` |
| S9 | `test_s9_next_submission_is_the_earliest_that_has_not_passed`、`test_s9_ties_are_broken_by_creation_order`、`test_s9_deleting_the_next_one_moves_to_the_following` |
| S10 | `test_s10_a_viewer_sees_the_next_submission` |
| S11 | `test_s11_submission_events_stay_out_of_activity_categories` |
| V1–V4 | `web/e2e/submission-deadline.spec.ts`（远端 Chromium 待跑） |

### 7.3 未验证与已知限制

- 远端 PostgreSQL 上的迁移 upgrade/downgrade 往返、模型漂移检查、`test_submissions.py` 尚未运行。
- Chromium 上的 V1–V4 尚未运行。
- 页面只加载时算一次倒计时，不自动走。
- 没有提醒、日历导入、自动抓取会议日期、稿件关联。
- 列表最多 200 条，没有分页。
- 没有在窄屏下检查两个倒计时卡片并排时的显示。
