# 团队协作中心、团队日报与合作推荐（TEAM-04、TEAM-05、TEAM-06）

- 状态：进行中（远端验收待补，见第 7 节）
- 需求映射：`TEAM-04`（团队项目/组会/成果/资源/反馈）、`TEAM-05`（团队日报）、`TEAM-06`（合作对象与研究交集推荐）
- 依赖：[001](./001-p0-workspace-paper-import.md)（工作区、项目、角色、归档）、[004](./004-p0-tasks.md)（任务事件风格）、[010](./010-p0-meetings.md)（组会与周期场次）、[025](./025-p1-weekly-report.md)（已保存周报的问题/待讨论栏目）、[032](./032-p2-experiment-runs.md)、[033](./033-p2-experiment-input-versions.md)、[034](./034-p2-experiment-artifacts.md)（数据集、环境与结果附件）、[039](./039-p0-project-materials.md)（项目资料不复制第三方事实）、[daily-report.md](./daily-report.md)（按事件聚合的只读日报口径）、[research-capability-profile.md](./research-capability-profile.md)（只读、可解释、样本与隐私口径）

## 1. 问题、目标、范围

**问题**：实验室的工作区已经承载项目、组会、稿件、投稿、实验资源、周报和事件，但成员缺少一个跨项目的团队视图：看不到团队正在做什么、最近开了什么会、有哪些成果与资源、组会里提出了哪些问题；也看不到“今天团队做了什么”的可核对日报；新成员更难从现有共享资料中发现可以合作的对象。

**目标**：在**不新增表、不改迁移、不复制第三方内部事实、不调用模型**的前提下，复用现有对象做出三个只读接口和一个工作区页面面板：

1. **团队协作中心**（TEAM-04）：按工作区聚合项目（进行中/已归档）、近期与即将开始的组会、已保存成果（当前稿件、成果包、投稿目标）、资源（数据集/环境/结果附件计数与链接）和反馈（已保存周报的“问题/待讨论”栏目）。
2. **团队日报**（TEAM-05）：按文档化的日期窗口与显示时区，从 `ResearchEvent` 与对象标题生成确定性的逐成员、逐项目活动报告；只统计请求者有权读取的工作区共享活动，每条活动都有来源链接；空窗口明确显示空，不编造条目。
3. **合作对象与研究交集推荐**（TEAM-06）：在同一工作区内，从**共享/公开字段**（项目名称与目标、文献标题、责任田矩阵的固定/自定义维度单元格）计算确定性的研究交集，返回候选成员、具体交集条目、中文理由与隐私范围；不读取笔记正文、稿件内容、私人记忆或实验运行记录。

**范围内**

- `GET /api/v1/workspaces/{workspace_id}/team-hub`
- `GET /api/v1/workspaces/{workspace_id}/team-daily-report?start=&end=&timezone=`
- `GET /api/v1/workspaces/{workspace_id}/collaboration-recommendations?limit=`
- 首页（工作区页）新增“团队协作中心”“团队日报”“合作推荐”三个面板
- 后端 pytest（真实 PostgreSQL）与 Playwright 端到端用例；规格、映射表更新

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 新建反馈表、成员画像表或推荐结果表 | 本切片要求聚合现有对象；新增持久化需单独规格与迁移 |
| 跨工作区聚合、跨工作区推荐 | 权限边界就是工作区（D-008）；跨空间验证只用于证明隔离 |
| 调用模型生成日报或推荐理由 | TEAM-05/06 要求确定性、可回查；模型版日报见 HOME-02 |
| 复制周报正文、笔记正文、稿件全文或实验记录 | 只返回标题、计数、短反馈片段与来源链接；完整内容留在原对象 |
| 导师反馈一键转任务 | 需要新的写入与来源字段；本切片只读聚合，写出仍走既有任务 API |
| 成员角色细分（学生/导师/外部协作者） | 由 TEAM-01/02 的后续切片处理；本切片只用现有 `viewer/member/admin/owner` 与工作区成员边界 |
| 第三方事实、外部数据集或模型相似度 | 只使用工作区内既有对象与确定性关键词 |

## 2. 用户场景与行为

### 2.0 角色与可读范围

