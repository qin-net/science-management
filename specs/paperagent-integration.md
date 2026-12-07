# PaperAgent 外部自主研究服务接入（WRITE-05）

- 状态：进行中
- 需求映射：`WRITE-05`（基于项目资料的 AI 协同写作）。
- 外部服务：PaperAgent，固定提交 `275ef880dcd9da68d0e10afca629cadbed3219c8`。
- 复用来源：项目、研究问题、任务、权限与归档规则；实验附件/交付归档的 SHA-256 与私有存储模式；Agent 评测的显式状态与“不伪造”原则。
- 许可说明：上游 `songhahaha66/PaperAgent` **没有 LICENSE 文件**，不能假定可复制、修改或分发。项目所有者已明确授权将其作为**外部固定服务**下载与使用。本仓库**不复制、不 vendor 上游源码**；下载脚本把源码放到可配置的 `PAPERAGENT_SRC_DIR`（默认 `data/paperagent-src/`，已被 git 忽略）。

## 1. 问题、目标、范围

**问题**：ResearchOS 需要真正的自主研究能力（建模、实验、写论文），但不能把未授权源码并入仓库，也不能用模板文本或占位结果伪装“已完成”。上游通过 HTTP/WebSocket 暴露工作、附件、任务状态与工作区文件；需要把这些真实状态接入项目页，同时保留来源与不可覆盖的导入规则。

**目标**：

- 新增 `researchos/paperagent.py`：用 `httpx` 访问认证、模板、工作（模板/输出模式）、研究入口配置、实验策略、附件、任务状态、研究状态、暂停、文件下载/导出与生成论文；用 WebSocket 提交真实研究问题。所有凭据只从环境读取，不写日志、不出现在错误中。
- 新 API `/api/v1/projects/{project_id}/paperagent`：启动运行（含模板/输出模式/入口配置）、查看状态、列出模板与实验结果、列出结果、导入真实结果、暂停。
- 运行去绑定项目；可选绑定本项目的研究问题与任务；可随运行上传数据附件（文件名、SHA-256、大小入库）。
- 导入只接受上游实际返回的文件字节；保存外部工作 id、上游提交、时间戳、文件名、路径、大小与 SHA-256。重复导入不覆盖。
- 未配置或不可达时返回显式状态（`paperagent_not_configured` / `paperagent_unreachable`），不创建假输出；上游调用失败时持久化真实错误码并在响应中返回。
- viewer 只读、member 及以上写入、非成员 404、归档项目只读；所有响应 `private, no-store`。
- 前端项目页面板“PaperAgent 自主研究”；后端未配置时隐藏。

**非目标**：

| 不做 | 原因 |
| --- | --- |
| 复制或 vendor 上游源码、镜像或执行镜像 | 无 LICENSE；只作为外部固定服务 |
| 在测试中下载/运行上游 | 测试使用真实 socket 的本地 fake 服务 |
| 伪造论文文本、结果文件或任务状态 | 只展示和导入上游真实响应 |
| 自动覆盖已有稿件/结果 | 导入是追加；同 `(run_id, path)` 不覆盖 |
| 把上游任务放到 ResearchOS Worker 中长时间执行 | 外部服务拥有执行；ResearchOS 只提交与轮询 |
| 在 1130M 验收窗口内启动完整服务 | 见部署要求 |

## 2. 用户场景与行为

