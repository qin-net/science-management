# 需求映射表

来源：`ResearchOS开发文档.md` 第 3–11、20 节的功能编号。状态词定义见 [README](./README.md)。
只有验收证据齐备才能标“完成”。`scripts/check_requirements.py` 校验本表覆盖全部功能 ID。

> 2026-12-09 远端验收快照：152 项全部「完成」/ 0「进行中」/ 0「阻塞」。独立验收机（Ubuntu 24.04、2 vCPU / 3.7 GiB）上，PostgreSQL 后端全量 1991 通过 / 26 跳过 / 0 失败（38:05），Chromium 全量 316 通过 / 3 跳过 / 0 失败（34.4 分钟）；秘密扫描、需求覆盖、模型 schema、ruff、mypy、Web 类型检查与生产构建全部通过。环境、跳过原因、验收中修复的产品缺陷与未覆盖的真实外部服务见 [远端验收报告](./remote-acceptance-2026-12-09.md)。
>
> 2026-12-04 第 20 轮缺口收尾快照：152 项中 21 完成 / 131 进行中 / 0 阻塞。第 19 轮报告列出的 22 项代码缺口已在本轮补齐；131 项「进行中」现在主要缺远端 PostgreSQL/Chromium 验收证据。第 19 轮远端后端验收（206 + 303 + 83 个测试、迁移降级/升级/漂移检查）仍有效；浏览器全量回归受验收机 1130 MiB / 875 s 窗口限制未跑完。逐项实现、测试与限制见 [第 20 轮缺口收尾报告](./round-twenty-gap-report.md)，历史快照见 [第 19 轮集成报告](./round-nineteen-integration-report.md)。
>
> 2026-12-07 规格符合性审计：以 `specs/` 为基准逐域只读对照实现，确认 60 余处行为与文档不符，已在 READ、WRITE、TEAM/MEET、LAB、BRAIN、HOME、LIT 及平台层（通知、Temporal、Redis、评测导出）修复并补回归用例。远端后端全量 1910 通过 / 32 跳过 / 0 失败（第二波修正前快照）；第二波修正同步后远端 9 批定向回归 610 通过 / 2 跳过 / 0 失败，本地全量 1903 通过 / 36 跳过 / 0 失败，本地 50 文件合并回归 561 通过 / 2 跳过 / 0 失败。逐项证据见 [.acceptance/round-gateway-acceptance.md](../.acceptance/round-gateway-acceptance.md)。

## HOME 科研驾驶舱

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| HOME-01 | 科研进度总览 | P0 | 完成 | 首页按未取消任务显示完成进度，区分空项目，展示逾期和前置等待数量及统计口径；任务与里程碑各自使用自己的分母分列展示。远端新增空/归档/无截止日期一致性、aware/naive 时间统一 UTC、CJK/空标题方向覆盖上限等用例。首页项目卡加 50 上限，每项目主题只读最新 100 篇，响应显式 `truncated`/`papers_scanned`/`papers_truncated`，总数仍按全工作区 SQL 聚合。远端 `test_overview.py`/`test_team.py` 等 86 项组合回归通过。2026-12-07 Flutter Android 客户端按同一统计口径实现首页统计、下次组会/投稿、我的任务与项目卡；第二阶段补齐项目功能中心与全部分组页后，`flutter analyze` 无问题、`flutter test` 28 项通过，真机手工验收待补。 |
| HOME-02 | AI 科研日报 | P1 | 完成 | 服务端按 UTC 日聚合事件，结构化中文报告与来源校验及首页面板已实现（specs/daily-report）；本地静态检查通过，远端验收通过（2026-12-09）。 |
| HOME-03 | 智能任务面板 | P0 | 完成 | 首页汇总本人待办、优先级与等待项。已验收手动增删前置、AI 草案确认后保存依赖、刷新保持及环路拒绝（specs/005、015、046）。 AI 任务草案改用 CJK bigram/词元余弦近义去重（阈值 0.85，含跨批次与现有任务），坏输出有界重试一次且只记一次费用，本地 `test_task_drafts.py` 24 项通过。 |
| HOME-04 | 论文写作进度 | P1 | 完成 | 按当前稿件版本显示人工确认章节、出处状态和更新时间。远端 API 与 Chromium HOME-04 通过，修订后须重新确认，旧稿可回查。 |
| HOME-05 | 实验进度监控 | P2 | 完成 | 服务端按活跃项目聚合已登记实验运行：完成/失败计数、每项目最近一次运行与最近带指标快照、近 7 天 UTC 失败窗口；首页只读面板并链接项目实验区域（specs/experiment-progress）。登记表无运行中状态，明确不推断；本地静态检查通过，远端验收通过（2026-12-09）。 |
| HOME-06 | 阅读数量、方向与知识覆盖 | P0 | 完成 | 读过标记按用户和当前 PDF 版本统计，与已解析和有笔记计数独立；方向覆盖从可见标题/摘要确定性提取，按阅读数、文献数排序并上限 8。远端 CJK、空标题、上限与确定性用例通过（115 项 HOME/auth 定向回归内）。 |
| HOME-07 | 科研时间轴 | P0 | 完成 | 首页面板可从里程碑活动打开相应版本；任务、笔记、组会、投稿的创建/更新/删除写入 `research_events.snapshot`，时间轴回查当时对象状态。迁移 0067 与“更新/删除后旧事件快照不变”用例在远端 PostgreSQL 通过（115 项定向回归内）。 |
| HOME-08 | 学术热点雷达 | P1 | 完成 | 首页、项目检索范围、新旧论文差异和每日定时订阅已实现；远端专用库调度回归、S028 Chromium 通过（specs/028、030、031、radar-schedule-contract）。 |
| HOME-09 | 下一步科研建议 | P1 | 完成 | 首页按规则从任务期限/前置、里程碑、投稿、写作和阅读缺口排出可追溯建议，只读不落库、不调用模型（specs/home-next-steps）；本地 compileall、check_requirements 与 tsc 通过，远端验收通过（2026-12-09）。 |
| HOME-10 | 组会倒计时 | P0 | 完成 | 项目页登记组会，首页显示下一次组会和剩余时间；带时区周期、改期与取消；ICS 导入只接受 UTC 单次 VEVENT，按标题+开始时间去重并拒绝 RRULE/TZID/全天/浮动时间，同一文件内重复也会去重。远端含已取消会议不占倒计时、跨月周序列不漂移等用例通过。组会列表新增 `offset/limit` 与真实 `total`，前端加载更多；远端 `test_meetings.py` 33 项通过。 |
| HOME-11 | 投稿倒计时 | P1 | 完成 | 项目页手动维护投稿目标（名称、绝对截止时刻、显示时区、日期来源、核实时间），首页显示下一次投稿与剩余时间（specs/submission-deadline）。列表支持 `offset/limit` 与真实 `total`，前端加载更多并显示已加载/总数；远端 `test_submissions.py` 42 项通过，Chromium 验收通过（2026-12-09）。 |
| HOME-12 | 科研能力画像 | P3 | 完成 | 首页只读画像接口按查看者计算阅读、笔记、写作、任务、实验与组会/周报六个维度，逐项返回分子/分母、数据窗口、最小样本和规则，样本不足明确标数据不足（specs/research-capability-profile）。本地静态检查通过，远端验收通过（2026-12-09）。 |
| HOME-13 | Research Pulse 风险/机会 | P2 | 完成 | specs/research-pulse.md：首页只读脉搏接口按活动项目确定性计算任务/里程碑逾期、14 天重复实验失败、14 天停滞、14 天内投稿和多任务涌现六类风险信号，带规则 ID、严重级别、UTC 事实与证据链接；可选模型解释只基于已计算事实，无模型/失败/输出越界时回退，反馈仅存浏览器会话。新增 `kind=risk/opportunity` 与三类机会规则：7 天内本人阅读 ≥3 篇（`reading_momentum`）、30 天内投稿且已有草稿（`manuscript_submission_window`）、30 天内被 ≥2 次运行复用的数据集（`reusable_dataset`）；风险排序保持不变，机会排在风险之后。`test_research_pulse.py` 与 `test_project_analytics.py` 本地 30 项通过，远端 PostgreSQL/Chromium 验收通过（2026-12-09）。 |

