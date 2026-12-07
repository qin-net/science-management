# 可选开源服务：真实部署与客户端冒烟

本文件记录 ResearchOS 可选开源组件的**真实进程部署**验证，而不是假服务用例。所有命令都在
远端验收机执行，凭据只从环境变量读取；任何未实际跑通的项都明确写“未验证”，不把假服务通过
当成真实服务通过。

## 1. 主机约束

验收机：4 vCPU / 3655 MiB RAM / 40 GiB 磁盘。验收期间暂停了 11 个无关业务容器，可用内存约
2.9 GiB；拉取镜像和安装可选依赖后，磁盘余量在 0.8–2.3 GiB 之间波动。内存和磁盘决定了一次
只能启动一个中型服务。`scripts/smoke_service.sh` 把下表的启动、等待、冒烟和清理串成一条命令，
并在可用内存不足时拒绝启动。

## 2. 服务矩阵

| 服务 | ResearchOS 客户端 | 独立进程启动方式 | 约需内存 | 约需磁盘 | 本机可行性 | 真实冒烟入口 |
| --- | --- | --- | --- | --- | --- | --- |
| Temporal | `researchos.temporal_client` / `temporal_workflows` | `docker-compose.temporal.yml` | 0.9 GiB | 0.3 GiB | 可 | `TEST_TEMPORAL_HOST=localhost:7233 pytest tests/test_temporal_workflows.py` |
| Graphiti + Neo4j | `researchos.graphiti_backend` | `docker-compose.graphiti.yml` | 1.6 GiB | 0.6 GiB | 可（需 graphiti extra） | `GRAPHITI_NEO4J_URI=bolt://127.0.0.1:7687 pytest tests/test_graphiti_temporal.py::test_graphiti_real_neo4j_episode_roundtrip` |
| Jupyter Server | `researchos.jupyter_runner` | `docker-compose.jupyterhub.yml`（`jupyter-server` profile） | 0.8 GiB | 0.8 GiB | 可 | `python scripts/oss_smoke.py jupyter --url ... --token ...` |
| MLflow | `researchos.mlflow_tracking` | `mlflow server`（外部部署；客户端用 `mlflow-skinny`） | 0.3 GiB | 0.2 GiB | 可 | `python scripts/oss_smoke.py mlflow --uri http://127.0.0.1:5000` |
| Presenton | `researchos.presenton` | `docker-compose.presenton.yml` | 1.5 GiB + LLM | 1 GiB+ | 内存与磁盘紧张；生成需 LLM | `python scripts/oss_smoke.py health/presenton ...` |
| RAGFlow | `researchos.ragflow` | `docker-compose.ragflow.yml` | >4 GiB | >2 GiB | 不可（本机） | 只用 `tests/test_ragflow.py` 假服务 |
| PaperAgent | `researchos.paperagent` | `deploy/paperagent/docker-compose.yml` + OpenSandbox | >3.3 GiB | >3 GiB | 不可（本机） | `scripts/paperagent_smoke.py` 已校验未配置路径；真实上游待更大主机 |
| LightRAG | `researchos.lightrag_backend` | 库内运行，无独立服务 | 取决于模型 | 小 | 可（extra + fake embed/LLM） | `pytest tests/test_lightrag_retrieval.py` |
| DVC | `researchos.dvc_store` | 本地仓库，无服务 | 小 | 小 | 可 | `pytest tests/test_dvc_versioning.py` |
| LangGraph | `researchos.literature_analysis` | 库内运行 | 小 | 小 | 可 | `pytest tests/test_literature_analysis.py` |
| PaperQA2 | `researchos.paperqa_adapter` | 库内运行 | 小 | 中 | 可（配置网关） | `pytest tests/test_paperqa_adapter.py` |
| Docling | `researchos.parsers.docling_adapter` | 独立 venv（约 1.3 GiB） | 取决于模型 | >1.3 GiB | 本机磁盘不足 | env-gated `test_docling_adapter.py` |

