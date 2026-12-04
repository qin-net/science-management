# 论文发表与成果登记（WRITE-16）

- 状态：进行中（远端验收待补，见第 7 节）
- 需求映射：`WRITE-16`（论文发表与成果登记）
- 依赖：[001](./001-p0-workspace-paper-import.md)（成员、角色、项目归档）、[024](./024-p1-writing-workspace.md)（稿件版本）、[submission-deadline](./submission-deadline.md)（项目级人工登记与乐观并发）、[003](./003-p0-notes-annotations.md)（事件与审计风格）

## 1. 问题、目标、范围/非目标

**问题**：投稿、修回、录用和发表分散在邮件、投稿系统和记忆里；项目里已有稿件版本和投稿截止日期，却没有一条可回查的"这篇论文最后投到哪里、哪一版是终稿、DOI 和代码数据链接是什么、何时改变了状态"的记录。

**目标**：在每个项目内登记论文成果（outcome）：标题、目标会议/期刊、所处阶段、最终稿版本、投稿/修回/录用/发表日期、DOI、代码与数据链接、备注；每次状态变化追加一条不可改写的审计记录（操作者、UTC 时间、可选原因）。系统只做登记与校验，不向任何投稿系统提交内容。

**范围内**

- `project_outcomes` 与 `project_outcome_history` 两张表、迁移 0048、模型与 Pydantic 校验
- 项目级列表（按阶段筛选）、单条读取、新建、状态流转、非状态字段编辑
- 最终稿必须是同项目的真实稿件版本；DOI 只做格式校验，Crossref 元数据查询是可选连接器
- 项目页"论文成果"面板：筛选、登记、编辑、状态流转、历史、空/加载/错误状态
- 后端 pytest 用例与 Playwright 用例；规格、README、需求映射表

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 向 EasyChair/OpenReview/期刊系统提交或查询审稿状态 | 需要各目标系统的授权与网络；本切片只登记人工事实 |
| 自动抓取会议/期刊日期或录用通知 | 与 HOME-11 一致：只记录人工来源；外部集成另立需求 |
| "拒稿"作为独立阶段 | WRITE-16 的阶段集合不含 rejected；拒稿可用 `withdrawn` 加原因记录，未来单独建模 |
| 删除成果或改写历史 | 历史只追加；成果本身也保持可回查，不提供删除接口 |
| 默认联网核验 DOI 或补全期刊、卷期、页码 | 默认关闭且标"未核验"；只通过可注入的连接器读取，绝不编造元数据 |
| 成果统计进入项目分析/首页指标 | 本切片只提供项目页面板；分析口径另立需求 |

## 2. 用户场景与行为

### 2.1 角色权限

- 非工作区成员：所有接口 404，不泄露项目或成果是否存在。
- viewer：可列表、读取单条、查看稿件选项和 DOI 核验结果；写操作 403。
- member 及以上：可新建、编辑非状态字段、状态流转。
- 归档项目：读取与历史仍可用；所有写操作 409 `project_archived`。响应中的 `editable` 为假。
- 所有读取响应 `Cache-Control: private, no-store`。

### 2.2 阶段与允许的流转

阶段：`draft`（草稿）、`submitted`（已投稿）、`under_review`（审稿中）、`revision`（修回）、`accepted`（已录用）、`published`（已发表）、`withdrawn`（已撤回）。

允许的流转是显式映射；未列出的流转一律 422 `invalid_transition`，响应 `details` 带 `from_stage`、`to_stage`、`allowed`：

| 当前 | 可变为 |
| --- | --- |
| `draft` | `submitted`、`withdrawn` |
| `submitted` | `under_review`、`revision`、`accepted`、`withdrawn` |
| `under_review` | `revision`、`accepted`、`withdrawn` |
| `revision` | `submitted`、`accepted`、`withdrawn` |
| `accepted` | `published`、`withdrawn` |
| `published` | （终态，无） |
| `withdrawn` | （终态，无） |

新建只允许初始阶段 `draft` 或 `submitted`；其余阶段必须经状态流转进入。同一阶段"流转"到自身也按非法流转拒绝。

### 2.3 各阶段必填字段

状态流转时，先把本次请求携带的日期/最终稿/DOI/链接/备注写入候选值，再按目标阶段校验：

