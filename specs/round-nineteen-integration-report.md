# 第 19 轮开源能力集成：验收与交接报告

- 日期：2026-12-04
- 代码：`main` @ `5981417`（集成合并 `97be5ca`，分支 `integration/round-thirteen` 的 `8993f47..3e68c41`）
- 远端验收机：`212.64.14.155`（3.6 GB RAM，40 GB 磁盘，验收窗口 1130 MiB / 875 s）
- 结论：**功能代码并未全部完成：22 个功能 ID 仍有明确的未实现子项（见 4.1），其余「进行中」多为已实现待验收。backend-a/b/c 覆盖的后端与迁移验收通过；DVC、Temporal、LightRAG、Graphiti 四组测试未在验收机运行（未装对应 extra）；浏览器全量回归因验收机无法在窗口内完成 Next.js 生产构建而未跑完；重型外部服务未常驻部署。**

## 1. 本轮目标与范围

开发文档推荐、但此前只有接口或配置位的开源能力，本轮全部接到真实代码路径；未配置时显式返回 `disabled` / `unavailable`，不返回假数据，不静默回退成自研实现。

| 组件 | 接入形态 | 主要开关 | 规格 |
| --- | --- | --- | --- |
| Keycloak / OIDC | Authlib 授权码 + PKCE，JWKS、iss/aud/exp/sub/nonce/azp 校验，一次性 state/授权码，外部身份表 | `OIDC_ISSUER`、`OIDC_CLIENT_ID`、`OIDC_CLIENT_SECRET` | [keycloak-oidc](keycloak-oidc.md) |
| LangGraph | 文献分析用真实 `StateGraph` 编排，节点失败保留可恢复状态 | Python extra `langgraph` | [langgraph-orchestration](langgraph-orchestration.md) |
| MLflow | `mlflow-skinny` 写本地文件存储，评测与实验运行记录参数/指标/产物，按 `researchos.*` 标签发现 | `MLFLOW_ENABLED`、`MLFLOW_TRACKING_URI` | [mlflow-tracking](mlflow-tracking.md) |
| Redis | 分布式租约、滑动窗口限流、短缓存、健康检查；`redis` extra + `fakeredis` 测试 | `REDIS_URL` | [redis-coordination](redis-coordination.md) |
| LightRAG | 可选项目级检索后端，确定性块映射，问答失败回退 | `LIGHTRAG_ENABLED`、`LIGHTRAG_WORKING_DIR` | [lightrag-retrieval](lightrag-retrieval.md) |
| Graphiti + Neo4j | 可选时态知识图谱，真实对象 episode 与 Neo4j 后端 | `GRAPHITI_ENABLED`、`GRAPHITI_NEO4J_URI` | [graphiti-temporal-graph](graphiti-temporal-graph.md) |
| RAGFlow | HTTP 客户端：数据集、文档解析轮询、检索、块映射 | `RAGFLOW_ENABLED`、`RAGFLOW_BASE_URL`、`RAGFLOW_API_KEY` | [ragflow-retrieval](ragflow-retrieval.md) |
| FunASR / WhisperX / CosyVoice | 可互换 ASR/TTS：本地 WhisperX（可选 extra）、FunASR HTTP、CosyVoice HTTP；无模型时显式不可用 | `MEDIA_ASR_BACKEND`、`MEDIA_TTS_BACKEND`、`MEDIA_*_BASE_URL` | [media-asr-tts](media-asr-tts.md) |
| DVC | 真实 DVC 本地版本化，实验数据集/附件/评测修订的 hash 与 pointer | `DVC_ENABLED`、`DVC_REPO_DIR` | [dvc-versioning](dvc-versioning.md) |
| Temporal | 通知 Outbox 的持久 workflow/activity/worker，未启用保留原进程内扫描 | `TEMPORAL_ENABLED`、`TEMPORAL_HOST` | [temporal-workflows](temporal-workflows.md) |
| JupyterHub | 真实 Jupyter Server WebSocket kernel 通道，Notebook 执行与超时/输出上限 | `NOTEBOOK_RUNNER_BACKEND`、`JUPYTERHUB_*`、`JUPYTER_*` | [jupyterhub-runner](jupyterhub-runner.md) |
| Presenton | 自托管 HTTP API：生成、轮询、可编辑 PPTX 下载与私有存储 | `PRESENTON_BASE_URL`、`PRESENTON_API_KEY` | [presenton-integration](presenton-integration.md) |
| PaperAgent | 外部固定提交服务：项目绑定运行、附件上传、WebSocket 提交、有界轮询、结果导入与 SHA-256 来源 | `PAPERAGENT_BASE_URL`、`PAPERAGENT_TOKEN` | [paperagent-integration](paperagent-integration.md) |