## 3. 逐项命令

### 3.1 Temporal

```bash
docker compose -f docker-compose.temporal.yml up -d
# 等待 127.0.0.1:7233 可连接
TEST_TEMPORAL_HOST=localhost:7233 pytest -q tests/test_temporal_workflows.py
docker compose -f docker-compose.temporal.yml down -v
```

### 3.2 Graphiti + Neo4j

```bash
GRAPHITI_NEO4J_PASSWORD=researchos-graphiti \
  docker compose -f docker-compose.graphiti.yml up -d
GRAPHITI_NEO4J_URI=bolt://127.0.0.1:7687 \
GRAPHITI_NEO4J_USER=neo4j \
GRAPHITI_NEO4J_PASSWORD=researchos-graphiti \
  pytest -q tests/test_graphiti_temporal.py::test_graphiti_real_neo4j_episode_roundtrip
docker compose -f docker-compose.graphiti.yml down -v
```

### 3.3 Jupyter Server

```bash
JUPYTER_SERVER_TOKEN="$(openssl rand -hex 24)" \
  docker compose -f docker-compose.jupyterhub.yml --profile jupyterhub up -d jupyter-server
python scripts/oss_smoke.py jupyter --url http://127.0.0.1:8888 --token "$JUPYTER_SERVER_TOKEN"
docker compose -f docker-compose.jupyterhub.yml --profile jupyterhub down -v
```

### 3.4 MLflow

```bash
mlflow server --host 127.0.0.1 --port 5000 \
  --backend-store-uri sqlite:////tmp/researchos-mlflow.db \
  --default-artifact-root /tmp/researchos-mlflow-artifacts
python scripts/oss_smoke.py mlflow --uri http://127.0.0.1:5000
```

### 3.5 Presenton

```bash
PRESENTON_API_KEY="$(openssl rand -hex 24)" \
  docker compose -f docker-compose.presenton.yml --profile presenton up -d
python scripts/oss_smoke.py health --url http://127.0.0.1:5000
python scripts/oss_smoke.py presenton --url http://127.0.0.1:5000 --api-key "$PRESENTON_API_KEY"
docker compose -f docker-compose.presenton.yml --profile presenton down -v
```

### 3.6 库内组件

```bash
pytest -q tests/test_lightrag_retrieval.py
pytest -q tests/test_dvc_versioning.py
pytest -q tests/test_literature_analysis.py
pytest -q tests/test_paperqa_adapter.py
```

## 4. 结果（2026-12-06，验收机实测）

主机在验收时暂停了 11 个无关容器，空闲内存约 2.7 GiB。每项跑完即 `down -v` 并删除临时目录。

| 服务 | 结果 | 客户端证据 | 备注 |
| --- | --- | --- | --- |
| Temporal 1.25.2 | 通过 | `tests/test_temporal_workflows.py` 4 passed | 真实 gRPC `localhost:7233`，工作流提交/查询/取消走真实服务 |
| Graphiti + Neo4j 5 | 通过 | `test_graphiti_real_neo4j_episode_roundtrip` 1 passed | 真实 bolt 写入 episode、列出、检索；确定性 LLM/embedder |
| Jupyter Server 2.21.1 | 通过 | `oss_smoke.py jupyter` → `42`，`status=succeeded`，397 ms | 真实 REST + WebSocket 内核；本机 8888 被宝塔面板占用，改用 8899 |
| MLflow 3.18.0 | 通过 | `oss_smoke.py mlflow` → `status=logged`，读回同一 run | 真实 tracking server + SQLite backend |
| Presenton | 未运行 | 仅单测假服务 | 需 1.5 GiB + 外部 LLM；当时磁盘余量 0.9 GiB，镜像拉取会占满根盘 |
| RAGFlow | 未运行 | 仅单测假服务 | 组件合计 >4 GiB 内存，超出 3655 MiB 主机 |
| PaperAgent | 未运行 | `scripts/paperagent_smoke.py` 覆盖未配置路径 | 需 OpenSandbox + 2 GiB backend + PostgreSQL，合计 >3.3 GiB；无 LICENSE，不复制源码 |