| 阶段 | 必填 |
| --- | --- |
| `draft` | 无 |
| `submitted` | `submitted_on` |
| `under_review` | `submitted_on` |
| `revision` | `submitted_on`、`revised_on` |
| `accepted` | `submitted_on`、`accepted_on`、`manuscript_version_id` |
| `published` | `submitted_on`、`accepted_on`、`published_on`、`manuscript_version_id` |
| `withdrawn` | 无（已有值保留） |

缺字段返回 422 `outcome_fields_required`，`details.missing` 列出字段名。`published` 不要求 DOI：允许先发表后补，界面标"DOI 未登记"。

日期是 UTC 日历日（`YYYY-MM-DD`），年份 2000–2100；同一条成果的非空日期必须按 投稿 ≤ 修回 ≤ 录用 ≤ 发表 排列。日期不等于时刻，服务端不按浏览器时区换算。

### 2.4 字段与校验

| 字段 | 规则 |
| --- | --- |
| `title` | 去首尾空白后 1–200 字符，不含控制字符，必填 |
| `venue` | 目标会议/期刊，去首尾空白后 1–200 字符，不含控制字符，必填 |
| `stage` | 上述七个值之一；新建只收 `draft`/`submitted` |
| `manuscript_version_id` | 可空 UUID；非空时必须属于本项目，指向真实存在的稿件版本；跨项目或不存在 422 `invalid_manuscript_version` |
| `submitted_on` / `revised_on` / `accepted_on` / `published_on` | 可空 UTC 日期；年份 2000–2100；顺序见 2.3 |
| `doi` | 可空；Crossref 形态 `10.\d{4,9}/\S+`；可带 `https://doi.org/` 或 `doi:` 前缀，保存为小写裸 DOI；无效 422 `invalid_doi`（与文献 DOI 规则一致） |
| `code_url` / `data_url` | 可空；仅 `https://` 绝对地址，8–500 字符，不含用户/密码和控制字符；无效 422 `validation_error` |
| `notes` | 0–2000 字符纯文本，允许换行与制表符，不含其他控制字符 |
| `reason` | 状态流转可选原因，去首尾空白后 0–1000 字符；空串存为 null |
| `version` | 乐观并发；PATCH 与流转必须带 `expected_version`，不一致 409 `version_conflict`，`details.current_version` 为当前值 |

客户端不能提交 `created_by`、`updated_by`、`version`、`editable`、`history`、`doi_status`、`manuscript` 等派生字段；未知字段 422。

### 2.5 历史与审计

- 新建时追加一条历史：`from_stage = null`，`to_stage` = 初始阶段，操作者 = 当前用户，服务端 UTC 时间，原因为空。
- 每次合法流转追加一条：`from_stage` 旧阶段、`to_stage` 新阶段、操作者、服务端 UTC 时间、可选原因。旧记录不更新、不删除。
- 编辑非状态字段不改变阶段，也不追加历史；但升 `version` 并写一条 `outcome.updated` 事件。
- 不提供历史编辑/删除接口；客户端提交的历史字段被 422 拒绝。
- 同一事务写 `ResearchEvent`：`outcome.created`、`outcome.transitioned`、`outcome.updated`；载荷只含阶段名和"变化的字段名"，不含标题、备注、DOI 或链接文字。

### 2.6 DOI 元数据核验

- `GET .../outcomes/{id}/doi-verification` 按需返回：`status` 为 `not_registered`（无 DOI）、`unverified`（默认）或 `verified`。
- 默认连接器为空：不发起任何网络请求，返回 `unverified` 和"未核验（默认关闭外部 Crossref 查询）"。
- 连接器是模块级可注入函数；只有返回记录的 DOI 经规范化后与请求 DOI 完全一致时才标 `verified`，并只转发连接器给出的 `title`、`container_title`、`publisher`、`issued` 四个短文本字段。
- 连接器报错、无结果、DOI 不一致或字段缺失时一律 `unverified`，不猜测、不补全期刊或卷期信息。

### 2.7 页面

项目页新增"论文成果"面板：

- 列表显示标题、阶段徽标、目标会议/期刊、关键日期、最终稿版本链接（显示标题与版本号）、DOI（无则"DOI 未登记"）、代码/数据链接、备注与历史。历史按时间正序显示操作者、时间、`旧阶段 → 新阶段` 和原因。
- 阶段筛选：全部与七个阶段；切换后重新请求。
- 有写权限时可登记（初始 `draft`/`submitted`）、编辑非状态字段、按允许映射流转。流转表单只列出允许的目标阶段；没有可用流转时显示"已结束，无可用的状态变更"。
- 归档或只读时不显示写表单/按钮，列表与历史仍可见。
- 中文界面；表单有 label；错误用现有 `role="alert"`；加载、错误（可重试）、空状态齐全。

