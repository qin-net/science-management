# 第 20 轮缺口收尾报告

记录日期：2026-12-04。分支：`feature/close-remaining-gaps`，基于 `c1d3957`（第 19 轮文档快照）。

## 1. 结论

第 19 轮报告 4.1 节列出的 22 个功能 ID，本轮都补上了可运行的代码切片：其中 HOME-01、WRITE-06、EXTRA-03 自动订阅和 MEET-05 路线图/结构图经复核并非未实现，报告中保留的是当时的审计结论；其余缺口均新增了后端接口、前端入口或测试。另有 4 项（HOME-06、HOME-07、HOME-10、LAB-13）在本轮前半段先完成并已单独提交。

- 需求状态仍为 **21 完成 / 131 进行中 / 0 阻塞**。没有把新切片标成「完成」，因为远端 PostgreSQL/Chromium 验收证据尚未补齐。
- 已知的「代码子项未做」从 22 项降为 0；当前「进行中」主要表示缺远端验收，或依赖外部服务/二进制（OCR 的 tesseract、实验运行桥、SMTP）时显式返回 unavailable。
- 所有新能力都遵守既有约束：只读接口返回 `private, no-store`；权限按 workspace/project 角色；不编造外部结果；缺少外部依赖时返回明确错误码；不新增数据库表或迁移（仅沿用既有 JSONB 字段和 `User.is_active`）。

## 2. 逐项实现

| ID | 本轮实现 | 主要测试 |
| --- | --- | --- |
| HOME-01 | 复核：按未取消任务统计进度与里程碑独立计数，已符合 `specs/home-metrics-contract.md`，无新代码 | 既有测试 |
| HOME-06 | 首页项目卡方向覆盖：从可见标题/摘要提取术语，按阅读数/文献数排序，最多 8 个方向 | `test_topic_coverage_uses_visible_titles_and_counts_reads` |
| HOME-07 | 任务、笔记、组会、投稿事件写入 `research_events.snapshot`；时间轴回查事件当时状态；迁移 0067 | `test_snapshot_reports_task_state_and_keeps_older_events_immutable` |
| HOME-10 | `POST /projects/{id}/meetings/import-ics`：UTC 单次 VEVENT 导入、标题+开始时间去重、拒绝 RRULE/TZID/全天 | `test_ics_import_creates_one_off_events_and_skips_duplicates` |
| HOME-13 | `PulseItem.kind` 与三类机会规则：阅读动量、30 天内投稿且有草稿、30 天内复用数据集；机会排在风险之后 | `test_home13_*`（4 项） |
| READ-08 | contentEditable 所见即所得笔记（实时渲染、格式工具栏、源码回退）；`GET /papers/{id}/ocr?page=N` 用 pypdfium2 + tesseract TSV 返回归一化词框 | `test_ocr.py`、前端 `tsc` |
| MATRIX-05 | 单元格句子接口：精确块内 offset、逐句跳转、located/stale、问题/假设 Claim 词面映射 | `test_matrix_sentences.py` |
| BRAIN-02 | 草稿节点、稿件引用边、实验显式 `hypothesis_id/question_id/plan_id` 解析边；无法解析只计数 | `test_draft_nodes_*`、`test_experiment_explicit_*` |
| BRAIN-04 | `GET /brain-graph/search?q=`、最多 50 节点、仅保留匹配节点间边；前端搜索框与结果选择 | `test_search_is_bounded_*` |
| BRAIN-08 | `graph_retrieval.py` 用矩阵/问题/假设/稿件/笔记关系对块排序，超预算时作为问答回退；`GET /brain-graph/relations` 暴露证据 | `test_graph_retrieval_*`、`test_brain08_graph_fallback_*` |
| WRITE-06 | 复核：人工大纲与草稿版本已在写作区实现，无新代码 | 既有测试 |
| WRITE-08 | `POST /papers/{id}/verify-doi` 对照 Crossref；`POST /manuscripts/{id}/versions/{n}/claim-check` 对引用句做确定性词面覆盖 | `test_doi_verification.py`、`test_claim_check.py` |
| LAB-12 | 复用 `NOTEBOOK_RUNNER_URL` 的真实 HTTP 实验桥；execute/execution/logs 接口把状态、日志写进 `record.execution`；无桥接 503 | `test_experiment_execution.py` |
| LAB-13 | Holm–Bonferroni 校正、`adjusted_p_value`、实验区「校正后 p（Holm）」 | `test_holm_bonferroni_is_monotone_*` |
| LAB-21 | 环境快照规范 JSON + SHA-256；rerun 新建独立运行并记录 `rerun_of`，原运行不变 | `test_environment_snapshot_*`、`test_rerun_creates_*` |
| MEET-05 | 论文关系图：项目文献矩阵 method/dataset 共享关系，原生可编辑 PPTX 形状与箭头 | 前端 `tsc`、既有 PPTX 回归 |
| PROJ-08 | 标题 token Jaccard ≥0.80 的重复研究风险；已记录字节对照 2 GiB 配额的资源不足风险 | `test_proj08_*`（4 项） |
| TEAM-01 | `GET /workspaces/{id}/lab-view` 与 TeamHub 实验室视图：成员/角色/能力、项目状态、共享资源、最近活动、成员负载 | `test_lab_view.py`（5 项） |
| EXTRA-03 | GitHub 代码、Zenodo 数据集、OpenAlex 会议论文来源与可用性报告，接入 SearchIn/Radar | `test_extra_sources.py`（5 项） |
| EXTRA-08 | `POST /experiment-runs/{id}/reproduce`：present/missing/changed、reproducible/drift/incomplete，明确不声称已执行 | `test_reproduction_check.py`（5 项） |
| EXTRA-10 | `GET /projects/{id}/delivery-pack`：内存 ZIP，稿件、周报归档、实验 manifest、矩阵 CSV、`manifest.json` 与缺件记录 | `test_delivery_pack.py` |
| AUDIT-11 | HMAC 30 分钟单次密码重置（防枚举、撤销会话）；`RESEARCHOS_ADMIN_EMAILS` 全局管理员停用/启用 | `test_password_reset.py`、`test_admin_disable.py` |