真实部署暴露并修复的问题：

1. **Temporal compose 启动即退出**：`temporalio/auto-setup:1.25.2` 不包含
   `config/dynamicconfig/development-sql.yaml`，原 compose 指向该文件导致
   `dynamic config ... no such file`。已删除 `DYNAMIC_CONFIG_FILE_PATH`，保留
   `NUM_HISTORY_SHARDS=1`，服务正常启动。
2. **Graphiti 真实客户端**：`graphiti-core` 用 Pydantic `isinstance` 校验
   `LLMClient/EmbedderClient/CrossEncoderClient`，测试里的鸭子类型假客户端被拒绝。已让真实
   roundtrip 的假客户端继承对应 ABC；适配器本身无需改动。
3. **Jupyter 部署环境**：8888 被主机上的宝塔面板占用，且以 root 运行需 `--allow-root`；
   目标 venv 未注册 `python3` kernelspec。安装 `ipykernel` 并注册后，真实内核执行成功。
   这些是部署前置条件，不是客户端协议错误；客户端在正确服务上返回 `42`。

未通过真实部署验证的服务不会被标记为“完成”。Presenton/RAGFlow/PaperAgent 的客户端代码由
单元测试覆盖，真实端到端验收需在内存 ≥8 GiB、磁盘 ≥10 GiB 的主机执行本文第 3 节的命令。

## 5. 浏览器端到端（真实 Chromium）

验收机另装了 Playwright 1.64.1 与 Chromium build 1248（无头模式），由 `scripts/e2e.py`
启动 PostgreSQL、Alembic、假模型/上游、API、worker 和 Next 前端，再由 Playwright 驱动真实
浏览器。日志在 `/srv/researchos-dev/logs/e2e-reader2.log`。

已通过的两项：

- `PDFium keeps text and pages readable when the structure parser is disabled`：真实浏览器上传、
  解析、打开 PDF，确认结构面板显示 PDFium，且未出现 Docling 入口。
- `a versioned structure item opens its PDF page and highlights the region`：真实浏览器中点击
  版本化结构条目，跳到第 2 页，高亮框与接口返回的归一化坐标误差在 0.01 内；页级定位的表格
  条目不显示高亮。

第一次运行 `D1 a new user imports a paper...` 时，测试用 `getByText("还没有项目")` 同时匹配到
项目页的空状态和工作区仪表盘的同类提示，触发 Playwright 严格模式而失败；这是测试选择器问题，
不是应用回归。已改为匹配完整句子（`还没有项目，先创建一个吧。` / `还没有文献，上传第一篇
PDF 吧。`）。修正后的定向重跑在启动 Chromium 后遇到验收机内存不足，连同主机 SSH 会话一起
中止，因此**修正后的结果未取得**。本轮不把 D1/D2 标记为通过；在内存更充裕的机器上应重跑：

```bash
PATH=/srv/researchos-dev/tools/node-v24.10.0-linux-x64/bin:$PATH \
PLAYWRIGHT_BROWSERS_PATH=/srv/researchos-dev/ms-playwright \
  python scripts/e2e.py web/e2e/reader.spec.ts
```

这一轮把验收机压到了 swap，ssh 无法完成 banner 交换；只能由机器所有者在腾讯云控制台重启。
重启后已恢复：`es-tmd`（本轮唯一被我们停止的容器）重新启动，其余 10 个容器按各自策略
自动启动，共 11 个在运行；没有遗留的 Next/Playwright/Chromium/uvicorn/`pg-e2e` 进程。重启后
可用内存约 1.6–2.0 GiB，根盘只剩 2.4 GiB，因此**浏览器栈与后端全量套件不应同时或再次在
这台主机上运行**。后续浏览器验收应放到内存 ≥8 GiB 的机器上执行。
