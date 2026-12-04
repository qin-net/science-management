# WRITE-02：稿件批注与共同编辑（Yjs + Tiptap 组装）

## 1. 问题、目标、范围/非目标、需求映射

### 1.1 问题

写作工作区当前只有整版保存：审稿人无法把意见钉在某一版稿件的某句话上，多位作者也无法同时看到一个文档房间里的在线状态和增量。论文原稿的 PDF 批注（specs/003、011）按文献块定位，不能替代稿件正文的批注。

### 1.2 目标

- 版本级批注线程：批注锚定到稿件某一版 `title`/`outline`/`draft` 的精确区间，服务端校验区间和原文快照，支持回复、解决/重开、作者编辑。
- 协作房间：每份稿件一个房间，复用既有 cookie 用户鉴权，只允许本项目成员进入；WebSocket 承载 Yjs 更新与 awareness，连接不可用时退回轮询并明确标注“非实时”。
- 版本化 Yjs 快照：客户端提交 `Y.encodeStateAsUpdate` 的字节（base64），服务端按稿件版本号保存、校验 SHA-256，可列出、下载和恢复为新版本。
- 复用 Tiptap（`@tiptap/react`、`@tiptap/pm`、`@tiptap/starter-kit`）与 Yjs（`yjs`）。不自建 CRDT、不复制协同算法。

### 1.3 非目标

- 不做服务端 Yjs 合并或冲突消解；服务端只校验、限流、广播和保存不透明字节。
- 不做跨进程/多副本广播；当前是单进程内存房间，详见风险。
- 不接入 Tiptap Pro 的 Comments、Version History、AI 等付费扩展；不承诺像素级 Word 排版。
- 批注不写入 `manuscript_versions`，不改变稿件正文；恢复快照也不会自动覆盖 `manuscript_versions`。
- 不做邮件/通知、@提醒、附件、富文本批注正文。

### 1.4 需求映射

| 需求 | 本切片 |
| --- | --- |
| WRITE-02 批注与共同编辑 | 本项目实现批注线程与本房间协作；状态标“进行中” |
| 协作鉴权、文档房间、批注与版本 | 见第 2、3 节 |
| 高级扩展授权逐项核对 | 只用 MIT 的 Tiptap 开源扩展与 Yjs；付费扩展不引入（第 5 节） |

## 2. 用户场景与行为

### 2.1 批注

1. member 在写作工作区打开某版稿件，选择 `draft` 中的一句话，填写批注并提交。服务端读取该版本正文，确认 `text[start:end] == quote`，保存字段、码点区间、服务端截取的 quote 快照。
2. 侧栏按版本列出线程：原文引用、状态、作者、时间、回复。点击引用高亮当前正文中的区间。
3. member 可回复未解决的线程；解决后线程只读，member 可重新打开再回复。
4. 批注作者可编辑自己的回复/首条内容；其他人只读。viewer 可读全部批注但看不到写按钮。
5. 项目归档后整个批注区只读（沿用 `require_writable_project`），历史仍可查看。
6. 新版本产生后旧版批注仍绑定原 `version_no` 和原文快照；页面默认显示当前版本，切换版本时按版本过滤。

### 2.2 协作

1. member 打开协作区，客户端建立 `Y.Doc`，创建 Tiptap 编辑器并挂载 Collaboration 扩展；首次进入且文档为空时用当前 `draft` 初始化段落。
2. 客户端优先连接 `/api/v1/projects/{project_id}/manuscripts/{manuscript_id}/collab/ws`。连接成功显示“实时协作已连接（WebSocket）”；连接失败、关闭或超时后自动轮询 `GET .../collab/events`，显示“轮询回退（非实时）”。状态文案由真实 transport 决定，不回退时绝不声称实时。
3. 收到远端更新通过 `Y.applyUpdate` 应用；本地更新经 `Y.encodeStateAsUpdate` 发送。awareness 发送显示名和颜色，服务端用 cookie 用户身份覆盖任何客户端身份字段。
4. viewer 可以连接房间接收内容与在线状态，但发送更新会被拒绝。
5. 任何更新进入持久事件日志（`manuscript_collab_events`），因此轮询客户端和断线重连可以按 `seq` 追上；WebSocket 同时做单进程内存广播。
6. 客户端可保存快照；服务端校验大小与 SHA-256，按稿件递增 `version_no` 保存。快照列表对 viewer 只读；member 可“恢复为新快照”（复制旧字节生成新版本），并可将快照字节载入当前编辑器（Yjs 更新合并，不做历史删除回滚，界面明确提示）。