## 3. 数据与接口

### 3.1 表 `project_outcomes`

`id`、`workspace_id`、`project_id`、`title`（text）、`venue`（text）、`stage`（varchar 16）、`manuscript_version_id`（uuid，可空）、`submitted_on` / `revised_on` / `accepted_on` / `published_on`（date，可空）、`doi`（text，可空）、`code_url`（text，可空）、`data_url`（text，可空）、`notes`（text，默认空串）、`version`（int）、`created_by`、`updated_by`、`created_at`、`updated_at`。

CHECK：阶段枚举；`title` 1–200；`venue` 1–200；`notes` 0–2000；`version >= 1`；DOI 非空时符合 `^10\.[0-9]{4,9}/\S+$` 且长度 5–255；链接非空时为 `https://` 且长度 8–500。索引：`(project_id, updated_at, id)`、`(project_id, stage)`。

### 3.2 表 `project_outcome_history`

`id`、`outcome_id`（FK，ondelete CASCADE）、`from_stage`（可空）、`to_stage`、`actor_id`、`reason`（可空）、`created_at`。CHECK：`from_stage` 为空或阶段枚举；`to_stage` 阶段枚举；`reason` 为空或 1–1000。索引：`(outcome_id, created_at, id)`。应用只插入，不更新、不删除。

迁移 `0048_project_outcomes.py`，`down_revision = "0047"`。

### 3.3 接口（`/api/v1/projects/{project_id}/outcomes`）

| 方法与路径 | 权限 | 行为 |
| --- | --- | --- |
| `GET ""` | viewer | `?stage=` 可选筛选，最多 100 条，按更新时间倒序；`{items,total}` |
| `GET "/manuscript-options"` | viewer | 本项目稿件版本选项，最多 200 条，按创建时间倒序；`{items,total}` |
| `GET "/{outcome_id}"` | viewer | 单条（含历史） |
| `POST ""` | member，201 | 新建；初始阶段 `draft`/`submitted`；返回单条 |
| `PATCH "/{outcome_id}"` | member | 编辑非状态字段；`expected_version`；返回单条 |
| `POST "/{outcome_id}/transitions"` | member | 状态流转；`expected_version`、`stage`、可选原因与字段；返回单条 |
| `GET "/{outcome_id}/doi-verification"` | viewer | 按需 DOI 核验，默认 `unverified` |

响应条目：

```json
{
  "id": "…", "project_id": "…", "title": "…", "venue": "…", "stage": "accepted",
  "manuscript_version_id": "…", "manuscript": {
    "manuscript_id": "…", "question_id": "…", "version_no": 2, "title": "…"
  },
  "submitted_on": "2030-01-01", "revised_on": "2030-02-01",
  "accepted_on": "2030-03-01", "published_on": null,
  "doi": "10.1234/example", "doi_status": "unverified",
  "code_url": "https://example.org/code", "data_url": null, "notes": "…",
  "version": 3, "editable": true, "created_by": "…", "updated_by": "…",
  "created_at": "…Z", "updated_at": "…Z",
  "history": [
    {"id": "…", "from_stage": null, "to_stage": "submitted",
     "actor_id": "…", "actor_name": "…", "reason": null, "created_at": "…Z"}
  ]
}
```

`manuscript` 为 null 时表示未绑定最终稿；`doi_status` 只表示"未登记/未核验"，核验结果以专门接口为准。

## 4. 验收标准

后端用例使用真实 PostgreSQL；外部来源与模型只用本地假服务，不用真实网络。

