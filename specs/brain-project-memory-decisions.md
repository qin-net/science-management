# 项目记忆与决策记忆（BRAIN-07、BRAIN-10）

- 状态：进行中（远端验收待补，见第 7 节）
- 需求映射：`BRAIN-07`（项目记忆）、`BRAIN-10`（决策记忆与长期提醒）
- 依赖：[001](./001-p0-workspace-paper-import.md)（工作区、项目、角色、归档）、[004](./004-p0-tasks.md)（任务与事件风格）、[017](./017-p0-user-memory.md)（用户记忆，区分 BRAIN-06 与项目记忆）、[submission-deadline.md](./submission-deadline.md)（项目级 CRUD、UTC 时刻、归档只读、事件只记字段名）

## 1. 问题、目标、范围

**问题**：项目的研究目标、背景、约束和偏好散落在项目描述、聊天和成员的记忆里，新成员或未来的 AI 助手无法稳定复用；重要决定（为什么放弃某个方案、何时复查）只留在会议记录里，过期后没人主动回看。

**目标**：项目成员显式维护两类可追溯记录：

1. **项目记忆**（BRAIN-07）：`事实 / 背景 / 偏好 / 约束` 四类条目，每条有标题、正文、创建与更新者/时间，可选指向项目内对象的来源引用；支持乐观并发编辑与删除。另有一个只读的“可用于未来 AI 上下文”的列表接口，按固定顺序返回有界条数；本切片不把它接入任何模型提示词。
2. **决策记忆与长期提醒**（BRAIN-10）：每条决策记录标题、决定、理由、考虑过的替代方案、状态（`open / superseded / revisit`）、决定时间、可选复查时间，以及创建与更新者/时间；成员可以显式标记已复查（PATCH 清空或顺延 `review_at`）。项目页显示长期提醒；首页显示工作区内活跃项目的到期提醒。提醒只由查询产生，没有后台任务，也不发送通知。

**范围内**

- 两张表 `project_memories`、`decisions`；迁移 `0044`（`down_revision = "0043"`）
- 项目记忆 CRUD 与只读的上下文列表接口
- 决策 CRUD、项目提醒、工作区提醒
- 项目页“项目记忆”“决策与长期提醒”面板；首页“长期提醒”小列表
- 事件 `memory.create|update|delete`、`decision.create|update|delete`，载荷只含字段名
- 后端 pytest（真实 PostgreSQL）与 Playwright 端到端

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 从模型输出、对话或阅读行为自动写入记忆 | 本切片中的写入都是用户显式操作；自动推断属于 BRAIN-06 已实现的用户记忆，项目记忆不自动保存 |
| 把上下文接口接入问答、总结、任务草案等提示词 | 先只提供稳定接口；接入时另行评估隐私、条数与提示词位置 |
| 后台定时任务、邮件/站内通知 | 提醒只在页面查询时计算；通知渠道见 AUDIT-08 |
| 决策之间的替代/关联边与知识图谱 | BRAIN-02/03 的图谱关系；本切片只存文字与来源引用 |
| 对来源引用做外键约束或对象存在性校验 | 引用是出处提示，可为已删除对象保留历史；只在项目范围内保存 UUID 与类型 |
| 全文检索、向量化或语义排序 | 条目数量有限；上下文接口按类别和更新时间排序 |

## 2. 用户场景与行为

### 2.1 角色权限

与投稿目标一致，权限按工作区角色与项目状态：

- 非成员（含其他工作区）读写一律 404，存在性不泄露。
- viewer 可读列表、上下文接口、项目提醒、工作区提醒；新建、编辑、删除 403。
- member 及以上可新建、编辑、删除项目内任何条目，不限于创建者。
- 归档项目可读；新建、编辑、删除返回 409 `project_archived`，响应中的 `editable` 与 `deletable` 都为 `false`。
- 工作区提醒与首页只统计该工作区**活跃**项目中的提醒；归档项目不会出现在首页列表，但其项目页仍可读。