- 非工作区成员（含其他工作区）一律 `404 not_found`，不泄露工作区是否存在。
- 工作区任意角色（`viewer`、`member`、`admin`、`owner`）都可读三个接口；本切片全部只读，没有写入口。
- 当前实现的唯一对象授权边界是工作区成员关系（`require_workspace`）。所有返回对象必须属于路径中的工作区；跨工作区事件、项目、文献、矩阵、周报一律不进入聚合。
- 个人活动不进入团队视图：`project_id IS NULL` 的事件（例如 `reader.marked_read` 的个人阅读标记）不进入团队日报和协作中心。以后若出现新的私有对象类型，团队日报使用**共享对象类型白名单**，默认不返回未知类型。
- 归档项目可读：项目、组会、成果、资源、反馈与推荐都可包含归档项目，并在响应中标注 `status="archived"` 与只读；归档不是删除。
- 所有响应带 `Cache-Control: private, no-store`；时间字段以 UTC 返回，界面按用户选择的显示时区格式化。

### 2.1 团队协作中心（TEAM-04）

`GET /api/v1/workspaces/{workspace_id}/team-hub` 查询参数：

| 参数 | 规则 |
| --- | --- |
| `project_status` | `active`、`archived`、`all`；默认 `all`。该筛选一致地作用于项目、组会、成果、资源、反馈 |
| `limit` | 每个列表最多返回条数，1–50，默认 10 |
| `recent_days` | “最近组会”回看天数，0–90，默认 14；0 表示不返回最近组会 |

响应按以下分区返回，全部为只读快照：

1. **项目**：工作区内项目总数、进行中数、已归档数；按创建时间倒序的有界列表，含 `id`、`name`、`status`、`updated_at`、`href`、`read_only`。超过上限或扫描上限时 `truncated=true`。
2. **组会**：
   - `upcoming`：尚未开始的有效场次，按开始时间升序；周期组会使用 `meeting_occurrences` 中 `state='scheduled'` 的场次，单次组会使用 `meetings.starts_at`；已取消的组会不出现。
   - `recent`：`now - recent_days` 到现在的有效场次，按开始时间倒序。
   - 每条含 `meeting_id`、可选 `occurrence_id`、`title`、`project_id/name/status`、`starts_at`、`href`（`/projects/{id}#project-meetings`）。
3. **成果**：分开列出
   - `manuscripts`：每个研究问题当前稿件版本的标题、版本号、时间与项目链接；
   - `deliveries`：已归档成果包（`delivery_archives`）对应周报周期、版本与项目链接；
   - `submissions`：已登记的投稿目标（venue、截止时刻、时区）与项目链接。
4. **资源**：按项目统计数据集版本数、环境版本数、结果附件数，并给出总数与项目链接；只统计 `experiment_input_versions(kind=dataset|environment)` 与 `experiment_artifacts`。
5. **反馈**：从每个项目**最新一版已保存周报**的 `sections.problems`（问题）与 `sections.discussion`（待讨论事项）中取非空文本，截断到 280 字并标注 `text_truncated`；含项目、周报版本、周期、时间和 `#project-reports` 链接。没有独立反馈表时明确返回 `note` 说明来源。
6. **隐私**：顶层 `privacy_note` 说明只聚合工作区内共享对象，不读取私有内容。

### 2.2 团队日报（TEAM-05）

`GET /api/v1/workspaces/{workspace_id}/team-daily-report` 查询参数：

| 参数 | 规则 |
| --- | --- |
| `start` | 起始自然日，`YYYY-MM-DD`；省略时取显示时区的当天 |
| `end` | 结束自然日，`YYYY-MM-DD`；省略时等于 `start` |
| `timezone` | `UTC` 或 `Asia/Shanghai`，默认 `Asia/Shanghai`；窗口边界按该时区的 00:00 计算并转换成 UTC |

校验：`1970-01-01 <= start <= end <= 2099-12-31`，且 `(end-start).days <= 31`（最多 32 个自然日）；否则 `422 invalid_report_window`。窗口包含首尾两天。

聚合规则：