### 2.3 状态与无障碍

- 加载：`加载中…`；错误：`role="alert"` 并带重试；空态：`还没有批注` / `还没有协作快照`。
- 批注正文使用普通文本渲染，不渲染用户 HTML；高亮用 `<mark>`，可点击并用 `aria-label` 标出“第 N 条批注”。
- 选择文本的只读全文区、批注输入框、回复输入框都有显式 `<label>`；协作状态用 `role="status"`；编辑器 `role="textbox"` 且 `aria-label="协作草稿编辑器"`。
- 时间全用 UTC ISO 8601，前端本地化显示。

## 3. 数据与接口

### 3.1 迁移

迁移 `0054`（`down_revision = "0053"`，与并行迁移批次约定一致；本分支不执行 alembic）。新增：

| 表 | 关键列与约束 |
| --- | --- |
| `manuscript_comment_threads` | `id`、`project_id`、`manuscript_id`(CASCADE)、`version_no>=1`、`field in ('title','outline','draft')`、`start_offset>=0`、`end_offset>start_offset`、`quote` 1–2000 字、`status in ('open','resolved')`、`version>=1`、`created_by`、`created_at`、`updated_at`、`resolved_by`、`resolved_at` |
| `manuscript_comments` | `id`、`thread_id`(CASCADE)、`project_id`、`author_id`、`body` 1–5000 字、`version>=1`、`created_at`、`edited_at` |
| `manuscript_collab_events` | `id`、`project_id`、`manuscript_id`(CASCADE)、`seq>=1`、`kind in ('update','awareness')`、`actor_id`、`size_bytes` 1–262144、`payload` bytea、`created_at`；`(manuscript_id, seq)` 唯一 |
| `manuscript_collab_snapshots` | `id`、`project_id`、`manuscript_id`(CASCADE)、`version_no>=1`、`created_by`、`created_at`、`sha256`、`size_bytes` 1–1048576、`content` bytea；`(manuscript_id, version_no)` 唯一 |

模型只追加在 `backend/researchos/models.py` 末尾；每个房间最多保留最近 2000 条事件，插入时删除更旧的。

### 3.2 批注 HTTP API

前缀：`/api/v1/projects/{project_id}/manuscripts/{manuscript_id}`。

| 方法/路径 | 权限 | 行为 |
| --- | --- | --- |
| `GET /comments?version_no=&status=&field=&limit=` | viewer | 返回线程及回复（最多 100 条），按创建时间倒序 |
| `POST /comments` | member + 活跃项目 | 创建线程和首条批注；校验版本、区间、quote |
| `POST /comments/{thread_id}/replies` | member + 活跃项目 | 回复未解决线程 |
| `PATCH /comments/{thread_id}` | member + 活跃项目 | `{status, expected_version}` 解决/重开 |
| `PATCH /comments/{thread_id}/comments/{comment_id}` | 该回复作者 + member | `{body, expected_version}` 编辑自己的内容 |

创建请求：

```json
{
  "version_no": 3,
  "field": "draft",
  "start": 120,
  "end": 156,
  "quote": "exact manuscript substring",
  "body": "这里需要补一句对照实验的说明"
}
```

- `start`/`end` 是 Python 码点偏移，前端用 `codePointRange` 从 UTF-16 DOM/textarea 偏移转换。
- 服务端以版本 JSON 的对应字段为准：`0 <= start < end <= len(text)` 且 `text[start:end] == quote`，否则 `422 invalid_anchor_quote`；保存的 quote 是服务端从正文截取的快照。
- 每个稿件最多 500 个线程、每个线程最多 200 条回复；超限 `409 comment_limit` / `409 reply_limit`。
- 已解决线程回复 `409 comment_thread_resolved`；非作者编辑 `403 comment_not_author`；版本冲突 `409 version_conflict`。
- 所有响应带 `Cache-Control: private, no-store`（归档项目同样）。

### 3.3 协作 HTTP API（轮询回退与快照）