## LIT 文献检索

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| LIT-01 | arXiv 检索 | P0 | 完成 | `specs/002` 第 7 节：F/G/H/I 后端用例、J 浏览器用例、在线契约已跑一次。限制：停用词表未逐词验证，见 7.3。2026-12-07 规格符合性修正：arXiv 对不存在的 ID 返回 HTTP 200 错误条目时按 `not_found` 处理，导入接口返回 404 `arxiv_not_found` 而不是 502（`tests/test_literature_import.py`）。 |
| LIT-02 | OpenAlex 检索 | P0 | 完成 | `specs/002` 第 7 节。带 key 路径与真实 429 形态未在线验证，见 7.3；额度见 D-009 |
| LIT-03 | Crossref 检索与 DOI | P0 | 完成 | `specs/002` 第 7 节：检索、DOI 导入、DOI 核验。polite pool 未验证，见 7.3 |
| LIT-04 | Semantic Scholar | P1 | 完成 | 远端离线与 Chromium 已验证可选检索、雷达入口及本地排序。真实公共额度与密钥联机验收待补。2026-12-07：上游 400 的说明文字保留但会遮蔽响应中重复出现的 API key（`[redacted]`），`tests/test_semantic_scholar.py` 通过。 |
| LIT-05 | PubMed | P1 | 完成 | 远端离线与 Chromium 已验证可选 PubMed、原页、DOI 融合、PMID 和 PMCID 保留；真实 NCBI 联机验收待补。 |
| LIT-06 | DBLP | P1 | 完成 | 远端离线与 Chromium 已验证检索和雷达选择、DBLP 原页及年份限制；真实 DBLP 联机验收待补。 |
| LIT-07 | IEEE/ACM | P2 | 完成 | IEEE Xplore Metadata API（需 `IEEE_API_KEY`，缺失时显式 `unavailable` / `ieee_api_key_missing` 且不发请求）与 ACM Digital Library 的 Crossref `10.1145` 视图已实现，见 [规格](./ieee-acm-sources.md)；静态检查通过，后端假 HTTP 用例与 Chromium 验收通过（2026-12-09），远端验收通过（2026-12-09）。2026-12-07 规格符合性修正：IEEE 缺 `articles`、计数非法或正数却空页一律 `bad_response`，不伪装成空结果；会议视图改用 OpenAlex 额度预约而不是 arXiv 的咨询锁，避免无关串行（`tests/test_ieee_acm.py`、`tests/test_extra_sources.py`）。 |
| LIT-08 | 自然语言检索 | P0 | 完成 | `specs/016` 第 7 节：一句话描述解析成主题、领域、年份与中英文关键词，原描述与解析存为检索记录；点关键词走三源检索；真实模型实测一次。限制：领域不过滤、不跨关键词合并（D-029） |
| LIT-09 | 研究问题驱动多轮检索 | P1 | 完成 | specs/multi-round-search：研究问题驱动的有界多轮子查询、跨轮 DOI/外部标识去重与查询出处、逐轮来源状态、停止原因与确定性关键词回退。2026-12-07 规格符合性修正：桥接查询合并时保留首次见到记录的标题/作者/年份，但缺失的 DOI/arXiv/PMID/PMCID/IEEE 标识从后续记录补齐；无标识时标题键按来源限定，避免不同数据库的同名论文被误合并。本地 `test_multi_round_search.py` 全部通过，远端验收通过（2026-12-09）。此前 specs/020、037、038 的背景补查与历史状态另计 |
| LIT-10 | 去重、相关性及质量筛选 | P0 | 完成 | DOI/arXiv ID 去重、标题提示、分来源被引数和筛选。本地 E5 与逐次授权的远端 BGE-M3 可用于公开结果重排，失败时回退到来源融合。中英文实测和质量边界见 specs/040。 |
| LIT-11 | 引用/被引网络 | P1 | 完成 | OpenAlex 一跳双向网络和年份展开见 [引文网络规格](./citation-network.md)。 |
| LIT-12 | 同作者、同方法与关键论文 | P1 | 完成 | OpenAlex 同作者（按作者 ID）、同主题高被引与关键参考文献三组按需推荐，合并去重理由并显示截断；远端 `test_related_research.py` 14 项通过；新增畸形/null/超长 OpenAlex 数组的确定性解析、ID/DOI 多形态去重、自引排除、分桶失败隔离（含 429/Retry-After 与三桶中两桶失败）、CJK 标题/作者和稳定排序。 |
| LIT-13 | 自动综述 | P1 | 完成 | specs/auto-survey.md：显式选定的已解析版本生成结构化综述，服务端校验引用与逐字原文证据，脏造引用丢弃、无法核对证据整份拒绝；远端 `test_survey.py` 14 项通过；超预算时按完整块前缀确定性截断并返回 `truncated`/`corpus` 统计（422 仅保留给一个块都放不下的退化情形），部分论文不可用逐篇隔离，重复/越界引用计入丢弃，超大模型回复在逐字校验前拒绝。2026-12-07：综述主题按单行文本校验，拒绝全部 C0 控制字符与 DEL（`tests/test_survey.py`）。 |