### 2.2 项目记忆字段与校验

| 字段 | 规则 |
| --- | --- |
| `kind` | `fact`（事实）、`context`（背景）、`preference`（偏好）、`constraint`（约束）；默认无，创建必填 |
| `title` | 连续空白压成一个空格后 1–200 字符，不含控制字符；必填 |
| `body` | 去首尾空白后 1–5000 字符，允许换行与制表符，不含其他控制字符；必填 |
| `source_refs` | 可选，最多 20 项；每项 `{object_type, object_id, label?}`；`object_type` 为 `paper|note|task|meeting|submission|milestone|decision`；`object_id` 为 UUID；`label` 为去空白后 0–200 字符且不含控制字符 |
| `version` | 服务端维护，从 1 开始；PATCH 必须带 `expected_version`，不一致 409 `version_conflict` 并带 `current_version` |
| `created_by` / `updated_by` / `created_at` / `updated_at` | 服务端维护，客户端提交即 422 |

PATCH 的 `kind`、`title`、`body` 置 `null` 一律 422，而不是清空必填字段；`source_refs: []` 可清空来源。没有变化的 PATCH 不升版本、不写事件。未知字段一律 422。

### 2.3 决策字段与校验

| 字段 | 规则 |
| --- | --- |
| `title` | 同项目记忆标题，1–200 字符 |
| `decision` | 去空白后 1–5000 字符，允许换行/制表符 |
| `rationale` | 可空，默认空串；去首尾空白后 0–5000 字符 |
| `alternatives` | 可空，默认空串；去首尾空白后 0–5000 字符 |
| `status` | `open`（现行）、`superseded`（已被后续决策取代）、`revisit`（需要重新讨论）；默认 `open` |
| `decided_at` | 带时区偏移的绝对时刻；创建时可省略，省略时服务端取当前 UTC 时刻；UTC 年份 2000–2100；不能清空 |
| `review_at` | 可空；带偏移的绝对时刻，UTC 年份 2000–2100；PATCH 显式传 `null` 可清空 |
| `version` | 同项目记忆 |

没有 `review_at` 的决策永远不会进入提醒。`superseded` 决策保留可读，但不再进入提醒。`open` 与 `revisit` 都可进入提醒。

### 2.4 长期提醒窗口

提醒由查询即时计算，没有后台任务：

- 条件：`status IN ('open','revisit')` 且 `review_at IS NOT NULL` 且 `review_at <= now + horizon_days`。
- 过去到期的与窗口内即将到期的都返回；边界是**包含**（恰好等于 `now + horizon_days` 的条目在窗口内，恰好等于 `now` 的条目到期）。
- `horizon_days` 查询参数：0–365，默认 30；`limit` 1–100，默认 20。
- 排序：`review_at` 升序（最早/最逾期在前），再按 `created_at`、`id`。
- 响应中的 `due` 为 `review_at <= now`，`now` 与 `horizon_days` 一并返回，页面不自行计算“是否到期”以外的东西；时间统一以 UTC 输出。
- 项目提醒只查该项目；工作区提醒 join 项目表，只取活跃项目，并附带 `project_name` 与 `project_id` 以生成链接。

### 2.5 上下文列表接口

`GET /projects/{project_id}/memories/context`（viewer 可读）：

- 仅返回仍存在的条目。删除是硬删除，因此表中每一行都是“活跃”的。
- 顺序：`constraint` → `preference` → `fact` → `context`；同类按 `updated_at` 倒序，再按 `id`。
- `limit` 1–50，默认 20；响应带 `total` 表示该项目全部记忆条数。
- 本切片不把它接入任何模型提示词，也不记录调用事件。

### 2.6 界面

- 项目页新增“项目记忆”面板：
  - 列表显示类别中文标签、标题、正文、更新者时间；有写权限时显示新建、编辑、删除。
  - 新建/编辑表单：类别、标题、正文（`textarea`）；来源引用本切片不提供 UI，但 API 保留。
  - 空状态：“还没有项目记忆。”（只读查看时同样明确）。