- S1 权限：非成员 GET/POST/PATCH/流转 404；viewer 读 200、所有写 403；member 新建 201、编辑 200、流转 200；归档项目读 200，新建/编辑/流转 409 `project_archived` 且 `editable=false`。
- S2 阶段流转：表中每条允许边 200 且历史追加；未允许边（含同阶段、终态出边、`published`/`withdrawn` 再生）422 `invalid_transition`，历史不变，`version` 不变。
- S3 历史不可改写：新建产生一条 `null → 初始`；每次流转追加一条且旧行内容不变；`actor_id`/`actor_name` 正确；`created_at` 带 UTC 时区；没有修改/删除历史的路由；未知历史字段 422。
- S4 各阶段必填：`submitted` 缺投稿日期、`revision` 缺修回日期、`accepted` 缺录用日期或稿件版本、`published` 缺发表日期或稿件版本均 422 `outcome_fields_required` 并列出 `missing`；补齐后成功；`published` 无 DOI 仍成功且 `doi=null`。
- S5 稿件版本：不存在、属于其他项目的版本在新建和流转中均 422 `invalid_manuscript_version`；本项目版本可绑定并在响应中带 `question_id`/`version_no`/`title`。
- S6 DOI/URL：非法 DOI 422 `invalid_doi`；`https://doi.org/...` 前缀被规范化；`http://`、`ftp://`、`javascript:`、带用户名密码、超长链接 422；合法 `https` 链接原样保存；超长标题/备注/原因 422。
- S7 版本冲突：过期 `expected_version` 的 PATCH 与流转都 409 `version_conflict`，`details.current_version` 为最新版本；成功后版本递增。
- S8 列表与筛选：`stage` 筛选只返回该阶段；非法阶段 422；最多 100 条；按更新时间倒序；跨项目通过自己的路径访问别人的成果 ID 404。
- S9 DOI 核验：无 DOI 为 `not_registered`；默认连接器返回 `unverified` 且本地假上游没有收到任何请求；注入假连接器且 DOI 一致时 `verified` 且只带四个元数据字段；DOI 不一致或连接器报错时 `unverified`。
- S10 事件：新建/流转/编辑各写一条 `outcome.created|transitioned|updated`；载荷只有阶段名与字段名，不含标题、备注、DOI、链接文字。
- S11 数据库自身拒绝非法阶段、空/超长标题、空/超长 venue、`version < 1`、非法 DOI 和指向不存在稿件版本的外键。

**界面（真实浏览器）**

- V1 Given 新项目，Then "论文成果"面板显示空状态；没有写权限时没有登记表单。
- V2 Given member 先创建研究问题和稿件版本，Then 在面板登记一条 `submitted` 成果，显示阶段、日期、稿件选择项。
- V3 Given 已投稿成果，Then 流转到 `revision` 并显示新历史；再流转到 `accepted` 并选最终稿，显示"已录用"、最终稿链接和完整历史（操作者、时间、阶段）。
- V4 Given 非法流转，Then 服务端返回 `invalid_transition`；缺失必填字段时显示中文必填错误。
- V5 Given 项目归档，Then 面板只读，列表与历史可见，没有登记/编辑/流转按钮。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 状态被静默覆盖 | 状态只能通过流转接口改变，每次追加历史；PATCH 不接受 `stage`；乐观并发版本冲突 409 |
| 历史被偷偷改写 | 只插入历史行；无更新/删除路由；事件载荷不含自由文本 |
| 最终稿张冠李戴 | 稿件版本必须 join 到本项目的研究问题；跨项目/不存在统一 422，不泄露存在性 |
| DOI 元数据被编造 | 默认无连接器、不联网；只有连接器返回且 DOI 完全一致才标 `verified`，字段透传不补全 |
| 日期顺序错误 | Pydantic 校验非空日期单调不减；按 UTC 日历日保存 |
| 链接注入 | 只接受 `https://` 绝对地址并拒绝凭据；React 文本/链接渲染，不拼 HTML |
| 历史与成果无限增长 | 列表上限 100、稿件选项上限 200；字段长度受限 |

**未验证假设**：Crossref 返回的元数据字段在真实环境中的稳定形态；本切片只用本地假连接器验证，真实联机核验待补。

## 6. 实施计划与完成定义

1. 迁移 0048、追加模型、Pydantic 校验。
2. 成果接口：列表/读取/新建/编辑/流转/稿件选项/DOI 核验与事件。
3. 后端用例 S1–S11。
4. 前端"论文成果"面板与项目页最小接入。
5. Playwright V1–V5。
6. 文档：本规格、README 索引、WRITE-16 状态与证据。

完成定义：静态检查通过；pytest 与 Playwright 用例已写入；远端真实 PostgreSQL/Chromium 执行后补第 7 节证据。

## 7. 验收证据

本地已执行并通过：`python -m compileall researchos migrations tests`、`python scripts/check_requirements.py`（152 ids / 152 rows / 0 problems）、`npx tsc --noEmit`。本地未执行 pytest 与 Playwright；远端真实 PostgreSQL 与 Chromium 验收待补。
