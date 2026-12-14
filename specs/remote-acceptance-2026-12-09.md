# 远端验收报告（2026-12-09）

本报告记录 ResearchOS 在独立远端验收机上的 PostgreSQL 后端全量测试、Chromium 全量浏览器回归和静态检查。验收基线为提交 `45284c6`，验收改动提交在 `acceptance/remote-2026-12-09` 分支；2026-12-10 补齐测试缺口并启用门控样本后重跑了全量，结果以本节为准。

## 环境

| 项目 | 值 |
| --- | --- |
| 主机 | `43.155.178.232`，Ubuntu 24.04.4 LTS，内核 6.8.0-124-generic |
| CPU / 内存 | 2 vCPU / 3.7 GiB RAM，另有 1.9 GiB swap |
| Python | 3.12.3（`backend/.venv`） |
| Node / npm | v22.13.1 / 10.9.2 |
| 前端 | Next.js 16.4.6 生产构建，端口 3100 |
| 浏览器 | Playwright 1.64.1 Chromium，`workers=1`，无重试 |
| 数据库 | 嵌入式 PostgreSQL 16.2（`pgserver`）+ pgvector，套接字位于 `data/pg-e2e` |
| 服务 | API `:8100`；假模型/假上游控制 `:8101`；解析、通知、分析 worker |
| 外部依赖 | 模型与检索上游均为本地 fixture；本轮启用 VersityGW 1.11.0（S3）、私有 E5 权重、Pandoc 3.1.3、Tesseract 与真实论文样本；其余外部服务按滚动矩阵单独验证 |

浏览器栈由 `scripts/e2e.py` 一次性启动和停止：迁移、API、三个 worker、生产 Web 构建、Chromium 用例，使用独立数据库与存储，不接触开发数据。

## 结果

| 检查 | 命令 | 结果 | 耗时 |
| --- | --- | --- | --- |
| 后端全量 | `cd backend && .venv/bin/python -m pytest -q -p no:cacheprovider` | **2211 passed, 22 skipped, 0 failed**（19 warnings）；行覆盖 91.5%、分支 82.7% | 45:59 |
| Chromium 全量 | `backend/.venv/bin/python scripts/e2e.py`（S3 + E5 + Pandoc + 真实论文） | **319 passed, 0 skipped, 0 failed** | 35.3 分钟 |
| 秘密扫描 | `backend/.venv/bin/python scripts/check_secrets.py` | 1029 个文件，0 问题 | — |
| 需求映射 | `backend/.venv/bin/python scripts/check_requirements.py` | 152 个 ID / 152 行，0 问题 | — |
| 模型 schema | `backend/.venv/bin/python scripts/check_model_schemas.py` | 30 组，0 不匹配 | — |
| ruff | `cd backend && .venv/bin/ruff check .` | All checks passed | — |
| mypy | `.venv/bin/mypy` | 208 个源文件，无问题 | — |
| Web 类型检查 | `npm run typecheck` | 通过 | — |
| Web 生产构建 | `npm run build` | 通过（Next.js 16.4.6） | — |

### 门控用例

浏览器全量 **0 跳过**：此前跳过的 K1（私有 E5 检索）、C3（Pandoc 导出）、D1（真实论文解析）均已真实执行并通过。K1 初跑时暴露了测试环境问题（启用 E5 时未启动 analysis worker；`late-fact.pdf` 未超过上下文预算；假模型固定引用第 1 个来源），修复见 [`test-gap-closure.md`](test-gap-closure.md) 6.5。

后端 22 个跳过均为可选运行时/样本门控（未常驻的 Redis/MLflow/Jupyter/GROBID/Keycloak/Temporal/Neo4j、ASR/TTS 模型等），不是失败；这些服务中的 Redis、MLflow、Jupyter、GROBID、Keycloak、Temporal、Neo4j/Graphiti、VersityGW 已在滚动验证中逐项跑通。

### 测试缺口补齐（2026-12-10）

新增 210 项确定性用例（11 个分支测试文件 + 4 个 API/客户端批次），后端行覆盖从 88% 提升到 91.5%、分支从 77% 提升到 82.7%，低于 80% 的文件从 42 个降到 9 个（全部为无法常驻的外部服务/重型模型）。批次、真实服务滚动矩阵与逐文件原因见 [`test-gap-closure.md`](test-gap-closure.md)。