| 方法/路径 | 权限 | 行为 |
| --- | --- | --- |
| `GET /collab` | viewer | `{transport:"websocket+poll", websocket_path, poll_path, cursor, snapshot_version}` |
| `GET /collab/events?after=0&limit=100` | viewer | `{transport:"poll", events:[{seq,kind,actor_id,actor_name,data,created_at}], cursor, has_more, truncated}`；`truncated` 表示游标早于已裁剪的事件 |
| `POST /collab/events` | member + 活跃项目 | `{kind:"update"|"awareness", data:<base64>}`，返回落库后的事件；限速 |
| `POST /collab/snapshots` | member + 活跃项目 | `{data:<base64>}`，追加快照版本 |
| `GET /collab/snapshots` | viewer | 快照元数据列表与 `latest_version` |
| `GET /collab/snapshots/{version_no}` | viewer | 元数据 + base64 内容 |
| `POST /collab/snapshots/{version_no}/restore` | member + 活跃项目 | 把旧快照复制成新的快照版本 |

- 更新原始字节上限 256 KiB（awareness 同通道），快照 1 MiB；base64 必须严格可解码。
- HTTP 写事件/快照限速：每用户每 60 秒 120 次；WS：每连接每 10 秒 120 条。
- 身份只来自 `ros_session` cookie 的会话；请求 JSON 中的 `actor_id`/`user_id` 一律忽略。

### 3.4 WebSocket 协议

路径：`/api/v1/projects/{project_id}/manuscripts/{manuscript_id}/collab/ws`，仅本项目 viewer 以上可连；项目归档时可连但不可写。

连接建立前校验：cookie 会话、Workspace 角色、项目→研究问题→稿件归属、`Origin`（若浏览器提供）与同源/允许列表。失败以 4401/4403/4404 关闭。

消息均为 UTF-8 JSON，文本帧上限 512 KiB：

```jsonc
// 客户端 → 服务端
{"type":"sync","after":0}
{"type":"update","data":"<base64 Yjs update>"}
{"type":"awareness","data":"<base64 JSON {name,color}>"}
{"type":"ping"}

// 服务端 → 客户端
{"type":"sync","transport":"websocket","events":[...],"cursor":42,"truncated":false}
{"type":"event","seq":43,"kind":"update","actor":{"id":"…","name":"张三"},"data":"<base64>","created_at":"…"}
{"type":"presence","event":"join"|"leave","actor":{"id":"…","name":"张三"}}
{"type":"pong","server_time":"…"}
{"type":"error","code":"forbidden"|"update_too_large"|"rate_limited"|"invalid_message"}
```

- 房间键只由路径中的 `manuscript_id` 生成，客户端不能指定房间；不同项目/稿件不会串房。
- 服务端不解析 Yjs 内部结构，只验 base64、大小、身份、权限，然后落库并广播。
- 单进程内存房间；多 worker/多副本时其他进程的连接收不到即时广播，轮询仍可从事件日志读取。

## 4. 验收标准（Given/When/Then）

- C1（锚点）：Given 某版草稿含唯一句子；When member 以正确 `start/end/quote` 建批注；Then 201 且返回服务端截取的 quote；错误 quote/越界/字段不在版本 → 422，不落库。
- C2（版本绑定）：Given 同一稿件两版；When 为第 1 版建批注后保存第 2 版；Then 第 1 版批注仍返回 `version_no=1` 与原文快照，第 2 版列表不混入。
- C3（权限与归档）：viewer 可读、不可写（403）；非成员/跨项目 404；归档项目写入 409 `project_archived`，读取仍 200。
- C4（回复/解决/重开）：member 回复 201；解决后回复 409；reopen 后恢复可回复；`expected_version` 不符 409。
- C5（作者编辑）：作者编辑自己的回复 200 且 `edited_at` 非空；其他 member 编辑 403；viewer 403。
- C6（不泄漏）：所有批注/协作响应 `Cache-Control: private, no-store`；不存在与无权返回同一 404。
- C7（UTC/校验）：`created_at` 带 UTC 偏移；body/quote 含 NUL 或超长 → 422；超线程/回复上限 → 409。
- C8（WS 鉴权）：无 cookie 连接 4401；跨项目稿件 4404；viewer 发更新收到 `error/forbidden`。
- C9（WS 大小/房间）：超过 256 KiB 的 update 被拒绝且不落库；A 房间广播不会被 B 房间收到；同一稿件的两个连接能互相收到更新。
- C10（事件日志/轮询）：`after` 游标单调前进；事件可读回；`truncated` 在裁剪后为真；`transport` 明确为 `poll`。
- C11（快照）：保存 1 MiB 内快照得到版本 1，SHA-256 与客户端一致；超限 413；列表/下载/恢复为新版本；viewer 可读不可写。
- C12（UI/e2e）：两个浏览器上下文订阅同一稿件；批注侧栏显示高亮、回复、解决；协作状态明确显示 WebSocket 或轮询回退，输入文本在另一端可见（轮询最长等待一个轮询周期）；快照保存后出现第 1 版。