1. 成员打开项目页。后端报告 `configured=false` 时面板不渲染；配置后显示“PaperAgent 自主研究”。
2. 成员填写研究问题，可选从 `GET /templates` 选择 PaperAgent 模板与输出模式（`markdown` / `word` / `latex`），可选选择本地数据文件；前端把文件读为 base64，随启动请求提交。模板列表按上游 `id` 去重合并本账号模板与公开模板。
3. 后端校验项目权限、研究问题/任务归属、模板/输出模式、入口配置、附件数量/大小/文件名、base64 与 SHA-256；先持久化 `starting` 运行，再调用外部服务。
4. 外部服务登录（或使用配置的 bearer token）→ 创建 work（带 `template_id`/`output_mode`）→ 若提供 `setup` 则 `PUT research-setup` → 上传附件 → 通过 WebSocket 发送 `problem` → 有界轮询 `task-status`。入口配置必须在上游首个研究轮次/检查点之前应用；任何一步失败都会把运行标记为 `failed`/`unavailable` 并保存真实错误码。
5. 前端每 2 秒轮询运行列表（仅活动状态）；对活动运行每 10 秒调用 `GET /runs/{id}` 刷新上游任务状态、研究快照与最新助手回复，更新 `last_seen_at`。列表接口本身不联系上游。
6. 成员查看结果：`GET /runs/{id}/outputs` 返回上游工作区文件（真实列表）与已导入记录；`GET /runs/{id}` 同时返回上游聊天历史中最后一条非空助手消息（`reply`，≤20000 字符，不落库），用于解释“仍在研究/等待数据”等真实状态；不可达时只返回已导入记录和错误码。
7. 成员点击“导入全部结果”：服务端按文件路径下载字节、计算 SHA-256、写入 `paperagent_outputs`；可选把 `GET .../paper` 返回的、确实含正文的生成论文保存为 `paper/document.json`。0 字节占位文件（例如尚未写入的 `paper.md`）不导入；空工作区、仅有占位文件或空文档返回 `409 paperagent_no_outputs`（含 `empty_files` 计数），不生成任何内容。
8. 成员可暂停；只有上游明确返回 `paused/cancelled` 才把状态改为 `paused`，否则返回 `409 paperagent_pause_ineffective`。
9. viewer 可读取状态、结果和下载；归档项目读取 200，启动/暂停/导入 409。

## 3. 外部服务契约（固定提交）

所有 HTTP 请求使用 `Authorization: Bearer <token>`（登录除外）。客户端不记录请求或响应头中的凭据。

| 方法与路径 | 用途 |
| --- | --- |
| `POST /auth/login` `{email,password}` → `{access_token,token_type}` | 获取 bearer token |
| `POST /auth/register` `{email,password,username}` | 可选自动注册（`PAPERAGENT_AUTO_REGISTER=true`） |
| `GET /health` | 可选健康探测 |
| `POST /api/works` `{title,description,template_id?,output_mode}` → `{work_id,...}` | 创建外部工作；`output_mode` 只接受 `markdown/word/latex`，模板不存在 404、无权限 403、格式不匹配 400 |
| `PUT /api/workspace/{work_id}/research-setup` `ResearchSetupRequest` → `{configured,literature}` | 在首个研究轮次前设置预算、文献模式、来源 URL、技能等；运行中或已有检查点 409，非法 URL/技能 422 |
| `GET /templates`、`GET /templates/public` | 本账号模板 / 公开模板（`PaperTemplateResponse[]`） |
| `GET /api/workspace/{work_id}/experiments` → `{policy,files,comparisons}` | 实验策略与比较历史；上游最多返回 30 条比较记录 |
| `POST /api/works/{work_id}/attachment`（multipart `file`） | 上传附件；同名 409 |
| `GET /api/works/{work_id}/attachments` | 附件清单 |
| `GET /api/chat/work/{work_id}/task-status` | `{has_task,status,task_id,error,...}` |
| `GET /api/chat/work/{work_id}/research` | 研究快照 |
| `POST /api/chat/work/{work_id}/pause` | 暂停；只读任务可能不真正取消 |
| `GET /api/workspace/{work_id}/files` | 工作区文件分类清单 |
| `GET /api/workspace/{work_id}/download/{path}` | 下载真实文件字节 |
| `GET /api/workspace/{work_id}/paper` → JSON 文档 | 生成的论文结构化文档 |
| `GET /api/workspace/{work_id}/export` → ZIP | 工作区导出 |
| `WS /api/chat/ws/{work_id}` | **实际的任务提交入口** |

**重要**：上游没有“POST 消息”接口。`POST /api/chat/work/{work_id}/items` 只解析回复中的证据引用（`reply_id` + `item_ids`），不能提交研究问题。真正的提交协议是：