### 最终一次全量回归的稳定性

全量回归在一次中间运行中只有 `matrix-trend` 失败：测试辅助函数用大小写不敏感的 `getByText("imagenet")` 同时匹配了 `ImageNet` 与 `imagenet`。改为在对应论文行内定位后，该用例单独通过；最终启用全部门控后 319 项 **0 失败**。此外早期定向批次发现并修复了下列产品缺陷和测试选择器问题。

## 验收中发现并修复的问题

### 产品代码

- 协作传输（`web/src/lib/collabProvider.ts`）：WebSocket、轮询 `events` 和提交事件三条路径都缺少 `/api/v1` 前缀，导致共同编辑轮询全部 404；补齐后 `write-collab` 正常同步。
- 通知弹层（`web/src/app/globals.css`）：头部没有独立层叠上下文，`通知偏好` 面板的下半部分在无头 Chromium 的命中测试中被主内容遮挡，保存按钮无法点击；给 `.shell-header` 增加 `position: relative; z-index: 40`。
- 团队面板（`web/src/app/projects/[id]/page.tsx`）：`TeamRolesPanel` 只在挂载时读取文献列表，上传后仍显示旧列表；按文献刷新计数重新挂载，并给项目保存状态/归档标记补稳定 `data-testid`。
- 投稿要求（`web/src/components/SubmissionWorkflow.tsx`）：只读要求列表缺少 `submission-requirement` 测试标识，与编辑态不一致；补齐。
- 冲突面板（`web/src/components/ConflictsPanel.tsx`）：文献仍在排队/解析时持续轮询，避免候选列表长期为空。
- 实验统计（`backend/researchos/api/experiment_runs.py`）：有指标但没有可计算 p 值时明确提示未做多重比较校正。
- LabFlow（`web/src/components/LabFlowPanel.tsx`）：空画布优先显示空状态，保存时只提交后端 schema 允许的节点字段。
- 其他可测试性修正：文献比较维度 `data-dimension`、多轮检索来源/标识 `multi-round-identifiers`、首页各面板的稳定 key。

### 测试代码

修正集中在真实 UI 行为：列表按最新在前时的行定位、Playwright strict mode 下的作用域收窄（`region`/`row`/`paragraph`/`spinbutton`）、React Flow 节点用 `allTextContents()`、`contentEditable` 的既有加粗格式导致的 Markdown 双重转义、原生 datalist 弹层吞掉合成点击、SPA 跳转后过早读取 URL/标题、文献上传后等待行数与解析完成、以及过期文案/角色 `select` 值断言。

## 未覆盖与限制

- 浏览器栈仍使用本地假模型和假检索上游；真实 IEEE/ACM、PubMed、Semantic Scholar、DBLP、OpenAlex 联机路径与真实 PaperAgent 实例未在浏览器全链路中联机。
- 可选外部服务按内存滚动验证：Redis、MLflow、Jupyter、GROBID、Keycloak、Temporal、Neo4j/Graphiti、VersityGW 均已跑通；2026-12-14 补测真实 SMTP（Mailpit）与真实 XeLaTeX 中文 PDF 均通过；RAGFlow（>4 GB）、Presenton（需外部 LLM）、WhisperX/FunASR/CosyVoice（模型与 CPU 推理）受 3.7 GiB 验收机限制未能常驻。
- 仅验证 Chromium 无头模式，未覆盖 Firefox/WebKit 和真机移动端；Flutter 客户端仍需真机验收。
- 验收机为 2 vCPU / 3.7 GiB，浏览器用例串行执行；全量耗时约 35 分钟。

## 日志

以下文件保留在验收机 `/home/ubuntu`：

- `accept-coverage-final3.log` / `coverage-final3.json`：最终后端全量与逐文件覆盖率。
- `accept-e2e-final4.log`：最终 Chromium 全量（含逐请求 JSON 日志，约 15 MB）。
- `accept-e2e-k1-final.log`、`accept-e2e-target-final.log`：K1 与 S020/S037 的定向修复验证。
- `accept-coverage.log`、`accept-e2e-final2.log`、`accept-checks-final.log`：基线轮次的后端、浏览器与静态检查。
- `accept-e2e-target3.log`、`accept-e2e-targeted{,2,3,4}.log`、`accept-e2e-mat4.log`：定向回归与缺陷定位。