e2e 文件：`web/e2e/write-collab.spec.ts`。真实实时性以 `backend/tests/test_write_collab.py` 的 TestClient WebSocket 用例为准；浏览器用例同时覆盖轮询回退标签，若部署代理不支持 WS 升级则等待轮询传播。

## 5. 技术决策与风险

### 5.1 复用与版本

- 前端从最新集成分支复制依赖：`@tiptap/react@^3.35.1`、`@tiptap/pm@^3.35.1`、`@tiptap/starter-kit@^3.35.1`、`@tiptap/extension-collaboration@^3.35.1`、`yjs@^13.6.33`。
- `@tiptap/extension-collaboration-cursor` 当前是 v2，与 v3 collaboration 不兼容，因此不引入；在线状态用本切片的 awareness 消息（显示名/颜色）表达，不画远端光标，避免混用 v2/v3 的内部插件。
- Tiptap Collaboration v3 依赖 `@tiptap/y-tiptap` 与 Yjs 的 XML fragment，服务端不需要 Python Yjs 实现。
- 许可：Tiptap 核心与 Collaboration 扩展为 MIT，Yjs 为 MIT；Tiptap Pro（Comments、Version History、AI）不安装、不复制。逐项核对见本节依赖清单。

### 5.2 风险

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| Next.js rewrite 不一定代理 WebSocket 升级 | 浏览器可能只能轮询 | 连接失败自动回退并明确标“非实时”；后端 WS 由 TestClient 直接验收 |
| 单进程内存房间 | 多 uvicorn worker/多副本时即时广播只在单进程有效 | 所有更新同时落事件日志，轮询与重连可补齐；不在 UI 声称跨进程实时 |
| 无水平扩展/共享订阅 | 部署扩容后延迟上升 | 风险明示；后续可换 Redis pub/sub，接口不变 |
| 服务端不合并 Yjs | 不能服务端生成权威文档 | 快照是客户端编码的不透明字节；版本化保存与 SHA-256 保证可核对 |
| 快照“恢复”不是历史回滚 | 载入旧更新会与当前状态合并 | 服务端恢复=复制为新快照；UI 提示“载入为合并”，不承诺删除回滚 |
| 事件日志裁剪 | 极旧游标丢失增量 | 返回 `truncated`，客户端提示重新同步/载入快照 |
| 大消息与滥用 | 内存/带宽 | 256 KiB/1 MiB 上限、base64 严格校验、HTTP/WS 限速、房间鉴权 |
| cookie 跨站 WS | 第三方页面不能借 cookie 连入 | SameSite=Lax + Origin 校验 + 仅 Workspace 成员可连 |

## 6. 实施计划与完成定义

1. 规格与依赖（本文件、`package.json`）。
2. 迁移 `0054` 与模型追加。
3. 批注 + 协作 API、WebSocket、事件日志与快照。
4. 前端批注侧栏、Tiptap/Yjs 协作面板、轮询状态。
5. 后端真实 PostgreSQL 用例与双上下文 e2e。
6. 静态检查：`compileall`、`pyflakes`、`scripts/check_requirements.py`、`tsc --noEmit`、`git diff --check`。

完成定义：上述检查通过；本地不跑 pytest/Playwright/数据库；远端验收待补，因此需求状态保持“进行中”。

## 7. 验收证据

2026-12-03：实现完成。按任务约束只做静态检查：

- `python -m compileall -q backend/researchos backend/migrations backend/tests`：通过。
- `pyflakes`（本次新增/修改的 Python 文件）：通过。
- `python scripts/check_requirements.py`：152 个 ID、152 行、0 问题。
- `web`: `tsc --noEmit`：通过（含 `web/e2e/write-collab.spec.ts`）。
- `git diff --check`：通过（只有换行归一化 warning，无空白错误）。

未运行 pytest、Playwright 或数据库迁移。`0045`–`0053` 属于并行批次，本分支没有这些文件；`0054` 按任务约定声明 `down_revision = "0053"`。远端 PostgreSQL/Chromium 验收待补。
