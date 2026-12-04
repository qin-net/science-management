# ResearchOS

面向研究生的科研工作台。当前实现了 P0 的前三个切片：账号与工作区、项目、PDF 文献导入、后台解析、带页码和坐标的文本块、PDF 阅读器与块定位，以及 arXiv / OpenAlex / Crossref 文献检索和按 DOI / arXiv ID 导入元数据。

需求见 `功能预想.md`，技术方案见 `ResearchOS开发文档.md`，开发约束见 `PROMPT.md`。规格、需求映射和决策记录在 [`specs/`](specs/README.md)。

## 当前状态

没有任何阶段标为"完成"。阶段 0 与 P0.1/P0.2 的验收证据见 `specs/000-foundation.md`、`specs/001-p0-workspace-paper-import.md` 第 7 节；P0.3 见 `specs/002-p0-literature-search.md` 第 7 节。

| 已实现并有检查 | 未实现或未验证 |
| --- | --- |
| 注册、登录、退出；Workspace 成员角色与科研授权：student/advisor/admin/owner/external，显式 view/edit/run/share/manage 能力，外部协作者 UTC 有效期（[TEAM-02/03 规格](specs/team-roles-shared-views.md)） | OIDC/Keycloak、账号恢复、邀请邮件 |
| 项目创建、编辑、归档。项目资料入口关联目标、背景、假设、文献、实验和组会，可直接查看稿件及下载归档成果。共享文献视图只引用工作区内已授权文献，搜索不越界。 | 项目级权限（同 Workspace 成员可见全部项目） |
| PDF 上传、校验、去重、版本、元数据和可选私有 S3（[存储配置](specs/041-p0-s3-paper-storage.md)） | 机构订阅全文下载 |
| 文献检索融合、DOI/arXiv 去重，按摘要、DOI 和来源被引次数筛选。支持本地 E5 和逐次启用的远端 BGE-M3 重排。[specs/040](specs/040-p0-literature-ranking.md) | 其他来源与多轮检索 |
| IEEE Xplore 元数据接口与 ACM Digital Library 视图（Crossref 10.1145）：显式选择、独立来源状态、去重保留来源；IEEE key 缺失时报告 `ieee_api_key_missing` 且不发请求。[specs/ieee-acm-sources](specs/ieee-acm-sources.md) | 机构订阅全文下载；不抓取 IEEE/ACM 页面 |
| 持久化解析任务：租约、重试、取消、重启恢复 | 章节、结构化表格、公式识别（Docling 未接入默认流程） |
| PDFium 文本块（页码、坐标、内容 hash）及可选私有全文索引 | OCR 文字与结构质量评估 |
| PDFium 图注及原文裁图，阅读器支持跳转原页（specs/018） | 表格裁图、Docling 图表、独立矢量路径定位 |
| PDF.js 阅读器、原生书签目录、点击块跳转并高亮、当前 PDF 版本问答 | 驾驶舱里的进度百分比、「读过」的记录、里程碑时间轴 |
| 参考文献与正文引文识别：按当前 PDF 版本列出条目、编号/作者-年份标记、匹配状态与页码链接，原文逐字保留；可选 GROBID，失败回退并标注；DOI 只标「未核验」 | 外部 DOI 核验、复杂版面/双栏与真实 GROBID 部署验收 |
| 项目、文献笔记与带原文的块级批注。可从解析文本或 PDF 画布选中同一行的字并保存精确高亮 | 富文本笔记、跨块选区、OCR 字符框 |
| 项目任务与看板（状态、负责人、期限、优先级、受阻原因、关联文献、按负责人过滤、跨列拖拽、分页、并发冲突提示） | 依赖、日历 |
| 首页总览：活跃项目、文献、未完成与逾期任务的计数，每个项目的任务状态与最近活动，「我的待办」，最近动态，已解析与有笔记的文献数，最近 14 天按天的活动计数，下一次组会的倒计时（项目页登记组会），页面上有统计口径 | 进度百分比与健康度、AI 日报与建议、阅读量与研究方向、里程碑时间轴、投稿倒计时、组会提醒与重复组会 |
| 引用导出：项目内下载 BibTeX、RIS，也可用本机 Pandoc 下载 APA 7、GB/T 7714—2025 或 2015 的纯文本参考文献。BibTeX 引用键可编辑，导出子集时保留原键 | 网页勾选部分文献、条目类型区分 |
| LaTeX 稿件：写作工作区按版本保存 UTF-8 源码，离线检查花括号、环境、引用键与未定义引用并给出行/列；无隔离编译器时明确报告 `compiler_unavailable`，不生成 PDF；引用键补全来自项目文献，公式与模板切换使用固定已测目录（[specs](specs/manuscript-latex.md)） | Monaco、真实沙箱编译、实时协作 |
| 带出处的文献问答（Anthropic Messages API）、阅读器选区问答及本次会话追问。引用可定位到 PDF 版本和原文区间。配置模型后，问题、当前范围原文和最近四轮对话会随请求发送。 | 跨会话历史、流式输出 |
| 单篇核心贡献总结（中文/英文）：分段、带出处，一键存成文献笔记（无出处的段落标「【无出处】」） | 缓存、多篇综述、分段总结长文 |
| 单篇研究动机分析（中文/英文）：作者陈述与模型解释分组显示，作者陈述必须有库里的原文，找不到的被舍弃；存成笔记时每行标明归属 | 缓存、多篇对比、核对陈述的意思是否真的来自所引原文 |
| 段落翻译（中文/英文）：阅读页一键翻译当前页的文本块，译文显示在原文下、标「机器翻译」；同一段文字按内容哈希只翻一次，重新解析后仍复用；只读成员能看不能发起 | 全文双语对照、跨行合并成句再翻、编辑单条译文 |
| 翻译术语表：项目页按目标语言维护「原文 → 译法」，翻译时只把命中的术语发给模型；改动术语后，含这个词的译文标「术语表已变」，点翻译才重译，不含的不受影响 | 自动抽取术语、导入导出、核对译文是否真的用了术语 |
| AI 任务草案：任务区按项目目标、背景、未完成任务（可选文献）生成最多 10 条草案，带理由、出处原文与前置任务/草案；修改后点接受才建任务。前置关系随已确认草案保存，看板与首页待办可查看等待条件 | 换说法的重复检测、自动重试 |
| 三源默认检索与可选 PubMed、DBLP、Semantic Scholar、IEEE Xplore、ACM Digital Library 视图（来源状态、去重合并、缓存、限速）；按 DOI / arXiv ID 导入无 PDF 文献 | 自动下载 PDF；OpenAlex key 与 Crossref polite pool 的在线路径 |
| 自然语言检索：一句话描述由模型解析成主题、领域、年份与中英文关键词，点关键词即带年份检索；原描述与解析结果存为项目检索记录，可回看、删除；有用户记忆时一并发给模型 | 按领域过滤来源、跨关键词合并结果、多轮检索（LIT-09） |
| 用户记忆：首页「我的研究记忆」按研究方向、偏好记录，只有本人可见；可手写、编辑、删除；可让模型按当前工作区进行中项目推断，推断的条目标「AI 推断」并列出依据项目，编辑或确认后变成「我说的」 | 问答、总结、翻译、任务草案使用记忆；从阅读行为推断；项目记忆（BRAIN-07） |
| 实验中心超参搜索：有界数值/枚举/分类空间、Optuna TPE 或 NSGA-II（未安装时确定性网格回退）、注入真实读数、多目标 Pareto、AutoML 候选、主动学习队列与按 trial 账本的预算预警（[specs/lab-automl-search](specs/lab-automl-search.md)） | 真实训练与评测、GPU/费用实测、自动执行实验（LAB-18） |
| 稿件批注与共同编辑：版本级批注锚定精确原文区间（服务端校验），支持回复、解决/重开、作者编辑；每份稿件一个 Yjs 房间，WebSocket 不可用时明确标“轮询回退（非实时）”，协作快照按版本保存并可恢复（specs/write-collab-comments）。本地静态检查通过，远端验收待补 | 多副本/水平扩展的即时广播、远端光标、Tiptap Pro 扩展、跨版本的批注迁移 |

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

