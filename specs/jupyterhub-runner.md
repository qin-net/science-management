# 真实 JupyterHub / Jupyter Server Notebook Runner（LAB-08 / LAB-09）

## 1. 问题、目标与范围

现有 Notebook 切片只有通用 Runner Bridge：未配置时显式 `unavailable`，从不执行代码。
本切片新增可选择的真实后端 `NOTEBOOK_RUNNER_BACKEND=jupyterhub`，由 ResearchOS
直接调用 JupyterHub 与 Jupyter Server 的公开 API，完成用户服务器启动、Notebook 上传、
内核创建、单元格执行、结果轮询和内核清理。通用 Bridge（`NOTEBOOK_RUNNER_BACKEND=bridge`）
保持不变，作为无法部署 JupyterHub 时的现有接缝。

### 目标

- JupyterHub REST：读取用户模型、启动用户服务器、轮询直到 `ready` 并解析服务器 URL。
- Jupyter Server REST：创建目录、上传 `.ipynb`、创建/删除/中断内核。
- 执行：通过 Jupyter 官方 messaging WebSocket
  `GET /api/kernels/{kernel_id}/channels` 发送 `execute_request`，接收
  `stream` / `execute_result` / `display_data` / `error` / `execute_reply`，映射为现有
  `RunnerOutcome`。
- 所有 HTTP 调用使用 `httpx`，有界超时；凭据只从环境读取，不写日志、不返回前端。
- 未配置、上游 503、超时、握手失败一律记录 `unavailable` 或 `failed`，不伪造成功。

### 非目标

- 不自研 JupyterHub、用户系统、容器编排或任意命令执行。
- 不调用 Jupyter Server 的 Terminal API，不拼接 shell 命令。
- 不持久化内核变量；进程重启后未完成的 job 由轮询显式失败/未知处理，不返回假输出。
- 不实现交互式流式输出、文件产物回收或 GPU 调度。

### 需求映射

| ID | 范围 |
| --- | --- |
| LAB-08 | 项目 Notebook 的执行请求接到真实 Jupyter Kernel |
| LAB-09 | 真实 JupyterHub/Jupyter Server 适配器、超时、不可用与清理 |

## 2. 用户行为

1. 部署方设置 `NOTEBOOK_RUNNER_BACKEND=jupyterhub`、Hub API URL 与服务 token；或直接设置
   一个 Jupyter Server URL 跳过 Hub。
2. 成员点击运行代码单元格。ResearchOS 确保用户服务就绪，上传单单元格 Notebook，创建
   内核并异步执行；执行记录进入 `running`。
3. 成员刷新执行记录，适配器轮询内存 job；完成后写入有界文本输出、耗时或失败码，并删除
   内核。
4. 未配置时 `GET /api/v1/projects/{id}/notebooks/runner-status` 返回 503
   `runner_unavailable`；`POST executions` 仍是 201 + `unavailable`，没有输出。
5. 上游 spawn 返回 5xx 或超时：执行记录 `unavailable`，`runner_job_id` 为空。
6. 代码本身抛错：执行记录 `failed`，`error_code` 来自内核 `ename`。

## 3. 接口、端点与配置

### 3.1 JupyterHub（`JUPYTERHUB_API_URL`，默认 `.../hub/api`）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/users/{username}` | 读取 `server.ready/url/pending`；404 表示用户/服务不存在 |
| POST | `/users/{username}/server` | 启动单用户服务器；接受 200/201/202/409 |

认证头为 Jupyter 官方 `Authorization: token <JUPYTERHUB_TOKEN>`。`JUPYTERHUB_PUBLIC_URL`
为空时从 API URL 去掉 `/hub/api` 推导；服务器返回相对 URL 时拼成绝对地址。

### 3.2 Jupyter Server（Hub 返回的 URL，或 `JUPYTER_SERVER_URL`）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| PUT | `/api/contents/{path}` | 创建目录、上传 nbformat 4 Notebook |
| POST | `/api/kernels` | 创建内核，`{"name": "python3"}` |
| DELETE | `/api/kernels/{id}` | 清理内核 |
| POST | `/api/kernels/{id}/interrupt` | 执行超时后中断 |
| GET (WS) | `/api/kernels/{id}/channels?session_id=...` | 官方 Jupyter messaging 执行通道 |

Jupyter Server 没有 HTTP `execute` 端点；官方执行协议就是 WebSocket messaging。本实现未
发明 REST 端点，也未使用 Terminal/命令执行。

### 3.3 配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `NOTEBOOK_RUNNER_BACKEND` | `bridge` | `bridge` 保留旧契约；`jupyterhub` 启用本客户端 |
| `JUPYTERHUB_API_URL` | 空 | 例 `http://127.0.0.1:8000/hub/api` |
| `JUPYTERHUB_PUBLIC_URL` | 空 | 可选，覆盖相对服务器 URL 的基地址 |
| `JUPYTERHUB_TOKEN` | 空 | SecretStr，仅环境变量 |
| `JUPYTERHUB_USERNAME` | `researchos-runner` | 专用服务用户 |
| `JUPYTER_SERVER_URL` | 空 | 直连 Jupyter Server，跳过 Hub spawn |
| `JUPYTER_SERVER_TOKEN` | 空 | 直连 token；为空时回退 Hub token |
| `JUPYTER_KERNEL_NAME` | `python3` | 内核名 |
| `JUPYTER_NOTEBOOK_DIR` | `researchos` | Contents 根目录 |
| `JUPYTER_HTTP_TIMEOUT_SECONDS` | 15（≤120） | 单次 REST 超时 |
| `JUPYTER_SPAWN_TIMEOUT_SECONDS` | 120（≤600） | spawn 总等待 |
| `JUPYTER_SPAWN_POLL_SECONDS` | 1（0.05–10） | 轮询间隔 |
| `JUPYTER_EXECUTION_TIMEOUT_SECONDS` | 60（≤600） | 单元格执行上限 |
| `JUPYTER_MAX_OUTPUT_CHARS` | 20000（≤100000） | 输出截断 |

