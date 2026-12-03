# HOME-10 · 组会日历导出

补充 [Spec 010](010-p0-meetings.md) 与 [周期组会扩展](meeting-recurrence.md)，交付 HOME-10 剩余的“日历文件导出”部分。范围只读：把项目内未来的组会导出为单个 iCalendar 文件。日历导入仍不做。

## 1. 问题、目标、范围

**问题**：组会只存在于项目页和首页倒计时里，成员无法把它带进自己的日历应用。周期组会、改期和取消已经实现，但没有一个可互操作的交换格式。

**目标**：项目成员（含 viewer 和归档项目的只读访问者）可以下载一个 RFC 5545 文件，在 Google Calendar、Apple Calendar、Outlook 等应用里看到同一项目的未来组会。每个有效场次是一条独立事件，时间和标题与项目页一致。

**范围内**

- `GET /api/v1/projects/{project_id}/meetings/calendar.ics`
- RFC 5545 `VCALENDAR` 文本的生成：CRLF、75 字节折行、文本转义、UTC 时刻、稳定 UID
- 项目页“导出日历 (.ics)”链接
- 后端契约用例与一条真实浏览器下载用例

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 日历导入 | 需要解析、去重和冲突合并规则，另立规格 |
| `RRULE`/`EXDATE` 重复规则 | 已物化的场次更直接地保留改期和取消；导出逐场事件，见第 5 节 |
| 订阅地址、增量同步、日历推送 | 需要外部服务令牌与投递渠道 |
| 提醒通知 | 仍属 HOME-10 未完成部分 |
| 新的数据库迁移 | 现有 `meetings`、`meeting_occurrences` 足够 |

## 2. 行为与权限

- 权限与组会列表一致：`require_project(db, user, project_id, "viewer")`。非成员或不存在的项目一律 404，不泄露项目是否存在。
- viewer 可读；归档项目可读。导出是只读操作，不写事件，不受 `project_archived` 影响。
- 事件选择：
  - 单次（非周期）组会：`starts_at` 不早于服务端当前时刻，且未被取消。
  - 周期组会：读取物化场次中 `state='scheduled'` 且生效时刻 `starts_at` 不早于当前时刻的场次。物化过程已把后续场次限制到 `repeat_until`（系列至多约 53 场）；单次改期可能把某场移出原窗口，这种仍然有效的场次也按生效时刻导出。系列整体取消后不导出任何场次。
  - 已取消的单次组会和已取消的场次不导出，也不生成 `STATUS:CANCELLED` 事件（选择见第 5 节）。
  - 改期后的场次导出其生效的 `starts_at`，不是 `original_starts_at`。
- 每条事件：
  - `UID` = `<场次 ID>@researchos`，单次组会用 `<组会 ID>@researchos`。同一场次重复下载时 UID 不变。
  - `DTSTAMP` = 本次生成时刻，UTC，形如 `20261203T090000Z`。
  - `DTSTART` = 生效开始时刻，UTC，带 `Z`。
  - `DTEND` = `DTSTART + duration_minutes`；时长为空时默认 60 分钟。
  - `SUMMARY` = 组会标题；`LOCATION` 仅在设置了地点时输出。
- 输出按 `DTSTART`、然后 `UID` 稳定排序。为防异常数据造成超大响应，最多 5000 条事件；正常数据（每个系列至多约 53 场）不会触顶。
- 空项目返回合法的空日历（仅 `VCALENDAR` 头尾）。

## 3. 数据与接口

`GET /api/v1/projects/{project_id}/meetings/calendar.ics`

- 成功：`200`，`Content-Type: text/calendar; charset=utf-8`，`Content-Disposition: attachment; filename="meetings.ics"`，`Cache-Control: private, no-store`，`X-Content-Type-Options: nosniff`。
- 无权限或项目不存在：`404`（与其他组会接口一致）。
- 响应体是 UTF-8 编码的 iCalendar 2.0 文本：

```
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//ResearchOS//Meetings//EN
CALSCALE:GREGORIAN
METHOD:PUBLISH
BEGIN:VEVENT
UID:<id>@researchos
DTSTAMP:20261203T090000Z
DTSTART:20300601T013000Z
DTEND:20300601T023000Z
SUMMARY:...
LOCATION:...
END:VEVENT
END:VCALENDAR
```

**转载规则**（`backend/researchos/calendar_export.py`）