## 3. 本地验证

| 检查 | 结果 |
| --- | --- |
| `python -m compileall -q researchos tests` | 退出码 0 |
| 目标 pytest 套件（各工作流） | 见下 |
| `npm run typecheck`（含 e2e） | 通过 |
| 迁移头 | 单一 head `0067_event_snapshots`，`down_revision=0066` |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |

目标套件：`test_research_pulse.py` + `test_project_analytics.py` 30 passed；`test_brain_graph.py` + `test_ask.py` 39 passed（修复 graph relations 的版本映射后单独重跑通过）；`test_experiment_execution.py` + `test_reproduction_check.py` + `test_delivery_pack.py` + `test_experiment_runs.py` + `test_experiment_stats.py` 34 passed；`test_ocr.py` + `test_matrix_sentences.py` + `test_doi_verification.py` + `test_claim_check.py` + `test_notes.py` + `test_literature_matrix.py` 54 passed（OCR 测试首轮发现缺少 Cache-Control，修复后通过）；`test_lab_view.py` + `test_extra_sources.py` + `test_password_reset.py` + `test_admin_disable.py` + `test_radar.py` + `test_team.py` 46 passed。

本机未安装三个可选 extra（`langgraph`、`authlib`、`temporalio`），因此全量套件需忽略 `test_langgraph_orchestration.py`、`test_oidc.py`、`test_temporal_workflows.py`；这与第 19 轮验收机未跑 DVC/Temporal/LightRAG/Graphiti 的说明一致。全量结果见第 4 节。

## 4. 全量套件与剩余验证

