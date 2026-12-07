# 规格目录（SDD）

本目录是 ResearchOS 的规格来源。流程要求见 `PROMPT.md` 任务 2026-10-30-2：**任何编码前先写或更新规格**，实现偏离时先改规格和决策记录，阶段结束记录验收证据。

| 文件 | 作用 |
| --- | --- |
| [REQUIREMENTS.md](./REQUIREMENTS.md) | 需求映射表：每个功能 ID 的阶段、状态、证据 |
| [DECISIONS.md](./DECISIONS.md) | 技术决策记录，含偏离开发文档的原因 |
| [DEVELOPMENT-DAG.md](./DEVELOPMENT-DAG.md) | 子任务依赖、冲突、并行批次、会话和合并步骤 |
| [task-graph.toml](./task-graph.toml) | 可供 `scripts/spec_graph.py` 验证和 dry-run 的子任务清单 |
| [mobile-flutter-client.md](./mobile-flutter-client.md) | Flutter Android 客户端：Web 核心流程的 APK 化代码、接口、验收与非目标 |
| [round-nineteen-integration-report.md](./round-nineteen-integration-report.md) | 第 19 轮 OSS 集成：组件清单、远端验收证据、未完成项与审查顺序 |
| [round-twenty-gap-report.md](./round-twenty-gap-report.md) | 第 20 轮缺口收尾：22 项未实现子项的实现、测试、限制与远端验收建议 |
| [000-foundation.md](./000-foundation.md) | 阶段 0：工程底座 |
| [001-p0-workspace-paper-import.md](./001-p0-workspace-paper-import.md) | P0.1 / P0.2：工作区与 PDF 导入纵向切片 |
| [002-p0-literature-search.md](./002-p0-literature-search.md) | P0.3：文献检索（arXiv、OpenAlex、Crossref）与元数据导入 |
| [pubmed-source.md](./pubmed-source.md) | P1：按需选择 PubMed 来源 |
| [dblp-source.md](./dblp-source.md) | P1：按需选择 DBLP 来源 |
| [semantic-scholar-source.md](./semantic-scholar-source.md) | P1：按需选择 Semantic Scholar 来源 |
| [ieee-acm-sources.md](./ieee-acm-sources.md) | P2：IEEE Xplore 元数据与 ACM Digital Library（Crossref 10.1145）视图（LIT-07） |
| [multi-round-search.md](./multi-round-search.md) | P1：研究问题驱动的有界多轮检索、跨轮去重与出处、模型回退（LIT-09） |
| [citation-network.md](./citation-network.md) | P1：项目文献引文网络 |
| [related-research.md](./related-research.md) | P1：同作者、同主题与关键论文推荐 |
| [003-p0-notes-annotations.md](./003-p0-notes-annotations.md) | P0.4（第一部分）：笔记与带来源的批注 |
| [004-p0-tasks.md](./004-p0-tasks.md) | P0.5（第一部分）：项目任务与看板 |
| [005-p0-cockpit.md](./005-p0-cockpit.md) | P0.6：最小驾驶舱（工作区总览） |
| [006-p0-citation-export.md](./006-p0-citation-export.md) | P0.7：引用导出（BibTeX、RIS） |
| [007-p0-cited-qa.md](./007-p0-cited-qa.md) | P0.8：带出处的文献问答（接入 Anthropic 模型） |
| [008-p0-paper-summary.md](./008-p0-paper-summary.md) | P0.9：单篇文献的核心贡献总结 |
| [009-p0-cockpit-reading-activity.md](./009-p0-cockpit-reading-activity.md) | 驾驶舱的阅读覆盖与 14 天活动 |
| [010-p0-meetings.md](./010-p0-meetings.md) | 组会登记与倒计时 |
| [meeting-recording.md](./meeting-recording.md) | P2/P3：同意后录音、发言人区分、实时纪要/重点标记与虚拟导师追问（MEET-07/08/09/12） |
| [media-asr-tts.md](./media-asr-tts.md) | P2/P3：可替换的真实 ASR/TTS 媒体管线：本地 WhisperX、自建 FunASR HTTP、自建 CosyVoice HTTP 与配置选择 |
| [meeting-calendar-export.md](./meeting-calendar-export.md) | HOME-10：组会日历导出（RFC 5545） |
| [meeting-experiment-charts.md](./meeting-experiment-charts.md) | P2：组会实验性能图与 Loss 曲线（MEET-04） |
| [meeting-ppt-import.md](./meeting-ppt-import.md) | P2：PPTX/文稿导入、逐页模拟提问与证据引用（MEET-11） |
| [011-p0-annotation-ranges.md](./011-p0-annotation-ranges.md) | 块内区间批注 |
| [012-p0-block-translation.md](./012-p0-block-translation.md) | P0.10：按文本块的段落翻译 |
| [013-p0-motivation-analysis.md](./013-p0-motivation-analysis.md) | P0.11：单篇文献的动机分析 |
| [014-p0-translation-glossary.md](./014-p0-translation-glossary.md) | P0.10 续：项目术语表 |
| [015-p0-task-drafts.md](./015-p0-task-drafts.md) | P0.5 续：AI 任务草案 |
| [016-p0-natural-language-search.md](./016-p0-natural-language-search.md) | P0.3 续：自然语言检索 |
| [017-p0-user-memory.md](./017-p0-user-memory.md) | P0.12：用户记忆 |
| [018-p0-paper-figures.md](./018-p0-paper-figures.md) | P0 阅读器：原文图表、图注与页码 |
| [019-p1-agent-foundation.md](./019-p1-agent-foundation.md) | P1.1：Agent 运行、证据和产物底座 |
| [020-p1-literature-analysis.md](./020-p1-literature-analysis.md) | P1.2 首版：可推进、可恢复的项目内文献分析 |
| [021-p1-literature-matrix.md](./021-p1-literature-matrix.md) | P1.3 第一切片：固定维度文献对照矩阵 |
| [matrix-custom-dimensions.md](./matrix-custom-dimensions.md) | P1.3 续：项目自定义矩阵维度（MATRIX-02） |
| [022-p1-research-questions.md](./022-p1-research-questions.md) | P1.3：研究问题与可证伪假设 |
| [023-p1-research-plans.md](./023-p1-research-plans.md) | P1.3：版本化研究方案 |
| [024-p1-writing-workspace.md](./024-p1-writing-workspace.md) | P1.4：可追溯写作工作区（人工切片） |
| [manuscript-format-check.md](./manuscript-format-check.md) | WRITE-11：稿件图表与格式规范检查（确定性 lint） |
| [manuscript-latex.md](./manuscript-latex.md) | WRITE-03/04：LaTeX 版本、离线检查、编译不可用状态、BibTeX/公式补全与模板切换 |
| [write-quality-report.md](./write-quality-report.md) | WRITE-09 / WRITE-13：结构、逻辑、创新与全文一致性检查，结构化质量报告与客户端复查状态 |
| [writing-polish.md](./writing-polish.md) | P1：稿件选区的学术润色与中英翻译（WRITE-07） |
| [writing-richtext.md](./writing-richtext.md) | WRITE-01：结构化富文本块（标题/段落/表格/图片/公式/引用/证据）与版本化保存 |
| [write-collab-comments.md](./write-collab-comments.md) | P2：版本级稿件批注与 Yjs/Tiptap 文档房间、轮询回退和快照（WRITE-02） |
| [write-submission.md](./write-submission.md) | P2：投稿目标、确定性投稿检查、审稿意见映射与回复信（WRITE-14） |
| [025-p1-weekly-report.md](./025-p1-weekly-report.md) | P1.5：基于项目事件的可编辑周报 |
| [026-p1-meeting-pptx.md](./026-p1-meeting-pptx.md) | P1.5：离线组会 PPTX |
| [presenton-integration.md](./presenton-integration.md) | P1：Presenton 自托管生成、轮询、可编辑 PPTX 私有存储（MEET-03/AUDIT-04） |
| [meeting-intelligence.md](./meeting-intelligence.md) | P2/P3：组会记录提议抽取与回答 rubric 诊断（MEET-10、MEET-13） |
| [027-p1-delivery-bundle.md](./027-p1-delivery-bundle.md) | P1.6：可核对的组会成果包 |
| [028-p1-literature-radar.md](./028-p1-literature-radar.md) | P1.6：文献 Radar 手动快照 |
| [029-p1-delivery-archive.md](./029-p1-delivery-archive.md) | P1.6：版本化组会成果包归档 |
| [030-p1-radar-tracked-scopes.md](./030-p1-radar-tracked-scopes.md) | P1.6：Radar 可复用追踪范围 |
| [031-p1-radar-home.md](./031-p1-radar-home.md) | P1.6：首页工作区 Radar 摘要 |
| [032-p2-experiment-runs.md](./032-p2-experiment-runs.md) | P2.1：外部实验运行登记 |
| [033-p2-experiment-input-versions.md](./033-p2-experiment-input-versions.md) | P2.1：数据集与环境版本目录 |
| [034-p2-experiment-artifacts.md](./034-p2-experiment-artifacts.md) | P2.1：实验结果附件与 SHA-256 |
| [035-p2-experiment-manifest.md](./035-p2-experiment-manifest.md) | P2.1：外部实验清单导出 |
| [036-p2-experiment-metrics.md](./036-p2-experiment-metrics.md) | P2.3：外部实验指标与两次对比 |
| [experiment-statistics.md](./experiment-statistics.md) | P2：实验指标的 Welch/Mann–Whitney 统计检验（LAB-13 续） |
| [experiment-progress.md](./experiment-progress.md) | HOME-05：活跃项目的实验运行进度聚合与首页监控面板 |
| [experiment-protocols.md](./experiment-protocols.md) | P2：版本化结构化实验协议、训练配置与固定样例评价模板（LAB-04、LAB-05） |
| [lab-automl-search.md](./lab-automl-search.md) | P2：有界超参搜索、Optuna 适配/回退、AutoML 候选、主动学习与预算预警（LAB-14..17） |
| [037-p1-literature-agent-two-tools.md](./037-p1-literature-agent-two-tools.md) | P1.2：文献 Agent 的本地 PDF 与公开搜索 |
| [038-p1-analysis-history.md](./038-p1-analysis-history.md) | P1.2：项目页分析历史分页与状态反馈 |
| [039-p0-project-materials.md](./039-p0-project-materials.md) | P0：项目资料关联视图 |
| [040-p0-literature-ranking.md](./040-p0-literature-ranking.md) | P0：文献语义排序与质量筛选 |
| [041-p0-s3-paper-storage.md](./041-p0-s3-paper-storage.md) | P0：PDF 与解析图像的 S3 对象存储 |
| [redis-coordination.md](./redis-coordination.md) | 基础设施：可选 Redis 分布式租约、滑动窗口限流、短缓存与健康检查 |
| [042-p1-task-timeline.md](./042-p1-task-timeline.md) | P1：任务时间轴、甘特图与日历（PROJ-03） |
| [043-p0-pdf-annotation-geometry.md](./043-p0-pdf-annotation-geometry.md) | P0 PDF 画布选区批注（READ-08） |
| [044-p0-private-paper-retrieval.md](./044-p0-private-paper-retrieval.md) | P0 私有全文与长文问答（READ-21、BRAIN-08） |
| [ragflow-retrieval.md](./ragflow-retrieval.md) | P2：RAGFlow 项目数据集、文档解析、检索与块映射（BRAIN-08/READ-21） |
| [045-p0-paperqa-adapter.md](./045-p0-paperqa-adapter.md) | P0 PaperQA2 文献问答与版本化引用（READ-21） |
| [lightrag-retrieval.md](./lightrag-retrieval.md) | P1 可选 LightRAG 项目级检索后端、确定性块映射与问答回退（BRAIN-08） |
| [046-p0-task-dependencies.md](./046-p0-task-dependencies.md) | P0 前置任务、AI 草案接受与首页待办（HOME-03） |
| [matrix-trend-timeline.md](./matrix-trend-timeline.md) | P1 文献矩阵趋势与技术演进时间线（MATRIX-03） |
| [literature-comparison.md](./literature-comparison.md) | P1 基于矩阵单元格的多篇论文对比与条件可比性判断（READ-18） |
| [matrix-related-work.md](./matrix-related-work.md) | P1 由所选矩阵单元格生成 Related Work 初稿（MATRIX-04） |
| [047-p1-experiment-design.md](./047-p1-experiment-design.md) | P1：单篇文献的实验设计分析（READ-13） |
| [047-p1-reproducibility-guide.md](./047-p1-reproducibility-guide.md) | P1：单篇文献的复现指南、逐字引用校验与缺失信息清单（READ-17） |
| [home-next-steps.md](./home-next-steps.md) | HOME-09：首页规则派生的下一步科研建议 |
| [research-pulse.md](./research-pulse.md) | HOME-13：工作区 Research Pulse 确定性风险信号、可选 AI 解释与会话内反馈 |
| [047-p2-mock-review-committee.md](./047-p2-mock-review-committee.md) | P2 模拟审稿委员会（WRITE-12） |
| [047-p3-tensor-formula.md](./047-p3-tensor-formula.md) | P3：单篇文献的张量维度与公式推导（READ-20） |
| [read-formula-detect.md](./read-formula-detect.md) | P1：当前解析版本的公式识别、定位与聚焦 AI 解释（READ-03） |
| [auto-survey.md](./auto-survey.md) | P1 基于选定已解析文献的自动综述与证据核对（LIT-13） |
| [047-p1-lab-opportunity.md](./047-p1-lab-opportunity.md) | P1：研究方向、空白与候选问题、机会报告（LAB-01/02/03） |
| [lab-notebook-runner.md](./lab-notebook-runner.md) | P2：Notebook、外部 Runner 接缝与 GPU 资源记录（LAB-08/09/11） |
| [jupyterhub-runner.md](./jupyterhub-runner.md) | P2：真实 JupyterHub/Jupyter Server 客户端与 Notebook 执行（LAB-08/09） |
| [lab-code-workspace.md](./lab-code-workspace.md) | P2：项目代码工作区、不可变版本、AI 代码助手与 Git 补丁导出（LAB-06/07/10） |
| [lab-flow-dag.md](./lab-flow-dag.md) | P2/P3：React Flow 实验流程 DAG、校验与版本、编译 seam、数字孪生、有界自动循环（LAB-18/19/20/22） |
| [code-test-runs.md](./code-test-runs.md) | P2：通过外部 Runner 执行项目已有测试并记录 TestRun（AUDIT-06 / `code.test`） |
| [agent-evaluation.md](./agent-evaluation.md) | P2–P3：五类任务的可冻结评测集、显式结果、确定性评分、报告与同版本前后比较（AUDIT-09） |
| [mlflow-tracking.md](./mlflow-tracking.md) | P2：可选的真实 MLflow 评测/实验追踪，本地文件存储、标签发现与显式 disabled/unavailable 状态（AUDIT-09 续） |
| [paperagent-integration.md](./paperagent-integration.md) | P1：PaperAgent 外部固定提交自主研究服务、项目绑定运行、真实状态/结果导入与来源（WRITE-05） |
| [dvc-versioning.md](./dvc-versioning.md) | P2：真实 DVC 本地版本化，实验数据集/附件/评测修订的 hash 与 pointer（LAB-21、LAB-12、AUDIT-09） |
| [temporal-workflows.md](./temporal-workflows.md) | P3：真实 Temporal 持久通知 workflow、activities、worker/client 入口、回退与本地栈（AUDIT-08、LAB-18） |
| [research-time-machine.md](./research-time-machine.md) | P2：研究时间机器，只读事件回看与版本快照（EXTRA-02） |
| [read-citations.md](./read-citations.md) | P1：参考文献条目、正文引文识别与确定性匹配，可选 GROBID（READ-05） |
| [project-outcomes.md](./project-outcomes.md) | P2：论文发表与成果登记、状态历史与 DOI/链接（WRITE-16） |
| [extra-copilot.md](./extra-copilot.md) | P1：Research Copilot 全局助手，工作区/项目级只读问答与证据引用（EXTRA-01） |
| [extra-debate.md](./extra-debate.md) | P3：研究辩论，多角色中文辩论与服务端逐字证据校验（EXTRA-07） |
| [reading-speech.md](./reading-speech.md) | P1：PDF 阅读器文本块语音朗读（READ-09） |
| [read-bilingual.md](./read-bilingual.md) | P1：按解析块对齐的全文双语对照与缺失译文生成（READ-07） |
| [reading-mindmap.md](./reading-mindmap.md) | P1：按章节或页码生成的文献结构思维导图（READ-16） |
| [read-method-animation.md](./read-method-animation.md) | P3：标准方法模板配置、逐字证据、React Flow/SVG 步骤播放（READ-19） |
| [limitations-analysis.md](./limitations-analysis.md) | P1：单篇文献的局限与潜在方向，作者陈述与 AI 推断分组（READ-15） |
| [read-experiment-data.md](./read-experiment-data.md) | P1：单篇文献的实验数据抽取，表格/数值逐字校验与图中估读标注（READ-14） |
| [extra-paper-code.md](./extra-paper-code.md) | P3：论文到代码草稿，逐字核验依据、补全假设与可核验结果分离（EXTRA-06） |
| [submission-deadline.md](./submission-deadline.md) | P1 投稿目标与首页下一次投稿倒计时（HOME-11） |
| [idea-galaxy.md](./idea-galaxy.md) | P3 项目内技术/问题/方法组合/假设图谱，可展开且有来源（EXTRA-05） |
| [research-capability-profile.md](./research-capability-profile.md) | P3 首页科研能力画像：可解释维度、样本口径与数据不足状态（HOME-12） |
| [research-dna.md](./research-dna.md) | P3 Research DNA：七个解释性维度、固定公式与上限、证据回查与仅响应自评（EXTRA-04） |
| [extra-twin.md](./extra-twin.md) | P3 学术数字孪生：只读行为模式、专长覆盖与工作节奏，带证据 id（EXTRA-09） |
| [daily-report.md](./daily-report.md) | P1 AI 科研日报：按事件生成并校验来源（HOME-02） |
| [brain-project-memory-decisions.md](./brain-project-memory-decisions.md) | P1 项目记忆与决策记忆、长期复查提醒（BRAIN-07、BRAIN-10） |
| [brain-research-graph.md](./brain-research-graph.md) | P1 统一科研对象与关系图谱、2D 图谱与表格（BRAIN-01、BRAIN-03、BRAIN-04） |
| [graphiti-temporal-graph.md](./graphiti-temporal-graph.md) | P1/P2 可选 Graphiti 时态知识图谱、真实对象 episode 与 Neo4j 后端（BRAIN-01、BRAIN-08） |
| [brain-conflict-checks.md](./brain-conflict-checks.md) | P2/P3 稿件数字一致性、引用证据、实验冲突与跨论文矛盾候选（BRAIN-11/12/13/14） |
| [brain-star-map.md](./brain-star-map.md) | P3 3D 知识星图与 2D/列表切换、复用同一图谱接口（BRAIN-05） |
| [task-dependencies-contract.md](task-dependencies-contract.md) | P1 任务依赖图与里程碑版本实施契约（PROJ-04） |
| [project-analytics.md](./project-analytics.md) | P1 项目进度统计与确定性风险规则（PROJ-05、PROJ-08 部分） |
| [project-goal-planning.md](./project-goal-planning.md) | P1–P2 目标分期草案与进度调整建议（PROJ-06、PROJ-07） |
| [team-roles-shared-views.md](./team-roles-shared-views.md) | P2 科研角色/细粒度能力/外部有效期（TEAM-02）与共享文献授权视图（TEAM-03） |
| [team-hub.md](./team-hub.md) | P2 团队协作中心、团队日报与合作推荐（TEAM-04、TEAM-05、TEAM-06） |
| [lab-view.md](./lab-view.md) | P2 只读实验室视图：成员/角色、项目状态、共享资源、最近活动与成员负载（TEAM-01） |
| [extra-03-sources.md](./extra-03-sources.md) | P1 GitHub 代码、Zenodo 数据集与 OpenAlex 会议论文来源及可用性报告（EXTRA-03） |
| [password-reset-admin-disable.md](./password-reset-admin-disable.md) | P0 HMAC 密码重置与环境配置的全局管理员停用/启用（AUDIT-11） |
| [brain-experiment-memory.md](./brain-experiment-memory.md) | P2 实验记忆：复用项目记忆行、关联真实实验运行/版本、长期复查提醒与证据链接（BRAIN-09） |
| [notifications.md](./notifications.md) | P1 通知中心：PostgreSQL Outbox、站内/可选邮件渠道、去重、权限复核与免打扰（AUDIT-08） |
| [browser-worker.md](./browser-worker.md) | P1 受约束的 Playwright 网页读取、SSRF 策略、截图与下载导入（AUDIT-01） |
| [project-update-tool.md](./project-update-tool.md) | P1 统一项目更新、乐观并发、授权策略与待确认提议（AUDIT-07） |
| [write-experiment-consistency.md](./write-experiment-consistency.md) | WRITE-10：稿件数字、表格、跨章节数字与图表编号的实验数据一致性报告（可选 AI 定性审查） |
| [keycloak-oidc.md](./keycloak-oidc.md) | P0：Keycloak / OpenID Connect 单点登录，授权码+PKCE、JWKS/ID Token 校验与外部身份表（AUDIT-11） |
| [spikes/](./spikes/) | 上游候选验证记录（版本、许可、实测结果、失败情况） |