1. 建立 `/api/chat/ws/{work_id}`；
2. 发送 `{"token": "<bearer>"}`，收到 `auth_success`；
3. 发送 `{"problem": "...", "action": "auto"}`；
4. 客户端在有界时间内读取一帧：`type=error` 表示被拒绝；其他事件或读取超时表示命令已被服务端接收；
5. 再通过 HTTP 有界轮询 `task-status`，确认任务已出现。

客户端在 `researchos/paperagent.py` 中把该协议封装为 `send_problem` + `poll_started`，轮询次数与间隔由配置限定。

## 4. 配置

只从环境/`.env` 读取；错误和日志不含 secret。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `PAPERAGENT_BASE_URL` | 空 | 外部服务根地址；空则显式不可用 |
| `PAPERAGENT_TOKEN` | 空 | 直接 bearer token；与 email/password 二选一 |
| `PAPERAGENT_EMAIL` / `PAPERAGENT_PASSWORD` | 空 | 登录用凭据 |
| `PAPERAGENT_USERNAME` | `ResearchOS` | 自动注册用户名 |
| `PAPERAGENT_AUTO_REGISTER` | `false` | 登录 401 时是否尝试注册 |
| `PAPERAGENT_TIMEOUT_SECONDS` | `30` | HTTP/WS 连接超时 |
| `PAPERAGENT_MESSAGE_TIMEOUT_SECONDS` | `5` | 提交后读取第一帧的等待时间 |
| `PAPERAGENT_POLL_INTERVAL_SECONDS` | `1` | 任务确认轮询间隔 |
| `PAPERAGENT_POLL_MAX_ATTEMPTS` | `5` | 任务确认轮询上限 |
| `PAPERAGENT_ATTACHMENT_MAX_BYTES` | 10 MiB | 单附件上限 |
| `PAPERAGENT_ATTACHMENTS_MAX_TOTAL_BYTES` | 25 MiB | 启动请求附件总上限 |
| `PAPERAGENT_ATTACHMENTS_MAX_FILES` | 10 | 启动请求附件数量上限 |
| `PAPERAGENT_OUTPUT_MAX_BYTES` | 20 MiB | 单结果下载上限 |
| `PAPERAGENT_OUTPUT_MAX_FILES` | 50 | 单次导入文件上限 |
| `PAPERAGENT_IMPORT_MAX_TOTAL_BYTES` | 100 MiB | 单次导入总上限 |

`configured()` 要求 base URL 存在且 token 或 email/password 至少一组存在。未配置时 `status` 返回 `configured=false, enabled=false`，启动返回 503，且不创建运行记录。

## 5. 数据与迁移

### 5.1 迁移 `0063`（`down_revision = "0062"`）

OIDC Agent 拥有 `0062`；**合并顺序必须先 OIDC 后本切片**。本分支单独运行时 Alembic 找不到 `0062`；本地测试可临时创建一个未提交的 `0062` 占位迁移，提交前删除。最终仓库只包含 `0063`。

| 表 | 关键列 |
| --- | --- |
| `paperagent_runs` | `id`、`project_id`、`created_by`、`external_work_id`(≤128, null)、`title`(1–200)、`question`(1–20000)、`manuscript_question_id`、`task_id`、`status`、`upstream_commit`(40)、`attachments` JSONB、`last_seen_at`、`error_code`(≤64)、`error_message`(≤500)、`created_at`、`updated_at` |
| `paperagent_outputs` | `id`、`run_id`(CASCADE)、`project_id`、`imported_by`、`filename`(1–255)、`path`(1–500)、`kind in ('file','paper')`、`sha256`(64)、`size_bytes`、`source_modified_at`、`content`（deferred LargeBinary）、`created_at`；`(run_id,path)` 唯一 |

状态：`starting/created/running/paused/completed/failed/unavailable`。模型追加在 `backend/researchos/models.py` 末尾；请求/响应模型追加在 `schemas.py` 末尾。

### 5.2 来源与不覆盖