- 项目页新增“决策与长期提醒”面板：
  - 顶部“长期提醒”列表：到期的决策标题、复查时间、“已到期”/“即将到期”标签、项目内跳转；没有时显示“没有到期的复查提醒。”。
  - 决策列表：标题、决定、状态中文标签、决定时间、复查时间、理由、替代方案；可编辑、删除。
  - 有 `review_at` 且到期的条目显示“标记已复习”，发送显式 PATCH（清空 `review_at`，状态回到 `open`）。
  - 新建表单：标题、决定、理由、替代方案、状态、决定时间（可选）、复查时间（可选）。
  - 空状态：“还没有决策记录。”
- 首页新增“长期提醒”小列表：来自当前工作区活跃项目、窗口 30 天内到期的决策，显示标题、项目名、复查时间；点击进入项目页；空状态“没有到期的长期提醒。”。
- 所有加载、失败、空状态用中文；归档项目隐藏写表单并由页面徽标说明只读。
- 文本一律按 React 文本节点渲染，不拼 HTML。

## 3. 数据与接口

### 3.1 表设计选择

使用**两张表**而不是一张带 `kind` 判别列的表：项目记忆的字段是 `kind/title/body/source_refs`，决策的字段是 `status/decided_at/review_at/rationale/alternatives`；合并会让一半列对另一种记录永远为 NULL，且 CHECK、索引与提醒查询都要不断排除另一类。两表各自有清晰的 CHECK 与索引，API 与事件类型也一一对应。决策记录见 `specs/DECISIONS.md`。

### 3.2 `project_memories`

`id UUID PK`、`workspace_id UUID NOT NULL`、`project_id UUID NOT NULL`、`kind VARCHAR(16)`、`title TEXT`、`body TEXT`、`source_refs JSONB NOT NULL`、`version INTEGER`、`created_by UUID`、`updated_by UUID`、`created_at TIMESTAMPTZ`、`updated_at TIMESTAMPTZ`。

CHECK：`kind in ('fact','context','preference','constraint')`；`char_length(title) between 1 and 200`；`char_length(body) between 1 and 5000`；`version >= 1`。

索引：`workspace_id`、`project_id`、`(project_id, created_at, id)`。

### 3.3 `decisions`

`id UUID PK`、`workspace_id UUID NOT NULL`、`project_id UUID NOT NULL`、`title TEXT`、`decision TEXT`、`rationale TEXT NOT NULL DEFAULT ''`（模型层默认空串）、`alternatives TEXT NOT NULL DEFAULT ''`、`status VARCHAR(16)`、`decided_at TIMESTAMPTZ`、`review_at TIMESTAMPTZ NULL`、`version INTEGER`、`created_by UUID`、`updated_by UUID`、`created_at TIMESTAMPTZ`、`updated_at TIMESTAMPTZ`。

CHECK：`status in ('open','superseded','revisit')`；`char_length(title) between 1 and 200`；`char_length(decision) between 1 and 5000`；`char_length(rationale) <= 5000`；`char_length(alternatives) <= 5000`；`version >= 1`。

索引：`workspace_id`、`project_id`、`(project_id, review_at)`、`(workspace_id, review_at)`。

迁移 `0044_memory_entries.py`：`revision = "0044"`、`down_revision = "0043"`，单线性链；downgrade 删除两张表。

### 3.4 接口

项目记忆（`/api/v1/projects/{project_id}`）：

- `GET /memories?limit=100&offset=0`（viewer）→ `{items,total,offset,limit}`，按 `created_at` 倒序、`id` 稳定排序；`limit` 1–500。
- `POST /memories`（member，201）→ 单条。
- `GET /memories/context?limit=20`（viewer）→ `{items,total,limit}`。
- `PATCH /memories/{memory_id}`（member，`expected_version`）。
- `DELETE /memories/{memory_id}`（member，204）。

决策（同一前缀）：