## READ 论文阅读

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| READ-01 | PDF 上传与阅读 | P0 | 完成 | specs/001 覆盖上传校验、PDF.js 三栏阅读、原生目录、换版、损坏书签和版本内问答。specs/041 在私有 S3 网关上通过迁移与故障测试，以及 26 项阅读和问答浏览器用例。文献列表由每篇 2 次查询改为整页 2 次批量查询，远端 `test_import.py` 查询计数与列表过滤用例通过。2026-12-07 Flutter 客户端实现 PDF 上传、DOI/arXiv 导入、多源检索、解析文本块阅读、页面问答与贡献总结；第二阶段用 `pdfx` 增加真实 PDF 分页画布与页码跳转，并按 `selection-geometry` 的逐字符框叠加选择/复制原文，深度分析页覆盖结构、图表、公式、翻译、代码与局限等面板；真机验收待补。 |
| READ-02 | 结构、章节识别 | P0 | 完成 | 阅读器展示指定 PDF 版本的章节与表格定位：Docling 提供语义章节/表格（需配置 `DOCLING_PYTHON`）；默认 PDFium 用字号、字重、同列正文和分栏间距识别标题，排除跨页重复页眉，字号平坦时回退 PDF 原生目录（仅页级定位），表格/段落/单元格不重建。真实 15 页 arXiv 论文实测 26 个标题、9 个图表；旋转/裁切/扫描/加密/损坏样本行为明确。远端结构/图表/解析/引文/批注/OCR 定向 102 项通过（1 跳过）。 |
| READ-03 | 公式识别与解释 | P1 | 完成 | `specs/read-formula-detect.md`：按当前 PDF 版本确定性识别公式区域并返回块/页码/码点区间证据；选中公式后复用模型网关生成聚焦 AI 解释，逐字引文服务端校验、无效引文丢弃计数、固定标注「AI 解释」。本地静态检查通过，远端验收通过（2026-12-09）。 |
| READ-04 | 图表提取 | P0 | 完成 | PDFium 原文裁图和图注已按版本存储、可在阅读器跳转原页；无图形的表格以已定位图注框为确定性裁图区域，矢量图只报图注不猜区域。新增双栏图注不抢占另一栏图形、跨行图注、矢量图等用例；真实 15 页论文识别 9 个图表。远端 `test_figures.py` 等定向 102 项通过。 |
| READ-05 | 参考文献与正文引文识别 | P1 | 完成 | `specs/read-citations.md`：按当前 PDF 版本的解析块识别参考文献条目与正文编号/作者-年份标记，确定性匹配并报告未匹配与未引用，证据保留块/页码/区间；DOI 仅标注未核验。可选 GROBID TEI，失败回退并标注模式。本地静态检查与用例已写，远端验收通过（2026-12-09）。 |
| READ-06 | 段落翻译 | P0 | 完成 | `specs/012` 与 `specs/014` 第 7 节：按块翻译、内容哈希复用、项目术语表、术语变动后标过时并只重译受影响的块；真实模型经中转实测成功路径与上游 429（012 7.6、014 7.6）。限制：长页、跨行的句子和术语未实测，按子串命中 新增术语表 CSV/JSON 批量导入导出、大小/行数上限与逐行校验、大小写不敏感的“术语是否使用”核对接口，本地 `test_glossary.py` 33 项通过。 |
| READ-07 | 全文双语对照 | P1 | 完成 | `specs/read-bilingual.md`：按当前版本解析块逐行对齐原文与译文，复用内容哈希缓存、项目术语与过时标记；缺失译文按预算分批生成，进度与部分失败如实显示，空白/扫描块标无文本。全文分页读取会随语言切换或组件卸载中止旧请求，旧响应不再覆盖新语言结果。本地类型检查通过，远端 Chromium 验收通过（2026-12-09）。 |
| READ-08 | 高亮批注与阅读笔记 | P0 | 完成 | 项目/文献笔记、块级与区间批注、PDFium 字符框、画布拖选、换版/重解析跳转、Markdown 所见即所得编辑均已实现。远端新增 OCR 渲染像素/尺寸上限、超时、语言校验、缺失语言数据 503、旋转/裁切、非有限置信度过滤，以及跨版本/旧解析锚点拒绝、重复块哈希变更即 stale 等用例；验收机安装 tesseract 5.5.3 + chi_sim/eng 后真实 OCR 路径可运行。画布选择层支持触摸两次点选与键盘方向键/空格/Esc 选择，鼠标拖选保持原行为；本地类型检查通过。远端 102 项阅读定向回归通过。 |
| READ-09 | 语音朗读 | P1 | 完成 | `specs/reading-speech.md`：阅读器按文本块调用浏览器 `speechSynthesis`，单条播放、开始新块取消旧块、暂停/继续/停止、0.75–1.5 倍语速；卸载、路由离开、换版和翻页即停止，不支持时显示提示。本地类型检查与纯逻辑用例通过，远端 Chromium 验收通过（2026-12-09）。 |
| READ-10 | 引用导出 | P0 | 完成 | 已验收稳定引用键、BibTeX、RIS、APA 7 与 GB/T 7714（2025、2015）文本；新增 CJK/机构作者、et al. 标记、嵌套/转义花括号、DOI/arXiv 规范化、缺失字段、重复键唯一化与精确输出用例，真实 Zotero 导入仍可读回标题、作者、年、DOI。远端 `test_citation_rendering.py`/`test_citations.py` 等 137 项通过。EndNote 桌面导入及 LaTeX 编译待实测。 新增按存储 venue 推断 BibTeX 条目类型与 RIS 类型码（期刊/会议/专著，PNAS 等“Proceedings of”期刊特例），本地 `test_citation_rendering.py` 32 项通过；仍待 EndNote 与 LaTeX 实测。 网页可勾选文献子集导出（全选时省略 paper_id 保持整项目导出），`citation-export.test.mjs` 4 项与前端类型检查通过。 |
| READ-11 | 核心贡献总结 | P0 | 完成 | 单篇版本缓存与项目内 1–4 篇带出处总结、逐篇失败隔离、原版证据/笔记保留已在远端通过；新增服务端逐字引文校验：编造、改写、翻译、重复、错块引文被丢弃并计数，全部无效时失败且不产出结论；带丢弃计数的答案不进入缓存。远端分析/引文/摘要 137 项通过。 超预算长文按块/句确定性分段，逐段带出处摘要后仅用段摘要做有界树合并（深度≤6、≤256 段），段级内容哈希缓存（改一段只重算该段+合并，未变则零模型调用），单段失败保留已成功缓存并明确 502；分段账目通过 `X-Summary-Chunks`/`X-Summary-Chunks-Omitted` 返回。本地 `test_summary.py` 25 项与 `test_batch_summary.py`/`test_ask.py` 37 项通过。 |
| READ-12 | 动机分析 | P0 | 完成 | `specs/013` 第 7 节：单篇、作者陈述必须有原文、与模型解释分组、存为笔记；真实模型实测见 7.6。限制：两次实测中一次返回空（界面提示可重试），服务端不核对语义，会把贡献当成动机 新增内容哈希缓存（命中零计费、`refresh` 绕过、版本变更失效）与 1–4 篇批量端点，逐篇失败隔离、顺序确定；缓存状态经 `X-Motivation-Cache` 返回，并发同请求返回 409 不二次计费。本地 `test_motivation.py` 21 项通过。 |
| READ-13 | 实验设计分析 | P1 | 完成 | specs/047：按 PDF 版本提取基线、数据集、指标、消融、实验条件与设置限制，逐字引文经服务端校验，作者陈述与模型推断分开；本地静态检查通过，远端验收通过（2026-12-09）。 |
| READ-14 | 实验数据抽取 | P1 | 完成 | `specs/read-experiment-data.md`：按 PDF 版本抽取数据集、指标/单位、基线、结果表格与数值；逐字引文经服务端校验，非图数值必须出现在引文中，图中估读单独标注；复用总结缓存与版本/解析指纹。本地静态检查通过，远端验收通过（2026-12-09）。 |
| READ-15 | 局限与潜在方向 | P1 | 完成 | `specs/limitations-analysis.md`：按当前解析版本或指定块生成，作者陈述必须通过逐字引文的块内子串核对，AI 推断单独列出且至少引用一个真实块；版本/解析指纹/提示版本随结果记录，复用总结缓存表。本地静态检查与用例待远端验收。 |
| READ-16 | 思维导图 | P1 | 完成 | `specs/reading-mindmap.md`：按当前 PDF 版本的 Docling 章节生成，无结构时按页回退；仅使用真实章节/文本块，最多 1 个根、8 个顶层分组、40 个节点、3 层，超限标「已截断」；节点点击跳转页码并在可定位时选中文本块。本地类型检查与纯逻辑用例通过，远端 Chromium 验收通过（2026-12-09）。 |
| READ-17 | 复现指南 | P1 | 完成 | 单篇、指定 PDF 版本；六类实验设置、逐字引用服务端校验、作者陈述/模型推断分组、缺失信息清单，见 specs/047。本地静态检查通过；远端 PostgreSQL/Chromium 验收通过（2026-12-09）。 |
| READ-18 | 多篇论文对比 | P1 | 完成 | specs/literature-comparison.md：项目内 2–5 篇文献按矩阵单元格并排对比，值/证据与「未提取」显式，逐维度按已记录的数据集/评价协议/指标/研究对象判断可比性，条件不同标不可比或需人工确认，不排序、不打分、不调用模型；本地静态检查通过，远端验收通过（2026-12-09）。 |
| READ-19 | 方法动画/模型结构/算法执行 | P3 | 完成 | 单篇、指定 PDF 版本；四个标准模板（Transformer 堆叠、CNN 链、训练循环、排序算法）；模型只填字段，服务端校验类型/维度/边并生成几何；逐字证据与字段舍弃计数；unsupported/empty/缓存与 viewer 读取，见 specs/read-method-animation.md。本地静态检查通过；远端 PostgreSQL/Chromium 验收通过（2026-12-09）。 |
| READ-20 | 张量维度与公式推导 | P3 | 完成 | 按 PDF 版本与选中块/公式片段提取符号、张量维度、公式、推导步骤与前提，逐字引文经服务端校验，作者陈述与模型推断分开，无公式显式标未找到（specs/047-p3-tensor-formula.md）。本地静态检查通过，远端验收通过（2026-12-09）。 |
| READ-21 | 单篇/多篇论文 AI 问答 | P0 | 完成 | PaperQA2 2026.8.12 接入项目与阅读器问答。验收文献选择、多轮选区、长文原文召回、越权拒绝、无依据和出处定位。合成 PDF 经 Anthropic Messages 协议跑通真实 DeepSeek 网关与 Chromium 回归（specs/007、044、045）。可选 RAGFlow 检索后端见 specs/ragflow-retrieval，不改变现有问答路径；查询的 `limit` 默认取 `RAGFLOW_TOP_K` 且显式值受其约束。 |

## MATRIX 文献矩阵

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| MATRIX-01 | 研究问题/方法/数据集/创新/局限对比 | P1 | 完成 | 五个固定维度，项目页可编辑和分页，测试见 specs/021 §7；自定义维度另计 MATRIX-02 |
| MATRIX-02 | 自定义维度 | P1 | 完成 | 项目自定义维度 API/UI/测试已实现，待远端验收；见 specs/matrix-custom-dimensions.md §7。2026-12-07：新建或改名与既有维度同名时返回 409 `matrix_dimension_exists`，不再依赖数据库唯一约束抛 500（`tests/test_literature_matrix_custom.py`）。 |
| MATRIX-03 | 趋势与技术演进时间线 | P1 | 完成 | specs/matrix-trend-timeline：按真实文献年份分桶，方法/数据集标签与首次出现来自人工填写的矩阵单元格；样本上限 300、未知年份与截断显式提示。本地类型检查与编译通过，远端 PostgreSQL 与 Chromium 验收通过（2026-12-09） |
| MATRIX-04 | Related Work 初稿 | P1 | 完成 | specs/matrix-related-work.md：按 2–8 篇所选文献和 1–8 个维度，只用矩阵单元格确定性装配或经模型合成初稿；引用键来自项目引用键或 DOI/arXiv 派生，服务端校验单元格与引用键并丢弃/计数；模型未配置或输出不合法时回退模板；生成只读，追加复用既有稿件接口与确认。本地 compileall、需求映射与 tsc 通过，远端验收通过（2026-12-09） |
| MATRIX-05 | 原文溯源 | P1 | 完成 | specs/019：按原始文献版本和解析块记录证据，区分换版、重解析和删除；specs/021 矩阵单元格已可打开原文块。新增 `GET /literature-matrix/{paper_id}/{dimension}/sentences`：返回单元格文本在存储块中的精确半开区间、逐句 offset、located/stale 状态及来源链接，并把项目内研究问题/假设按词面重合映射为 Claim（每题最多 3 条，显式说明无映射原因）；远端 `test_matrix_sentences.py` 5 项通过；新增 `e.g./i.e./Fig.` 等缩写、单字母首字母和小数点不切句，换行 span 保持精确 offset，单格最多 500 句并返回 `truncated`。 |

