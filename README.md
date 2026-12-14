# ResearchOS

面向研究生的科研工作台。当前覆盖账号与工作区、项目与任务、PDF 导入/解析/阅读与带出处问答、文献检索与排序、文献矩阵、研究问题与方案、写作与 LaTeX、周报与组会 PPTX、组会记录、实验登记与超参搜索，以及文献 Radar 与成果包；完整能力与逐项状态见 [`specs/REQUIREMENTS.md`](specs/REQUIREMENTS.md)。

需求见 `功能预想.md`，技术方案见 `ResearchOS开发文档.md`，开发约束见 `PROMPT.md`。规格、需求映射和决策记录在 [`specs/`](specs/README.md)。

## 当前状态

需求映射共 152 项：152 项「完成」、0 项「进行中」、0 项「阻塞」。远端 PostgreSQL 后端全量与 Chromium 全量回归均已完成（2026-12-10）：后端 2211 通过 / 22 跳过 / 0 失败（行覆盖 91.5%、分支 82.7%），Chromium 319 通过 / 0 跳过 / 0 失败；环境、日志、跳过原因与仍需真实外部服务的限制见[远端验收报告](specs/remote-acceptance-2026-12-09.md)与[测试缺口收尾计划](specs/test-gap-closure.md)。PaperAgent（WRITE-05）经所有者授权后改为固定提交的外部服务接入，不再阻塞。只有验收证据齐备才标「完成」；逐项证据、限制与后续项见 [`specs/REQUIREMENTS.md`](specs/REQUIREMENTS.md) 与各规格第 7 节。下表按能力切片摘要已实现与仍缺的部分。

第 19 轮集成的完整报告（组件、证据、未完成项、审查顺序）见 [`specs/round-nineteen-integration-report.md`](specs/round-nineteen-integration-report.md)。该轮把文档推荐但此前未接的开源能力落到了代码：OIDC/Keycloak（Authlib PKCE）、LangGraph、MLflow、LightRAG/Graphiti/RAGFlow、FunASR/WhisperX/CosyVoice、DVC、Temporal、Redis 协调、JupyterHub、Presenton 与 PaperAgent 外部服务适配；重型服务在未配置时一律显式返回 unavailable，不伪造结果。远端验收（212.64.14.155）已完成后端三轮：206 + 303 + 83 个测试通过，0058→0066 降级/升级与迁移漂移检查通过。2026-12-10 在另一台 2 vCPU / 3.7 GiB 验收机上启用 S3、私有 E5、Pandoc 与真实论文样本后重跑：Chromium 319 通过 / 0 跳过 / 0 失败（35.3 分钟），后端 2211 通过 / 22 跳过 / 0 失败（行覆盖 91.5%、分支 82.7%），详见[远端验收报告](specs/remote-acceptance-2026-12-09.md)。

