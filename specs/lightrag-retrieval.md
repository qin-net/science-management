# Spec LightRAG 可选检索后端（BRAIN-08）

- 状态：本地实现与真实库检索用例通过；远端/生产验收待补
- 需求映射：`BRAIN-08`（知识记忆：检索始终带来源、版本和访问条件）
- 依赖：[044 私有全文检索](./044-p0-private-paper-retrieval.md)（已解析块、版本与权限）、[brain-research-graph.md](./brain-research-graph.md)（只读事实图谱）、`ResearchOS开发文档.md` 第 3、8、10 节

## 1. 目标与范围

把 `lightrag-hku` 作为**可选**的项目级检索后端，建立在已有的 `paper_blocks` 上，而不是另建事实库。目标：

1. 每个项目一个 LightRAG `working_dir`，使用无需外部数据库的本地存储：`JsonKVStorage`、`NanoVectorDBStorage`、`NetworkXStorage`、`JsonDocStatusStorage`。
2. 每个 `paper_block` 作为独立文档插入，文档 ID 与 `file_path` 都确定性生成，能从召回块反查 `project_id / paper_id / version_id / block_id / page_no / seq`。
3. 提供查询与索引接口；查询只返回能解析到当前解析块的证据，索引过期或块已删除的条目直接丢弃。
4. 在现有问答检索路径中做特性开关：`LIGHTRAG_ENABLED=false`、索引为空或后端不可用时保持原有 pgvector/全文输入路径，不改变既有行为。
5. 嵌入复用现有本地 E5（`PRIVATE_EMBEDDING_MODEL_DIR`）；文本模型复用 `ANTHROPIC_*` 网关。测试通过 LightRAG 自带的 `embedding_func` / `llm_model_func` 注入确定性异步函数。

非目标：

| 不做 | 原因与去向 |
| --- | --- |
| 用 LightRAG 替代 `papers`、`paper_blocks` 等业务事实表 | 业务事实、版本与权限仍以 PostgreSQL 为准 |
| 引入 PostgreSQL/pgvector 之外的必选数据库 | 本轮只用 LightRAG 自带的 JSON/文件存储 |
| 自动为所有项目建索引 | 索引接口显式调用；问答只在索引非空时使用 |
| 把 LightRAG 结果当作无来源答案 | 每条结果必须回查当前解析块，否则丢弃 |
| 多租户共享一个图空间 | 每个项目独立 `working_dir` 与 `workspace` |

## 2. 用户流程与权限

- 项目 viewer 可读取 `GET /api/v1/projects/{id}/knowledge/lightrag/status`。
- 项目 viewer 可调用 `POST .../knowledge/lightrag/query`；非成员（含其他工作区）一律 404，不泄露项目是否存在。
- 索引会消耗嵌入/模型额度，调用 `POST .../knowledge/lightrag/index` 需要项目 `run` capability；viewer 返回 403。
- 禁用或未配置时返回 503 稳定错误码，不静默切换并假装成功。
- 查询不写业务表、不记录原始问题到日志。

## 3. 设置与存储

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `LIGHTRAG_ENABLED` | `false` | 总开关 |
| `LIGHTRAG_WORKING_DIR` | `<repo>/data/lightrag` | 根目录；每个项目追加 `project-{uuid}` |
| `LIGHTRAG_MODE` | `naive` | `local/global/hybrid/naive/mix/bypass`；`naive` 只做向量块检索，不需查询期模型调用 |
| `LIGHTRAG_TOP_K` | `20` | 图检索实体/关系上限 |
| `LIGHTRAG_CHUNK_TOP_K` | `20` | 块检索上限 |
| `PRIVATE_EMBEDDING_MODEL_DIR` | 空 | 本地 E5 目录；为空时状态明确报 `embedding_not_configured` |
| `ANTHROPIC_*` | 现有 | 插入期实体抽取和 `mix/local/global` 查询使用的网关 |

确定性映射：