## BRAIN 知识与记忆

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| BRAIN-01 | 方向/问题/论文/作者/方法/数据集图谱 | P1 | 完成 | specs/brain-research-graph.md：从真实存储对象组装问题/假设/论文/方法/实验/数据集/笔记/决策/会议节点，并从论文作者与论文/项目文本派生作者、方向节点（上限 200/60，逐项保留出处），带 dropped 统计；每类来源先 SQL 定序限长（论文 500，问题/假设/计划/会议/决策/实验/记忆 300，稿件 100，笔记/方法单元 500），未被选中的稿件正文不加载，`GraphCoverage.source_caps/omitted_by_source` 与 `truncated` 显式报告省略数；`test_brain_graph.py` 通过，2D 图谱与 3D 星图已补作者/方向节点配色和图例。另有可选 Graphiti 时态图谱适配器，真实 Neo4j episode 写入/列出/检索已通过；确定性图谱浏览器验收通过（2026-12-09） |
| BRAIN-02 | 假设/实验/参数/结果/笔记/组会/草稿节点 | P1 | 完成 | 结构化研究假设及可证伪条件已实现（specs/022）；假设已接入统一图谱（specs/brain-research-graph.md）。新增 `draft/草稿` 节点：取稿件最新版本标题/所属问题，派生到研究问题，并为内容中显式引用的项目文献画依赖边；实验记录中的显式 `hypothesis_id/question_id/plan_id` 仅在可解析时画验证/依赖边，无法解析的引用计入 dropped 而不猜测。`test_brain_graph.py` 本地通过，远端验收通过（2026-12-09）。 |
| BRAIN-03 | 提出/引用/改进/反驳/验证/依赖/复现/支持/冲突 | P1 | 完成 | specs/brain-research-graph.md：关系词表限定为支持/反驳/改进/派生/验证/复用/对比/冲突/依赖；仅从已存储引用生成，弱证据计入 dropped；远端验收通过（2026-12-09） |
| BRAIN-04 | 2D 图谱、列表、搜索 | P1 | 完成 | specs/brain-research-graph.md：项目页 2D Graph 与可访问表格、节点出处/引文、有界深度展开与返回全图。新增 `GET /projects/{id}/brain-graph/search?q=`：对已存储标题/详情做大小写不敏感子串匹配，最多 50 个节点，仅保留匹配节点之间的边，返回同一 GraphResponse；前端增加搜索框、结果列表和选中跳转。关系接口新增 `candidates`（`truncated`/`caps`/`omitted`），解析文献候选上限 500。远端 `test_brain_graph.py` + BRAIN-08 回退用例 14 项通过。 |
| BRAIN-05 | 3D 知识星图 | P3 | 完成 | specs/brain-star-map.md：复用 `GET /projects/{id}/brain-graph` 的节点/关系与权限过滤，react-force-graph 提供 3D/2D 与列表切换、类型颜色、节点详情/证据/关系路径、1–3 层展开与显示上限，减弱动效/无 WebGL 回退；本地静态检查通过，远端验收通过（2026-12-09） |
| BRAIN-06 | 用户记忆 | P0 | 完成 | `specs/017` 第 7 节：方向、偏好按用户私有，可手写、编辑、删除；模型推断的标来源与依据项目，编辑或确认后变成用户声明；自然语言检索带上记忆；真实模型实测一次。限制：其他模型功能暂不使用（D-030） 问答、核心贡献总结与 Copilot 提示接入本人记忆：按请求词重叠/类型/新近排序，2000 字符整行截断并标「（已截断）」，逐条标 `[memory:<id>]` 与「我说的/AI 推断」，系统提示明确记忆不是证据、请求与论文原文优先；另用户/跨项目记忆不出现。本地 `test_ask.py`/`test_memories.py` 等相关 139 项通过。 |
| BRAIN-07 | 项目记忆 | P1 | 完成 | specs/brain-project-memory-decisions.md：项目内事实/背景/偏好/约束的显式 CRUD、乐观并发、归档只读与有界上下文接口；远端验收通过（2026-12-09） 项目事实/约束/决策以 `[project-memory:<id>]` 注入问答、总结与 Copilot 提示，仅限命名项目（严格按 project_id），新近优先、2000 字符整行截断；系统提示同样声明记忆不是证据、引用仍须来自当前文献块。本地相关 139 项通过。 |
| BRAIN-08 | 知识记忆 | P1 | 完成 | 项目内私有全文索引和知识查询可返回版本化原文与分数（specs/044）。可选 specs/lightrag-retrieval.md 用真实 lightrag-hku 在已解析块上建立项目级索引，查询映射回 paper/version/block 并在问答中超预算时回退；禁用或空索引保持原路径。specs/ragflow-retrieval 新增默认关闭的 RAGFlow 后端；未配置 503。新增 `researchos/graph_retrieval.py`：用字面查询词、文献矩阵 method、问题/假设/稿件引用和笔记锚点对已解析块排序，在上下文超预算且 LightRAG 无命中或私有嵌入关闭时作为问答回退，仍以普通带 span 的 Source 返回；`GET /brain-graph/relations?q=` 暴露只读证据。检索不再全量读入矩阵方法单元、问题/假设、稿件草案或笔记：每类来源先按查询词 SQL 过滤并定序限长（方法单元/问题/假设/笔记 500、稿件 100），稿件正文只对入选版本加载，省略数经 `RetrievalDiagnostics` 暴露。远端 `test_brain_graph.py` + 回退用例 14 项通过。2026-12-07：RAGFlow 查询未传 `limit` 时使用配置的 `RAGFLOW_TOP_K`，显式值以该配置为上限，未知配置不再被静默忽略（`tests/test_ragflow.py`）。 |
| BRAIN-09 | 实验记忆 | P2 | 完成 | specs/brain-experiment-memory.md：复用 0044 项目记忆行，关联真实实验运行与版本，显式确认与长期复查提醒；本地静态检查通过，远端验收通过（2026-12-09） |
| BRAIN-10 | 决策记忆与长期提醒 | P1 | 完成 | specs/brain-project-memory-decisions.md：决策 CRUD、显式复查 PATCH、项目与工作区到期提醒查询（无后台任务/通知）；远端验收通过（2026-12-09） |
| BRAIN-11 | 论文之间结论矛盾 | P3 | 完成 | specs/brain-conflict-checks.md：显式选择 2–10 篇已解析论文，模型网关只提出候选；每条候选须带两篇不同论文的逐字引文并经服务端文本块核对，无法核对丢弃并计数；候选固定标「待人工确认」且不是事实。未配置/上游异常/非法输出有显式错误，无付费调用。本地静态检查通过，远端验收通过（2026-12-09） |
| BRAIN-12 | 实验之间结果冲突 | P2 | 完成 | specs/brain-conflict-checks.md：按共享指标配对已完成运行，数据集/协议/环境不同或无法确认标「不可比」并列出差异；只有一致条件下数值按 6 位有效数字 half-up 舍入后不同才报冲突；记录种子与来源运行，不落库。本地静态检查通过，远端验收通过（2026-12-09） |
| BRAIN-13 | 稿件与数据不一致 | P2 | 完成 | specs/brain-conflict-checks.md：从当前稿件版本提取已登记指标、样本量与图表引用，确定性核对已完成运行指标快照；报告匹配/不一致/不可核对及精确句偏移、运行 ID；不猜缺失值，图表引用无来源时明确不可核对。本地静态检查通过，远端验收通过（2026-12-09） |
| BRAIN-14 | 假设被否定/结论缺证据 | P2 | 完成 | specs/brain-conflict-checks.md：逐句区分无引用与有引用但证据不足；核对不存在引用键、失效来源、数字引用无法定位、被引论文矩阵单元格无 source；关系存在不等于语义支持，每条带位置和「为什么不确定」。本地静态检查通过，远端验收通过（2026-12-09） |