- `GET /decisions?limit=100&offset=0`（viewer）→ 分页，按 `decided_at` 倒序、`created_at` 倒序、`id`。
- `POST /decisions`（member，201）。
- `GET /decisions/reminders?horizon_days=30&limit=20`（viewer）→ `{items,total,now,horizon_days}`。
- `PATCH /decisions/{decision_id}`（member，`expected_version`）。
- `DELETE /decisions/{decision_id}`（member，204）。

工作区提醒：

- `GET /api/v1/workspaces/{workspace_id}/reminders?horizon_days=30&limit=20`（viewer）→ `{items,total,now,horizon_days}`，只含活跃项目，条目带 `project_id`、`project_name`。

事件：创建/修改/删除分别写 `memory.create|update|delete`、`decision.create|update|delete`，`object_type` 为 `memory` / `decision`，载荷只有 `{"changed": [字段名]}`（创建列出客户端提交的字段名，删除为空对象），不含标题、正文、决定、理由或替代方案文字。

## 4. 验收标准

后端用例使用真实 PostgreSQL，不 mock；迁移往返单独建临时库。

**项目记忆**

- M1 权限：非成员 GET/POST 404；viewer 读 200、写 403；member 对他人创建的条目 PATCH 200、DELETE 204；归档项目读 200、写 409 `project_archived`，`editable/deletable` 为假。
- M2 校验：四种 kind 可用；未知 kind、空/超长标题、空/超长正文、控制字符、来源超过 20 项、非法对象类型、非 UUID 对象 ID、超长 label、未知字段、客户端提交 `created_by/version/editable/...` 都 422；边界 200/5000 字符可用；文本原样存取（含 `<script>` 等敌意文本），不被执行或改写。
- M3 时刻：`created_at/updated_at` 以 UTC 输出且带时区偏移；数据库存储为 UTC。
- M4 并发：旧 `expected_version` 409 且带 `current_version`；部分 PATCH 只改发送字段；无变化不升版本；必填字段置 `null` 422。
- M5 删除：204 后列表与上下文都不再包含；再次 PATCH/DELETE 404。
- M6 上下文：顺序为 constraint→preference→fact→context，同类按更新时间倒序；`limit` 生效并带 `total`；删除条目立即消失；响应不含其他项目条目。
- M7 跨项目/工作区：用本项目路径访问另一项目的记忆 ID 得到 404；另一工作区成员读本项目 404。
- M8 事件：创建/修改/删除各一条，类型与对象类型正确，载荷只有字段名，不含标题正文。

**决策与提醒**

- D1 CRUD 与权限：同 M1 的角色规则；归档只读；非成员 404；viewer 读。
- D2 校验：空/超长标题、空/超长决定、超长理由/替代、非法状态、无偏移或越界时间、未知字段都 422；边界长度可用；`decided_at` 省略时由服务端填当前 UTC。
- D3 提醒窗口：过去到期、窗口内、边界 `review_at == now + horizon` 都在结果中；窗口外、`review_at` 为空、`superseded`、其他项目、其他工作区、归档项目（工作区提醒）不在；排序按 `review_at` 最早在前；`due` 与 `now` 一致；`horizon_days` 越界 422。
- D4 显式复查：PATCH `review_at: null` 后条目退出提醒且版本 +1；PATCH 同时 `status: "open"` 生效；事件载荷含 `review_at/status` 字段名。
- D5 工作区提醒：viewer 可读；跨工作区 404；只含活跃项目并带 `project_name`；空时 `items=[]`。
- D6 跨项目隔离：项目提醒 A 不含项目 B 的决策；通过 A 的路径 PATCH/DELETE B 的决策 404。
- D7 事件：`decision.create|update|delete` 载荷只有字段名，不含决定文字。
- D8 时刻：`decided_at/review_at/created_at/updated_at` 以 UTC 输出；`+08:00` 与 `Z` 表示同一时刻。
- D9 迁移往返：`upgrade 0043 → 0044` 建两张表；`downgrade 0043` 删除；再次 upgrade 成功（沿用已有迁移测试模式）。