- 运行行保存外部 work id、固定上游提交、创建/最后观察时间和附件文件名/SHA-256/大小。
- 输出行保存从上游实际收到的字节及其 SHA-256、上游 `modified` 时间和导入时间。
- 同一 `(run_id, path)` 已存在时只计数 `skipped_existing`，不覆盖；不会静默改写稿件。
- 生成论文只在上游 `/paper` 文档确实含正文（`sections[*].text/content` 非空）时作为 `paper/document.json` 导入；否则不生成。

## 6. API（`/api/v1/projects/{project_id}/paperagent`）

| 方法与路径 | 权限 | 说明 |
| --- | --- | --- |
| `GET /status` | viewer | `configured/enabled/credentials/base_url/upstream_commit` |
| `GET /templates` | viewer | 合并本账号 + 公开模板并按 `id` 去重；未配置/不可达时 `upstream_available=false` |
| `POST /runs` | member | 启动；可带 `template_id`、`output_mode`、`setup` 与 base64 附件；`503 not_configured` / `503 unreachable` / `409` / `404` / `403` / `422` / `502` |
| `GET /runs?offset=&limit=` | viewer | 最近运行，不主动联系上游 |
| `GET /runs/{run_id}` | viewer | 读取并更新真实任务状态/研究快照；返回上游 `history` 的最后一条非空助手回复 `reply`（≤20000 字符）；不可达时 `reachable=false` |
| `GET /runs/{run_id}/outputs` | viewer | 上游文件列表 + 已导入记录；不可达时只返回已导入 |
| `GET /runs/{run_id}/experiments` | viewer | 上游实验策略、输入文件与比较历史；不可达/未启动时显式错误码 |
| `POST /runs/{run_id}/import` | member | 下载并追加真实结果；跳过 0 字节占位文件；`409 no_outputs` / `404 output_not_found` / `413` |
| `POST /runs/{run_id}/pause` | member | 只有上游明确暂停才成功 |
| `GET /runs/{run_id}/outputs/{output_id}/download` | viewer | 下载已导入字节，`private, no-store` |

错误码：`paperagent_not_configured`(503)、`paperagent_unreachable`(503)、`paperagent_auth_failed`(502)、`paperagent_http_error`(502)、`paperagent_attachment_exists`(409)、`paperagent_attachment_invalid`(422)、`paperagent_message_rejected`(422)、`paperagent_setup_rejected`(422)、`paperagent_work_rejected`(422)、`paperagent_template_not_found`(404)、`paperagent_template_forbidden`(403)、`paperagent_task_not_started`(502)、`paperagent_task_failed`(状态字段)、`paperagent_no_outputs`(409)、`paperagent_output_not_found`(404)、`paperagent_import_too_large`(413)、`paperagent_not_started`(409)、`paperagent_run_finished`(409)、`paperagent_pause_ineffective`(409)。复用 `not_found`、`forbidden`、`project_archived`、`validation_error`。

## 7. 权限与缓存

| 操作 | viewer | member/admin/owner | 非成员 | 归档项目 |
| --- | --- | --- | --- | --- |
| 状态、运行、结果、下载 | ✓ | ✓ | 404 | ✓ 只读 |
| 启动、导入、暂停 | 403 | ✓ | 404 | 409 `project_archived` |

所有成功响应和下载均 `Cache-Control: private, no-store`；时间戳为 UTC。

## 8. 部署要求与内存

- `deploy/paperagent/docker-compose.yml`：PostgreSQL + PaperAgent 后端。后端镜像由 `${PAPERAGENT_SRC_DIR}/backend/Dockerfile` 构建，固定 upstream 提交。
- **OpenSandbox 1.1.1 + `paperagent-research:workspace-v2` 执行镜像必需**。没有它们，研究计算与 Pandoc/XeLaTeX/BibTeX 导出无法运行；Compose 不启动沙箱服务。
- 默认限制：后端 2 vCPU / 2 GiB，PostgreSQL 1 vCPU / 512 MiB；每个沙箱默认 1 vCPU / 768 MiB。主机至少预留约 4 GiB 可用内存，实际多项目并发需显式提高限制并监控。
- **不能塞进 1130M 验收窗口**：上游后端使用 Python 3.14 + 数值/文档栈，执行镜像更大；OpenSandbox 与沙箱另有开销。必须在验收环境之外、使用独立资源限制启动，再让 ResearchOS 通过 `PAPERAGENT_BASE_URL` 访问。
- 只暴露 loopback 端口（默认 `127.0.0.1:8002`）。上游前端不需要启动，本切片只使用 API。
- `.env.example` 同时记录 Compose 插值、上游后端和 ResearchOS 侧配置；`scripts/fetch-paperagent.sh` 把无许可证源码克隆到 `PAPERAGENT_SRC_DIR`（默认 `data/paperagent-src/`，gitignored）。