项目页每个组会条目可展开「录音、转写、纪要与虚拟导师」。先由成员记录同意（谁、何时、哪场组会），同意可撤销；撤销后停止自己的录音会话并阻止新建。录音会话支持开始/停止、分片上传（2 MiB/段，200 段/会话，64 MiB/会话）、幂等键防重复上传，以及断线后按 `next_sequence` 续传。**服务器没有接入 ASR/TTS**：状态明确显示不可用，音频只保存在本项目数据库，不发送到外部。转写片段来自浏览器语音识别（回退）或人工录入，先使用匿名编号，成员可手动对应姓名并撤销。临时纪要可增量保存，最终修订不可变；关键问题和重点标记的时间点必须落在转写片段内。虚拟导师只依据本场转写回答，引用必须逐字回查，固定显示「虚拟导师，非真实导师」，服务器 TTS 不可用时使用浏览器语音合成（回退）。权限与限制见 [specs/meeting-recording](specs/meeting-recording.md)。

## 已知限制

- 笔记在工作区内不分私有；删除文献会连带删除其笔记，没有回收站（specs/003 7.3）。
- PDFium 新解析可在画布拖过同一行的字，再点「批注所选文字」。既有解析可手动重解析补充字符框。没有字级坐标时，从左栏选择文字并保留块或页级定位。[PDF 选区规格](specs/043-p0-pdf-annotation-geometry.md)
- 任务的「逾期」按服务器 UTC 日期算，东八区早上 8 点前仍是前一天；看板支持拖拽和状态菜单，每页 50 条，列计数覆盖整个项目（specs/004 第 8 节）。
- 首页总览只有计数，没有进度百分比（D-019）；「有笔记的文献」不等于读过，最近 14 天活动按 UTC 日期、含解析的系统事件（specs/009，D-022）；按工作区汇总，项目数以数百为限，没有分页也没有做性能测量（specs/005 7.3）。
- 组会（specs/010，D-023）：时间按带时区的绝对时刻存，页面按浏览器时区显示；首页倒计时只在加载时由服务端算一次，不会自动走；没有提醒通知；夏令时切换日没有专门测试。组会录音、转写与虚拟导师见 [specs/meeting-recording](specs/meeting-recording.md)：必须先记录同意，服务器 ASR/TTS 明确不可用（不接 FunASR/CosyVoice，音频不发送外部），分片有大小/数量上限；浏览器语音识别/合成只作明确标注的回退，转写片段不得冒充实测结果。
- 在项目页选择「参考文献样式」，再点「导出参考文献」。格式化文本需要 API 环境有 [Pandoc 3.14](https://github.com/jgm/pandoc/releases/tag/3.14)，可将 `PANDOC_BINARY` 设为其绝对路径。样式来自 [Citation Style Language](https://citationstyles.org/)，由服务器本地执行。BibTeX 与 RIS 不依赖 Pandoc。引用键和兼容性验收见 [specs/006](specs/006-p0-citation-export.md)。
- 在写作工作区打开已保存版本后可导出 DOCX、PDF 或 TEX。PDF 需要 API 环境提供 TeX Live XeLaTeX、xeCJK 与 Noto Serif CJK SC。可在 `MANUSCRIPT_XELATEX_BINARY` 指定可执行文件，或者留空关闭 PDF。DOCX 与 TEX 可独立下载。各格式和运行边界见[稿件导出规格](specs/manuscript-export-contract.md)。
- 合成 PDF 已通过真实 DeepSeek 网关验证项目问答和阅读器选区两轮问答。总结的真实模型记录见 specs/008 §7.4。长文召回的试验范围见 specs/044 §7。官方地址直连和真实网关错误仍待验证。服务端验证引用来源，引用是否支持结论需核对原文。每用户每分钟 5 次、每日 50 次与单次 12 万字符为暂定值（specs/007 §7.3、§9，D-021）。
- 段落翻译（specs/012，D-025）：pdfium 的块是行，跨行的句子会被拆开翻；单次只发出不超过 `MODEL_MAX_OUTPUT_TOKENS` 个字符的原文，长页要点几次；真实模型只经中转跑过 5 行和 7 行的小文件（specs/012 与 014 的 7.6），长页没有实测。
- 术语表（specs/014，D-027）：按不区分大小写的子串命中，`net` 会命中 `network`；跨行的术语命中不了；服务端不核对模型是否用了指定译法（实测一次全部用上）。
- AI 任务草案（specs/015、046）：草案依赖可在接受时保存，也可在确认前移除。重名检查使用标题完全一致。真实模型出现过返回 Markdown 的情况，生成失败时可重试。
- 自然语言检索（specs/016，D-029）：中文关键词在 arXiv 上实测没有结果，OpenAlex 与 Crossref 的中文结果相关性参差；「最近」会被解析成具体年份，检索前请看一眼；原描述保存在项目里，成员都能看到。
- 用户记忆（specs/017，D-030）：目前只有自然语言检索会用到；推断只读项目的名称、目标、背景，结果直接保存（标「AI 推断」），依据里的项目名是推断时的快照；真实模型只实测一次。
- 动机分析（specs/013，D-026）：服务端只核对出处编号，不核对语义，模型可能把自己的推断或论文的贡献写成作者陈述，请对照陈述下方的原文；真实模型两次实测中一次返回了空结果，界面会提示再生成一次。
- 同一 Workspace 的成员能看到其全部项目。
- 上传走原始请求体而非 multipart，一次请求只能传一个文件（D-011）。
- 默认 PDFium 不重建章节或表格结构。图表定位依赖可识别的图注和图形对象；无区域时只显示图注。扫描件和加密 PDF 会明确失败，不会生成空结果。
- 块定位的真实论文样例只有一篇，其余用例使用生成的 PDF。
- 上游接入、版本和许可证见 `third_party.lock.yaml`。Docling 的初始实验见 `specs/spikes/`，PaperQA2 适配见 specs/045。Presenton 只核对过版本与许可证，PaperAgent 仓库未发现许可证。
- 本机没有 Docker，因此依赖 Docker 的候选（如 Presenton）未验证。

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

1. 评估阶段 0 与 P0.1/P0.2 是否标完成（取消解析按钮的浏览器用例已补，剩余缺口见 specs/001 第 7 节）。
2. PROJ-04 在现有依赖关系上接入 React Flow 图视图和里程碑验收。
3. 图表提取（READ-04）：验证 Docling 路径及表格区域；评估问答、总结等其他模型功能是否使用用户记忆。
4. [P1.2](specs/020-p1-literature-analysis.md) 已有后台执行与进度页面，[Spec 037](specs/037-p1-literature-agent-two-tools.md) 已验收两工具最小切片；LangGraph 与真实模型质量验收另做。
5. [P1.3 文献矩阵](specs/021-p1-literature-matrix.md) 支持人工对照和 PDF 出处；[相关工作初稿](specs/matrix-related-work.md) 只用所选矩阵单元格生成带引用和反向原文链接的初稿，可显式追加到稿件。 [研究问题和假设](specs/022-p1-research-questions.md) 支持范围、证伪条件和状态。[版本化研究方案](specs/023-p1-research-plans.md) 已保留每版问题、假设、文献快照；P1.4 人工写作见 [specs/024](specs/024-p1-writing-workspace.md)。
6. 项目页「项目周报」加载并保存所选日期范围后，可从当前版或历史版点击「导出组会 PPTX」。文件在浏览器生成，幻灯片文字为原生文本，事件 ID 在备注里；本机 PowerPoint 中文样例已通过文字边界和可编辑性检查，其他环境及多主题未验收（[specs/026](specs/026-p1-meeting-pptx.md)）。
7. 同一周报版本可点击「下载成果包 ZIP」，包含 TXT、PPTX 和 `manifest.json`；使用 HTTPS 或 localhost。缺件会在页面及清单中提示（[specs/027](specs/027-p1-delivery-bundle.md)）。也可归档完整 ZIP，之后从周报同一版本重新下载（需数据库迁移到 `0024` 或更新）。
8. 项目页「文献雷达」可保存追踪范围、手动采样并比较同范围窗口，展示每源状态和缓存。部分失败不覆盖完整基线，移出不代表文献下架。需要迁移到 `0025`；自动订阅尚未接入。

9. 项目页可登记外部实验运行，记录 Git SHA、数据版本、环境、种子和结果（`0026`，[specs/032](specs/032-p2-experiment-runs.md)）。这不执行实验，也不证明可复现。

10. 实验登记还可关联项目内不可变的数据集与环境版本目录（`0027`，[specs/033](specs/033-p2-experiment-input-versions.md)）；旧手填记录保持兼容。未被实验运行引用的版本可删除并重新登记，已被引用的版本会被拒绝删除。

11. 实验详情可上传和下载原始结果附件（每份 1 MiB、每实验最多 10 份），显示 SHA-256。附件不执行、不预览，需要迁移 `0028`（[specs/034](specs/034-p2-experiment-artifacts.md)）。
12. 实验详情可下载 JSON 记录清单（[specs/035](specs/035-p2-experiment-manifest.md)），包括输入版本、参数、结果及附件哈希，不包含附件字节，也不代表已验证复现。
13. 实验登记支持可选结构化指标，详情和清单可读取；在运行列表同页内选择两条实验可进行指标对比（[specs/036](specs/036-p2-experiment-metrics.md)）。支持同单位横条图和展开对照实际输入；差值不是复现结论。