## 状态词

| 状态 | 含义 |
| --- | --- |
| 未做 | 没有实现 |
| 进行中 | 有部分实现，验收未全部通过 |
| 完成 | 全部验收标准有证据；证据写在规格或映射表中 |
| 实验 | 隔离原型，不进入默认流程 |
| 阻塞 | 缺条件才能继续，写明缺什么 |

| 文件 | 作用 |
| --- | --- |
| [analysis-eval-contract.md](./analysis-eval-contract.md) | P1：文献 Agent 工具选择与证据评测契约 |
| [langgraph-orchestration.md](./langgraph-orchestration.md) | P1：文献分析流由真实 LangGraph `StateGraph` 编排（AUDIT-02） |
| [claim-evidence-contract.md](./claim-evidence-contract.md) | P1：稿件论断与原文证据契约（WRITE-08） |
| [home-metrics-contract.md](./home-metrics-contract.md) | P0：驾驶舱进度与阅读覆盖契约（HOME-01/06） |
| [home-writing-progress.md](./home-writing-progress.md) | P1：工作区写作进度（HOME-04） |
| [lab-runner-contract.md](./lab-runner-contract.md) | P2：固定实验复跑验收契约（LAB-12） |
| [manuscript-export-contract.md](./manuscript-export-contract.md) | P1：已保存稿件的 DOCX、PDF 与 TEX 导出（WRITE-15） |
| [meeting-gantt-contract.md](./meeting-gantt-contract.md) | P1：组会甘特图快照契约（MEET-05） |
| [meeting-pptx-themes.md](./meeting-pptx-themes.md) | P1：组会 PPTX 五种主题（MEET-06） |
| [meeting-project-diagrams.md](./meeting-project-diagrams.md) | P1：组会项目路线图与任务依赖图（MEET-05） |
| [meeting-recurrence.md](./meeting-recurrence.md) | P0：有时区的组会和周期场次（HOME-10） |
| [pdf-structure-contract.md](./pdf-structure-contract.md) | P0：Docling 结构识别验收契约（READ-02） |
| [radar-schedule-contract.md](./radar-schedule-contract.md) | P1：文献雷达定时订阅契约（EXTRA-03） |
| [read-summary-contract.md](./read-summary-contract.md) | P0：核心贡献总结的缓存与多篇契约（READ-11） |
| [reading-cross-block-contract.md](./reading-cross-block-contract.md) | P0：跨文本块选区（READ-08） |
| [reading-notes-format-contract.md](./reading-notes-format-contract.md) | P0：笔记格式契约（READ-08） |

只有有验收证据才能标“完成”。部分子项完成的功能 ID 标“进行中”，并写明完成了哪一部分。

## 每份规格的必备章节

1. 问题、目标、范围/非目标、需求映射
2. 用户场景与行为（流程、页面/API、状态变化、空/加载/失败状态、角色权限）
3. 数据与接口（实体、迁移、API 契约、外部服务版本/配置）
4. 验收标准（Given/When/Then，覆盖成功、异常、权限、数据一致性）
5. 技术决策与风险
6. 实施计划与完成定义
7. 验收证据（阶段结束时填写：实际命令与结果）

## 检查

`scripts/check_requirements.py` 校验开发文档中的每个功能 ID 都出现在映射表里，且状态词合法，防止需求被悄悄删掉。

增改编号规格或需求时，用 `python scripts/spec_graph.py --check` 检查任务图覆盖。