基础设施：新增 `docker-compose.{graphiti,jupyterhub,presenton,ragflow,redis,temporal}.yml` 与 `deploy/` 下的 FunASR/CosyVoice/JupyterHub/PaperAgent 配置；`third_party.lock.yaml` 记录版本与许可证。

## 2. 远端验收证据（已通过）

验收由临时 systemd 单元在暂停业务容器的隔离窗口内运行，结束后恢复业务容器并核对状态（`RESTORATION_CHECKED=yes`）。日志在验收机：

- `/srv/researchos-dev/logs/dispatch-round-nineteen-backend-a/run.log`
- `/srv/researchos-dev/logs/dispatch-round-nineteen-backend-b/run.log`
- `/srv/researchos-dev/logs/dispatch-round-nineteen-backend-c/run.log`
- `/srv/researchos-dev/logs/dispatch-round-nineteen-browser-a/run.log`

| 阶段 | 内容 | 结果 |
| --- | --- | --- |
| backend-a | 前端 typecheck、contract 测试、17 个后端测试文件（浏览器/代码执行/通知/LaTeX/协作/评测等） | `11 passed` + `206 passed`；`BACKEND_EXIT=0 CONTRACT_EXIT=0`；`WINDOW_EXIT=0` |
| backend-b | 26 个后端测试文件 + `alembic downgrade 0057 → upgrade head → check` | `303 passed`；`0058-0066 downgrade, re-upgrade and drift check passed`；`BACKEND_EXIT=0`；`WINDOW_EXIT=0` |
| backend-c | 本轮 OSS 接入测试：`test_media_asr_tts`、`test_paperagent`、`test_jupyter_runner`、`test_presenton`、`test_ragflow`、`test_oidc`、`test_mlflow_tracking`、`test_langgraph_orchestration`、`test_redis_coordination` | `83 passed`；`BACKEND_EXIT=0`；`WINDOW_EXIT=0` |
| browser-a | 10 个 Playwright spec（写作、LaTeX、质量报告、协作、参考文献、双语等） | **失败**：`Service reached runtime time limit. Stopping.`；停在上游 `next build` 的 `Creating an optimized production build ...`，15 分钟后被 875 s 单元时限终止。非测试断言失败。 |
| 未运行 | `test_dvc_versioning.py`、`test_temporal_workflows.py`、`test_lightrag_retrieval.py`、`test_graphiti_temporal.py` | 验收机未安装 `dvc`、`temporalio`、`lightrag-hku`、`graphiti-core/neo4j` extras，因此没有随 backend-c 执行。这四组测试在集成分支上编写并声称本地通过，但合并后未在验收机重跑。 |

说明：backend-a 日志里还有一次更早的 `JavaScript heap out of memory`，来自 384 MiB 下的 typecheck 尝试；给 typecheck 单独放宽到 640 MiB 后通过，最终结果以上表为准。

## 3. 前端验证现状

- `web` 的 typecheck 与 contract-tests 在 backend-a 中通过。
- 在本机用 `bash scripts/dev.sh` 启动真实嵌入式 PostgreSQL + FastAPI + Worker + Next.js，通过 UI 注册、创建项目、创建任务后逐页截图；覆盖登录/注册、工作区首页、项目工作区、任务看板、研究时间机器。
- 截图在 `data/coordination/screenshots/`（本机交付物，未提交仓库）。
- 结论：主流程和本轮新增面板能真实渲染；但**96 个 Playwright spec 没有在远端全量跑完**，不能把 UI 回归标为“完成”。

## 4. 未完成项与已知限制

### 4.1 仍含未实现子项的功能 ID（22 项）

下面这些行不是“只差验收”：需求描述里还有明确的代码子项没做。其余「进行中」大多已实现，缺的是远端/浏览器验收证据。

