# RAGFlow 项目知识库同步与检索（BRAIN-08 / READ-21）

## 1. 问题、目标与范围

开发文档把 RAGFlow 列为需要完整知识库后台时的可选方案；当前 ResearchOS 只有本地
pgvector 全文索引和 PaperQA2 适配器，没有 RAGFlow 客户端。本切片提供真实 RAGFlow HTTP
集成：按项目创建数据集、把当前解析版本的文本块上传为文档、触发解析、调用检索，并把
命中块映射回 `paper_id` / `paper_version_id` / `block_id` / 页码。

### 目标

- `POST /api/v1/projects/{id}/knowledge/ragflow/sync`：创建/复用项目数据集，上传当前解析
  块，触发 parse，幂等（内容哈希不变则跳过），返回上传/跳过/失败/截断计数。
- `POST /api/v1/projects/{id}/knowledge/ragflow/query`：调用 RAGFlow retrieval，过滤无法
  映射的块并返回来源；viewer 可读，外部项目 404。
- 数据表 `ragflow_documents` 保存文档 ID 到块 ID 的映射；块/版面重解析级联清理。
- `RAGFLOW_ENABLED` 与 URL/key 缺一即 503 `ragflow_unavailable`，不发送任何数据。

### 非目标

- 不替换 PaperQA2 或现有 pgvector `/knowledge/query`；本切片是可选并行后端。
- 不在 API 进程启动 RAGFlow、Elasticsearch、MySQL、MinIO；不实现 RAGFlow UI。
- 不解析文档的视觉内容，不保证 RAGFlow 分块边界；只映射文档到块。
- 不做跨项目数据集复用或增量删除远端孤儿文档（记录为风险）。

### 需求映射

| ID | 范围 |
| --- | --- |
| BRAIN-08 | 项目知识记忆的可选外部检索后端与来源映射 |
| READ-21 | 论文问答的候选原文召回来源之一（不改现有问答路径） |

## 2. 行为

1. 成员选择全部或部分文献，调用 sync。服务端只取每个当前版本、当前解析任务、
   `granularity=block` 且有文本的块。
2. 数据集名 `{RAGFLOW_DATASET_PREFIX}-{project_id}`；已存在则复用。
3. 每个块上传一个文本文件，文件名 `rs-{block_id}.txt`，正文头带
   `[researchos paper=... version=... block=... page=...]`，并附 `meta_fields`。
4. 上传后立即调用 parse 端点；映射行保存 dataset/document id 与内容 SHA-256。
5. 再次 sync 时内容哈希相同则跳过；内容变化则上传新文档并更新映射（旧文档可能成为
   远端孤儿，见风险）。
6. query 按项目映射集合调用 retrieval；只有 `document_id` 能映射到本地行的块才返回，
   其余计入 `dropped`。未同步时返回空集合且 `synced=false`。

## 3. 端点与配置

默认路径（RAGFlow 版本不同可覆盖）：

| 方法 | 默认路径 | 用途 |
| --- | --- | --- |
| GET | `/api/v1/datasets?name=...` | 查找/列出数据集 |
| POST | `/api/v1/datasets` | 创建数据集 `{name,description,chunk_method:"naive"}` |
| POST | `/api/v1/datasets/{dataset_id}/documents` | multipart 上传文档 |
| POST | `/api/v1/datasets/{dataset_id}/chunks` | `{document_ids:[...]}` 触发解析 |
| GET | `/api/v1/datasets/{dataset_id}/documents` | 可选解析状态 |
| POST | `/api/v1/retrieval` | `{question,dataset_ids,top_k,similarity_threshold,vector_similarity_weight}` |