## 9. 验收标准

后端 `backend/tests/test_paperagent.py`（真实 PostgreSQL、真实 httpx/WebSocket 到本地 fake）：

| 编号 | Given/When/Then | 用例 |
| --- | --- | --- |
| P1 | 未配置：status 明确 disabled；start 503；不创建运行 | `test_unconfigured_is_explicit_and_creates_no_run` |
| P2 | 不可达：start 503；持久化 `unavailable`；无外部 work、无假输出 | `test_unreachable_is_persisted_without_fake_outputs` |
| P3 | 启动真实上传附件、WebSocket 提交、有界轮询；完成后导入文件与生成论文、SHA-256/来源、重复导入不覆盖、下载 | `test_start_uploads_attachments_and_polls_to_completion` |
| P4 | 任务未出现时只轮询配置次数并持久化真实失败 | `test_polling_is_bounded_and_reports_the_real_failure` |
| P5 | 上游拒绝消息、bearer 认证失败均返回真实错误码 | `test_upstream_message_rejection_and_auth_failure_are_surfaced` |
| P6 | 空工作区/空论文不伪造；失败任务状态与错误原文可见 | `test_failed_task_and_empty_workspace_never_fabricate_a_paper` |
| P7 | 研究问题/任务必须属于本项目 | `test_references_must_belong_to_the_project` |
| P8 | 附件重复、非法 base64、路径文件名被拒绝 | `test_attachment_validation` |
| P9 | viewer/非成员/归档权限与 `private, no-store` | `test_permissions_archived_and_private_headers` |
| P10 | 暂停只在外部确实暂停时成功 | `test_pause_returns_the_upstream_state` |
| P11 | 模板合并/去重；不可达与未配置均显式；响应 `private, no-store` | `test_templates_are_merged_deduplicated_and_report_unavailability` |
| P12 | 启动透传模板/输出模式；入口配置在附件与 WS 之前应用；URL/技能/查询去重与单行校验 | `test_start_passes_template_mode_and_applies_setup_before_any_turn`、`test_template_run_input_validation_is_bounded` |
| P13 | 上游拒绝入口配置：422 持久化、未提交任何问题、无假输出 | `test_setup_rejection_is_explicit_and_leaves_no_message` |
| P14 | 上游创建工作错误保留 404/403/400 语义；实验结果真实转发；未启动显式 | `test_work_creation_errors_keep_their_real_status`、`test_experiments_expose_policy_and_comparisons`、`test_experiments_for_an_unstarted_run_are_explicit` |
| P15 | 运行详情返回上游最后一条非空助手回复；0 字节占位文件不按结果导入 | `test_start_uploads_attachments_and_polls_to_completion`、`test_empty_placeholders_are_not_imported_as_results` |

前端：`npx tsc --noEmit`；项目页面板在未配置时隐藏，活动运行每 10 秒调用 `GET /runs/{id}` 刷新状态与回复，导入/下载/暂停按钮受 `canWrite` 与归档状态约束。

## 10. 技术决策与风险

