# 通知中心：PostgreSQL Outbox 与站内投递（AUDIT-08）

## 1. 问题、目标与范围

**问题**：开发文档 §20.3 要求自研轻量站内通知，以 PostgreSQL Outbox + Worker 投递；AUDIT-08 指出原文只有 “Send Notifications”，没有通知模块和投递闭环。

**目标**：

- 事件发生后只调用一个 `notify()` 服务，写入通知 Outbox；Worker 负责站内（in-app）投递、可替换邮件渠道、失败重试。
- 通知保存接收人、渠道、事件、对象版本、去重键、投递状态、重试时间与已读时间。
- 重复事件不产生重复站内记录；失败重试复用同一行。
- 投递前重新检查对象权限；接收人失去权限时抑制投递并清空标题/正文。
- 用户可关闭渠道、按事件类型退订、设置随时区的免打扰时间，或退订全部通知。
- 修改任务期限或组会排期时撤销旧对象版本尚未投递的通知。

**非目标**：

- 不接入独立通知平台、消息队列或聊天工具；不实现双向日历同步。
- 不实际向任何人发送邮件。SMTP 仅在部署配置 `SMTP_HOST` 后构造；测试始终注入假邮件渠道。
- 不把通知当作对象授权依据；打开对象仍由原 API 重新鉴权。
- 不新增导师反馈业务入口：仓库目前没有导师反馈写入服务，因此本切片只保留事件类型与 `notify()` 通路，不伪造触发来源。

**需求映射**：AUDIT-08、开发文档 §20.3“通知中心”、`notification.send`。

## 2. 用户场景与行为

| 场景 | 行为 |
| --- | --- |
| 用户打开任意页面 | Header 显示通知铃铛；未读数来自 `GET /notifications`；每 30 秒刷新一次。 |
| 有未读通知 | 铃铛显示未读数；展开后按时间倒序列出，未读加标记；可“全部标为已读”。 |
| 打开通知对象 | “打开对象”先标记已读，再跳转到任务/组会/项目；对象已不可读时显示“内容不可用”，不提供链接。 |
| 通知偏好 | 可切换站内/邮件渠道、按事件类型关闭、设置免打扰开始/结束与 IANA 时区、退订全部通知。保存后立即生效。 |
| 空状态 | 显示“暂时没有通知。”；加载中显示“加载中…”；失败显示可重试错误。 |
| 角色与归档 | viewer/member 均可读自己的通知和偏好；项目归档后仍可读取已投递通知，但通知不能修改项目内容。 |
| 权限变化 | 投递时失去对象权限 → 行变为 `suppressed` 且标题/正文清空；已投递后失去权限 → 列表返回 `content_available=false` 并隐藏标题/正文。 |

## 3. 数据模型

迁移：`backend/migrations/versions/0057_notifications.py`，`revision="0057"`，`down_revision="0056"`。

### 3.1 `notification_preferences`

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `user_id` | UUID PK FK users | 每个用户一行；无记录时使用默认值（站内开启、邮件关闭、无免打扰）。 |
| `inapp_enabled` | bool | 站内渠道开关。 |
| `email_enabled` | bool | 邮件渠道开关；服务器未配置 SMTP 时邮件行会被抑制。 |
| `quiet_start_minute` / `quiet_end_minute` | int 0–1439 | 用户时区的本地墙钟分钟；必须同时为空或同时存在且不相等。 |
| `timezone` | varchar(128) | IANA 时区；应用层拒绝 `localtime`/`posixrules` 等。 |
| `event_opt_outs` | jsonb | 事件类型数组，只接受 `NOTIFICATION_EVENT_TYPES`。 |
| `unsubscribed_at` | timestamptz | 非空表示退订全部通知。 |
| `updated_at` | timestamptz | 最近保存时间。 |

