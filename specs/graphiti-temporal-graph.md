# Spec Graphiti 时态知识图谱（BRAIN-01、BRAIN-08）

- 状态：适配器、Compose、接口与本地用例已实现；真实 Neo4j 集成用例按环境变量门控，本机无 Docker 未执行
- 需求映射：`BRAIN-01`（统一科研对象图谱）、`BRAIN-08`（知识记忆）
- 依赖：[brain-research-graph.md](./brain-research-graph.md)（只读、有出处的确定性图谱）、[brain-project-memory-decisions.md](./brain-project-memory-decisions.md)、[010 组会](./010-p0-meetings.md)、[003 笔记](./003-p0-notes-annotations.md)、[lightrag-retrieval.md](./lightrag-retrieval.md)

## 1. 目标与范围

把 `graphiti-core` 作为**可选**的时态知识图谱适配器，使用 Neo4j 或 FalkorDB 作为后端。它补充而不是替代 `brain-research-graph` 的确定性只读图谱：

1. 每个项目一个 `group_id`（`project-{uuid}`），写入、查询、列 episode 都限定该组。
2. episode 只从真实 ResearchOS 对象派生：论文、笔记、决策、会议；保留对象 ID、项目、时间和原文内容。
3. 提供新增 episode、查询事实、列出最近 episode、查看状态的接口。
4. 未启用、未配置 Neo4j、缺少模型/嵌入或依赖未安装时，返回明确 unavailable/503，不伪造任何节点、边或事实。
5. 模型复用现有 `ANTHROPIC_*` 网关；嵌入复用本地 E5（`PRIVATE_EMBEDDING_MODEL_DIR`）。测试可用 `graph_driver`/`llm_client`/`embedder`/`cross_encoder` 注入替身。

非目标：

| 不做 | 原因与去向 |
| --- | --- |
| 用 Graphiti 替代 `papers/notes/decisions/meetings` 业务表 | 业务事实、权限和版本仍以 PostgreSQL 为准 |
| 把 Graphiti 推断边混入 `GET /brain-graph` | 确定性图谱只画存储证据；两者接口分离 |
| 未配置时返回空图并声称成功 | 必须显式 unavailable，避免把“没查”当成“没有” |
| 多项目共享 group | 每个请求按项目组限定 |
| 自动全量同步所有历史对象 | 本轮为显式 episode 写入；批量同步另行设计 |

## 2. 用户流程与权限

- viewer 可读 `GET /projects/{id}/graphiti/status`、`GET /projects/{id}/graphiti/episodes`、`POST /projects/{id}/graphiti/query`。
- 写入 episode 可能消耗模型额度，`POST /projects/{id}/graphiti/episodes` 需要项目 `run` capability；viewer 403。
- 非成员一律 404。
- 对象必须属于本项目；跨项目或不存在返回 404，不泄露存在性。
- 不把 episode 原文写入应用日志；查询不写业务表。

## 3. 设置与部署

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `GRAPHITI_ENABLED` | `false` | 总开关 |
| `GRAPHITI_NEO4J_URI` | 空 | 例如 `bolt://localhost:7687`；为空时显式 `neo4j_not_configured` |
| `GRAPHITI_NEO4J_USER` | `neo4j` | 数据库用户 |
| `GRAPHITI_NEO4J_PASSWORD` | 空 | 数据库密码；为空时显式不可用 |
| `GRAPHITI_EMBEDDING_DIM` | `384` | 本地 E5 维度；仅记录契约，Graphiti 不建向量索引 |

部署：仓库根目录的 [`docker-compose.graphiti.yml`](../docker-compose.graphiti.yml) 提供 `neo4j:5-community` 与认证卷。

```bash
GRAPHITI_NEO4J_PASSWORD=researchos-graphiti \
  docker compose -f docker-compose.graphiti.yml up -d
export GRAPHITI_NEO4J_URI=bolt://localhost:7687
export GRAPHITI_NEO4J_USER=neo4j
export GRAPHITI_NEO4J_PASSWORD=researchos-graphiti
```

