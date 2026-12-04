# Browser Worker：受约束的网页读取与来源证据（AUDIT-01）

- 状态：已实现，本地静态检查通过；远端 PostgreSQL 与 Chromium 验收待补（见第 7 节）
- 需求映射：`AUDIT-01`（开发文档 §20.2 Browser Worker、§14.1 `browser.read` 工具）
- 依赖：[019](./019-p1-agent-foundation.md)（执行、证据与产物底座）、[037](./037-p1-literature-agent-two-tools.md)（Agent 工具边界）、[039](./039-p0-project-materials.md)（项目资料入口）；决策 D-011（一个请求一个文件）、D-021（来源与生成内容分离）

## 1. 问题、目标、范围

**问题**：官方 API 之外的来源（会议主页、实验室页面、作者主页、数据/代码下载页）没有检索接口。直接让模型“读网页”会把抓取失败当成没有相关研究，也容易把内网地址、用户 Cookie 或截图路径暴露给其他用户。浏览器自动化本身不构成学术证据，下载文件也不能因为出现在页面上就成为可引用资料。

**目标**：项目成员对**一个 `http/https` URL** 发起一次受约束的读取。服务端在**每次调用独立的浏览器上下文**中打开页面，校验网络目标，提取有上限的正文与截图，记录最终 URL、抓取时间（UTC）和来源对象；失败只表示“这次没有取得内容”，绝不编造正文，也不表示“没有相关研究”。下载文件先暂存，只有成员显式导入并经过既有 PDF 导入/解析与权限绑定后，才进入文献库；导入不会自动创建证据。

**范围内**

- `POST /api/v1/projects/{id}/browser-fetches`：成员发起读取
- `GET /api/v1/projects/{id}/browser-fetches/{fetch_id}`：读取结果（含失败记录）
- `GET .../{fetch_id}/screenshot`、`GET .../downloads/{download_id}/file`：受项目权限约束的产物
- `POST .../downloads/{download_id}/import`：显式导入暂存的 PDF 下载
- SSRF/协议/域名策略、每用户每分钟额度、超时与重定向上限、正文/标题/产物大小上限
- `browser.read` 工具注册（schema、capabilities、timeout、side-effect、预算）
- 项目页「网页资料」面板：URL 输入、读取、结果卡片、截图缩略图、下载/导入、失败状态
- 迁移 0058：`browser_fetches`、`browser_artifacts`

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 自动遍历网站、点击链接、登录后爬取 | 本轮一个 URL 一次读取；批量抓取与站点地图属于后续能力 |
| 用浏览器结果直接生成证据或引用 | 浏览器是来源获取工具，不替代检索或证据判断；证据仍由 Agent 逐字核对 |
| 自动导入下载文件 | 必须显式导入；避免页面上的任意文件污染文献库 |
| OCR、扫描件识别 | 只提取 DOM 可见文本；无文本时明确“无正文”，不做 OCR |
| 通用工具注册中心或任意 Agent 调用 | `browser.read` 登记为显式工具，调用仍需项目成员权限与服务端参数校验 |
| 保存用户密码或代理配置 | 只保存 Cookie/存储状态的本地抽象；本轮没有凭证录入 API |
| 站点级渲染质量评估、反爬对抗 | Playwright 不绕过验证码；失败如实报告 |

## 2. 用户场景与行为

### 2.1 权限与项目状态

- 发起读取需要项目 member 及以上，且项目为 `active`；viewer 403，非成员 404，归档项目 409 `project_archived`。
- 查看已经产生的读取记录、截图和暂存下载需要 viewer 及以上；非成员 404。归档项目仍可只读查看。
- viewer 的界面保留说明但不显示可用读取按钮。
- 所有响应 `Cache-Control: private, no-store`；不进入共享缓存。

### 2.2 目标策略（SSRF 防护）

服务端在**发请求前**校验请求 URL，在**拿到最终 URL 后**再校验一次：

| 规则 | 结果 |
| --- | --- |
| 只允许 `http`、`https` | 其它协议 400 `browser_scheme_blocked` |
| URL 去空白后 1–2048 字符，无控制字符、反斜杠或内嵌账号密码 | 400 `browser_url_invalid` |
| 主机为字面量私有/环回/链路本地/保留/多播 IP（含 IPv4-mapped IPv6） | 403 `browser_host_blocked` |
| 主机使用整数、八进制或十六进制 IPv4 写法（`2130706433`、`0177.0.0.1`、`0x7f000001`） | 403 `browser_host_blocked` |
| 主机为 `localhost`、`*.localhost`、`*.local`、`*.internal`、`*.home.arpa`、云元数据主机名 | 403 `browser_host_blocked` |
| 配置了 `BROWSER_ALLOWED_DOMAINS` 且主机不在其中（含子域规则） | 403 `browser_domain_not_allowed` |
| 最终 URL 违反以上任一规则 | 403，且不保存正文/截图 |