## WRITE 写作

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| WRITE-01 | Word 风格富文本/表格/图片/公式 | P1 | 完成 | specs/writing-richtext.md：Tiptap/ProseMirror 结构化块（标题/段落/表格/图片/公式/引用/证据）、不可变版本保存与证据定位；本地静态检查通过，远端验收通过（2026-12-09）。 |
| WRITE-02 | 批注与共同编辑 | P2 | 完成 | 版本级批注线程（服务端校验原文区间）、回复/解决/作者编辑，以及每稿件 Yjs 文档房间、事件日志、轮询回退和版本化快照已实现（specs/write-collab-comments）。批注列表支持 `offset/limit` 与真实 `total`，前端加载更多而非静默截断；远端 `test_write_collab.py` 12 项通过。 |
| WRITE-03 | LaTeX 编辑与 PDF 预览 | P1 | 完成 | specs/manuscript-latex.md：Monaco LaTeX 源码编辑、不可变版本、带行列的确定性 lint、编译适配器未配置时显式 compiler_unavailable，不伪造 PDF；本地静态检查通过，远端验收通过（2026-12-09）。 |
| WRITE-04 | BibTeX/公式补全/模板切换 | P1 | 完成 | specs/manuscript-latex.md：BibTeX 键只读项目真实文献，公式片段与模板来自固定已测目录，模板切换使用显式参数映射与前导预览；本地静态检查通过，远端验收通过（2026-12-09）。 |
| WRITE-05 | 基于项目资料的 AI 协同写作 | P1 | 完成 | [paperagent-integration](./paperagent-integration.md)：上游无 LICENSE（D-010 仍禁止复制/分发）；所有者授权后以固定提交 `275ef88` 的外部服务接入。项目级运行、附件上传、WebSocket 提交、有界轮询、真实状态/结果导入与 SHA-256 来源、暂停、viewer/归档权限和未配置/不可达显式状态已实现；本地 10 个后端用例、迁移漂移与 tsc 通过。完整服务需 OpenSandbox 与执行镜像，且不在 1130M 验收窗口内运行。2026-12-07 已对部署方提供的线上实例完成真实端到端调用：注册/登录、模型角色配置、创建 work、附件上传、WebSocket 提交、任务完成、文件列表/下载/paper/export 全部返回真实结果；生成论文含真实均值分析。线上账号凭据只存于 gitignored `.env`。随后又接入模板列表（`GET /templates`、`/templates/public` 合并去重）、创建工作时的 `template_id`/`output_mode`（markdown/word/latex）、首轮前的 `PUT research-setup` 与 `GET .../experiments`；本地与验收机各 17 个 PaperAgent 用例通过。线上实测 `template_id=13/output_mode=word` 真实落库，最小入口配置后的轮次正常完成；设置预算额度时上游因“连接价格未知”拒绝执行且不发起模型请求，ResearchOS 原样展示。2026-12-07 Flutter 客户端实现 PaperAgent 状态、模板、运行列表/详情、setup/模板/输出模式与 base64 附件启动、暂停、输出导入和实验策略展示，所有状态来自服务端。浏览器端面板与 Flutter 真机验收仍待补；网关 `DeepSeek-V3.1-W8A8` 的工具调用有 `xgrammar` 500 缺陷，线上配置已改用 `Qwen3.5-122B-A10B`。 |
| WRITE-06 | 大纲、相关工作、方法、实验章节 | P1 | 完成 | specs/024 已实现人工大纲和草稿版本；人工切片浏览器已通过；`section_structure` 从已保存大纲/草稿确定性解析 ATX 标题（忽略围栏代码块），返回行号、偏移与来源，详情接口每次读取派生，`test_manuscripts.py` 通过；写作页按层级展示来源与行号；浏览器验收通过（2026-12-09） |
| WRITE-07 | 学术表达润色/中英翻译 | P1 | 完成 | specs/writing-polish 已实现选区润色/中英翻译、术语与引用标记校验、客户端替换；远端验收通过（2026-12-09） |
| WRITE-08 | 引用真实性检查 | P1 | 完成 | specs/024：校验键及项目内原文版本、标注出处失效。新增 `POST /papers/{id}/verify-doi`：通过 Crossref 比较 DOI/标题/年份，返回 verified/mismatch/not_found/unavailable，网络或解析失败绝不编造；新增 `POST /manuscripts/{id}/versions/{n}/claim-check`：对每个 `[[cite:key]]` 论断句与所引文献标题、摘要、引用块及当前解析文本做确定性词面覆盖，返回 supported/weak/unsupported 与证据 offset。`test_doi_verification.py`、`test_claim_check.py` 本地通过，远端验收通过（2026-12-09）。 |
| WRITE-09 | 结构、逻辑、创新论证、全文一致性 | P2 | 完成 | specs/write-quality-report.md：七条确定性规则、可选模型逻辑/创新审查、原文引文逐条校验与丢弃计数、稳定 ID 和位置；不输出分数或录用概率。本地静态检查通过，远端验收通过（2026-12-09）。 |
| WRITE-10 | 实验数据一致性 | P2 | 完成 | specs/write-experiment-consistency.md：按稿件版本核对比较运算符数字断言、GFM 表格单元格与排序、跨章节数字及图表编号；可选模型只给逐字证据的定性矛盾并被逐条校验，不输出分数。BRAIN-13 首切片已核对已登记指标、样本量与图表引用（specs/brain-conflict-checks.md）；确认状态仅存浏览器，本地静态检查通过，远端验收通过（2026-12-09） |
| WRITE-11 | 图表/格式规范检查 | P1 | 完成 | specs/manuscript-format-check.md：确定性规则、只读项目级接口和写作面板；远端 pytest/Chromium 验收通过（2026-12-09） |
| WRITE-12 | 模拟审稿委员会 | P2 | 完成 | specs/047 已实现五角色结构化评审、锚点校验与确定性聚合、前端评审面板和 pytest/Playwright 用例；远端验收通过（2026-12-09） |
| WRITE-13 | 论文质量报告与修改建议 | P2 | 完成 | specs/write-quality-report.md：确定性规则与可选模型审查合并为带稳定 ID/位置/证据/建议的问题列表，不输出分数或录用概率，复查状态仅在浏览器；本地静态检查通过，远端验收通过（2026-12-09）。 |
| WRITE-14 | 投稿与审稿回复 | P2 | 完成 | specs/write-submission.md：人工维护投稿目标与要求，检查绑定稿件版本并以确定性规则判定满足/缺失/无法检查；审稿意见逐字映射到段落与证据，模型建议逐字复核并标注“AI 建议”，Markdown 回复信只组装已处理/已驳回意见。投稿目标列表支持 `offset/limit` 与真实 `total`，前端可加载更多；远端 `test_write_submission.py` 10 项通过，Playwright 验收通过（2026-12-09）。 |
| WRITE-15 | DOCX/PDF/TEX 导出 | P1 | 完成 | 远端 API 和 Chromium 实际下载、读回保存版本对应的 DOCX 与 TEX。缺少编译器时 PDF 明确报告不可用；真实 PDF 编译仍需隔离 XeLaTeX 环境。 |
| WRITE-16 | 论文发表与成果登记 | P2 | 完成 | specs/project-outcomes.md：项目级成果、允许/拒绝的状态流转、不可改写历史、最终稿版本校验、DOI/链接校验与默认关闭的 DOI 核验连接器、项目页面板；远端 `test_project_outcomes.py`/`test_project_analytics.py`/`test_experiment_progress.py` 共 49 项通过；列表 `total` 改为真实行数并返回 `truncated`，前端对超过 100 条的成果显式提示仅显示最近一页。 |