- 只取 `ResearchEvent.workspace_id = 路径工作区`、`project_id IS NOT NULL`、`created_at` 在 `[start 00:00 显示时区, end+1 00:00 显示时区)` 的事件。
- 事件的项目必须属于同一工作区（join `projects`），项目状态不限；归档项目的事件保留并标注。
- 只取共享对象类型白名单：`project, paper, paper_version, note, task, meeting, submission, milestone, glossary_term, memory, decision, experiment_run, experiment_input, experiment_artifact`。`user_memory`、`reading` 个人事件、`workspace_member` 等不在白名单内，不返回。
- 事件按 `created_at, id` 升序，最多 200 条；超过时 `truncated=true`，总计明确说明“只统计返回条目”。
- 标题由服务端按对象类型批量查询：项目名、文献标题、任务标题、组会标题、投稿 venue、里程碑当前版本标题、术语原文、项目记忆/决策标题、实验输入名、附件文件名；笔记只显示“新建/修改笔记”，**不返回正文**。
- 每条活动含：`event_id`、`event_type`、中文 `label`、`title`（可空）、项目、操作者（可空，缺失时显示“未知成员”）、对象类型/ID、`created_at`（UTC）和 `href`。
- 分组成员与项目：
  - `by_member`：按操作者聚合，含 `actor_id`、`actor_name`、`event_count`、`event_ids`；
  - `by_project`：按项目聚合，含 `project_id`、`project_name`、`project_status`、`event_count`、`event_ids`；
  - 排序：事件数降序，再按名称、ID 稳定排序。
- `totals` 明确定义：`events` 是返回的活动条目数，`members` 是返回条目涉及的操作者数，`projects` 是返回条目涉及的项目数，`days` 是窗口自然日数；截断时 `totals.note` 说明不是区间总量。
- 空窗口：`status="empty"`、`reason="no_activity"`、`items=[]`、分组为空、`totals` 全零；不编造活动。
- 查询次数与成员/项目数量无关：标题查询按对象类型分批，最多固定几次。

### 2.3 合作对象与研究交集推荐（TEAM-06）

`GET /api/v1/workspaces/{workspace_id}/collaboration-recommendations?limit=`：

- `limit`：候选成员上限，1–50，默认 10；超过时 `truncated=true`。
- 以请求者为视角：返回与请求者存在真实交集的**其他工作区成员**；同一工作区、排除自己。
- 只使用以下共享字段：
  - 项目：`name`、`goal`、`status`（以及项目成员/贡献关系推断，见下）；
  - 文献：`title`；
  - 文献矩阵：`method`、`dataset` 与自定义维度的单元格文本；自定义维度名称来自 `matrix_dimensions.name`；
  - 成员显示名（工作区成员列表本来就可见）。
- **贡献归属**：项目创建者、文献创建者、任务创建者/负责人、笔记作者、组会创建者、实验运行/输入创建者、稿件版本创建者、矩阵维度创建者视为参与该项目；项目名称与目标的主题词归属该项目的参与者；文献标题与矩阵单元格归属该文献创建者。仅用于聚合，不新增存储。
- **交集条目必须是双方都真实拥有的键**：
  - `projects`：双方共同参与的项目；
  - `topics`：双方主题词相同（英文词长 ≥3 且去停用词；中文按二字组），附双方证据（项目/文献）；
  - `papers`：双方文献标题规范化后完全相同（不同项目也可），附双方文献；
  - `methods`：双方矩阵单元格主题词相同，附维度标签与文献证据；`dimensions` 列出发生交集的维度名称。
- **理由**只由上述真实条目拼成，例如“共同主题「graph」「molecule」；共同文献《…》；相近方法：方法 · message passing；同在项目「…」，可围绕这些交集交流。”没有交集不返回该成员。
- **排序与上限**：按交集分数降序（主题 3 分/项、共同文献 3 分/项、方法 2 分/项、共同项目 1 分/项），再按显示名、用户 ID 稳定排序；`limit` 截断时 `truncated=true`。
- **隐私**：响应顶层 `privacy` 与每个候选的 `privacy_note` 明确列出使用的字段和排除的字段；绝不读取/返回笔记正文、稿件内容、项目记忆/决策正文、实验运行记录、用户私人记忆、其他工作区对象。推荐是候选提示，不是评价或自动授权。
- 空状态：工作区只有请求者时 `status="empty"、reason="no_members"`；有成员但无交集时 `reason="no_overlap"`；不返回编造的交集。
- 查询有界：成员、项目、文献、单元格各用固定条数的批量查询，数据库查询数与成员数无关。

### 2.4 页面（工作区首页面板）

首页新增三个只读面板，均中文、可键盘操作、带加载/错误/空状态：