### 3.2 `notification_outbox`

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID PK | 通知 ID。 |
| `recipient_id` | UUID FK users | 接收人。 |
| `channel` | varchar(16) | `inapp` / `email`。 |
| `event_type` | varchar(32) | 见下方事件类型。 |
| `event_id` | UUID nullable | 来源研究事件（如将来可用）。 |
| `object_type` / `object_id` / `object_version` | varchar(40) / UUID / int | 权限复核与撤销范围。 |
| `workspace_id` / `project_id` | UUID nullable | 便于链接与审计。 |
| `dedupe_key` | varchar(240) | 去重键；站内直接使用调用方键，邮件行使用 `键::email`。 |
| `title` / `body` | varchar(200) / varchar(1000) | 有界 payload；抑制时置空。 |
| `status` | varchar(16) | `pending`、`sent`、`failed`、`suppressed`、`read`。 |
| `attempts` | int | 失败次数。 |
| `retry_at` | timestamptz nullable | 退避或免打扰结束后的最早投递时间。 |
| `sent_at` / `read_at` | timestamptz nullable | 投递与已读时间，UTC。 |
| `last_error` | varchar(200) | 最近失败/抑制代码，不含受限内容。 |
| `created_at` | timestamptz | UTC 创建时间。 |

约束：`UNIQUE (recipient_id, dedupe_key)`；渠道、状态、非负次数、版本、标题/正文长度、去重键长度均有 CHECK。索引覆盖接收人时间序以及 `(status, retry_at)`。

事件类型：`meeting_reminder`、`task_assignment`、`task_deadline`、`task_overdue`、`experiment_completed`、`experiment_failed`、`advisor_feedback`、`daily_report`。

## 4. API 契约

所有响应 `Cache-Control: private, no-store`，时间均为 UTC ISO 8601。

### 4.1 列表

`GET /api/v1/notifications?unread=true&offset=0&limit=20`

```json
{
  "items": [
    {
      "id": "…",
      "channel": "inapp",
      "event_type": "task_assignment",
      "event_id": null,
      "object_type": "task",
      "object_id": "…",
      "object_version": 1,
      "workspace_id": "…",
      "project_id": "…",
      "title": "新任务：复现实验",
      "body": "你被分配了项目任务「复现实验」，请在任务看板查看期限和状态。",
      "status": "sent",
      "created_at": "2026-12-03T08:00:00+00:00",
      "sent_at": "2026-12-03T08:00:01+00:00",
      "retry_at": null,
      "read_at": null,
      "content_available": true
    }
  ],
  "unread_count": 1,
  "offset": 0,
  "limit": 20,
  "has_more": false
}
```

只列出当前用户 `channel=inapp` 且状态为 `sent`/`read` 的行。`unread=true` 只保留 `read_at` 为空。`content_available=false` 时标题为“内容不可用”、正文为空。

### 4.2 已读

- `POST /api/v1/notifications/{id}/read` → 返回该通知；只能操作自己的站内通知，未投递返回 409 `notification_not_delivered`，不存在/非本人返回 404 `notification_not_found`。
- `POST /api/v1/notifications/read-all` → `{"updated": 3}`，只把已投递未读行改为已读。

### 4.3 偏好

`GET /api/v1/notifications/preferences`

```json
{
  "inapp_enabled": true,
  "email_enabled": false,
  "quiet_start_minute": 1320,
  "quiet_end_minute": 420,
  "timezone": "Asia/Shanghai",
  "event_opt_outs": ["daily_report"],
  "unsubscribed": false,
  "updated_at": "2026-12-03T08:00:00+00:00"
}
```

`PUT /api/v1/notifications/preferences` 接受同样字段（`updated_at` 由服务器返回）。免打扰两个分钟值必须同时提供或同时为 `null` 且不能相等；时区必须是有效 IANA 名称；事件类型必须是已知值。

## 5. 规则

### 5.1 去重