| ID | 已实现 | 未实现子项 |
| --- | --- | --- |
| HOME-01 | 按未取消任务统计进度、逾期与前置等待 | 里程碑与任务的综合进度 |
| HOME-06 | 阅读/已解析/有笔记计数 | 主题集合与方向覆盖 |
| HOME-07 | 里程碑活动回看当时版本 | 其他类型活动的对象与版本回钻 |
| HOME-10 | 组会登记、倒计时、周期/改期/取消、日历导出 | 提醒通知、日历导入（录音纪要见 D-023） |
| HOME-13 | 六类确定性风险信号 | 机会识别 |
| READ-08 | 块级/区间批注、字符框高亮、换版跳转 | 所见即所得编辑、OCR 字符框 |
| MATRIX-05 | 矩阵单元格打开原文块 | 句子跳转、Claim 映射 |
| BRAIN-02 | 研究假设与可证伪条件接入图谱 | 实验关联、草稿节点 |
| BRAIN-04 | 2D 图谱、可访问表格、节点展开 | 图谱搜索 |
| BRAIN-08 | 项目私有全文索引、LightRAG/RAGFlow 块级检索 | 图关系检索 |
| WRITE-06 | 人工大纲与草稿版本 | 章节结构 |
| WRITE-08 | 引用键、项目内原文版本、出处失效校验 | DOI 与论断语义验证 |
| LAB-12 | 外部结果/参数登记、带哈希附件 | 运行器、训练日志与监控 |
| LAB-13 | Welch/Mann–Whitney、Cohen's d、bootstrap 置信区间 | 多重比较校正 |
| LAB-21 | 数据集/环境版本元数据、DVC hash/pointer | 环境快照与实际复跑 |
| MEET-05 | 周报 PPTX 可编辑甘特图 | 路线图、结构图、论文关系图 |
| PROJ-08 | 逾期/阻塞/截稿/实验失败等确定性风险 | 重复研究相似度、资源不足 |
| TEAM-01 | Workspace/成员表、OIDC（本轮完成） | 实验室视图 |
| EXTRA-03 | 手动快照、可保存追踪范围 | 自动订阅、代码/数据集/会议源 |
| EXTRA-08 | 输入/结果/文件哈希清单 | 复现检查与复跑 |
| EXTRA-10 | 周报 TXT/PPTX ZIP 与归档 | 其他成果格式 |
| AUDIT-11 | 注册/登录/退出、OIDC/Keycloak | 账号恢复、管理员停用 |

此外还有一类“代码已实现、只缺真实环境/验收”：LIT-04/05/06 的真实在线额度、WRITE-15 的真实 XeLaTeX PDF 编译、HOME-05/12、TEAM-02/03、EXTRA-01/02/04/05/06/07/09 等（见各行证据说明），以及第 3 节所述浏览器回归。


1. **浏览器全量回归**：需要在能容纳 Next.js 生产构建的机器上执行。当前验收机在 1130 MiB / 875 s 下构建即被终止。命令：`backend/.venv/bin/python scripts/e2e.py <specs...> --workers=1`。
2. **HOME-07**：时间轴已能从里程碑活动打开当时版本；其他类型活动的对象/版本回查仍未实现。
3. **重型服务未常驻部署**：RAGFlow、JupyterHub、Presenton、WhisperX/FunASR/CosyVoice 模型、Graphiti/Neo4j、DVC/Temporal 服务端、真实 PaperAgent 执行镜像，均只完成客户端接入与本地假服务/真实 HTTP 契约验收；未在 3.6 GB 远端常驻。其中 DVC/Temporal/LightRAG/Graphiti 的测试文件未在合并后的验收机重跑，审查时应优先在装了对应 extra 的环境复跑。
4. **PaperAgent 许可证**：上游仓库无 LICENSE，代码不复制、不分发。所有者口头授权后，由 `scripts/fetch-paperagent.sh` 拉取固定提交 `275ef880dcd9da68d0e10afca629cadbed3219c8` 到 `data/coordination/vendor/paperagent`，仅作为外部服务运行。
5. **认证依赖**：`authlib` 固定为 `>=1.3,<1.9`。1.9+ 会在存在 `httpx2` 时改走 httpx2 传输，而 Starlette TestClient 的流对象不满足 httpx2 的 `SyncByteStream`，导致 OIDC 测试 500；测试中已兼容 httpx2 的 MockTransport，但版本上限仍需保留。
6. **迁移编号**：本轮把并发分支的 0062/0063 重排为 0063–0066，当前唯一 head 为 `0066`；改动迁移前先跑 `alembic heads` 与降级/升级/漂移检查。
7. **需求表状态**：152 项中 21 完成 / 131 进行中 / 0 阻塞。“进行中”表示验收证据尚未齐备，不等于功能完全未实现；逐项说明见 [REQUIREMENTS.md](REQUIREMENTS.md)。