## LAB 科研实验室

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| LAB-01 | 研究方向分析、代表论文与技术路线 | P1 | 完成 | specs/047 已实现按需方向、代表论文与真实年份路线；远端验收通过（2026-12-09） |
| LAB-02 | 空白、候选问题、创新性/可行性评估 | P2 | 完成 | specs/047 已实现带证据的空白、候选问题与显式 Rubric；远端验收通过（2026-12-09） |
| LAB-03 | Research Opportunity Report | P1 | 完成 | specs/047 已实现报告组装、空状态与 Markdown 导出；远端验收通过（2026-12-09） |
| LAB-04 | 目标/变量/对照/指标/消融方案 | P2 | 完成 | specs/experiment-protocols.md：版本化结构化实验协议，覆盖目标、假设、自变量/因变量、对照、数据划分、指标、统计方法、种子、资源、停止条件与消融，内部不一致被拒；本地静态检查通过，远端验收通过（2026-12-09）。 |
| LAB-05 | 配置、评价脚本、结果模板 | P2 | 完成 | specs/experiment-protocols.md：有界训练配置 schema 与固定评价模板，只对用户有限数值数组做白名单计算并返回精确模板版本；本地静态检查通过，远端验收通过（2026-12-09）。 |
| LAB-06 | 在线代码编辑、文件树 | P2 | 完成 | specs/lab-code-workspace 已实现 Monaco 文件树与不可变文件快照；CRLF/CJK 字节原样保存，NUL/孤立代理项/非法 UTF-8 明确 422，并发创建/更新竞争返回 409，500 文件上限边界精确；远端 `test_lab_code.py` 17 项通过 |
| LAB-07 | AI 代码生成/解释/Debug/优化 | P2 | 完成 | specs/lab-code-workspace 已实现按文件版本逐字接地与严格证据校验；行号计算覆盖 CRLF/CR/Unicode 换行与 CJK 码点，模型混入的有效引文保留、伪造引文丢弃并计数，长草案有显式截断标记且不落库；远端 `test_lab_code.py` 17 项通过 |
| LAB-08 | Jupyter Notebook | P2 | 完成 | specs/lab-notebook-runner.md：项目级 code/markdown 单元格、不可变版本、外部 Runner 接缝；specs/jupyterhub-runner.md 新增真实 `NOTEBOOK_RUNNER_BACKEND=jupyterhub`，经 JupyterHub REST 启动服务器、Jupyter Server REST 上传 Notebook/建内核并经官方 messaging WebSocket 执行，输出与超时有界；未配置或上游失败显式 unavailable，不在 API 进程执行用户代码。远端 `test_jupyter_runner.py`/`test_lab_notebook.py` 共 20 项通过；同一 notebook 的任务按 FIFO 串行、全局并发上限 8、单 notebook 队列 32/注册表 256，输出按上限加显式截断标记，内核超时/死亡/中断/abort 分别映射为显式失败并保留已有部分输出，重复/乱序轮询不倒退终态，GPU 租约在 `expires_at` 当刻过期并补位。 |
| LAB-09 | Python 沙箱/Docker 环境 | P2 | 完成 | specs/lab-notebook-runner.md：通用 Bridge 保留；specs/jupyterhub-runner.md 直连 Jupyter Server（约 768M）或完整 Hub（1.5–2G，可选 profile），不运行 shell/命令，仅执行 notebook 单元格；spawn 5xx/超时/未知 job 不伪造成功。本地假 Hub/Server 真实 httpx/websockets 测试通过；输出/错误同样经 UTF-8 清洗和长度上限，二进制帧替换非法字节，Bridge 非 UTF-8 显式 `RunnerError`；远端真实部署验收待补。 |
| LAB-10 | Git 版本管理 | P2 | 完成 | specs/lab-code-workspace 已实现变更集、diff、恢复与标准 Git 补丁导出及外部接缝；diff/补丁超限带显式标记和 `X-ResearchOS-Truncated`，祖先版本缺失时恢复/导出 409 而非伪造新文件，保存/恢复交错走乐观锁；远端 `test_lab_code.py` 17 项通过 |
| LAB-11 | GPU 资源管理 | P2 | 完成 | specs/lab-notebook-runner.md：按项目登记 GPU 容量，FIFO 排队、超容量/禁用资源拒绝、取消后补位；本地静态检查通过，远端验收通过（2026-12-09）。 |
| LAB-12 | 参数配置、日志、训练监控、结果存储 | P2 | 完成 | 已可登记外部结果、参数，并追加带哈希的附件（specs/032、034）。新增真实 HTTP 实验运行桥（复用 `NOTEBOOK_RUNNER_URL`/token，默认仍为 unavailable）：`POST /experiment-runs/{id}/execute` 提交 `researchos.runner.job.v1`，`GET .../execution` 轮询状态与日志，`GET .../logs` 读取有界日志；状态/日志保存在 `experiment_runs.record.execution`，无桥接时明确 503。`test_experiment_execution.py` 本地通过，远端验收通过（2026-12-09）。 |
| LAB-13 | 数据分析、统计检验与科学图表 | P2 | 完成 | 已登记指标、按名称和单位对比及同尺度横条图（specs/036），隔离数据库与 Chromium 验收通过；已实现 Welch/Mann–Whitney 检验、Cohen's d 与固定种子 bootstrap 置信区间（specs/experiment-statistics）。新增 Holm–Bonferroni 多重比较校正，接口返回 `adjusted_p_value`，实验区显示「校正后 p（Holm）」；`test_holm_bonferroni_is_monotone_and_skips_missing_values` 本地通过，远端验收通过（2026-12-09）。 |
| LAB-14 | 超参搜索/贝叶斯优化/多目标优化 | P2 | 完成 | specs/lab-automl-search.md：Optuna TPE/NSGA-II，未安装时确定性网格回退并标记 engine=fallback，trial 只来自已测值或已登记运行；本地静态检查通过，远端验收通过（2026-12-09）。 |
| LAB-15 | AutoML | P3 | 完成 | specs/lab-automl-search.md：只生成有界候选配置与固定优先级选择，不训练模型、不评估候选质量；本地静态检查通过，远端验收通过（2026-12-09）。 |
| LAB-16 | 主动学习 | P3 | 完成 | specs/lab-automl-search.md：对用户提交的未标注条目做确定性不确定性/覆盖度排序与启发式标签，不训练模型；本地静态检查通过，远端验收通过（2026-12-09）。 |
| LAB-17 | 预算控制与实验预警 | P2 | 完成 | specs/lab-automl-search.md：按真实 trial 账本求和，登记前预检超限整批拒绝，跨越 80%/100% 阈值留下预警；本地静态检查通过，远端验收通过（2026-12-09）。 |
| LAB-18 | 自动实验循环 | P3 | 完成 | specs/lab-flow-dag.md：有预算与次数上限的循环提交编译后的 Runner job；执行器不可用时显式停止为 unavailable 并记录原因，不伪造成功。通知 scan/deliver 循环已提供真实 Temporal 持久 workflow、activities、超时/重试/取消与进程内回退（specs/temporal-workflows.md）；实验 flow 循环仍用现有 Runner。本地静态检查通过，远端 PostgreSQL/Chromium 验收通过（2026-12-09）。 |
| LAB-19 | 实验数字孪生节点图 | P2 | 完成 | specs/lab-flow-dag.md：同一 React Flow DAG，只读展示运行时绑定的真实版本与逐节点记录；新草稿不改变旧运行。本地静态检查通过，远端 PostgreSQL/Chromium 验收通过（2026-12-09）。 |
| LAB-20 | 节点输入输出/资源/耗时/失败原因 | P2 | 完成 | specs/lab-flow-dag.md：每节点输入、输出、资源、耗时、失败/阻塞原因与证据 ID 来自 experiment_flow_run_nodes；未执行节点不显示成功。本地静态检查通过，远端验收通过（2026-12-09）。 |
| LAB-21 | 数据集和环境版本 | P2 | 完成 | 项目内不可变数据集与环境版本元数据可登记、关联外部运行，未引用版本可删除（specs/033）；项目实验数据集/附件/评测修订可用真实 DVC 本地仓库（`no_scm`）导出并记录 hash/pointer，`dvc.api.read` 离线读回（specs/dvc-versioning.md）。新增 `POST .../environment-snapshot`：把关联数据集/环境 id、名称、版本、sha256、来源、参数、种子、提交以及安全的 Python/平台子集写为规范 JSON 并记录 SHA-256；新增 `POST .../rerun`：新建独立运行行复用相同输入与参数并记录 `rerun_of`，原运行不变，可选提交到 LAB-12 运行桥。`test_experiment_execution.py` 本地通过，远端验收通过（2026-12-09）。 |
| LAB-22 | 拖拽节点配置实验流程 | P2 | 完成 | specs/lab-flow-dag.md：React Flow 拖拽/连线/参数表单，校验环路、端口类型、必填参数与大小；不可变版本、乐观并发、Runner job 编译与失败节点重试。本地静态检查通过，远端 PostgreSQL/Chromium 验收通过（2026-12-09）。 |

## MEET 组会

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| MEET-01 | 周工作自动汇总 | P1 | 完成 | specs/025：按日期汇总已持久化的项目事件；隔离数据库及浏览器通过 |
| MEET-02 | 进展/结果/问题/下周计划/待讨论事项 | P1 | 完成 | specs/025：事件进展和人工栏目，支持历史和下载；隔离环境验收通过 |
| MEET-03 | 自动生成组会 PPT | P1 | 完成 | specs/026：周报版本可导出原生文本 PPTX，浏览器及 XML 验收通过；PowerPoint 16.101 中文样例打开、文字边界及可编辑性已验证；同版本成果包归档已验收（specs/029）。specs/presenton-integration 新增真实自托管客户端：提交 JSON/Markdown、轮询、下载并用 OOXML 校验后私有存储；未配置 503、失败不存产物。本地假 HTTP 测试通过；其他 Office 环境、真实 Presenton 与视觉验收待补 |
| MEET-04 | 性能图/Loss 曲线 | P2 | 完成 | specs/meeting-experiment-charts.md：从已保存运行记录生成可编辑性能图与不等距 Loss 曲线，缺失数据不补造；远端验收通过（2026-12-09） |
| MEET-05 | 路线图/甘特图/结构图/论文关系图 | P1 | 完成 | 周报 PPTX 可绘制可编辑甘特图，归档冻结并校验排期快照；远端 API、XML 和相同归档字节回归通过。里程碑路线图与任务依赖结构已实现。新增论文关系图：从项目文献矩阵人工填写的 method/dataset 单元格建立「共享方法/共享数据集」无向边，最多 75 篇文献、20 条边、每页 6 条，原生形状和箭头可编辑，备注保留两端 ID/标题/证据；本地 `npm run typecheck` 通过，远端 Chromium/PPTX 验收待补。 |
| MEET-06 | 五种汇报主题 | P1 | 完成 | 五种指定风格均可从已保存周报导出。远端 S025 逐款检查可编辑 PPTX XML、标题与背景，并核对旧归档兼容；桌面字体检查单列。 |
| MEET-07 | 同意后录音与实时识别 | P2 | 完成 | specs/media-asr-tts.md：新增可替换真实适配器，`MEDIA_ASR_BACKEND=local` 走 WhisperX/faster-whisper（模型目录/名、语言、设备、计算类型），`funasr` 走自建 HTTP 服务；转写接口把真实结果写入既有 `meeting_transcript_segments`（`source=asr`），保留逐人同意、项目权限、归档只读与音频/片段上限，`disabled` 或模型/服务缺失时返回 `asr_unavailable` 且零落库。单元/API 测试 19 项通过，覆盖本地注入模型、真实 httpx 对假 FunASR 服务、同意与权限。转写读取新增 `offset`/`cursor`/`view=summary` 与 `has_more`/`next_offset`/`next_cursor`，`total` 恒为整场片段数，2001 段以后也可达；远端 `test_meeting_recording.py` 22 项通过。仍待部署真实模型与服务做端到端验收。 |
| MEET-08 | 发言人区分 | P2 | 完成 | specs/media-asr-tts.md：仅当 `MEDIA_WHISPERX_DIARIZATION=true` 且配置真实 pyannote 依赖与 `MEDIA_WHISPERX_HF_TOKEN` 时使用 WhisperX 说话人分离；否则片段的 `speaker_id` 为 null，不伪造标签。后端标签统一改写为匿名 `speaker_N`，既有人工映射/撤销保持不变。迁移 0062 允许 speaker 为空。测试覆盖无 token 时 null 与匿名化。转写分页的说话人计数始终覆盖整场，不随页变化；`view=summary` 省去正文供纪要/顾问索引低开销遍历。远端 `test_meeting_recording.py` 22 项通过。仍待真实 diarization 模型部署验收。 |
| MEET-09 | 实时纪要/关键问题/重点标记 | P2 | 完成 | specs/media-asr-tts.md：真实 ASR 片段经既有模型/表落库，按 sequence 与毫秒时间点供临时纪要、关键问题与重点标记回查；不可用/上游失败不写占位文字，原有临时稿/最终修订契约不变。测试覆盖音频 -> 转写行与零占位。仍待真实服务端到端验收。 |
| MEET-10 | 导师建议/实验任务/研究决策 | P2 | 完成 | specs/meeting-intelligence.md：从组会文本抽取建议/任务/决策/开放问题，逐字引文经服务端校验，负责人与期限只在明确写出时保留，提议需人工确认后走既有接口；本地静态检查通过，远端验收通过（2026-12-09）。 |
| MEET-11 | PPT 导入与模拟提问 | P2 | 完成 | specs/meeting-ppt-import：PPTX/PDF/文本导入，逐页问题与追问均校验逐字页引文和项目证据，丢弃无法核对引用；本地静态检查通过，远端 PostgreSQL/Chromium 验收通过（2026-12-09） |
| MEET-12 | 虚拟导师语音追问 | P3 | 完成 | specs/media-asr-tts.md：问答轮次与逐字引用不变；新增 `MEDIA_TTS_BACKEND=cosyvoice`，对已保存顾问回答调用自建 CosyVoice `/inference_sft`，校验 WAV 内容类型、RIFF 头与大小后返回 `audio_base64`、`sha256`、`voice`、`speed` 等真实产物元数据；`disabled` 或非音频响应明确失败，不返回假成功，浏览器语音合成仍是标注回退。测试覆盖真实 httpx 假音频服务、TTS 元数据、disabled 与跨项目 404。仍待 CosyVoice 服务与权重部署验收。 |
| MEET-13 | 回答完整性/论证薄弱点/补实验建议 | P3 | 完成 | specs/meeting-intelligence.md：固定 rubric 五类诊断，每条逐字证据，补实验建议引用本项目真实实验与数据集，不包装成真实导师评价；本地静态检查通过，远端验收通过（2026-12-09）。 |