- 调用方给出稳定的 `dedupe_key`；数据库唯一约束 `(recipient_id, dedupe_key)` 保证重复事件不产生第二行。
- 邮件行的最终键是 `调用方键 + "::email"`，站内行直接使用调用方键，因此两个渠道各自最多一行。
- Worker 重试只更新原行，不插入新行。

### 5.2 重试与投递

- Worker 每轮最多 `NOTIFICATION_BATCH_SIZE` 行，`FOR UPDATE SKIP LOCKED` 领取。
- 失败：`attempts += 1`、`status=failed`；未达 `NOTIFICATION_MAX_ATTEMPTS` 时 `retry_at = now + base * 2^(attempts-1)`，达到上限后 `retry_at=null` 且不再领取。
- 成功：`status=sent`、`sent_at=now`、清除 `retry_at`。站内渠道投递即“进入收件箱”；邮件渠道由 SMTP 适配器实现。
- 渠道缺失（例如未配置 SMTP）直接抑制邮件行，不重试、不发信。

### 5.3 权限复核

- 投递前按 `object_type` 重新解析对象所属 workspace，并检查接收人仍是 workspace 成员；未知对象类型一律不可读。
- 不可读：`status=suppressed`、`title/body` 置空、`last_error=recipient_lost_access`，不再重试。
- 列表读取时再次检查；权限已丢失的已投递行仍保留用于已读状态，但内容不可用。

### 5.4 免打扰、退订与偏好

- 免打扰按用户 IANA 时区的墙钟分钟判断，支持跨午夜；命中时行保持 `pending`，`retry_at` 设为窗口结束的 UTC 时刻。
- 关闭渠道、事件类型 opt-out、全部退订：新行直接 `suppressed`，不保存标题/正文；已排队的行在投递时再次检查并抑制。
- 偏好保存在数据库，重启后仍生效。

### 5.5 期限/排期撤销

- 任务 `due_date` 或 `assignee_id` 改变时，撤销该任务所有未投递的到期/逾期通知；负责人改变还会撤销旧分配通知；任务变为 done/cancelled 时撤销分配、到期与逾期通知。撤销会覆盖更早的对象版本（标题编辑也会递增版本），避免旧行残留；新的扫描使用新版本、新负责人和新的期限去重键。
- 组会规则字段变化、单场改期/取消、删除组会时，撤销该组会所有未投递提醒（同样覆盖更早版本）。

### 5.6 触发接入

| 事件 | 接入点 | 接收人 | 去重键 |
| --- | --- | --- | --- |
| 组会提醒 | Worker 扫描已物化的 `meeting_occurrences`（提前 1 小时） | 项目成员 | `meeting:{id}:occurrence:{occ}:{start}` |
| 任务分配 | 创建任务、修改负责人 | 新负责人（操作者除外） | `task:{id}:assignment:{user}:{version}` |
| 任务到期/逾期 | Worker 扫描未完成任务（提前 1 天） | 负责人 | `task:{id}:deadline:{assignee}:{due_date}` |
| 实验完成/失败 | `POST experiment-runs` | 项目成员（操作者除外） | `experiment:{run}:{outcome}` |
| 科研日报 | 日报生成成功后 | 工作区成员（请求者除外） | `daily_report:{workspace}:{date}` |
| 导师反馈 | 预留事件类型；当前无写入服务 | — | 由未来服务提供 |

既有业务逻辑（组会物化、任务期限定义、实验记录、日报生成）保持原实现，通知只在事务内追加 Outbox 行。

## 6. 验收标准

### 6.1 后端（真实 PostgreSQL，假渠道）