- **D-1 只作为外部服务**：无 LICENSE，因此不复制、不 vendor、不提交上游文件；脚本与 Compose 都指向可配置的外部 checkout。
- **D-2 WebSocket 提交**：固定提交没有 HTTP 提交接口；`/items` 仅解析证据。若未来上游新增 HTTP 提交，应新增版本化适配而不是把 `/items` 当作提交接口。
- **D-3 先持久化后调用**：启动在外部调用前写入 `starting`，失败后更新为 `failed/unavailable`；避免超时后没有任何证据。
- **D-4 有界轮询**：提交确认与前端状态刷新都不无限等待；超时是明确的失败，不推断成功。
- **D-5 不覆盖导入**：输出表唯一键保证重复导入幂等；不做基于文件名的隐式覆盖。
- **D-6 生成论文只在有正文时导入**：空文档不保存为“论文”，避免空壳产物。
- **D-7 迁移顺序**：`0063` 依赖 `0062`（OIDC）；本分支独立测试需要临时占位迁移，最终不提交。

**风险**：上游研究任务可能长时间运行，ResearchOS 只做短轮询；页面关闭不影响外部任务。上游重启会丢失进程内 task 状态，此时状态查询返回真实 `none/error`，不会伪造完成。OpenSandbox 不可用时上游任务失败，错误会原样持久化。

## 11. 实施计划与完成定义

1. 迁移 `0063`、末尾模型与 schema；配置项。
2. `researchos/paperagent.py`：认证、works、附件、WebSocket 提交、有界轮询、状态/研究/暂停/文件/论文/导出。
3. `api/paperagent.py` 路由与 `main.py` 注册；权限、归档、缓存头、错误映射。
4. `tests/fake_paperagent.py` 与 `tests/test_paperagent.py`。
5. 前端 types、错误文案、`PaperAgentPanel.tsx` 与项目页挂载。
6. `deploy/paperagent/*`、`scripts/fetch-paperagent.sh`、本规格与 README/需求映射。

**完成定义**：上述 P1–P10 通过；迁移漂移检查通过；TypeScript 通过；上游服务真实启动与端到端运行由部署方在独立资源环境中完成（本切片不在 1130M 验收窗口运行）。

## 12. 验收证据

- `cd backend && uv sync --group dev`（pyproject 把 dev 放在 dependency-group，`--extra dev` 不适用）。
- `RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short -p no:cacheprovider tests/test_paperagent.py` → `18 passed`（含新增 P15；本地）。
- `tests/test_foundation.py::test_models_and_migrations_do_not_drift` → `1 passed`（测试期间使用未提交的临时 `0062` 占位迁移；提交前已删除）。
- `cd web && npx tsc --noEmit` → exit 0。
- `uv run python -c "from researchos.main import app"` → 成功。
- 未下载、未运行上游 PaperAgent；测试只连接本地 fake。
- 线上真实运行详情核对（2026-12-07）：完成跑次 `8f7c47c6…` 的任务槽已被上游清空为 `none`，但 `GET /api/chat/work/{id}/history` 仍返回 419 字助手回复；运行中跑次 `dd934c87…` 返回 3525 字最新回复。两者经 `GET /runs/{id}` 的 `reply` 字段原样透出，未本地生成。
- 导入回归：上游只有 0 字节 `paper.md` 时 `POST /runs/{id}/import` 返回 `409 paperagent_no_outputs` 且 `details.empty_files=1`，不再把空占位当成结果。

## 13. 线上服务接入与调用测试（2026-12-07）

部署方提供了线上实例 `https://pa.songhahaha.com`、账号与模型网关 key。凭据只写入
gitignored 的 `.env` 与 `.acceptance/`，未进入任何提交。

**接口一致性**：`GET /openapi.json` 返回 79 条路径，包含本节第 3 节列出的认证、works、
chat、workspace、model-configs 路由，与固定提交 `275ef88` 的路由集合一致；安全方案只有
`HTTPBearer`，没有额外 API key 头。

**账号与模型**：

- 提供的账号当时不存在（`POST /auth/login` 401），`POST /auth/register` 注册成功，随后登录
  200；注册使用 `schemas.UserCreate` 的 `email/username/password`。
- `POST /model-configs/test` 对 `DeepSeek-V3.1-W8A8` 返回 `{"ok":true}`；保存 `brain` 后
  `POST /model-configs/apply-default` 复制到 `code/writing`，`readiness` 三项为 `true`。