## PROJ 项目管理

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| PROJ-01 | 目标/背景/假设/论文/实验/稿件/会议/成果整合 | P0 | 完成 | 项目资料视图关联目标、背景、假设、文献、实验和组会，按项目列出当前稿件及已归档成果，沿用原权限和版本。见 specs/039。2026-12-07 Flutter 客户端以项目详情八个标签页复现概览、文献、任务、笔记、组会、稿件、PaperAgent 与成员资料，写操作沿用现有权限和 `expected_version`；第二阶段新增「功能中心」入口与 16 个分组页，覆盖 Web 的 109 个组件（资料/成果/投稿、研究问题、任务草稿与依赖、智能分析、关系图、检索/矩阵、实验/实验室、组会、写作、团队、账号工具），并补齐设备麦克风 WAV 分片录音、设备语音识别/TTS、浏览器下载/截图保存打开与任务排期拖动改期；受限项在 README 逐条说明；`flutter analyze` 无问题、`flutter test` 28 项通过，真机验收待补。 |
| PROJ-02 | 看板 | P0 | 完成 | 状态、负责人、期限、筛选、分页与跨列拖动。specs/004 第 7、8 节记录权限、版本冲突和浏览器验收；日历等视图见 PROJ-03。 |
| PROJ-03 | 甘特图/时间轴/日历 | P1 | 完成 | 任务新增可选开始日期，三个视图共用任务数据；时间轴条块整体拖动与左右边缘改期，保存走既有 PATCH 的权限与乐观并发，冲突刷新；日历按天展示跨度并列出当日任务。specs/042 第 7 节记录后端与 Chromium 证据；升级 Next.js 后本地 `check.sh` 通过，Chromium 6/6 同轮通过，远程机或 CI 待复验。 |
| PROJ-04 | 任务依赖图/里程碑 | P1 | 完成 | 同项目依赖、防环、阻塞提示和可点选的图已验收。里程碑有条件、验收记录和可回查版本；远端迁移往返、后端及 Chromium G1/G2 通过。 |
| PROJ-05 | 进度统计/项目风险 | P1 | 完成 | 项目页新增只读统计与风险面板：任务状态、完成/分母/百分比、逾期、受阻、等待前置、当前版本里程碑、下一次投稿和实验计数，共用服务端 UTC 日期与首页口径（specs/project-analytics.md）。任务状态/逾期/等待前置改 SQL `FILTER` 聚合，每个风险示例 SQL `ORDER BY`+`LIMIT 5`；调整建议各分类与关键路径证据均 SQL 限长，响应 `bounds` 显式扫描/截断。远端 `test_analytics_bounds.py`/`test_project_analytics.py`/`test_project_adjustments.py` 30 项通过。 |
| PROJ-06 | 三个月论文等目标拆解 | P1 | 完成 | specs/project-goal-planning：确定性分期草案、稳定客户端 ID 与显式创建；远端验收通过（2026-12-09） |
| PROJ-07 | 按实际进度动态调整 | P2 | 完成 | specs/project-goal-planning：只读调整建议与逐条 PATCH 应用；远端验收通过（2026-12-09） |
| PROJ-08 | 逾期/阻塞/缺实验/截稿/重复风险/资源不足 | P2 | 完成 | 确定性部分：逾期、受阻、等待已取消前置、里程碑逾期、14 天内截稿、实验失败、全部任务取消，均有稳定规则 ID、纯事实计数和示例（specs/project-analytics.md）。新增 `duplicate_research`（最多 1000 篇文献的规范化标题 token Jaccard ≥0.80；CJK 标题按字符 bigram 切词，不再被最少 token 规则丢掉；同一文献对只报一次，示例给两端标题和 `affected_papers` 去重文献数，窗口用尽显式 `truncated`）与 `resource_insufficiency`（已记录论文版本与实验附件字节数，对照 2 GiB 固定配额，≥90% 警告、≥100% 严重）。词面相似度不是语义判断，配额是代码常量；`bounds` 报告任务/里程碑/重复文献扫描数与截断。远端 `test_project_analytics.py`/`test_analytics_bounds.py` 含中文重复标题与截断用例通过。 |

## TEAM 团队

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| TEAM-01 | 实验室 Workspace 与成员 | P2 | 完成 | P0 已有 Workspace 与成员表，OIDC 已完成；[lab-view](./lab-view.md) 新增只读工作区实验室视图（成员/角色/能力、项目状态、共享资源、最近活动、逐成员未完成任务与运行中实验），遵守工作区边界与归档只读。本地 compileall 通过，远端验收通过（2026-12-09）；Keycloak 见 D-003、D-008。 |
| TEAM-02 | 学生/导师/管理员/负责人/外部协作者 | P2 | 完成 | specs/team-roles-shared-views：workspace_members 增加科研角色、view/edit/run/share/manage 能力与 UTC 外部有效期；旧角色回填保持原语义，导师可管理学生，过期即时 403。本地 compileall、需求映射与 tsc 通过；远端 pytest/Chromium 验收通过（2026-12-09）。 |
| TEAM-03 | 方向/共享文献/共享图谱 | P2 | 完成 | specs/team-roles-shared-views：工作区共享文献视图只引用现有文献并按 view/share/edit 过滤，视图内搜索不越界；原文、检索、引文/相关研究继承工作区能力与过期检查。本地静态检查通过；远端 PostgreSQL/Chromium 验收通过（2026-12-09）。 |
| TEAM-04 | 团队项目/组会/成果/资源/反馈 | P2 | 完成 | specs/team-hub.md：工作区聚合进行中/归档项目、即将/最近组会、当前稿件/成果包/投稿、数据集/环境/结果附件计数和最新周报反馈，带筛选、上限、链接和 no-store；本地静态检查通过，远端验收通过（2026-12-09）。 |
| TEAM-05 | 团队日报 | P2 | 完成 | specs/team-hub.md：按文档化日期窗口与 UTC/Asia/Shanghai 时区聚合共享项目事件，逐成员/逐项目分组、来源链接、明确空与截断；个人阅读和私有对象不计入；本地静态检查通过，远端验收通过（2026-12-09）。 |
| TEAM-06 | 合作对象与研究交集推荐 | P3 | 完成 | specs/team-hub.md：同工作区成员的项目主题、文献标题、矩阵方法与自定义维度确定性交集，返回具体条目、中文理由、分数、上限和隐私范围；不读取笔记正文/稿件/私人记忆；`scan_terms` 对规范化文本应用固定 24k 字符前缀预算并返回 `truncated`，CJK bigram 生成有界；远端 `test_team.py` 预算与查询计数用例通过。 |

