# Spec 044 私有论文全文检索与长文问答

## 1. 目标与范围

关联 READ-21、BRAIN-08 和 `knowledge.query`。以 Spec 007 的版本、权限和证据契约为基础。索引覆盖用户有权访问的已解析 PDF。长文问答沿用项目中选择的论文范围，阅读器使用打开的版本。显式选区仍只读取用户选中的范围。知识关系图、跨项目检索、流式问答和多文档摘要独立验收。

## 2. 用户流程和权限

- 旧论文入库后无需重新上传。新解析发布后，后台从当前解析结果建立索引。更新 PDF 后，项目问答使用新版本，指定旧版本的阅读器仍可查询该版本当前解析的索引。
- 长文问答将预算内的候选作为原文输入。回答标明已用全文索引，可以跳转到引用的 PDF、页和字符区间。缺证据沿用现有提示。索引待建或不可用时显示重试或缩小范围的提示。
- 查看者可以使用项目内的只读证据检索。生成模型仍沿用问答的 member 门槛。外部项目用户和混入外部论文 ID 的请求拒绝整次操作。

## 3. 数据、接口与部署

- 迁移 0035 建立 `paper_indexes` 和 `paper_chunks`。索引块依赖原文解析和块外键，随源记录删除。存储用原文块 ID、Unicode 左闭右开字符区间和 384 维向量，正文继续由 `paper_blocks` 提供。片段字符窗口有重叠，依据 tokenizer 的实际偏移避免截断后丢字。
- `POST /api/v1/projects/{id}/knowledge/query` 接收 `{question, paper_ids?, limit?}`。默认范围是该项目的已解析当前版本，默认 8 条，最多 20 条。返回 `[{evidence, similarity}]`，每条包含原文、块、页、PDF 版本和可用的区间坐标。索引未就绪返回 409 `retrieval_not_ready`，含相关版本状态。
- 项目、版本和当前解析任务的过滤发生在 pgvector 排序前。正常问答的全文超过预算时检索最多 24 个相关片段，按预算选取后按原文顺序交给配置的文本模型，响应 `retrieved=true`。最近一轮问题参与追问的检索。短文和显式选区保持原问答路径。解析范围在打分过程中变化时要求重试。
- 迁移前在应用 PostgreSQL 上安装 vector 扩展，迁移角色可启用它。应用升级 0035，回滚删除两张表并保留共享扩展。使用 `uv sync --locked --extra semantic` 安装本地编码依赖。依据 specs/040 下载并校验固定的 E5 权重和词表，将 `PRIVATE_EMBEDDING_MODEL_DIR` 配置为该目录，在同一环境运行 `uv run --no-sync -m researchos.knowledge_worker`。API 和索引器需加载相同模型目录。配置空时关闭全文索引路径。内存有限的环境可用 `--drain` 批量处理当前待建索引并退出，避免索引器在空闲时继续占用模型内存。

## 4. 验收标准

- K1 已有长 PDF 经 Worker 解析并由索引器处理后，从项目输入问题可以命中末页。浏览器显示索引路径并随引用打开正确页和区间。
- K2 两个项目与两个选定范围使用相似命中，查询结果只包含允许的论文。重解析前后验证块 ID 变化、索引不可用时拒绝、旧版本问答可达。删除源论文后索引级联清除。
- K3 两个后台进程不能重复索引同一工作。向量编码在首批后失败时，未发布片段可见数为零。恢复后重试，确保不重复发布且可召回。
- K4 固定 E5 的英文和中文真实提问命中同一合成 PDF 事实。调用真实 DeepSeek 网关时只发送预算内原文。有证据问题返回页码和原文；无关问题返回无依据。
- K5 在临时 PostgreSQL 上运行迁移升级、降级、再次升级和模型漂移检查。未配置索引的既有问答与选区入口通过回归。

## 5. 技术决策与限制

- PostgreSQL 使用 pgvector 原生精确余弦距离。索引编排是独立 Worker，使用事务级锁串行构建，失败采用退避。编码前只读源文，编码结果在受限临时文件中分批暂存，准备就绪后在一个事务内发布。每个解析最多 200 万字符、8 千片段。超限的版本保留明确的索引状态。大规模库的延迟与索引策略仍待评估。
- 复用 ONNX Runtime 和 multilingual-e5-small，私有索引与查询在部署环境计算。公开文献另有独立的 BGE-M3 配置。索引和只读查询不调用文本模型，不触发外部元数据检索。
- 开发文档指定 PaperQA2。其 `Docs.retrieve_texts` 和 `VectorStore` 可接已授权的 pgvector 候选。正式引入前用固定 wheel 验证禁用默认云模型、外部元数据请求和自动日志，并严格回查 Evidence。当前采用数据库原生候选与 Spec 007 的文本回答链路，PaperQA2 适配和独立验收保留在需求表。已核对 [PyPI 2026.8.12](https://pypi.org/project/paper-qa/2026.8.12/) wheel 的 SHA-256 和源码接口。尚未执行库的检索流程。

## 6. 实施次序与完成定义

先交付版本化索引、数据恢复与权限，再接长文问答入口和原文跳转。当前阶段完成需要临时库迁移、实际索引、检索及网关和浏览器验收证据。READ-21 的上游集成完成还需要 PaperQA2 兼容证明。BRAIN-08 后续覆盖授权知识关系。

依据 [pgvector 0.6.2](https://github.com/pgvector/pgvector/tree/v0.6.2)、[pgvector-python 0.4.2](https://pypi.org/project/pgvector/0.4.2/) 和 specs/040 的本地模型验收记录。

## 7. 验收证据

- 临时库验证 pgvector 0.6.2 的 `CREATE EXTENSION vector` 与 `<=>` 原生余弦排序。
- 在临时 PostgreSQL 中运行 `pytest -q tests/test_private_retrieval.py tests/test_ask.py tests/test_foundation.py::test_models_and_migrations_do_not_drift`，`TEST_E5_MODEL_DIR` 指向哈希匹配的 E5 文件。32 项通过，含英语、中文查询和 Unicode 长文本窗口重叠验证。覆盖并行索引锁、重试、版本切换、重解析、删除级联和跨项目拒绝。Ruff 和 mypy（70 个源文件）通过。
- 在临时库依次执行 `alembic upgrade head`、`alembic downgrade 0034` 与 `alembic upgrade head`。合成 PDF 的 12 页干扰文字和第 13 页事实超出测试上下文预算。按原权限解析、索引和发问。真实 DeepSeek 网关仅收到第 13 页的一条原文，返回 71%、正确版本和原文范围。第二个无关问题返回无依据。两次模型调用均使用合成资料。
- 生产构建、TypeScript 与真实 Chromium 的 K1 用例通过。使用全新临时库，将 `E2E_PRIVATE_MODEL_DIR` 指向实际 E5 文件、`E2E_MODEL_CONTEXT_CHARS=95`，运行 `python scripts/e2e.py ask.spec.ts --grep 'K1:' --workers=1`。实际上传、解析、索引、提交问答、打开出处并在第 13 页显示选区高亮。浏览器阶段使用本地文本模型替身，上条记录单独覆盖真实网关。
- 开发机的同时驻留测试曾触发 cgroup 内存上限。浏览器用例改为等 `knowledge_worker --drain` 完成并退出后再请求问答，复验通过。典型长文之外的召回与并发资源曲线尚未评估。