真实 Playwright 后端对初始主机做 DNS 解析并拒绝任一非公网地址；每个导航请求再次走 URL 策略与导航主机解析。DNS 在“检查”和“连接”之间变化（DNS rebinding）仍是残余风险，见第 5 节。

### 2.3 读取与失败语义

| 状态 | 行为 |
| --- | --- |
| 成功 | 记录 `requested_url`、规范化后的 `final_url`、标题（≤500 字符）、正文（≤`BROWSER_MAX_TEXT_CHARS`，默认 20000 字符）、`text_truncated`、UTC `fetched_at`、来源对象、截图 |
| 超时 | 504 `browser_timeout`；写入 `status=failed` 记录，正文/最终 URL/截图为空 |
| 被策略阻止 | 403 `browser_blocked` 或 `browser_host_blocked` 等；同样不保存内容 |
| 页面无法解析 | 422 `browser_parse_error`；如实失败 |
| Playwright 未安装 | 503 `browser_unavailable`；不伪装成空页面 |
| 后端意外异常 | 502 `browser_failed`；记录失败 |
| 请求过频 | 429 `browser_rate_limited`；每用户每分钟计数包括失败记录 |

失败响应带 `error.details.fetch_id`、`content_available=false`、`research_absence=false`；客户端可随后 `GET` 该记录。失败记录没有正文、截图、下载和证据，界面写明「本次未取得网页内容，不代表没有相关研究」。

### 2.4 浏览器上下文、重定向与凭证

- 每次调用创建一个新的 browser context，调用结束（成功或失败）后关闭；不同调用、不同用户之间不共享 Cookie。
- Cookie/存储状态按 `(user_id, project_id)` 读取；凭证不进入数据库、API 响应、事件或日志。本地存储为每用户每项目一个 JSON 文件，目录 `0700`、文件 `0600`，是**本地专用**抽象且**未加密**；部署须限制磁盘访问。管理界面与凭证录入不在本轮范围。
- 重定向上限默认 5（本次请求可设 0–10）。真实后端统计导航级 3xx 响应，超限报 `browser_blocked`；最终 URL 一律重新校验。
- 正文只取 `article`、`main` 或 `body` 的可见 `innerText`；不执行站点自定义脚本，不绕过登录或验证码。

### 2.5 截图、下载与导入

- 截图以 PNG 存入项目对象存储，键包含 workspace、project、fetch、artifact，记录 SHA-256、大小与 MIME；默认上限 2 MiB，超限则本次不保存截图（正文仍可返回）。读取截图需项目 viewer 及以上。
- 页面响应不是文本/HTML/XML 时按下载处理（例如直接打开 PDF）。下载暂存上限 10 MiB、每次最多 5 个，记录 `import_status=staged`，**不创建 Paper、不创建证据**。
- 成员调用导入后：检查仍在 `staged`；非 `%PDF-` 文件标记 `rejected` 并返回 415 `not_a_pdf`；PDF 交给既有 `papers._ingest_new` 路径（校验权限、去重、写版本、排队解析），成功后 `import_status=imported` 并绑定 `paper_id`。重复导入 409 `browser_download_not_staged`。
- 导入让下载成为文献库中的来源文件；解析完成前仍不可用于证据；解析与证据核对沿用既有规则。

### 2.6 界面状态

- 面板标题「网页资料」；说明「只读取你输入的公开 URL；失败只表示本次没取得内容，不代表没有相关研究」。
- URL 输入、读取按钮；读取中「正在读取网页…」；按钮在空 URL、非 active 项目或 viewer 下禁用。
- 成功卡片：标题、最终 URL（新窗口）、抓取时间、正文摘要（可展开）、截图缩略图、下载列表与导入按钮、导入状态。
- 失败：结构化错误码与中文说明；提示可以读取其它页面。
- 空状态：「还没有读取网页。」
- 使用 `aria-live="polite"` 报告读取结果，错误用 `role="alert"`。

## 3. 数据、接口与工具