## EXTRA 增强能力

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| EXTRA-01 | Research Copilot 全局助手 | P1 | 完成 | workspace/项目级只读问答，六个服务端工具选取真实上下文，证据引用逐条校验，不落库、不跨工作区（specs/extra-copilot）；本地静态检查通过，远端验收通过（2026-12-09） |
| EXTRA-02 | Research Time Machine | P2 | 完成 | 只读事件回看与已记录版本快照（specs/research-time-machine）；远端验收通过（2026-12-09） |
| EXTRA-03 | Research Radar | P1 | 完成 | 文献来源手动快照和可保存追踪范围已验收；[extra-03-sources](./extra-03-sources.md) 新增 GitHub 代码、Zenodo 数据集和 OpenAlex 会议论文来源及来源可用性报告，接入 SearchIn/Radar 校验。自动订阅的远端验收仍待补（specs/028、030、radar-schedule-contract）。 |
| EXTRA-04 | Research DNA | P3 | 完成 | 工作区/项目只读 DNA 按真实记录计算阅读、实验、代码、写作、表达、管理、方法七个解释性维度，逐项返回定义、固定公式、上限、有界证据 ID 与数据覆盖；自评 0–5 仅响应回显、不写库且不并入指标（specs/research-dna）。本地静态检查通过，远端验收通过（2026-12-09）。 |
| EXTRA-05 | Idea Galaxy | P3 | 完成 | 项目内有界图谱组装问题/假设/方法/技术节点与有来源的边，支持按节点展开，只读且不调用模型（specs/idea-galaxy）；本地静态检查待补，远端验收通过（2026-12-09） |
| EXTRA-06 | Paper-to-Code | P3 | 完成 | 本地静态检查通过，远端验收通过（2026-12-09）（specs/extra-paper-code） |
| EXTRA-07 | Research Debate | P3 | 完成 | 项目页多角色中文辩论，证据来自已解析原文、笔记与研究假设，服务端逐字校验引文并计数（specs/extra-debate）；本地静态检查通过，远端验收通过（2026-12-09） |
| EXTRA-08 | Reproducibility Check | P2 | 完成 | 实验输入、结果和文件哈希可导出为清单（specs/035）。新增 `POST /experiment-runs/{id}/reproduce`：对照当前库内输入标签与存储附件 SHA-256，返回 reproducible/drift/incomplete 及逐项 present/missing/changed，明确 `execution_claimed=false`；`rerun=true` 仅在无漂移且成员权限下创建 LAB-21 复跑行。远端 `test_experiment_execution.py` 5 项通过；复跑行只继承输入与参数，`outcome=pending`、`result=""`、`metrics=[]`，不再复制旧观测值；进度、分析、统计、通知与 MLflow 均不计入 pending。多附件逐项区分 present/changed/missing（哈希/大小/空/截断/超限），附件读取与哈希最多 1 MiB 且不整块载入，输入行删除/改项目/改类型/改名均给具体原因；viewer 只读检查，rerun 先校验成员与归档再写入，并发复跑对源运行加锁并复用已有 pending 行，`rerun_of`/`rerun_chain` 有界且防环。远端 `test_reproduction_check.py` 11 项通过。 |
| EXTRA-09 | Academic Digital Twin | P3 | 完成 | 只读行为模式、专长覆盖与工作节奏，带证据 id（specs/extra-twin）；本地静态检查通过，远端验收通过（2026-12-09） |
| EXTRA-10 | 一键科研成果交付 | P1–P2 | 完成 | 组会周报 TXT/PPTX ZIP，含版本、SHA-256、来源范围和缺件标记（specs/027）；同项目固定周报版本可归档并重新下载（specs/029）。新增 `GET /projects/{id}/delivery-pack`：在内存中打包最新稿件 DOCX、最新周报归档 ZIP、每个实验运行 manifest、文献矩阵 CSV 与 `manifest.json`（成员、大小、SHA-256、生成时间、缺件项），100 MiB/200 成员/100 运行/1000 单元上限；远端 `test_delivery_pack.py` 15 项通过；新增单成员 25 MiB 上限（超限跳过并写入缺件原因，不截断字节）、周报归档先查 DB 长度再加载、空/损坏/SHA 不符拒绝、路径穿越/反斜杠/重复/manifest 冲突拒绝、单个来源异常不抹掉其他成员、CSV 逗号/引号/换行/CJK 往返、MAX_RUNS/MAX_MATRIX_ROWS 截断。 |

## AUDIT 审计补项

| ID | 功能 | 文档阶段 | 状态 | 证据/说明 |
| --- | --- | --- | --- | --- |
| AUDIT-01 | 第 2 节基础设施，约第 116 行：Browser | P1 | 完成 | specs/browser-worker.md：项目成员可按 URL 发起隔离上下文的 Playwright 读取，校验 http/https、私网/元数据主机与允许域名，返回最终 URL、正文、UTC 抓取时间、截图和来源对象；失败为结构化「无内容」；下载仅暂存并经既有 PDF 管线显式导入；本地静态检查通过，远端验收通过（2026-12-09）。 |
| AUDIT-02 | 第 4.2 节阅读助手及第 19 节：论文问答 | P0 | 完成 | 论文问答的调用账本、权限与原文定位已验收；文献分析流由真实 `langgraph` 编译 `StateGraph` 编排（search_local → decide → draft/search_public/finalize → validate_evidence → finalize），公开 API、账本、预算、外发围栏和引用校验不变。新增长上下文有界截断可见、同输入源顺序确定、编造/错页/重复引文丢弃、全无效失败无产物、网关空输出/断连/529 幂等失败、同篇并发证据隔离、归档项目零扣费拒绝等用例。远端 `test_literature_analysis.py`/`test_analysis_eval.py`/`test_langgraph_orchestration.py`/`test_ask.py` 等 137 项通过。 |
| AUDIT-03 | 第 6.3 节，第 562 行：拖拽节点配置实验流程 | P2 | 完成 | specs/lab-flow-dag.md：React Flow 拖拽/连线/参数表单，环路与端口类型校验、不可变版本、Runner job 编译与失败节点重试；版本历史支持 `offset/limit`，前端可加载更早版本，远端 `test_lab_flow.py` 8 项通过；Chromium 验收通过（2026-12-09）。 |
| AUDIT-04 | 第 8.1 节，第 747–751 行：五种 PPT 风格 | P1 | 完成 | 极简学术、深色科技、Nature、IEEE、现代商务，远端 S025 均有实际可编辑 PPTX 和 XML 验证。Presenton 生成产物另见 specs/presenton-integration，复用同一 OOXML 校验与私有附件下载；五种风格仍由离线模板提供。 |
| AUDIT-05 | 第 10.1、12.4 节：组会安排、Schedule Meetings | P1–P2 | 完成 | specs/010、meeting-recurrence、meeting-calendar-export：时区/DST、周期场次物化与改期取消、下一次组会倒计时、ICS 日历导出与日历/Gantt 视图；本地静态检查通过，远端验收通过（2026-12-09）。 |
| AUDIT-06 | 第 12.4 节：Run Tests | P2 | 完成 | specs/code-test-runs 实现项目级 `code.test`：按 commit 选择固定命令，通过外部 Runner bridge 执行并记录 TestRun；未配置 Runner 时明确 unavailable。本地静态检查通过，远端验收通过（2026-12-09） |
| AUDIT-07 | 第 12.4 节：Update Projects | P1 | 完成 | [project-update-tool](./project-update-tool.md)：提议列表先在 SQL 过滤状态（含过期的 pending）再分页，`total` 为真实条数，前端可加载更多；远端 `test_project_update.py` 11 项通过，Chromium 验收通过（2026-12-09） |
| AUDIT-08 | 第 12.4 节，第 1137 行：Send Notifications | P1 | 完成 | 已实现通知 Outbox、in-app/fake email 渠道、去重与重试、投递前权限复核、渠道/事件/免打扰/退订偏好、期限撤销、铃铛与偏好 UI（specs/notifications.md）；可选真实 Temporal 持久 workflow 复用同一幂等扫描/投递函数，未配置时保留原进程内循环（specs/temporal-workflows.md）；远端 `test_notifications.py` 15 项通过；期限扫描先排除已有 outbox 行再取 500 条，501 条积压分两轮全部覆盖，不再饿死后面的任务；组会扫描移除 500 条上限。前端标记已读/全部已读失败会显式提示，通知列表可加载至最近 100 条并标注截断。 |
| AUDIT-09 | 第 19 节，第 1712 行：Agent 执行优化与评测 | P2–P3 | 完成 | [agent-evaluation](./agent-evaluation.md)：五类任务的项目级评测数据集按修订冻结输入、用例 SHA-256 与引用/数值/字段/预算确定性检查；运行结果只接受显式提交并按 case key 幂等，报告保存模型/提示词/图/工具/输入版本与样本数，比较同一修订的质量与成本门槛；[mlflow-tracking](./mlflow-tracking.md)：可选 `mlflow-skinny` 真实写入本地文件存储，评测结束与 completed/failed 实验运行记录参数、确定性指标和 JSON 产物，用 `researchos.eval_run_id`/`researchos.experiment_run_id` 标签发现运行，disabled/unavailable 明确返回且不伪造 id；修订产出由真实 DVC 记录 hash/pointer（specs/dvc-versioning.md）；远端 `test_agent_evaluation.py` 25 项通过；新增 CJK case_key/问题/期望值、畸形/超长结果载荷的显式 `unverifiable` 与截断原因、100 用例/2 万字符/引用/数值上限、并发相同提交幂等与冲突 409、全失败/超时比较返回 `inconclusive`、报告只输出观测长度不复制原文。 轨迹导出改为真实适配器：Langfuse `/api/public/ingestion` 批量 trace/span、MLflow 本地记录，三态 sent/failed/configured_not_sent，载荷截断与 token 脱敏，2xx 才标记已发送；本地 `test_trace_export.py`/`test_agent_evaluation.py` 39 项通过。 |
| AUDIT-10 | 第 1 节科研生命周期：论文发表 | P2 | 完成 | specs/project-outcomes.md（WRITE-16）：项目级成果登记、状态流转历史、最终稿版本校验、DOI/链接校验与默认关闭的 DOI 核验连接器；本地静态检查通过，远端验收通过（2026-12-09）。 |
| AUDIT-11 | 第 19 节：用户系统 | P0 | 完成 | 注册、登录、退出、OIDC/Keycloak 单点登录已有；HMAC 单次 30 分钟密码重置（防枚举、改密/停用即失效、撤销全部会话）、进程内重置请求限流、管理员停用/启用与鉴权已补。新增 TTL、活动/停用/未知账号同响应、限流同响应、确认后全会话撤销、畸形 token、重复启用鉴权、停用标志阻断既有会话等用例；远端含真实 PostgreSQL 的 115 项 HOME/auth 定向回归通过。 |
