# 项目更新工具 `project.update`（AUDIT-07）

- 状态：进行中（本地静态检查通过，远端验收待补）
- 需求映射：`AUDIT-07`（第 12.4 节 Update Projects；开发文档 20.3）
- 依赖：[001](./001-p0-workspace-paper-import.md)（工作区、成员、归档）、[004](./004-p0-tasks.md)（任务与权限）、[project-goal-planning](./project-goal-planning.md)（PROJ-07 只读边界）、[project-analytics](./project-analytics.md)（派生统计口径）

## 1. 问题、目标与范围

**问题**：项目中已有多个写入入口（PATCH 项目、任务、里程碑、组会），但没有统一的更新语义：Agent 或成员一次要改摘要、统计和任务时必须逐接口调用；并发修改只能靠各接口自行处理；哪些动作能自动执行、哪些必须人工确认，没有项目级规则；也没有"提议 → 确认"的记录。

**目标**：提供 `project.update` 服务函数与 HTTP 入口：

- 用 `expected_version` 乐观并发统一防止覆盖并发修改，归档项目只读。
- 直接执行低风险动作：更新摘要/说明、刷新派生统计、在调用者权限范围内创建字段完整的任务。
- 限制动作（改研究目标、付费实验、扩大共享、归档、删除）绝不直接执行，生成 `pending_confirmation` 提议；确认时重新校验版本与权限。
- 每次实际应用在同一个事务写 `ResearchEvent`，记录操作者、可选来源事件、变更前后值与项目新版本。
- 任务创建使用客户端幂等键，重试返回原任务而不是重复插入。
- 项目级 `update_policy` 可调整摘要/任务是否自动执行；受限动作永远不能被策略改为自动执行。

**范围内**

- 模型与迁移 `0059`：`project_update_settings`、`project_update_proposals`、`project_update_task_requests`
- 服务 `researchos/project_update.py` 与 `projects` 路由下的更新/策略/提议接口
- 项目页"项目更新与授权"面板：摘要编辑、策略开关、待确认提议确认/拒绝
- 后端真实 PostgreSQL 用例 U1–U10 与 Chromium E2E

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 真正发起付费实验、扣费或调用外部实验平台 | 本切片只校验参数；付费执行与预算审批另立需求 |
| 真正修改工作区共享范围或删除项目 | 现有数据模型没有共享对象和删除接口；只记录提议与确认结果，不改变权限 |
| 由模型自动撰写摘要或任务内容 | 本切片接收调用者给出的字段；生成能力属于既有 Agent/任务草案 |
| 引入新的通用审批流引擎 | 仅项目级提议表，状态和过期时间足够覆盖本需求 |
| 允许任何角色把受限动作加入自动执行 | 授权矩阵与策略校验明确禁止；需要新决策记录才能扩展 |
| 在事件中保存完整摘要、任务正文或凭证 | 事件载荷有界并拒绝明显凭证；完整内容保存在项目/任务自身 |

## 2. 用户场景与行为

### 2.1 授权矩阵

| 调用者 | 读设置/提议 | 直接更新摘要/统计 | 直接创建任务 | 受限动作提议 | 确认/拒绝 | 修改策略 |
| --- | --- | --- | --- | --- | --- | --- |
| 非工作区成员 | 404 | 404 | 404 | 404 | 404 | 404 |
| viewer | 可读 | 403 | 403 | 403 | 403 | 403 |
| member | 可读 | 可（受策略） | 可（受策略） | 可 | 可 | 可（不能放宽受限项） |
| admin / owner | 可读 | 可（受策略） | 可（受策略） | 可 | 可 | 可 |
| 归档项目 | 只读 | 409 `project_archived` | 409 | 409 | 409 | 409 |

"受策略"指：`auto_summary=false` 时摘要更新也生成提议；`auto_tasks=false` 时任务创建生成提议。默认策略对任务保守（不自动创建）。受限动作不受 `auto_*` 影响，永远先生成提议。

### 2.2 直接动作

1. `update_summary`：保存项目级摘要（≤2000 字）和补充说明（≤20000 字），至少提供一个字段。
2. `refresh_statistics`：只读取并返回派生的论文、任务状态、里程碑、组会、实验运行和研究问题计数；不写项目字段，不升版本。
3. `create_tasks`：一次最多 20 条任务；每条必须有 8–120 字符的客户端幂等键、标题、可选描述/优先级/起止日期/负责人。负责人必须是本工作区成员。同一项目内同键只创建一个任务。

### 2.3 受限动作与提议