- **团队协作中心**：项目范围筛选（全部/进行中/已归档）、项目数与列表、近期/即将组会、成果列表（稿件/成果包/投稿）、资源计数、反馈条目与链接；归档项显示“已归档”和“只读”。
- **团队日报**：起止日期与显示时区输入，展示窗口、总计定义、逐成员与逐项目分组、每条活动的来源链接；空窗口显示“该窗口没有团队活动”；截断提示。
- **合作推荐**：显示隐私说明、候选成员、中文理由、交集条目（项目/主题/文献/方法）与链接、隐私注释；空状态说明没有交集。
- 所有链接使用服务端返回的 `href`，只读；不在前端重新推导权限。

## 3. 数据与接口

**不新增表、不改迁移、不改数据库结构。** 只读以下既有实体：

- `workspaces`、`workspace_members`、`users`、`projects`
- `research_events`、`meetings`、`meeting_occurrences`
- `research_questions`、`manuscripts`、`manuscript_versions`
- `submission_deadlines`、`weekly_report_versions`、`delivery_archives`
- `experiment_runs`、`experiment_input_versions`、`experiment_artifacts`
- `papers`、`literature_matrix_cells`、`matrix_dimensions`
- `tasks`、`notes`、`glossary_terms`、`project_memories`、`decisions`

不读取：`user_memories`、`notes.body`、`manuscript_versions.content`（推荐/日报）、`experiment_runs.record`、`experiment_artifacts.content`、`delivery_archives.content`、`model_calls`。

新增模块：

- `backend/researchos/collaboration.py`：确定性中英文主题词提取（纯函数）。
- `backend/researchos/api/team.py`：三个接口、响应模型、批量聚合。

响应时间统一为 UTC 的带时区 `datetime`；日期窗口的 `start/end` 为自然日。所有接口使用既有 `require_workspace` 与 `current_user`，并设置 `private, no-store`。

## 4. 验收标准

### TEAM-04

- **T4-1 权限**：非成员（含其他工作区）对 `team-hub` 返回 404；工作区 `viewer/member/admin/owner` 均返回 200；响应 `Cache-Control: private, no-store`。
- **T4-2 聚合**：给定一个工作区，含进行中/归档项目、即将开始/最近/已取消组会、当前稿件、成果包、投稿目标、数据集/环境版本、结果附件和已保存周报的问题/待讨论，返回各分区正确计数、标题、状态和 `href`；已取消组会不出现。
- **T4-3 筛选**：`project_status=active` 时项目、组会、成果、资源、反馈都只含进行中项目；`archived` 只含归档项目；`all` 两者都有。归档项 `read_only=true`。
- **T4-4 上限**：项目/组会/成果/资源/反馈超过 `limit` 时列表长度为 `limit` 且 `truncated=true`；不超过时 `truncated=false`，不丢条目。
- **T4-5 空工作区**：新工作区返回 200，项目计数 0，各列表为空、`truncated=false`，不编造组会或成果。
- **T4-6 不复制第三方事实**：响应只含标题、计数、短反馈片段和链接；不返回周报来源事件全文、附件内容或第三方数据。
- **T4-7 查询有界**：项目数增加不导致每项目一次查询；查询数与项目数无关（测试以语句计数验证）。

### TEAM-05

- **T5-1 可读范围**：成员 A 能看到同一工作区内成员 B 的共享项目活动；A 看不到 B 的个人阅读事件（`project_id IS NULL`）、B 在其他工作区的活动、`user_memory` 等非白名单对象的事件；外部工作区用户 404。
- **T5-2 窗口与时区**：`Asia/Shanghai` 与 `UTC` 的日边界分别正确；边界前 1 微秒排除、边界时刻包含、结束日 24:00 排除；超长窗口、倒置窗口、越界年份返回 422。
- **T5-3 分组与总计**：`by_member`、`by_project` 的事件数与 `event_ids` 与 `items` 一致；`totals.events/members/projects/days` 定义正确；每条 item 有来源链接与 UTC 时间；没有操作者的事件进入“未知成员”分组。
- **T5-4 空窗口**：无活动时 `status="empty"`、`reason="no_activity"`、总计为零、无编造条目。
- **T5-5 截断**：超过 200 条活动时只返回前 200 条，`truncated=true`，总计说明只统计返回条目。
- **T5-6 归档**：归档项目的共享事件仍出现在日报中并标注 `project_status="archived"`。
- **T5-7 不泄露正文**：笔记事件只返回“笔记”类标签，不返回笔记正文；其他长文本不进入响应。
- **T5-8 查询有界**：查询数与活动数/成员数无关。

### TEAM-06

