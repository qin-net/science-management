# 远端验收报告（2026-12-09）

本报告记录 ResearchOS 在独立远端验收机上的 PostgreSQL 后端全量测试、Chromium 全量浏览器回归和静态检查。验收基线为提交 `45284c6`，验收改动提交在 `acceptance/remote-2026-12-09` 分支。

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
| 外部依赖 | 模型与检索上游均为本地 fixture；未设置 `E2E_VERSITYGW`、`E2E_PRIVATE_MODEL_DIR`、`E2E_PANDOC` |

浏览器栈由 `scripts/e2e.py` 一次性启动和停止：迁移、API、三个 worker、生产 Web 构建、Chromium 用例，使用独立数据库与存储，不接触开发数据。

## 结果

| 检查 | 命令 | 结果 | 耗时 |
| --- | --- | --- | --- |
| 后端全量 | `cd backend && .venv/bin/python -m pytest -q -p no:cacheprovider` | **1991 passed, 26 skipped, 0 failed**（19 warnings） | 38:05 |
| Chromium 全量 | `bash scripts/setup.sh` 后 `backend/.venv/bin/python scripts/e2e.py` | **316 passed, 3 skipped, 0 failed**（319 项） | 34.4 分钟 |
| 秘密扫描 | `.venv/bin/python scripts/check_secrets.py` | 1009 个文件，0 问题 | — |
| 需求映射 | `.venv/bin/python scripts/check_requirements.py` | 152 个 ID / 152 行，0 问题 | — |
| 模型 schema | `.venv/bin/python scripts/check_model_schemas.py` | 30 组，0 不匹配 | — |
| ruff | `.venv/bin/ruff check .` | All checks passed | — |
| mypy | `.venv/bin/mypy` | 208 个源文件，无问题 | — |
| Web 类型检查 | `npm run typecheck` | 通过 | — |
| Web 生产构建 | `npm run build` | 通过（Next.js 16.4.6） | — |

### 跳过的浏览器用例（3）

| 用例 | 原因 |
| --- | --- |
| `ask.spec.ts` K1：长项目问题取最后一页并打开引用区间 | 需要本地 E5 权重（`E2E_PRIVATE_MODEL_DIR` 未设置） |
| `export.spec.ts` C3：APA 与两版 GB/T 7714 下载 | 需要 Pandoc（`E2E_PANDOC` / `PANDOC_BINARY` 未设置） |
| `reader.spec.ts` D1：真实论文的文本块 | 样本 `samples/pdfs/1706.03762.pdf` 未随仓库提供 |

后端 26 个跳过均为可选运行时/样本门控（本地 E5 权重、tesseract、PDF 运行时、真实论文样本等），不是失败。

### 最终一次全量回归的稳定性

全量回归在一次中间运行中只有 `matrix-trend` 失败：测试辅助函数用大小写不敏感的 `getByText("imagenet")` 同时匹配了 `ImageNet` 与 `imagenet`。改为在对应论文行内定位后，该用例单独通过；随后 319 项全量重跑 **0 失败**。此外早期定向批次发现并修复了下列产品缺陷和测试选择器问题。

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

- 本次浏览器栈使用本地假模型和假检索上游；真实 IEEE/ACM、PubMed、Semantic Scholar、DBLP、OpenAlex 联机路径，真实 PaperAgent 实例、Presenton、完整 JupyterHub、WhisperX/FunASR/CosyVoice 模型、Docling/GROBID/tesseract 运行时仍不在本次范围内。
- Pandoc 与私有 E5 权重未安装，对应 3 个浏览器用例按设计跳过。
- 仅验证 Chromium 无头模式，未覆盖 Firefox/WebKit 和真机移动端；Flutter 客户端仍需真机验收。
- 验收机为 2 vCPU / 3.7 GiB，浏览器用例串行执行；全量耗时约 34 分钟。

## 日志

以下文件保留在验收机 `/home/ubuntu`：

- `accept-backend-full2.log`：后端全量 pytest。
- `accept-e2e-final2.log`：最终 Chromium 全量（含逐请求 JSON 日志，约 15 MB）。
- `accept-checks-final.log`：秘密、需求、schema、ruff、mypy、类型检查与构建。
- `accept-e2e-target3.log`、`accept-e2e-targeted{,2,3,4}.log`、`accept-e2e-mat4.log`：定向回归与缺陷定位。