- 但真实研究轮次失败：`task-status.error` 为“模型服务暂时不可用”。直接探测网关
  `POST http://aigw.dlut.edu.cn/v1/chat/completions` 发现：只要请求带 `tools` 且
  `tool_choice` 为 `auto` 或缺省，网关返回 **HTTP 500**
  `cannot import name 'normalize_tool_choice' from 'xgrammar'`；`tool_choice:"none"` 与纯
  聊天正常。PaperAgent 的 brain 必须工具调用，因此该模型在该网关上不可用于研究轮次。
  `Qwen3.5-122B-A10B`、`Qwen3.5-35B-A3B`、`MiniMax-M2.5-bf16`、
  `deepseek-coder-33b-instruct` 的工具调用均为 200。
- 三个角色已切到 `Qwen3.5-122B-A10B`，连接测试 200，`readiness` 仍为三项 `true`。

**客户端真实调用**（全部通过 `researchos.paperagent.PaperAgentClient`）：

- 创建工作：`POST /api/works` 返回 `architecture_version=2`，满足 WS 的历史项目限制。
- 上传附件：`POST /api/works/{id}/attachment` multipart 字段 `file`，返回真实
  `AttachmentUploadResponse`。
- 提交：`WS /api/chat/ws/{id}`，`{"token":...}` → `auth_success`，
  `{"problem","action":"auto","request_id":null}` → 任务出现；`poll_started` 有界确认。
- `GET /api/chat/work/{id}/task-status`、`/research`、`POST .../pause` 均返回真实结构。
- 完成轮次（工作 `f0597880…`）：状态 `running` → `completed`，助手回复 `OK`。
- 附件分析轮次（工作 `e4e54ab0…`，`data.csv`，A/B 各 3 个数值）：约 42 秒完成，
  `output_count=38`；`GET /api/workspace/{id}/files` 返回
  `outputs/code-history/research_solution.py`、`paper.md`、`attachment/data.csv`；
  `download` 返回真实字节；`paper` 返回含标题/章节的 JSON；`export` 返回 3579 字节 ZIP。
  生成的 `paper.md` 真实包含 A 组均值 2.0、B 组均值 4.0 与差异说明，不是空壳或模板。

结论：ResearchOS 侧客户端与线上 PaperAgent 的 13 个 HTTP 端点及 1 个 WebSocket 协议均可用；
使用工具调用的模型必须避开当前网关上有 `xgrammar` 缺陷的 `DeepSeek-V3.1-W8A8`，改用
`Qwen3.5-122B-A10B` 等可工具调用的模型。

**扩展接口第二轮（模板 / 输出模式 / 入口配置 / 实验）**：

- `GET /templates` 返回 0 条（该账号尚无自有模板），`GET /templates/public` 返回 1 条
  公开模板（`id=13`，`output_format=word`，`is_public=true`）。
- `POST /api/works` 传 `template_id=13, output_mode=word`：响应和随后的 `GET /api/works/{id}`
  都返回 `template_id=13, output_mode=word`，证明模板与输出模式真实透传。
- `PUT research-setup` 在提交问题前返回 `{configured:true,literature:{mode,policy,sources,
  operations,budget}}`。仅设置 `literature_mode=off/compact_paper/reuse_experience` 的最小配置
  后，WS 提交的普通轮次正常完成（工作 `6d2bf94d…`，6 个工作区文件）；`GET experiments`
  返回 `{policy:{enabled:false,spec:null,version:0},files:[],comparisons:[]}`，与上游实际
  状态一致。
- 若同时设置 `cost_limit_usd`（预算额度），上游要求模型连接已有“已确认的单次调用价格”；
  当前线上模型价格未知，任务立即失败且**未发起任何模型请求**，错误原文为
  “费用额度需要已确认的连接价格；当前价格未知，未发起请求”（工作 `bf447fbb…`）。这是
  上游预算策略的真实行为，ResearchOS 只透传并展示，不伪造成功。
- 上游的 409 保护是“任务运行中或已存在研究检查点”；纯聊天轮次完成后不会创建检查点，
  因此再次 `PUT research-setup` 仍可能被接受。测试 fake 以“任务运行中”模拟该保护，
  不在客户端伪称所有后续配置都会被拒绝。