认证：`Authorization: Bearer <RAGFLOW_API_KEY>`。响应包统一解包 `{code,data}`；`code != 0`
视为失败；401/403 为 `ragflow_auth_failed`。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `RAGFLOW_ENABLED` | `false` | 必须显式为 true |
| `RAGFLOW_BASE_URL` | 空 | 例 `http://127.0.0.1:9380` |
| `RAGFLOW_API_KEY` | 空 | SecretStr，仅环境变量 |
| `RAGFLOW_DATASET_PREFIX` | `researchos` | 数据集名前缀 |
| `RAGFLOW_*_PATH` | 上表 | 可按上游版本覆盖 |
| `RAGFLOW_TIMEOUT_SECONDS` | 30（≤120） | 单次 HTTP |
| `RAGFLOW_PARSE_WAIT_SECONDS` | 0（≤600） | 0 表示上传后不等待解析完成 |
| `RAGFLOW_PARSE_POLL_SECONDS` | 1 | 解析轮询间隔 |
| `RAGFLOW_TOP_K` | 8（1–64） | 检索上限 |
| `RAGFLOW_SIMILARITY_THRESHOLD` | 0.2 | 0–1 |
| `RAGFLOW_VECTOR_SIMILARITY_WEIGHT` | 0.3 | 0–1 |
| `RAGFLOW_MAX_DOCUMENTS_PER_SYNC` | 2000 | 单次同步上限，超出 `truncated=true` |

## 4. 验收标准

| 编号 | Given/When/Then | 证据 |
| --- | --- | --- |
| R1 | 真实 `httpx` 调假 RAGFlow：创建数据集、multipart 上传、parse、retrieval 均被调用。 | `test_ragflow.py::test_ragflow_syncs_blocks_parses_and_maps_retrieval_to_block_ids` |
| R2 | 检索命中映射回真实 paper/version/block/page；伪 document_id 计入 dropped。 | 同上 |
| R3 | 幂等：第二次 sync 上传 0、跳过全部；内容未变不重复上传。 | 同上 |
| R4 | 权限：viewer 不能 sync、可 query；外部项目 404；归档项目 sync 409。 | `test_ragflow_permissions_paper_filter_and_archived_write` |
| R5 | paper_ids 过滤只上传/检索该项目文献；跨项目 paper id 404。 | 同上 |
| R6 | 未配置或错误 key：503 `ragflow_unavailable` / `ragflow_auth_failed`。 | `test_ragflow_unconfigured_is_explicit_503`、`test_ragflow_auth_failure_is_explicit` |

## 5. 技术决策与风险

- RAGFlow 多容器、>4GB，本机 1130M 窗口不可能同时运行；因此默认关闭、可选 compose，
  测试只用本地假服务。
- `RAGFLOW_PARSE_WAIT_SECONDS=0` 时上传即返回；解析仍在 RAGFlow 后台进行，检索可能短期
  未就绪。需要确定解析完成时设置等待时间并用 documents 端点轮询。
- 内容变化会新增文档，旧文档在远端成为孤儿；本地映射只指向新文档。后续可用 RAGFlow
  删除文档接口做 GC。
- 只用本地映射行的文档 ID，不信任远端返回的来源字段；无法映射的命中丢弃并计数。
- 不把 RAGFlow 结果伪装成 PaperQA2/pgvector 路径；两个后端独立，可同时存在。

## 6. 部署与运行手册

```bash
docker compose -f docker-compose.ragflow.yml --profile ragflow up -d
# 打开 http://127.0.0.1/ 创建 API key，然后：
# .env
RAGFLOW_ENABLED=true
RAGFLOW_BASE_URL=http://127.0.0.1:9380
RAGFLOW_API_KEY=<UI 创建的 key>
# 如需等待解析：RAGFLOW_PARSE_WAIT_SECONDS=120
```

内存下限：ragflow 2G + Elasticsearch 1G + MySQL 512M + Redis 128M + MinIO 256M，
合计约 3.9–4.2G；不得在 API/测试窗口启动。验证：
`curl -H "Authorization: Bearer $KEY" "$BASE/api/v1/datasets"` → `code:0`。

## 7. 验证记录

- `uv run pytest -q tests/test_ragflow.py` → `4 passed`（真实 `httpx`，127.0.0.1 假
  RAGFlow HTTP 服务；真实嵌入式 PostgreSQL 与解析块）。
- 组合回归（Notebook + PPT 导入 + 成果包归档 + 三个新集成）→ `33 passed`（另含模型/迁移漂移检查为 34 passed）。
- 迁移 `0062_oss_services` 在测试库升级通过；未启动真实 RAGFlow 多容器栈，未验证真实
  上游分块/解析延迟和大批量同步。