### 3.1 迁移与实体

迁移 `0058`，`down_revision = "0057"`（集成序列由协调分支提供；本分支静态检查不执行 alembic）。

`browser_fetches`：`id`、`workspace_id`、`project_id`、`created_by`、`requested_url`、`final_url`、`title`、`text`、`text_truncated`、`status`、`error_code`、`error_message`、`fetched_at`、`created_at`。索引按项目和用户时间查询。

`browser_artifacts`：`id`、`fetch_id`（CASCADE）、`project_id`、`kind`（`screenshot`/`download`）、`filename`、`media_type`、`size_bytes`、`sha256`、`storage_key`、`import_status`、`paper_id`（SET NULL）、`created_at`。截图 `import_status` 为 NULL；下载只能是 `staged/imported/rejected`。

模型与响应 schema 均追加在 `models.py` / `schemas.py` 末尾，不改既有表。

### 3.2 API

`POST /api/v1/projects/{project_id}/browser-fetches`：

```json
{"url": "https://example.org/page", "timeout_seconds": 15, "max_redirects": 5}
```

`extra=forbid`；`url` 1–2048；`timeout_seconds` 0.1–30（默认沿用配置）；`max_redirects` 0–10。

响应 201 `BrowserFetchOut`：`id`、`requested_url`、`final_url`、`title`、`text`、`text_truncated`、`status`、`error_code`、`error_message`、`fetched_at`、`source`、`screenshot`、`downloads`。`source` 是 `{kind:"web_page", fetch_id, project_id, url, final_url, title, fetched_at}`，可直接作为来源对象绑定项目授权范围。

`GET .../{fetch_id}` 返回同一结构。截图/下载文件接口返回字节并带 `nosniff`。导入返回 `{fetch_id, download_id, import_status:"imported", paper_id}`。

### 3.3 配置

| 变量 | 默认 | 含义 |
| --- | --- | --- |
| `BROWSER_USER_PER_MINUTE` | 10 | 每用户每分钟读取次数（含失败） |
| `BROWSER_TIMEOUT_SECONDS` | 15 | 默认导航超时，最大 30 |
| `BROWSER_MAX_REDIRECTS` | 5 | 默认重定向上限 |
| `BROWSER_MAX_TEXT_CHARS` | 20000 | 正文截断上限 |
| `BROWSER_SCREENSHOT_MAX_BYTES` | 2 MiB | 截图保存上限 |
| `BROWSER_DOWNLOAD_MAX_BYTES` | 10 MiB | 单个暂存下载上限 |
| `BROWSER_ALLOWED_DOMAINS` | 空 | 逗号分隔的允许域名；空表示任意公网主机 |

### 3.4 工具注册

`researchos/tools.py` 登记统一工具契约。`browser.read`：

- `input_schema`：`url`（必填）、可选 `timeout_seconds`、`max_redirects`；`project_id`、调用者和角色来自执行上下文，不由模型填写
- `output_schema`：状态、`fetch_id`、最终 URL、标题、正文、抓取时间、来源对象、`content_available`、错误码
- `capabilities`：`project.member`、`external.network`
- `timeout_seconds`：30；`side_effect_level`：`external_read`
- `budget`：每分钟调用数、正文/重定向/下载/截图上限

`browser_worker.read_tool(db, user, project_id, arguments)` 是 Agent 入口；它再次执行项目角色、项目状态和 URL 策略校验，失败返回结构化“无内容”，不返回伪造页面。

### 3.5 假后端

`api.browser.get_browser_backend` 是唯一切换点。测试用 `FakeBrowser` 覆盖依赖，记录 `url/timeout/max_redirects/credentials` 并返回预置 `FetchedPage` 或抛 `BrowserTimeout`、`BrowserBlocked`、`BrowserParseError`。测试不启动 Playwright、不访问网络。真实实现 `PlaywrightBackend` 懒加载依赖，部署未安装时给 503。

## 4. 验收标准（B1–B12 与浏览器用例）