**界面（真实浏览器）**

- V1 新建项目、新建一条项目记忆和一条复查时间已过的决策；项目页分别显示条目和“已到期”提醒；首页“长期提醒”显示同一决策与项目名；文字中没有 `NaN` / `undefined` / `null`。
- V2 编辑决策标题并保存；项目页与首页提醒同步更新；用服务端请求抢先修改版本后，界面保存显示“内容已被他人修改，请刷新后再试”，草稿保留。
- V3 “标记已复习”后项目页提醒消失；复查时间置空；首页提醒同步消失。
- V4 归档项目：项目页显示只读徽标，两个面板不显示新建/编辑/删除控件，已有条目仍可见；空工作区/空项目的两个面板显示明确中文空状态，首页提醒显示“没有到期的长期提醒。”。
- V5 删除项目记忆与决策后恢复空状态；页面无伪造提醒、无控制台错误。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 项目记忆被误认为全局记忆 | 两个面板与接口都写明“项目内可见”；用户私有记忆仍是 BRAIN-06 的 `/memories`，路径与对象类型不同 |
| 模型自动写入不可控 | 本切片没有任何自动写入路径；编辑/删除都需要用户操作；上下文接口只读 |
| 提醒造成“已通知”的误解 | 只在查询时计算，文案写“复查提醒”；没有后台任务、邮件或站内通知 |
| 提醒窗口边界歧义 | 明确包含下界：`review_at <= now + horizon`；`due` 用 `<= now`；测试覆盖相等边界 |
| 跨项目/工作区泄露 | 所有查询先经 `require_project` / `require_workspace`，再按 `project_id/workspace_id` 过滤；按 ID 访问还带上项目条件，越界 404 |
| 归档后仍被改写 | 复用 `require_writable_project` 语义与 `editable/deletable` 标志；首页提醒只取活跃项目 |
| 文本注入 | 服务端只校验长度与控制字符，原样存储；前端用文本节点渲染；事件不记录文字 |
| 无上限增长 | 列表分页、上下文与提醒有界；不额外设置武断的唯一条目上限 |
| 单一 table 判别列带来的 NULL 与约束复杂度 | 选两张表，字段各自 NOT NULL/可空，约束与索引独立 |

**未验证的假设**：真实 PostgreSQL 上的 CHECK、索引与 UTC 行为按现有测试套路验证；本切片不运行本地 pytest/Playwright，远端验收待补。

## 6. 实施计划与完成定义

1. 迁移 0044、两张表模型。
2. Pydantic 请求/响应模型与校验。
3. 项目记忆与决策 API、上下文接口、项目/工作区提醒、事件。
4. 后端 pytest：M1–M8、D1–D9，含迁移往返。
5. 前端：项目页两个面板、首页提醒、事件中文标签、错误码文案。
6. Playwright V1–V5。
7. 文档：本规格、README 索引、REQUIREMENTS 的 BRAIN-07/BRAIN-10 行、DECISIONS 表设计记录。

完成定义：静态检查通过；远端真实数据库 pytest 与 Playwright 验收通过后才可从“进行中”改为“完成”。

## 7. 验收证据

- 本地静态检查（本工作树，2026-12-03）：
  - `python -m compileall -q backend`：通过（exit 0）
  - `python scripts/check_requirements.py`：通过（152 ids、152 rows、0 problems）
  - `web: npx tsc --noEmit`：通过（exit 0）
- 真实 PostgreSQL pytest：远端验收待补（本地未运行，按房源规则）。新增用例见
  `backend/tests/test_project_memory.py`（M1–M8、D1–D9）。
- Playwright 端到端：远端验收待补（本地未运行）。新增用例见
  `web/e2e/project-memory.spec.ts`（V1–V5）。
- 迁移 `0044` 往返：远端验收待补（用例 `test_d9_migration_0044_roundtrip`）。