- 每行以 CRLF 结束，文件最后一行的 `END:VCALENDAR` 后也有 CRLF。
- 内容行（不含 CRLF）最多 75 个八位组。折行在 UTF-8 字符边界上发生，绝不在一个多字节字符中间切断；续行以一个空格开头，续行内容最多 74 个八位组（含前导空格共 75）。折行不把一个反斜杠转义对拆开。
- `SUMMARY`/`LOCATION` 先转义再折行：`\` → `\\`，`;` → `\;`，`,` → `\,`，换行（CRLF/CR/LF）→ `\n`。
- 所有时刻转成 UTC 后以 `YYYYMMDDTHHMMSSZ` 输出，不输出 `TZID`。
- 接口直接返回 `fastapi.Response`，没有用响应模型。字段来自 `Meeting`/`MeetingOccurrence`，不新增表或迁移。

前端：`web/src/components/Meetings.tsx` 的“组会”面板标题旁增加 `data-testid="export-calendar"` 的下载链接，`href` 为 `/api/v1/projects/{projectId}/meetings/calendar.ics`。它位于写权限判断之外，因此 viewer 与归档项目同样可见。首页不新增导出入口，避免为次要操作扩大 `NextMeeting` 的请求面。

## 4. 验收标准

后端用例使用真实 PostgreSQL，不用 mock；浏览器用例用 Playwright。

- C1 空项目：`200`；正文以 `BEGIN:VCALENDAR` 开头、`END:VCALENDAR` 结尾；没有 `BEGIN:VEVENT`。
- C2 单次未来组会：一条事件；`SUMMARY`、`LOCATION` 正确；`DTSTART` 为 UTC 且以 `Z` 结尾；`DTEND` 等于开始时间加 60 分钟（未填时长）或加填写时长。
- C3 周期组会：每条未来、未取消的物化场次一条事件，UID 使用场次 ID；数量与 `GET /meetings` 返回的未来场次一致。
- C4 取消：已取消的单次组会不出现在日历；取消的系列不出现任何场次。
- C5 改期：被移动的场次导出生效的 `starts_at`，不含 `original_starts_at`。
- C6 权限：非成员 404；viewer 200；归档项目 200 且事件仍在。
- C7 响应头：`Content-Type` 含 `text/calendar` 与 `charset=utf-8`；`Content-Disposition` 是 `attachment` 且文件名为 `meetings.ics`；`Cache-Control` 为 `private, no-store`。
- C8 折行：含长中文标题的事件，正文每行不超过 75 个八位组；按 RFC 展开（删除 `CRLF + 空格`）后 `SUMMARY` 行与转义后的标题完全一致；正文为合法 UTF-8，没有在字符中间切断。
- C9 转义：标题和地点里的反斜杠、逗号、分号被写成 `\\`、`\,`、`\;`；换行转义函数直接用例覆盖 `\n`。
- C10 浏览器：项目页点击/请求导出链接，下载响应以 `BEGIN:VCALENDAR` 开头并包含刚创建组会的标题。viewer 也能看到导出链接。

## 5. 技术决策与风险

| 决策 | 理由 |
| --- | --- |
| 逐场导出，不用 `RRULE` | 取消、单次改期和系列规则调整都已经物化为 `scheduled`/`cancelled`/`replaced`。用 `RRULE` 还得重建 `EXDATE`，且会导出已被跳过的场次 |
| 已取消场次完全跳过，不发 `STATUS:CANCELLED` | 成员的下载是“把还要开的会带进日历”；发送取消事件会在部分客户端生成已取消条目。选择在此写明并有 C4 覆盖 |
| UTC + `Z` | 与存储一致，避免客户端把 `TZID` 解释错。组会当地时间已由周期规则换算成绝对时刻 |
| 单次事件 UID 用组会 ID、场次事件用场次 ID | 稳定且可去重；不同项目间的 UUID 不会冲突 |
| 默认时长 60 分钟 | 无时长时仍需要一个 `DTEND`；与项目页“未填时长”的语义最接近，且固定可预测 |
| 最多 5000 条事件 | 防止异常数据造成超大响应；正常周期系列远低于此 |

| 风险 | 处理 |
| --- | --- |
| 折行切断 UTF-8 字符或 CSV 式转义 | 按字符的 UTF-8 字节数折行，并保持反斜杠转义对完整；C8 用中文标题检查每行八位组数与展开结果 |
| 时区/DST 导出偏移 | 只输出 UTC；场次时刻已在物化时按 IANA 规则算好 |
| 大量历史场次拖慢查询 | 查询带 `starts_at >= now` 与项目条件，现有 `ix_meetings_project_start` 与场次活动索引支持 |
| 权限与列表不一致 | 复用同一个 `require_project(..., "viewer")`；C6 覆盖 viewer、非成员与归档项目 |

**未验证的假设**：外部日历应用（Google/Apple/Outlook）导入该文件的实际显示未在本任务中联机验证；远端 Playwright 与真实 PostgreSQL 用例由协调者执行。

## 6. 实施计划与完成定义

1. 新增 `backend/researchos/calendar_export.py`：转义、折行、UTC 格式化和日历组装。
2. 在 `backend/researchos/api/meetings.py` 注册只读导出路由与响应头。
3. 在 `web/src/components/Meetings.tsx` 增加导出链接。
4. 新增 `backend/tests/test_meeting_calendar.py`；在 `web/e2e/meetings.spec.ts` 增加下载断言。
5. 更新 `specs/README.md` 与 `specs/REQUIREMENTS.md` 的 HOME-10 行。

**完成定义**：第 4 节每一条都有自动化用例；本地类型检查、Python 编译与纯契约脚本通过；远端 PostgreSQL 与 Playwright 验收由协调者执行后，HOME-10 才能从“进行中”改为“完成”。

## 7. 验收证据

记录日期 2026-12-03，本地工作副本 `local/meeting-calendar`（Windows）。

### 7.1 本地已执行

| 命令 | 结果 |
| --- | --- |
| `cd web; npm run typecheck` | 退出码 0，`tsc --noEmit` 无输出 |
| `python -m compileall -q backend` | 退出码 0 |
| 纯 Python 契约脚本（转义、75 字节折行、中文展开、空日历、CRLF、UTC） | 输出 `CALENDAR_CONTRACT_OK` |

本机**未**启动 PostgreSQL、未运行 pytest 套件、未运行 Playwright，按协调者的分工由远端执行。因此本规格第 4 节的后端与浏览器用例在本地没有执行证据。

### 7.2 远端验收（待执行）

- 待协调者在隔离 PostgreSQL 上运行 `backend/tests/test_meeting_calendar.py` 及现有 `test_meetings.py`、`test_meeting_recurrence.py`、`test_overview.py`，确认 C1–C9 与迁移漂移检查通过。
- 待协调者用生产构建运行 `web/e2e/meetings.spec.ts`，确认 C10（导出响应以 `BEGIN:VCALENDAR` 开头、包含组会标题、viewer 可见链接）通过。
- 在远端证据回来前，HOME-10 保持“进行中”，本规格不标记“完成”。