| 已实现并有检查 | 未实现或未验证 |
| --- | --- |
| 注册、登录、退出；OIDC/Keycloak 单点登录（Authlib 授权码 + PKCE、JWKS 与 nonce/state 校验，本地密码登录保留）；Workspace 成员角色与科研授权：student/advisor/admin/owner/external，显式 view/edit/run/share/manage 能力，外部协作者 UTC 有效期；HMAC 单次密码重置与环境配置的全局管理员停用/启用（[TEAM-02/03 规格](specs/team-roles-shared-views.md)、[OIDC 规格](specs/keycloak-oidc.md)、[账号恢复规格](specs/password-reset-admin-disable.md)） | 邀请邮件、数据库级全局管理员角色 |
| 项目创建、编辑、归档。项目资料入口关联目标、背景、假设、文献、实验和组会，可直接查看稿件及下载归档成果。共享文献视图只引用工作区内已授权文献，搜索不越界。 | 项目级权限（同 Workspace 成员可见全部项目） |
| PDF 上传、校验、去重、版本、元数据和可选私有 S3（[存储配置](specs/041-p0-s3-paper-storage.md)） | 机构订阅全文下载 |
| 文献检索融合、DOI/arXiv 去重，按摘要、DOI 和来源被引次数筛选。支持本地 E5 和逐次启用的远端 BGE-M3 重排；新增 GitHub 代码、Zenodo 数据集与 OpenAlex 会议论文来源及来源可用性报告。[specs/040](specs/040-p0-literature-ranking.md)、[EXTRA-03 规格](specs/extra-03-sources.md) | 真实联机验收（外部来源需联网） |
| IEEE Xplore 元数据接口与 ACM Digital Library 视图（Crossref 10.1145）：显式选择、独立来源状态、去重保留来源；IEEE key 缺失时报告 `ieee_api_key_missing` 且不发请求。[specs/ieee-acm-sources](specs/ieee-acm-sources.md) | 机构订阅全文下载；不抓取 IEEE/ACM 页面 |
| 持久化解析任务：租约、重试、取消、重启恢复 | 真实复杂版面/扫描件验收；Docling 章节/表格适配器需配置 `DOCLING_PYTHON`，默认流程仍是 PDFium |
| PDFium 文本块（页码、坐标、内容 hash）及可选私有全文索引；可选 tesseract OCR 词框（缺少二进制时明确 503） | OCR 结构质量评估、CJK/多语言 TESSDATA 验收 |
| PDFium 图注及原文裁图，阅读器支持跳转原页（specs/018） | Docling 图表/表格单元格、独立矢量路径定位 |
| PDF.js 阅读器、原生书签目录、点击块跳转并高亮、当前 PDF 版本问答 | 跨工作区阅读统计；驾驶舱指标与里程碑时间轴的远端验收 |
| 参考文献与正文引文识别：按当前 PDF 版本列出条目、编号/作者-年份标记、匹配状态与页码链接，原文逐字保留；可选 GROBID，失败回退并标注；DOI 可对照 Crossref 核验（verified/mismatch/not_found/unavailable，失败不编造） | 复杂版面/双栏与真实 GROBID 部署验收 |
| 项目、文献笔记与带原文的块级批注；所见即所得 Markdown 编辑（实时渲染、格式工具栏、源码回退）；可从解析文本或 PDF 画布选中同一行的字并保存精确高亮 | 跨块选区验收、OCR 语言质量 |
| 项目任务与看板（状态、负责人、期限、优先级、受阻原因、关联文献、按负责人过滤、跨列拖拽、分页、并发冲突提示） | 项目级权限、跨项目视图 |
| 首页总览：活跃项目、文献、未完成与逾期任务的计数，每个项目的任务状态与最近活动、方向覆盖，「我的待办」，最近动态，已解析与有笔记的文献数，最近 14 天按天的活动计数，下一次组会的倒计时，Research Pulse 风险/机会；页面上有统计口径 | 健康度评分、任务与里程碑合并进度、远端验收证据 |
| 引用导出：项目内下载 BibTeX、RIS，也可用本机 Pandoc 下载 APA 7、GB/T 7714—2025 或 2015 的纯文本参考文献。BibTeX 引用键可编辑；网页可勾选文献子集导出，全选时保持整项目导出；条目类型按存储 venue 推断（期刊/会议/专著，未知保持 `@misc`） | EndNote 桌面导入与 LaTeX 编译实测 |
| LaTeX 稿件：写作工作区按版本保存 UTF-8 源码，离线检查花括号、环境、引用键与未定义引用并给出行/列；无隔离编译器时明确报告 `compiler_unavailable`，不生成 PDF；引用键补全来自项目文献，公式与模板切换使用固定已测目录（[specs](specs/manuscript-latex.md)） | 真实沙箱编译 |
| 带出处的文献问答（Anthropic Messages 协议；验收经配置的 DeepSeek 网关）、阅读器选区问答及本次会话追问。引用可定位到 PDF 版本和原文区间。配置模型后，问题、当前范围原文和最近四轮对话会随请求发送。 | 跨会话历史、流式输出 |
| 单篇核心贡献总结（中文/英文）：分段、带出处，一键存成文献笔记（无出处的段落标「【无出处】」）；按内容哈希缓存，项目内可一次对 1–4 篇逐篇生成并复用单篇缓存 | 真实超长 PDF 的端到端验收 |
| 单篇研究动机分析（中文/英文）：作者陈述与模型解释分组显示，作者陈述必须有库里的原文，找不到的被舍弃；存成笔记时每行标明归属；按内容哈希缓存，项目内可一次对 1–4 篇批量生成并逐篇隔离失败 | 核对陈述的意思是否真的来自所引原文（跨语言/改写） |
| 段落翻译（中文/英文）：阅读页一键翻译当前页的文本块，译文显示在原文下、标「机器翻译」；同一段文字按内容哈希只翻一次，重新解析后仍复用；只读成员能看不能发起 | 跨行合并成句再翻、编辑单条译文 |
| 翻译术语表：项目页按目标语言维护「原文 → 译法」，翻译时只把命中的术语发给模型；改动术语后，含这个词的译文标「术语表已变」，点翻译才重译，不含的不受影响 | 自动抽取术语 |
| AI 任务草案：任务区按项目目标、背景、未完成任务（可选文献）生成最多 10 条草案，带理由、出处原文与前置任务/草案；修改后点接受才建任务。前置关系随已确认草案保存，看板与首页待办可查看等待条件 | 跨项目草案复用 |
| 三源默认检索与可选 PubMed、DBLP、Semantic Scholar、IEEE Xplore、ACM Digital Library 视图（来源状态、去重合并、缓存、限速）；按 DOI / arXiv ID 导入无 PDF 文献 | 自动下载 PDF；OpenAlex key 与 Crossref polite pool 的在线路径 |
| 自然语言检索：一句话描述由模型解析成主题、领域、年份与中英文关键词，点关键词即带年份检索；原描述与解析结果存为项目检索记录，可回看、删除；有用户记忆时一并发给模型 | 按领域过滤来源、跨关键词合并结果的远端验收 |
| 用户记忆：首页「我的研究记忆」按研究方向、偏好记录，只有本人可见；可手写、编辑、删除；可让模型按当前工作区进行中项目推断，推断的条目标「AI 推断」并列出依据项目，编辑或确认后变成「我说的」；问答、核心贡献总结与 Copilot 会带上限地注入本人记忆（标注「我说的/AI 推断」与记忆 ID），请求与论文原文始终优先 | 翻译、任务草案使用记忆；从阅读行为推断 |
| 实验中心超参搜索：有界数值/枚举/分类空间、Optuna TPE 或 NSGA-II（未安装时确定性网格回退）、注入真实读数、多目标 Pareto、AutoML 候选、主动学习队列与按 trial 账本的预算预警；实验运行可通过配置的 HTTP 桥执行并轮询日志/状态，环境快照与复跑/复现检查均保留来源（[specs/lab-automl-search](specs/lab-automl-search.md)） | 内置沙箱、GPU/费用实测 |
| 稿件批注与共同编辑：版本级批注锚定精确原文区间（服务端校验），支持回复、解决/重开、作者编辑；每份稿件一个 Yjs 房间，WebSocket 不可用时明确标“轮询回退（非实时）”，协作快照按版本保存并可恢复（specs/write-collab-comments）。本地静态检查通过，远端 Chromium 验收通过（2026-12-09） | 多副本/水平扩展的即时广播、远端光标、Tiptap Pro 扩展、跨版本的批注迁移 |