依赖：`graphiti = ["graphiti-core>=0.9", "neo4j>=5"]`。本轮锁定 `graphiti-core 0.32.1`、`neo4j 6.4.1`。

## 4. Episode 派生

| 对象 | 内容 | reference_time |
| --- | --- | --- |
| 论文 | 标题、作者、年份、DOI、venue、摘要、当前版本号 | `updated_at` |
| 笔记 | 笔记正文；有锚点时附原文引文 | `updated_at` |
| 决策 | 标题、决策、理由、备选、状态、决策时间、复查时间 | `decided_at` |
| 会议 | 标题、开始时间、地点、时长 | `starts_at` |

episode `name` 为 `类型:对象 UUID`，`source_description` 为 `ResearchOS {type} {id}`，`source` 为 `EpisodeType.text`，`group_id` 为项目组。时间统一为 UTC。

## 5. 接口

`GET /api/v1/projects/{project_id}/graphiti/status`

```json
{"enabled": true, "available": true, "reason": null,
 "uri": "bolt://localhost:7687", "group_id": "project-<uuid>"}
```

不可用原因：`disabled`、`graphiti_not_installed`、`neo4j_not_configured`、`neo4j_password_not_configured`、`llm_not_configured`、`embedding_not_configured`。

`POST /api/v1/projects/{project_id}/graphiti/episodes`（run）

请求：`{"object_type": "paper|note|decision|meeting", "object_id": "<uuid>"}`

```json
{"status": "ok", "episode_uuid": "...", "name": "note:...",
 "group_id": "project-...", "source": "text", "valid_at": "...",
 "object_type": "note", "object_id": "..."}
```

`POST /api/v1/projects/{project_id}/graphiti/query`（viewer）

请求：`{"query": "...", "limit": 10}`；执行 Graphiti 自己的 `search`，按 `group_ids=[group]` 限定。

```json
{"status": "ok", "group_id": "project-...", "facts": [
  {"uuid": "...", "fact": "...", "group_id": "project-...",
   "source_node_uuid": "...", "target_node_uuid": "...",
   "valid_at": "...", "invalid_at": null, "created_at": "...",
   "episodes": ["..."]}
]}
```

`GET /api/v1/projects/{project_id}/graphiti/episodes`（viewer）返回最近 episode（`retrieve_episodes`，默认 20 条）。

## 6. 验收标准

- G1 未配置：status 明确 `disabled`/`neo4j_not_configured`；query/episode 返回 503 稳定错误码，绝不返回伪造 facts。
- G2 派生：论文/笔记/决策/会议到 episode 的标题、正文、项目 metadata 与 UTC 时间由真实数据库行产生。
- G3 权限：viewer 读；写 episode 需 run；outsider 404；跨项目对象 404。
- G4 真实后端：设置 `GRAPHITI_NEO4J_URI` 后，使用 graphiti-core 真实 `Graphiti` API 与 Neo4j 驱动写入 episode，并用 `retrieve_episodes`/`search` 读回；未设置时用例跳过并明确原因。
- G5 测试不调用公网模型：集成用例注入确定性的 LLM/embedding/cross-encoder 客户端。
- 未验证：本机没有 Docker，真实 Neo4j 写入/查询、真实 Anthropic 抽取质量和 FalkorDB 路径均未执行。

## 7. 验收证据

- `cd backend && uv run pytest -q --tb=short -p no:cacheprovider tests/test_graphiti_temporal.py`：不可用状态、ACL、真实对象派生；Neo4j 用例因 `GRAPHITI_NEO4J_URI` 缺失跳过。
- `docker-compose.graphiti.yml` 提供 `neo4j:5-community` 与认证；需要外部 Neo4j 的用例只在环境变量存在时运行。
- 锁定版本：`graphiti-core 0.32.1`、`neo4j 6.4.1`。
- 已知限制：`Graphiti.add_episode` 的实体抽取由真实网关完成；Cypher/Neo4j 的实际延迟、索引约束并发与 FalkorDB 兼容性待远端验收。