| action | 提议字段 | 确认后的效果 |
| --- | --- | --- |
| `update_goal` | `goal` | 写入项目目标，升版本，写 `project.update_confirmed` |
| `archive_project` | 无 | 归档项目，升版本；之后所有写入口只读 |
| `start_paid_experiment` | `experiment.name/provider/budget_cents/protocol` | 只重新校验，标记"已校验未执行"，不扣费、不建实验运行 |
| `widen_sharing` | `sharing_scope=workspace/project_team` | 只记录结果，权限不变 |
| `delete_project` | 无 | 只记录结果，项目与资料保留 |

提议状态：`pending_confirmation` → `confirmed` / `rejected`；超过 `expires_at`（创建后 7 天）显示为 `expired`，确认/拒绝返回 409 `proposal_expired`。确认必须携带当前 `expected_version`；版本不一致返回 409 `version_conflict`。确认和拒绝都要求 member+，并校验提议属于当前项目。

### 2.4 页面

项目页新增"项目更新与授权"面板：

- 摘要/说明编辑与保存；只读或归档时禁用。
- 两个策略开关：摘要直接执行、任务直接执行；始终列出五个受限动作并说明不可自动执行。
- 待确认提议列表：动作、拟议内容摘要、提出者、创建/过期时间、来源备注；member+ 可确认或拒绝。空列表显示"没有待确认的提议。"。
- 加载、错误（可重试）、成功提示均为中文；表单有 label；错误沿用 `role="alert"`。

## 3. 数据与接口

### 3.1 迁移 `0059`

`revision = "0059"`，`down_revision = "0058"`。

- `project_update_settings`：`project_id` 唯一，`summary`/`description` 文本，`update_policy` JSONB，`version`，`created_by/updated_by`，时间戳。CHECK 限制摘要/说明长度。
- `project_update_proposals`：`action`、`status`、`proposed_fields` JSONB、`evidence` JSONB、`source_event_id`、`requested_by`、`expires_at`、`decided_by/decided_at/decision_reason`、`result` JSONB、时间戳。CHECK 限制动作/状态枚举、原因长度与 `expires_at > created_at`；索引 `(project_id,status,created_at,id)`。
- `project_update_task_requests`：`project_id + idempotency_key` 唯一，`task_id` 外键（随任务 CASCADE），`created_by`，`created_at`。

### 3.2 更新请求 `POST /api/v1/projects/{project_id}/updates`

```json
{
  "action": "update_summary",
  "expected_version": 3,
  "source_event_id": "可选，必须是本项目已有事件",
  "summary": "本季度聚焦可复现性",
  "description": "补充说明"
}
```

其他动作的字段：`update_goal` 用 `goal`；`create_tasks` 用 `tasks`；`start_paid_experiment` 用 `experiment`；`widen_sharing` 用 `sharing_scope`；`refresh_statistics`、`archive_project`、`delete_project` 无额外字段。未用于该动作的已知字段一律 422，未知字段由 `extra="forbid"` 拒绝。

成功直接执行：

```json
{
  "applied": true,
  "action": "update_summary",
  "project_id": "…",
  "project_version": 4,
  "changes": {"summary": {"before": "旧摘要", "after": "本季度聚焦可复现性"}},
  "statistics": null,
  "tasks": [],
  "proposal": null,
  "message_zh": "已更新项目摘要。",
  "now": "2026-12-03T08:00:00Z"
}
```

需要确认时仍返回 200，但 `applied=false` 且 `proposal.status=pending_confirmation`，项目内容不变。

### 3.3 其他接口

| 方法与路径 | 权限 | 行为 |
| --- | --- | --- |
| `POST /projects/{id}/update-proposals` | member | 显式创建提议（201），同样校验版本/受限字段/来源事件 |
| `GET /projects/{id}/update-proposals?status=&limit=` | viewer | 列表；过期未决提议显示为 `expired` |
| `POST /projects/{id}/update-proposals/{pid}/confirm` | member | 重新校验 `expected_version`、权限、状态与过期时间 |
| `POST /projects/{id}/update-proposals/{pid}/reject` | member | 记录拒绝原因，不修改项目 |
| `GET /projects/{id}/update-settings` | viewer | 摘要、说明、有效策略、`policy_default`、项目版本、只读标记 |
| `PUT /projects/{id}/update-policy` | member | 替换 `auto_summary/auto_tasks/require_confirmation`；缺任受限项 422 |

读取与写响应都带 `Cache-Control: private, no-store`；时间均为带时区 UTC 时刻，日期字段是 UTC 自然日。

### 3.4 策略

默认值：

```json
{
  "auto_summary": true,
  "auto_tasks": false,
  "require_confirmation": ["goal", "sharing", "paid_experiment", "archive", "delete"]
}
```

`require_confirmation` 是五个受限类别，客户端不能删除任一项，也不能增加 `auto_goal` 之类字段。服务端在存储前再次取并集，保证旧数据或未来调用者不能放宽。修改策略要求 `expected_version`，成功后项目版本 +1，并写 `project.update_policy_changed`。