| 编号 | Given/When/Then |
| --- | --- |
| B1 | 已登录成员读取公开 URL：返回 201；`final_url` 去掉片段；标题/正文截断；`fetched_at` 为 UTC；来源对象字段完整；截图按项目权限可取；响应 `private, no-store` |
| B2 | `ftp/file` 协议、私网/环回/链路本地/元数据字面量与主机、内嵌账号密码均被拒；假后端没有收到调用；不落 fetch 记录 |
| B3 | 配置允许域名后，域外主机 403；允许域名及其子域通过 |
| B4 | 后端超时返回 504 `browser_timeout`；失败记录无正文/最终 URL/截图；`content_available=false`、`research_absence=false`；无证据、无产物 |
| B5 | 最终 URL 被重新校验；重定向到内网时不保存正文；`max_redirects` 传给后端 |
| B6 | viewer 不能发起（403），非成员 404；归档项目不能发起（409）但仍可只读查看 |
| B7 | 凭证按用户+项目读取；同一项目另一成员拿不到；另一个项目拿不到；任何响应不含凭证值 |
| B8 | 解析失败返回 422，且不产生证据/Paper/产物 |
| B9 | 下载以 `staged` 返回，未创建 Paper；显式导入后走既有 PDF 管线、创建 Paper、`imported` 并回填 `paper_id`；重复导入 409；仍无自动证据 |
| B10 | 非 PDF 下载导入返回 415 并标记 `rejected` |
| B11 | 每用户每分钟额度生效（429）；超长 URL 由请求校验拒绝（422） |
| B12 | `browser.read` 工具契约含 budget、timeout、side-effect 与 `project.member` capability |

浏览器用例（`web/e2e/browser-worker.spec.ts`）：项目页出现「网页资料」面板；空 URL 禁用；用路由夹具返回成功卡片（标题、最终 URL、UTC 时间、正文摘要、截图、下载导入状态）；读取中与失败（504）状态可见；viewer 界面不提供读取按钮。夹具仅替代浏览器后端响应，登录、项目和权限仍走真实 API。

## 5. 技术决策与风险

| 风险/决策 | 处理 |
| --- | --- |
| Playwright 未在所有环境部署 | 懒加载依赖；缺失时 503 `browser_unavailable`，不伪装成功；测试全部使用假后端 |
| JS 重站点渲染不完整 | 只等待 `domcontentloaded` 并取可见 `innerText`；不承诺等价于人工浏览；正文为空时如实返回失败或无正文 |
| 验证码、登录墙 | 不绕过；页面可能只返回登录提示；凭证能力是本地抽象，未做交互式登录 |
| 无 OCR | 扫描件/图片正文无法提取；明确失败，不猜测内容 |
| 截图与下载的存储成本 | 截图 2 MiB、下载 10 MiB、每次最多 5 个；键按项目隔离；随项目删除由存储清理覆盖；未做自动保留期 |
| DNS rebinding / 重定向竞态 | 初始解析 + 导航级解析 + 最终 URL 校验；残余风险记录在此，不宣称完整防护 |
| Cookie 文件未加密 | 本地专用、`0600`、不进数据库和日志；部署需限制卷权限；生产应换 KMS 加密存储 |
| 归档项目仍可 GET | 读取记录是只读历史；发起读取会写新记录，因此归档时拒绝 |
| 浏览器结果不是证据 | 结果只提供来源与暂存下载；导入、解析、Agent 逐字核对是后续独立步骤 |
| 开发库迁移链 | 本分支静态检查不运行 alembic；集成分支须提供 `0057` 前驱 |

## 6. 实施计划与完成定义

1. 规格、策略与假后端边界（本文件）
2. 迁移 0058、模型与 schema（追加）
3. `browser_worker` 服务、Playwright 实现、凭证存储、工具注册
4. API 路由、导入复用既有 PDF 管线、`main.py` 注册
5. 项目页面板与类型/错误文案
6. 后端假后端用例与 Playwright UI 用例
7. 静态检查（compileall、pyflakes、check_requirements、tsc、`git diff --check`）与交接

完成定义：B1–B12 有可执行用例；UI 成功/失败/空/权限状态齐全；静态检查通过；未在本地运行 pytest、Playwright、应用或数据库时明确标注远端验收待补。

## 7. 验收证据

2026-12-03 本分支：

- `specs/browser-worker.md` 与需求映射已更新；后端逻辑使用注入的假后端，未启动 Playwright，未访问网络。
- 待执行：隔离 PostgreSQL 上 `pytest tests/test_browser_worker.py`；Chromium 上 `web/e2e/browser-worker.spec.ts`；真实 Playwright 部署下的 JS 重站点、超时、重定向、截图和下载导入验收。
- 本机只做静态检查（compileall、pyflakes、check_requirements、tsc、`git diff --check`）；没有运行应用、数据库或浏览器。远端验收待补。