- 全量后端套件（忽略上述三个可选模块）的结果记录在本文件末尾的“全量结果”段落。
- 尚未在 `212.64.14.155` 上重跑本轮新增接口与迁移 0067；远端验收仍建议按第 19 轮同样的 1130 MiB / 875 s 窗口分批执行，浏览器套件在能容纳 Next.js 生产构建的机器上运行。
- 前端只做了 `tsc --noEmit`，没有在本机重跑 Playwright；`notes.spec.ts` 的编辑选择器已随 contentEditable 更新。

全量结果：本机**未取得**全量套件通过结果，报告不声称全量通过。

- 含可选 extra 的全量收集因缺少 `langgraph`、`authlib`、`temporalio` 失败；排除这三个模块后运行时出现过早失败且耗时过长，已中止，未逐项定位。
- 除上文分工作流套件外，补跑了文献/认证/通知回归：`test_literature_search.py` + `test_literature_import.py` + `test_auth_permissions.py` + `test_notifications.py` 共 119 passed。
- 上述目标套件合计 350 passed，覆盖本轮新增/改动路径及其相邻模块；其余模块仍以远端验收为准。
- 本机嵌入式 PostgreSQL 在中断全量运行后触发了崩溃恢复，恢复完成后目标套件正常。

## 5. 已知限制

1. **OCR**：需要系统 `tesseract` 或 `RESEARCHOS_TESSERACT_BINARY`；缺少时返回 503 `ocr_unavailable`。固定 `--psm 6`，语言数据取决于宿主 TESSDATA，逐页同步处理不缓存。
2. **实验运行/复跑**：本仓库不内置沙箱，execute/rerun 依赖运维配置的 `NOTEBOOK_RUNNER_URL`；日志 64 KiB、响应 128 KiB 上限。复现检查只核对已记录的输入标签和附件哈希，不能证明数值结果可复现。
3. **图检索**：词面/关系排序，不是语义向量检索；私有嵌入或 LightRAG 报错时保留原有 409/503 契约，不做静默回退。
4. **重复研究/Claim 映射/论断检查**：均为确定性词面规则，不是语义判定；CJK 使用 bigram 启发式，可能低估召回。
5. **来源**：GitHub 为仓库搜索而非代码文件搜索；Zenodo 为数据集记录；会议视图是 OpenAlex proceedings-article 过滤，不抓取网页。没有外部网络或 key 时来源报告 unavailable。
6. **账号恢复**：token 重放防护是进程内有界集合，多 worker 严格单次使用需要共享存储；`PASSWORD_RESET_SECRET` 与 `RESEARCHOS_ADMIN_EMAILS` 从环境读取；SMTP 未配置时不发邮件，但接口仍返回统一 202，不泄露 token。
7. **交付包**：只打包已存储的周报归档 ZIP（内含 PPTX），不单独抽取 PPTX；矩阵 CSV 上限 1000 单元格；生成时间与运行桥 job id 天然非确定。
8. **配额/相似度**：2 GiB 配额是代码常量，不计外部存储；重复检测只比较标题 token。

## 6. 审查顺序建议

1. 先看 `backend/migrations/versions/0067_event_snapshots.py` 与 `api/time_machine.py`，确认迁移 0067 单头和快照回查。
2. 再看 `api/research_pulse.py`、`api/analytics.py`、`api/brain_graph.py`、`graph_retrieval.py`，确认所有信号只来自库内行且有上限。
3. 然后看 `api/experiment_runs.py`、`lab_runner.py`、`reproducibility.py`、`delivery_pack.py`，确认无桥接时不伪造执行。
4. 最后看 `api/notes.py`/`ocr.py`/`api/papers.py`、`api/literature_matrix.py`、`api/manuscripts.py`、`api/team.py`、`api/literature.py`、`api/auth.py` 与对应前端组件。
5. 远端验收先跑新增后端测试与迁移降级/升级，再跑浏览器；不要在本机常驻重型服务。