## 环境要求

- macOS 或 Linux
- 外置 PostgreSQL 需要 pgvector 扩展。开发使用的嵌入式 PostgreSQL 已包含扩展。
- [uv](https://docs.astral.sh/uv/getting-started/installation/)，Python 3.12 由 uv 管理
- Node.js 20.9 或更新（开发时用 24.21.0）
- 不需要 Docker 和本机 PostgreSQL。`DATABASE_URL` 留空时，脚本会启动内嵌 PostgreSQL，数据在 `data/pg`（见 D-001）

## 安装与启动

```bash
bash scripts/setup.sh   # 安装依赖，缺 .env 时从 .env.example 创建，执行数据库迁移
bash scripts/dev.sh     # 同时启动 API(8000)、Worker、Web(3000)
```

打开 http://localhost:3000，注册账号后会自动得到一个个人 Workspace。`Ctrl-C` 停止三个进程，内嵌数据库继续运行，用 `bash scripts/stop_db.sh` 停止。

检查配置和依赖：

```bash
bash scripts/doctor.sh   # 逐项检查数据库、迁移、存储、Worker 心跳，失败项给出修复方法
```

`doctor.sh` 要求 Worker 正在运行。单独运行时报 `worker (no worker heartbeat)` 是预期结果。

健康检查端点：`GET /health/live`（进程存活）、`GET /health/ready`（真实检查数据库、迁移、存储、Worker，任一失败返回 503）。

## 配置

复制 `.env.example` 为 `.env`（`setup.sh` 会做），所有变量都有说明。`.env` 已被 git 忽略，不要提交真实密码或密钥。

- `DATABASE_URL`：留空使用内嵌数据库。生产写法 `postgresql+psycopg://USER:PASSWORD@HOST:5432/researchos`。
- `ALLOWED_ORIGINS`：允许发起写请求的前端来源。部署到其他域名时必须改，否则前端写操作全部 403（D-012）。
- `COOKIE_SECURE`：HTTPS 后面设为 `true`。
- `MAX_UPLOAD_MB`、`STORAGE_DIR`：上传大小上限与文件目录，默认 `data/files`。
- `CONTACT_EMAIL`：写进 User-Agent 与 Crossref 的 `mailto`，让 Crossref 把请求放进 polite pool（未在线验证）。留空也能用。
- `OPENALEX_API_KEY`：留空时与同一出口 IP 的所有请求共用 OpenAlex 每日额度（D-009），界面会提示。key 只放在请求头里（带 key 的在线路径未验证）。
- `IEEE_API_KEY`：IEEE Xplore Metadata API 的 key。留空时选择 IEEE 会在来源状态中显示 `unavailable` / `ieee_api_key_missing`，不发送任何请求，也不返回假结果。该 API 要求 key 出现在查询参数里，因此应用关闭了 httpx 记录完整 URL 的日志。
- ACM Digital Library 不是独立 API：来源视图用 Crossref 元数据筛选 DOI 前缀 `10.1145/`，只保存元数据与外链，不抓取 ACM 页面。
- `SEARCH_USER_PER_MINUTE` 等检索相关项见 `.env.example`。arXiv 的请求间隔不能小于 3 秒。
- `DOCLING_PYTHON`：Docling 独立环境的 Python 绝对路径，留空即禁用。Docling 适配器代码存在，但本仓库没有它的安装脚本，也没有在默认流程中验证过。
- `API_ORIGIN`：Web 转发 `/api` 的目标，默认 `http://127.0.0.1:8000`。它在 `next build` 时编译进产物，要在构建环境里设置，不读 `.env`。

## 使用

1. 注册并登录。
2. 创建项目，填写目标和背景。
3. 在项目页上传 PDF。状态依次为排队、解析中、成功或失败；失败会显示真实错误码，并可重新解析。
4. 点击文献进入阅读器。点击文本块可跳到对应页并高亮。右侧「原文图表」展示当前版本的原文裁图和图注，可跳到原页；早期导入的 PDF 可点「重新解析」生成图表记录。
5. 解析失败的文献仍可阅读 PDF，块区不会出现占位内容。
6. 在项目页「检索文献」输入关键词。每个来源的状态（正常、超时、被限流、额度用完等）和原因都会列出，某个来源失败不影响其余来源的结果。结果按各来源名次融合排序，不是相关性评分。点「导入」把元数据放进项目，得到一篇「无 PDF」的文献，之后可在文献页上传 PDF。

角色：旧角色仍兼容。viewer 只读；member 可上传、编辑、运行、重解析、取消、删除；admin 可管理成员；owner 可管理 owner 并授予 owner。TEAM-02 新增科研角色与细粒度能力：student 默认 view/edit/run；advisor 可管理学生并可分享；admin/owner 有全部能力；external 默认只读且必须设置 UTC 有效期，到期后所有接口返回 403 `membership_expired`。工作区成员仍可见该工作区全部项目；共享文献视图只展示其引用的已授权文献。非成员访问任何资源返回 404，外部过期用户明确返回 403。

## 检查

```bash
bash scripts/check.sh                                 # 密钥扫描、需求映射、ruff、mypy、pytest、前端类型检查与构建
npm --prefix web exec -- playwright install chromium  # 首次运行浏览器验收前执行一次
backend/.venv/bin/python scripts/e2e.py               # 真实数据库、API、Worker 与 Web 构建上的 Playwright 验收
TEST_DOCLING_PYTHON=/path/to/docling/bin/python uv run --directory backend pytest tests/test_docling_adapter.py   # 可选：Docling 适配器，不设置则跳过
TEST_LIVE_SOURCES=1 uv run --directory backend pytest tests/test_literature_live.py -s   # 可选：访问三个真实文献来源，需要外网
```

`check.sh` 会跑完全部步骤再汇总失败项。`e2e.py` 使用独立端口（8100、3100、8101）和独立数据目录，不动开发数据；检索用例访问本地的假文献来源，不访问外网。

## 目录

```
backend/    FastAPI、SQLAlchemy、Alembic 迁移、Worker、解析器适配、测试
web/        Next.js 前端、PDF.js 阅读器、Playwright 用例
scripts/    安装、启动、迁移、检查脚本
specs/      规格、需求映射表、决策记录
samples/    本地测试用 PDF（不入库，见 .gitignore）
data/       本地数据库与上传文件（不入库）
.spike/     上游候选的原始验证文件（不入库），结论见 specs/spikes/
```

## 私有全文检索

默认使用项目内 PDF 原文。需要对超过上下文预算的文献提问时，在 ResearchOS 的 PostgreSQL 安装 pgvector 并应用迁移 0035。执行 `uv sync --directory backend --locked --extra semantic`，将 [固定 E5 权重](specs/040-p0-literature-ranking.md)的目录设为 `PRIVATE_EMBEDDING_MODEL_DIR`。API 与独立索引进程读取同一配置。在启动 API 的同一数据库环境运行 `uv run --directory backend --no-sync -m researchos.knowledge_worker`。已有解析会自动建索引。

本地编码用于私有索引与查询。长文问答会将有限的原文片段发送给配置的文本模型。项目只读查询、版本处理、超限和重试见 [Spec 044](specs/044-p0-private-paper-retrieval.md)。

## PaperQA2 文献问答

执行 `uv sync --directory backend --locked --extra paperqa`，启用 `PAPERQA_ENABLED=true`，并继续使用现有 Anthropic Messages 网关设置。需要同时启用私有全文检索时，安装时一并加上 `--extra semantic`。用 `uv run --directory backend --no-sync` 启动已安装的环境，避免默认同步移除可选依赖。PaperQA2 使用项目范围内的原文，在生成回答时调用同一个已配置网关。所选全文段落、阅读器选区及追问仍使用版本化证据。[Spec 045](specs/045-p0-paperqa-adapter.md)

## 组会录音、转写、纪要与虚拟导师

项目页每个组会条目可展开「录音、转写、纪要与虚拟导师」。先由成员记录同意（谁、何时、哪场组会），同意可撤销；撤销后停止自己的录音会话并阻止新建。录音会话支持开始/停止、分片上传（2 MiB/段，200 段/会话，64 MiB/会话）、幂等键防重复上传，以及断线后按 `next_sequence` 续传。服务器有可配置的真实 ASR/TTS 适配器：本地 WhisperX/faster-whisper、自建 FunASR HTTP 服务和自建 CosyVoice HTTP 服务；但默认 `MEDIA_ASR_BACKEND=disabled`、`MEDIA_TTS_BACKEND=disabled`，状态明确显示不可用，音频只保存在本项目数据库，不会离开本服务。只有运维显式配置后端地址/模型后，音频或待朗读文本才会发送到该地址；未配置时转写片段来自浏览器语音识别（回退）或人工录入，先使用匿名编号，成员可手动对应姓名并撤销。临时纪要可增量保存，最终修订不可变；关键问题和重点标记的时间点必须落在转写片段内。虚拟导师只依据本场转写回答，引用必须逐字回查，固定显示「虚拟导师，非真实导师」，服务器 TTS 不可用时使用浏览器语音合成（回退）。权限与限制见 [specs/meeting-recording](specs/meeting-recording.md)。

## 已知限制

- 笔记在工作区内不分私有；删除文献会连带删除其笔记，没有回收站（specs/003 7.3）。
- PDFium 新解析可在画布拖过同一行的字，再点「批注所选文字」。既有解析可手动重解析补充字符框。没有字级坐标时，从左栏选择文字并保留块或页级定位。[PDF 选区规格](specs/043-p0-pdf-annotation-geometry.md)
- 任务的「逾期」按服务器 UTC 日期算，东八区早上 8 点前仍是前一天；看板支持拖拽和状态菜单，每页 50 条，列计数覆盖整个项目（specs/004 第 8 节）。
- 首页任务进度百分比只按未取消任务计算，里程碑另按当前版本单独统计，二者没有合并的单一综合进度（specs/home-metrics-contract）；「有笔记的文献」不等于读过，最近 14 天活动按 UTC 日期、含解析的系统事件（specs/009，D-022）；按工作区汇总，项目数以数百为限，没有分页也没有做性能测量（specs/005 7.3）。
- 组会（specs/010，D-023）：时间按带时区的绝对时刻存，页面按浏览器时区显示；首页倒计时只在加载时由服务端算一次，不会自动走；提醒通知已实现（默认站内信，邮件渠道需配置 SMTP；specs/notifications.md），夏令时切换日没有专门测试。组会录音、转写与虚拟导师见 [specs/meeting-recording](specs/meeting-recording.md)：必须先记录同意；服务器提供可配置的 WhisperX/FunASR/CosyVoice 适配器，但默认 ASR/TTS 均关闭并明确返回不可用，未配置时音频不离开本服务，只有运维显式配置后端后才会发送到该地址；分片有大小/数量上限；浏览器语音识别/合成只作明确标注的回退，转写片段不得冒充实测结果。
- 在项目页选择「参考文献样式」，再点「导出参考文献」。格式化文本需要 API 环境有 [Pandoc 3.14](https://github.com/jgm/pandoc/releases/tag/3.14)，可将 `PANDOC_BINARY` 设为其绝对路径。样式来自 [Citation Style Language](https://citationstyles.org/)，由服务器本地执行。BibTeX 与 RIS 不依赖 Pandoc。引用键和兼容性验收见 [specs/006](specs/006-p0-citation-export.md)。
- 在写作工作区打开已保存版本后可导出 DOCX、PDF 或 TEX。PDF 需要 API 环境提供 TeX Live XeLaTeX、xeCJK 与 Noto Serif CJK SC。可在 `MANUSCRIPT_XELATEX_BINARY` 指定可执行文件，或者留空关闭 PDF。DOCX 与 TEX 可独立下载。各格式和运行边界见[稿件导出规格](specs/manuscript-export-contract.md)。
- 模型网关兼容性：原生 Anthropic 会执行 `output_config` 里的 JSON Schema；OpenAI 兼容中转可能接受但忽略该字段。`model.call` 因此同时把 Schema 原文附在系统提示末尾，并在解析前剥离模型自带的 ```json 围栏；两种网关下都保持同一套 Pydantic 校验，仍不合法时明确返回 `model_bad_output`，不伪造结果。若网关接受 `output_config` 但会产出 `null` 占位字段，可设 `MODEL_SEND_OUTPUT_CONFIG=false` 关闭该扩展。`scripts/model_sweep.py` 可对全部 31 个结构化入口做真实网关验收（对 manuscript/translation 使用其真实输入信封），`scripts/check_model_schemas.py` 校验 Schema 与解析器约束一致。每次调用默认只尝试一次以免重复计费；网关偶发返回不可解析正文时可用 `MODEL_MAX_ATTEMPTS=2` 开启一次有界重试，拒绝/4xx 请求错误不会重试。
- 合成 PDF 已通过真实 DeepSeek 网关验证项目问答和阅读器选区两轮问答。总结的真实模型记录见 specs/008 §7.4。长文召回的试验范围见 specs/044 §7。官方地址直连和真实网关错误仍待验证。服务端验证引用来源，引用是否支持结论需核对原文。每用户每分钟 5 次、每日 50 次与单次 12 万字符为暂定值（specs/007 §7.3、§9，D-021）。
- 段落翻译（specs/012，D-025）：pdfium 的块是行，跨行的句子会被拆开翻；单次只发出不超过 `MODEL_MAX_OUTPUT_TOKENS` 个字符的原文，长页要点几次；真实模型只经中转跑过 5 行和 7 行的小文件（specs/012 与 014 的 7.6），长页没有实测。
- 术语表（specs/014，D-027）：按不区分大小写的子串命中，`net` 会命中 `network`；跨行的术语命中不了；服务端不核对模型是否用了指定译法（实测一次全部用上）。
- AI 任务草案（specs/015、046）：草案依赖可在接受时保存，也可在确认前移除。重名检查使用标题完全一致。真实模型出现过返回 Markdown 的情况，生成失败时可重试。
- 自然语言检索（specs/016，D-029）：中文关键词在 arXiv 上实测没有结果，OpenAlex 与 Crossref 的中文结果相关性参差；「最近」会被解析成具体年份，检索前请看一眼；原描述保存在项目里，成员都能看到。
- 用户记忆（specs/017，D-030）：目前只有自然语言检索会用到；推断只读项目的名称、目标、背景，结果直接保存（标「AI 推断」），依据里的项目名是推断时的快照；真实模型只实测一次。
- 动机分析（specs/013，D-026）：服务端只核对出处编号，不核对语义，模型可能把自己的推断或论文的贡献写成作者陈述，请对照陈述下方的原文；真实模型两次实测中一次返回了空结果，界面会提示再生成一次。
- 同一 Workspace 的成员能看到其全部项目。
- 上传走原始请求体而非 multipart，一次请求只能传一个文件（D-011）。
- 默认 PDFium 用字号、字重和位置线索保守识别章节标题：分栏文本按水平间距切分，标题需要同列下方有正文确认，跨页重复的页眉页脚会被排除；字号平坦时回退到 PDF 原生目录（只给页级定位，不伪造层级或坐标）。表格、段落和单元格不重建，粗体但字号不变的标题仍识别不到。真实 15 页论文实测识别 26 个章节标题、9 个图表，旋转/裁切/扫描/加密/损坏样本行为明确。图表定位依赖可识别的图注和图形对象；表格没有图形对象时，以已定位的图注框作为确定性裁图区域，图注框也没有时只显示图注。扫描件和加密 PDF 会明确失败，不会生成空结果。
- 块定位的真实论文样例只有一篇，其余用例使用生成的 PDF。
- 上游接入、版本和许可证见 `third_party.lock.yaml`。Docling 的初始实验见 `specs/spikes/`，PaperQA2 适配见 specs/045。Presenton 已按 HTTP 客户端接入并提供 compose 配置。PaperAgent 上游仓库仍未提供 LICENSE，代码不复制、不分发；只有所有者口头授权时，才通过 `scripts/fetch-paperagent.sh` 拉取固定提交 `275ef88` 作为外部服务运行。
- 2026-12-06 在 3.6 GB 内存的远端验收机依次启动并验证了 Temporal、Graphiti + Neo4j、Jupyter Server 与 MLflow：真实服务上的客户端用例和冒烟结果见 [`specs/oss-deployment-smoke.md`](specs/oss-deployment-smoke.md)。Presenton、RAGFlow、PaperAgent 与完整 JupyterHub 因内存/磁盘限制未启动，仍只有假服务或静态配置证据；ASR/TTS 模型也未部署。

## 项目文献分析 Agent

用 `scripts/dev.sh` 启动（会应用迁移并启动独立分析 Worker）。上传并解析 PDF 后，在项目页「项目文献分析」提交问题，等待后台推进，然后查看出处或下载报告。单独部署时运行 `python -m researchos.analysis_worker`。

文献雷达也由这个 Worker 采集。项目成员可在已保存追踪范围上选择时区和每日时刻，确认关键词可以发送给所选公开来源后启用。项目页显示下次采样时间和最近结果，工作区首页显示已生成的定时快照。

默认只查项目内 PDF。勾选「允许公开文献检索」并填写可公开关键词，才允许 Agent 额外查询一次 Crossref（API 对应独立的 `public_keywords` 字段；需要迁移 `0029`）。Crossref 只接收该字段作为检索词，结果单列为阅读线索，不用来支持报告结论。请勿把未公开内容填入关键词。

分析历史每页 8 条，可翻页查看更早的后台运行；列表只显示时间和状态，不展示研究问题、公开关键词或 PDF 摘录。列表加载失败可重试，已经保存的运行不会丢失。

手动 API 模式仍可使用已登录会话访问 `/api/v1/projects/{project_id}/agent-executions`：

1. `POST /analysis`，例如 `{"question":"这几篇论文如何验证结果？","step_budget":2}`。只创建运行，不调用模型。
2. `POST /{execution_id}/advance`，传 `{"expected_step":0}`。如果返回 `analysis.phase=ready`，用返回的 `analysis.step` 推进下一轮。刷新或重启后先 `GET /{execution_id}` 再决定是否推进；不要自动重发结果未知的模型轮次。
3. `GET /{execution_id}` 查看阶段、证据和产物 ID；通过 `GET /{execution_id}/artifacts/{version_id}/file` 下载报告，也可 `POST /{execution_id}/cancel` 阻止继续或发布。

每次 `advance` 最多调用一次模型；默认两轮、最多三轮，共用文献问答额度。启用前确认配置的模型服务允许接收项目资料。API 客户端也可创建时设置 `automatic: true` 让 Worker 推进；引用检查验证来源编号和定位，不验证结论语义。

## 下一步

1. 远端 PostgreSQL 与 Chromium 全量验收已完成，152 项需求均为「完成」；剩余为需要真实外部服务/部署的联机验收，见[远端验收报告](specs/remote-acceptance-2026-12-09.md)。
2. 补齐任务图覆盖：编号 047 的多份规格尚未进图，HOME-07 也还没有后续节点（`python scripts/spec_graph.py --check`）。
3. 组会排期（AUDIT-05）：补远端对时区/DST、周期场次、改期撤销提醒和 ICS 导出的验收。
4. 重型开源服务的实际部署：Presenton/RAGFlow/完整 JupyterHub、WhisperX/FunASR/CosyVoice 模型与真实 PaperAgent 运行镜像仍未在远端启动；Temporal、Graphiti + Neo4j、Jupyter Server、MLflow 已完成一次性真实冒烟（见 `specs/oss-deployment-smoke.md`），但未常驻。
5. 生产部署验证：OIDC、项目级权限、私有 S3、GROBID 与 ASR 服务、可容纳前端构建的远端 CI 验收环境；Docling 默认化及 OCR/表格/公式质量评估仍待做。