- 文档 ID：`block-{block_id}`。
- 文件路径（LightRAG 会取 basename，因此不使用斜杠）：`ros-paper-{paper_id}__version-{version_id}__block-{block_id}__page-{page_no}__seq-{seq}`。
- 插入文本：`paper_blocks.text` 原文；查询返回的块内容按原文子串回填 `start/end`。
- 只索引 `parse_job_id == paper_version.current_parse_job_id` 的当前块。
- 重复索引相同文档 ID 时跳过已存在文档，幂等。

## 4. 接口

`GET /api/v1/projects/{project_id}/knowledge/lightrag/status`（viewer）

```json
{"enabled": true, "available": true, "reason": null,
 "working_dir": ".../project-<uuid>", "mode": "naive",
 "indexed_documents": 12, "failed_documents": 0}
```

`POST /api/v1/projects/{project_id}/knowledge/lightrag/index`（run）

```json
{"status": "ok", "total_blocks": 13, "inserted": 13, "skipped": 0,
 "working_dir": "...", "mode": "naive"}
```

`POST /api/v1/projects/{project_id}/knowledge/lightrag/query`（viewer）

请求：`{"question": "...", "limit": 8, "mode": "naive"}`。`limit` 1–20。

```json
{"status": "ok", "mode": "naive", "hits": [
  {"paper_id": "...", "version_id": "...", "block_id": "...",
   "page_no": 13, "seq": 12, "text": "...", "range": [0, 71],
   "rank": 1, "score": null}
]}
```

复用 `knowledge.query` 的权限与项目范围，但使用独立路径，避免给已有响应增加必填字段或伪造相似度分数。`score` 为 `null` 表示 LightRAG 未提供可复核分数，服务端不编造。

## 5. 问答回退行为

在 `collect_sources` 中：

1. 仅当存在检索问题、上下文超出预算且 `LIGHTRAG_ENABLED=true` 时尝试 LightRAG。
2. 索引为空返回 `[]`；后端异常（依赖缺失、嵌入未配置、查询失败）记录警告并返回原来路径。
3. LightRAG 命中且能映射到当前解析块时，按项目内论文顺序和块顺序编号为 `Source`，每条带块和字符区间。
4. 否则继续原有 `knowledge.retrieve`（pgvector）路径；没有本地嵌入时保持原有 `context_too_large` 等行为。
5. 显式选区仍只读取选区，不经过 LightRAG。

## 6. 验收标准

- L1 真实 LightRAG 实例（本地 JSON/NanoVectorDB/NetworkX 存储）插入已解析 PDF 块；注入确定性异步嵌入与 LLM 后，`naive` 查询返回事实所在块，并映射到真实的 `paper_id/version_id/block_id/page_no/seq`。
- L2 确定性 ID：同一块重复索引被跳过；删除/重解析后的旧索引条目在映射阶段被丢弃，不返回悬空证据。
- L3 权限：viewer 可 status/query；索引需 run；outsider 404；跨项目块不出现。
- L4 开关：禁用时 status 明确 `disabled`，query 返回 503 `lightrag_disabled`；启用但索引为空时问答仍走原有路径。
- L5 测试不使用真实模型/网络；`tests/test_lightrag_retrieval.py` 通过真实 `lightrag-hku` API 执行。
- 生产环境需要 `uv sync --extra lightrag` 与 `PRIVATE_EMBEDDING_MODEL_DIR`；真实 E5 和各 mode 的召回质量未在本机验收。

## 7. 验收证据

- `cd backend && uv run pytest -q --tb=short -p no:cacheprovider tests/test_lightrag_retrieval.py`：真实 LightRAG 插入/查询、端点映射、权限、禁用/空索引回退。
- 相关既有回归：`tests/test_ask.py`、`tests/test_private_retrieval.py`、`tests/test_brain_graph.py`。
- 依赖：`lightrag = ["lightrag-hku>=1.0"]`，锁定 `lightrag-hku 1.5.8`。
- 未验证：真实 E5 编码下的召回率、`mix/local/global` 模式需要的模型调用成本、生产多进程同时索引同一项目（当前为显式接口串行调用）。