## 5. 建议的审查顺序

1. 看集成提交：`git log --oneline 29466c8..3e68c41`，重点 `f2efaf9`（OIDC）、`e9648f4`（LangGraph）、`c2ddfda`（Redis）、`b754edf`（LightRAG/Graphiti）、`8993f47`（媒体）、`5dba9eb`（JupyterHub/Presenton/RAGFlow）、`9f66285`（PaperAgent）、`6f02457`（DVC/Temporal）。
2. 看合并提交 `97be5ca` 的 diff 统计与冲突处理，确认 append-only 的 `models.py` / `schemas.py` 没有丢字段。
3. 跑本轮新增测试（需先 `uv sync --extra dev --extra langgraph --extra redis --extra dvc --extra temporal --extra lightrag --extra graphiti --extra mlflow` 或按部署实际选择）：
   `cd backend && uv run pytest -q tests/test_oidc.py tests/test_media_asr_tts.py tests/test_paperagent.py tests/test_jupyter_runner.py tests/test_presenton.py tests/test_ragflow.py tests/test_mlflow_tracking.py tests/test_langgraph_orchestration.py tests/test_redis_coordination.py tests/test_dvc_versioning.py tests/test_temporal_workflows.py`
4. 检查未配置路径：清空对应 `*_ENABLED` / `*_BASE_URL` / token，确认接口返回明确的 disabled/unavailable，且不发起外网请求、不伪造数据。
5. 检查迁移：`cd backend && uv run alembic heads`（应为 0066 单头）；有隔离库时跑 `downgrade 0057 → upgrade head → check`。
6. 检查安全边界：OIDC state/nonce、PaperAgent 附件大小与输出上限、Presenton/RAGFlow/JupyterHub 的 SSRF/超时/响应大小限制、日志不记录密钥与完整 URL。
7. 前端：`npm --prefix web run typecheck`；如需浏览器回归，使用能完成 `next build` 的机器运行 `scripts/e2e.py`。
8. 远端证据只读复核：用有权限的账号登录 `212.64.14.155`，读取第 2 节日志；不要重跑重型服务以免影响机器上其他业务。

## 6. 本轮新增/修改文件索引

- 迁移：`backend/migrations/versions/0062_external_identities.py` … `0066_dvc_versioning.py`
- 服务适配：`backend/researchos/{oidc,paperagent,presenton,ragflow,lightrag_backend,graphiti_backend,mlflow_tracking,jupyter_runner,dvc_store,temporal_client,temporal_worker,temporal_workflows,redis_client,redis_cache,redis_lease,ratelimit}.py`
- 媒体：`backend/researchos/media/{base,registry,local_whisperx,funasr_http,cosyvoice_http}.py`
- API：`backend/researchos/api/{paperagent,presenton,ragflow,lightrag,graphiti,dvc}.py`
- 测试与假服务：`backend/tests/{fake_services,fake_paperagent}.py` 及 `tests/test_{oidc,media_asr_tts,paperagent,jupyter_runner,presenton,ragflow,mlflow_tracking,langgraph_orchestration,redis_coordination,dvc_versioning,temporal_workflows,lightrag_retrieval,graphiti_temporal}.py`
- 部署：根目录 `docker-compose.*.yml`、`deploy/`（FunASR、CosyVoice、JupyterHub、PaperAgent、媒体 runbook）、`scripts/fetch-paperagent.sh`
- 前端：`web/src/components/PaperAgentPanel.tsx`，`web/src/lib/{api,types}.ts`，登录页 OIDC 入口，项目页面板挂载
- 规格：`specs/` 下 13 份新规格，见 [规格目录](README.md)