- **T6-1 权限与空状态**：非成员 404；只有一个成员时 `reason="no_members"`；没有真实交集时 `reason="no_overlap"`；不返回自己。
- **T6-2 交集与理由**：双方共享项目、相同主题词、相同文献标题、相同方法/矩阵单元格时，候选含对应 `projects/topics/papers/methods/dimensions` 条目；理由只引用这些条目；分数稳定。
- **T6-3 隐私**：响应不包含笔记正文、稿件内容、项目记忆/决策正文、实验运行记录或用户私人记忆；`privacy` 与 `privacy_note` 明确列出使用的共享字段和排除项。
- **T6-4 确定性**：相同数据下除 `generated_at` 外的候选顺序、交集、分数和理由完全一致。
- **T6-5 上限与有界查询**：候选超过 `limit` 时截断；查询数与成员数、项目数无关；同工作区外对象不参与计算。
- **T6-6 归档与状态**：归档项目可用于交集，条目带 `status="archived"`；推荐只读，不改变任何对象。
- **T6-7 矩阵维度**：固定 `method/dataset` 或自定义维度单元格可形成交集，`dimensions` 返回真实维度名称。

### 跨切片

- **UTC**：所有 `created_at/starts_at/at` 响应为 UTC；窗口边界测试覆盖。
- **无 N+1**：三个接口都以固定次数的批量查询完成，测试用 `before_cursor_execute` 计数。
- **静态检查**：`compileall`、`check_requirements.py`、`npx tsc --noEmit` 通过。

## 5. 技术决策与风险

| 决策 | 理由 |
| --- | --- |
| 反馈复用已保存周报的“问题/待讨论” | 没有独立反馈表；周报栏目是团队显式保存的反馈记录，可链接且不新增存储。 |
| 团队日报只取共享对象白名单 | 默认拒绝未知对象类型，避免未来私有对象因新事件类型被意外公开；与 HOME-02 的“仅项目事件”口径一致。 |
| 推荐使用确定性关键词而非向量/模型 | 需求要求可解释、可复现、无网络；关键词交集能给出具体证据，避免模型编造。 |
| 项目主题词归属所有参与者 | 现有模型没有项目成员表；用“在该项目创建过共享对象”推断参与关系，只用共享字段。 |
| 推荐以请求者为视角 | 直接回答“我可以和谁合作”；不展示与请求者无关的成员配对，减少不必要的成员画像暴露。 |
| 文档化时间窗口最多 32 个自然日 | 与周报/日报一致，控制响应大小与 UTC 转换；更长区间拆分查询。 |

风险与限制：

- 关键词匹配不识别同义词、词形变化和中文分词；交集是线索，不是研究结论。
- “参与项目”由创建关系推断，可能漏掉只读成员或后来加入者；界面与规格明确说明。
- 反馈只来自最新周报，历史反馈需到项目周报中查看。
- 组会“即将开始”不设时间上限，只按条数截断；如需日历范围可后续扩展。
- 远端 PostgreSQL/Chromium 尚未执行；时区、归档和权限证据待补。

## 6. 实施计划与完成定义

1. 新增 `collaboration.py` 主题词纯函数与单元覆盖。
2. 新增 `api/team.py` 三个只读接口、CORS/缓存头/权限与批量查询。
3. 注册路由；新增 `TeamHub` 组件并最小化接入首页。
4. 新增后端 pytest 与 Playwright e2e；更新 README、REQUIREMENTS。
5. 运行静态检查（不本地运行 pytest/Playwright，遵守当前工作流）。

完成定义：三个接口在工作区权限内返回可核对、可链接、确定性的结果；空/错误/截断状态明确；测试静态检查通过；规格与映射表更新；不新增迁移。

## 7. 验收证据

本地静态检查（2026-12-03）：

- `python -m compileall -q backend/researchos backend/tests`：退出码 0。
- `python scripts/check_requirements.py`：`152 ids, 152 rows, 0 problems`。
- `cd web && npx tsc --noEmit`：退出码 0。
- 未本地运行 pytest/Playwright（按团队工作流）；远端 PostgreSQL pytest 与 Chromium Playwright：**待补**。

新增证据文件：

- `backend/tests/test_team.py`：TEAM-04 T4-1..T4-7、TEAM-05 T5-1..T5-8、TEAM-06 T6-1..T6-7。
- `web/e2e/team-hub.spec.ts`：种子工作区的协作中心/日报/推荐与链接、理由、隐私；受限视图不含其他工作区项目；空工作区三处空状态。