- N1 相同接收人与去重键重复调用只产生一行；已投递后再次调用仍不新增。
- N2 邮件假渠道首次失败时原行 `failed/attempts=1` 且有退避 `retry_at`；重试成功后仍只有一行，假渠道只收到一次。
- N3 接收人在投递前失去 workspace 权限 → `suppressed`，标题和正文为空。
- N4 修改任务期限 → 旧版本通知被撤销，重新扫描用新期限生成新行（共两行，旧行 suppressed）。
- N5 免打扰窗口内不投递，`retry_at` 为窗口结束；窗口结束后投递为 `sent`，列表可见。
- N6 退订后旧 pending 行在投递时被抑制，新事件直接 suppressed 且无内容。
- N7 只能读/标记自己的通知；未读数、单条已读与 read-all 正确；响应为 private/no-store。
- N8 分页 `offset/limit/has_more` 正确，时间均为 UTC。
- N9 偏好往返保存；非法时区、单边免打扰、相同起止、未知事件类型返回 422。
- N10 标题、正文、去重键、NUL/控制字符和未知事件类型被拒绝。
- N11 已投递后失去权限 → 列表内容标记不可用且不泄露标题/正文。
- N12 邮件渠道只在显式启用时创建，假适配器收到 `键::email`，站内与邮件均只一行。
- N13 组会提醒复用已物化场次，重复扫描去重。
- N14 任务分配与实验失败触发正确接收人，操作者不通知自己。

### 6.2 E2E（Playwright）

- E1 新用户收件箱为空；保存免打扰与时区后刷新仍保留。
- E2 负责人分配任务后，接收人铃铛出现未读数；展开、标已读并打开到任务锚点。
- E3 自分配任务不产生通知；收件箱保持空状态。

## 7. 技术决策与风险

- **Outbox 而非独立平台**：复用 PostgreSQL，事务内写入与对象变更原子；代价是 Worker 轮询延迟（默认 1 秒）。
- **站内先入 Outbox 再由 Worker 标记 sent**：投递状态可审计，但用户看到通知最多晚一个轮询周期。
- **邮件默认关闭**：未配置 SMTP 时抑制邮件行，避免把“可替换适配器”误当成已部署能力。测试只注入 `FakeEmailAdapter`。
- **日报由 GET 生成**：日报接口本身是 GET，生成成功后向其他成员发通知；用 `workspace+日期` 去重，重复查看不会重复通知。若将来改为定时生成，应把触发移到定时任务。
- **导师反馈未接入**：仓库没有导师反馈写入服务，本切片不伪造来源；事件类型已保留。
- **时区与 DST**：免打扰和组会提醒都按用户/组会时区计算，跨午夜可用；极端 DST 跳变按 zoneinfo 的映射处理，不做自定义规则。
- **去重键渠道后缀**：数据库唯一约束是 `(recipient, dedupe_key)`，邮件键追加 `::email`，规格明确记录以免误判为重复。

## 8. 实施与完成定义

- 模型：`NotificationPreference`、`NotificationOutbox`，追加在 `models.py` 末尾。
- 服务：`researchos/notifications.py`（唯一 `notify()`）、`notification_triggers.py`（时间触达）、`notification_worker.py`（投递）。
- API：`researchos/api/notifications.py`，在 `main.py` 注册。
- 迁移：`0057_notifications.py`。
- 前端：`Notifications.tsx` 铃铛/收件箱/偏好，挂在 `Header`；类型与中文错误消息追加。
- 启动：`scripts/dev.sh` 与 `scripts/e2e.py` 增加通知 Worker。
- 完成定义：静态检查通过；真实 PostgreSQL 测试和 Playwright E2E 在具备 0056 迁移与远端环境后执行并留证。

## 9. 验收证据

本工作树只执行静态检查，未运行 pytest、Playwright、应用或数据库：

```text
python -m compileall researchos migrations/versions/0057_notifications.py tests/test_notifications.py  → 通过
pyflakes 变更文件 → 通过
python scripts/check_requirements.py → 见下
npm run typecheck → 通过
git diff --check → 通过
```

远端验收（真实 PostgreSQL 的 N1–N14、Playwright E1–E3）待合并到含 `0056` 迁移的环境后补。