### 3.4 状态映射

- 提交前失败（spawn/上传/建内核）→ `unavailable`，无 job id。
- 执行线程已启动 → 立即返回 job id，执行行 `running`；GET 轮询。
- 内核 `execute_reply.status != ok` → `failed`，保留有界输出和 ename/evalue。
- 超时 → 中断内核并 `failed`，`error_code=jupyter_timeout`。
- 未知 job id（进程重启）→ 适配器拒绝轮询，执行行保持 `running`，不伪造结果。

## 4. 验收标准

| 编号 | Given/When/Then | 证据 |
| --- | --- | --- |
| J1 | 直连 Jupyter Server：上传 Notebook、创建内核、执行输出与 `execute_result` 合并、删除内核。 | `test_jupyter_runner.py::test_direct_jupyter_server_uploads_notebook_executes_kernel_and_maps_output` |
| J2 | Hub 模式：第一次 GET 无服务器 → POST spawn → 轮询 ready → 取得 URL；API 执行行从 `running` 变 `succeeded`。 | `test_jupyterhub_spawns_user_server_and_executes_through_notebook_api` |
| J3 | 未配置 backend：runner-status 503，执行显式 `unavailable` 且无输出。 | `test_jupyterhub_unconfigured_is_explicitly_unavailable` |
| J4 | spawn 返回 503：执行 `unavailable`，没有内核执行。 | `test_jupyterhub_spawn_failure_records_unavailable` |
| J5 | 真实 `httpx`/`websockets` 客户端打到本地假 Hub/Server；断言 token 头、spawn、contents、kernel、WS 执行。 | 上述测试 |
| J6 | 既有 Bridge 行为和 `tests/test_lab_notebook.py` 不回归。 | 回归命令见 §7 |

## 5. 技术决策与风险

- 真实 Jupyter Server 无 HTTP execute；使用官方 WebSocket messaging 是唯一不伪造的路径。
- 后台线程保存 job 结果于有界内存（最多 256 条，完成后 1 小时清理）。进程重启会丢失
  未完成结果，但不会返回假成功；部署应缩短执行时间或重启后重新运行。
- `DockerSpawner` 需要 Docker socket（等价 root）；仅建议专用主机。单机轻量路径使用
  `JUPYTER_SERVER_URL` 直连，避免 Hub 和 spawner。
- 输出只保留文本，不含 image/HTML；大输出截断。内核、Notebook 与目录均以 ID 派生，
  不接受用户文件名。
- 内存：直连 Jupyter Server 约 768M；Hub + 单用户约 1.5–2G，超过宿主 1130M 窗口，必须
  可选启动且不得在测试窗口运行。

## 6. 部署与运行手册

```bash
# 轻量直连（推荐本机）
export JUPYTER_SERVER_TOKEN="$(openssl rand -hex 24)"
docker compose -f docker-compose.jupyterhub.yml --profile jupyterhub up -d jupyter-server
# .env
NOTEBOOK_RUNNER_BACKEND=jupyterhub
JUPYTER_SERVER_URL=http://127.0.0.1:8888
JUPYTER_SERVER_TOKEN=...

# 完整 Hub（需专用主机和 Docker socket）
export JUPYTERHUB_API_TOKEN="$(openssl rand -hex 24)"
export JUPYTERHUB_RUNNER_PASSWORD="$(openssl rand -hex 16)"
docker compose -f docker-compose.jupyterhub.yml --profile jupyterhub-hub up -d
# .env
NOTEBOOK_RUNNER_BACKEND=jupyterhub
JUPYTERHUB_API_URL=http://127.0.0.1:8000/hub/api
JUPYTERHUB_TOKEN=...
JUPYTERHUB_USERNAME=researchos-runner
```

验证：`curl -H "Authorization: token $TOKEN" "$HUB/users/researchos-runner"`；或在 API
层 `GET /api/v1/projects/{id}/notebooks/runner-status` 返回 200。测试窗口只使用本地假服务，
不启动 compose。

## 7. 验证记录

- `uv run pytest -q tests/test_jupyter_runner.py tests/test_lab_notebook.py` →
  `10 passed`（真实嵌入式 PostgreSQL；JupyterHub/Server 为 127.0.0.1 假 HTTP+WebSocket，
  客户端使用真实 `httpx`/`websockets`）。
- 组合回归（Notebook + PPT 导入 + 成果包归档 + 三个新集成测试）→ `33 passed`（另含模型/迁移漂移检查为 34 passed）。
- `python -c "import researchos.main"` → 通过；`ruff check` 新文件与迁移 → 通过。
- 未启动真实 JupyterHub compose，未验证真实 DockerSpawner、GPU 内核和大输出。