### 3.5 来源事件与前后值

- `source_event_id` 必须是本项目 `ResearchEvent`，否则 422 `invalid_source_event`；不泄露其他项目事件是否存在。
- 事件类型：直接应用 `project.update_applied`；提议创建 `project.update_proposed`；确认 `project.update_confirmed`；拒绝 `project.update_rejected`；策略 `project.update_policy_changed`。
- `actor_id` 记录操作者；载荷包含 `action`、`source_event_id`、`proposal_id`、`project_version`、`changes`、可选的 `statistics/tasks/effect_zh`。
- `changes` 只含发生变化的字段，字符串截断到 500 字符，列表最多 20 项；不保存完整任务正文或请求头。
- 摘要、说明、目标、任务文本、实验字段均检查明显凭证形态（私钥块、`sk-`、`ghp_`、AKIA、Bearer 长串），命中 422 `restricted_content`，不回显原值。

### 3.6 幂等

- `project_update_task_requests(project_id, idempotency_key)` 唯一约束。
- 顺序重试时，已有键返回原任务并标记 `created=false`；同次请求重复键 422。
- 全部任务都复用时不再升项目版本，也不重复插入任务。

## 4. 验收标准

| 编号 | 场景 | 期望 |
| --- | --- | --- |
| U1 | member/viewer/outsider 与归档 | member 可写；viewer 403；outsider 404；归档 409 |
| U2 | 旧 `expected_version` | 409 `version_conflict`，`details.current_version` 为当前值，内容不变 |
| U3 | 摘要 + 统计 | 摘要保存，统计为派生计数；事件记录 actor、来源事件、500 字截断的前后值 |
| U4 | 目标提议 | 不直接改目标；版本变化后确认 409；当前版本确认后写入目标；拒绝不改项目 |
| U5 | 付费实验/共享/删除 | 均可生成提议；确认后 `applied=false`，无扣费、无实验运行、无权限变化、项目仍存在 |
| U6 | 任务幂等 | 默认生成提议；确认创建后重试同键 `created=false`，任务数不增；混合新键只新增缺少的任务 |
| U7 | 归档 | 读设置/提议可用，更新、提议、确认、拒绝、改策略全部 409 `project_archived` |
| U8 | 策略 | 默认保守；缺受限项或未知自动字段 422；合法策略保存并升版本 |
| U9 | 边界与安全 | 超长 422；凭证 422 `restricted_content`；跨项目/不存在来源事件 422；同请求重复幂等键 422；混入其他动作字段 422 |
| U10 | 头部与时刻 | 读取/写响应 `Cache-Control: private, no-store`；`now/created_at/expires_at` 带 UTC 时区，过期晚于创建 |

E2E（`web/e2e/project-update.spec.ts`）：加载面板、保存摘要、切换策略、生成受限提议、确认后看到状态更新、拒绝后从待确认列表消失、空状态与错误提示。

## 5. 风险与决策

| 风险 | 处理 |
| --- | --- |
| Agent 滥用自动创建任务或反复重试 | 默认关闭 `auto_tasks`；受限动作永远人工确认；任务幂等键去重；每次事件记录来源 |
| 并发确认覆盖别人的修改 | 所有写入口锁项目行并要求 `expected_version`；确认再次校验；409 不自动重试 |
| 受限内容进入审计或提议 | 输入长度有界；凭证形态直接拒绝；事件只存截断片段；提议只对本项目成员可见 |
| 权限扩大 | 只允许 member+；策略不能移除受限类别或自动执行它们；viewer 全写 403 |
| 付费实验被误解为已执行 | 响应和提议结果明确 `applied=false`、中文 `effect_zh`，测试核对实验运行数不变 |
| 迁移链 | 本分支按任务编号写 `0059`/`0058`；若本地基线尚未包含 `0058`，合入前需按实际链重新编号（见第 7 节） |

## 6. 实施与完成定义

- 后端：模型、迁移、Pydantic 校验、服务函数、路由、事件。
- 前端：`ProjectUpdateSettings` 面板、类型、事件标签。
- 测试：`backend/tests/test_project_update.py`（U1–U10）、`web/e2e/project-update.spec.ts`。
- 完成定义：静态检查全部通过；真实 PostgreSQL 与 Chromium 验收在具备数据库和浏览器的环境补跑并记录证据。

## 7. 验收证据

- 本地静态检查：`compileall`、`pyflakes`、`check_requirements.py`、`tsc --noEmit`、`git diff --check`（结果见本次提交报告）。
- 未运行：pytest、Playwright、应用启动、数据库迁移（按要求本轮只做静态检查）。
- 待补：迁移链 `0058` 在当前工作树不存在，需在合入目标分支时确认编号；真实 PostgreSQL U1–U10 与 Chromium E2E 尚待远端/本地运行。
