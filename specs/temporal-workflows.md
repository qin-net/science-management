# 持久通知工作流：Temporal 集成（AUDIT-08 运行方式 / LAB-18 耐久执行）

- 状态：进行中
- 需求映射：`AUDIT-08`（通知 Outbox 与投递）、`LAB-18`（自动实验循环的耐久执行方向）。
- 复用来源：通知 Outbox、触发扫描、去重与重试（specs/notifications.md）；开发文档 §Temporal 决策“跨天执行、回调与恢复复杂时引入”。
- 结论：接入真实 `temporalio` Python SDK（`temporalio>=1.20`，锁定 1.37.0）。通知扫描/投递循环可选择由持久 Workflow 驱动；`TEMPORAL_ENABLED=false` 或 `TEMPORAL_HOST` 为空时保留原进程内循环。

## 1. 问题、目标、范围

**问题**：通知 worker 是自定义有界循环（`OutboxWorker.run_forever` → `run_once`）。进程重启会丢失循环状态，重试只靠数据库行；开发文档要求复杂/跨天流程使用 Temporal，但仓库里没有 `temporalio`、没有 workflow/worker，也没有可运行栈。

**目标**：

- 定义真实 Workflow + Activities，替换一个现有循环：通知扫描/投递周期。
- Activities 直接调用现有幂等函数：`notification_triggers.scan` 与 `notification_worker.deliver_batch`。
- Worker 入口 `python -m researchos.temporal_worker`，客户端启动器 `python -m researchos.temporal_client`。
- 明确 task queue、activity 超时、重试策略、持久循环间隔、`stop` signal 与取消处理。
- `TEMPORAL_ENABLED=false` 或 `TEMPORAL_HOST` 为空时，`notification_worker.main` 回退到原来的进程内有界循环。
- 提供低内存 `docker-compose.temporal.yml`（auto-setup + UI）与 runbook。
- 测试使用 SDK 自带的离线 time-skipping 测试环境执行真实 workflow/activities，并断言数据库幂等；另留 env-gated 本地 Temporal server 集成测试。

**非目标**：

| 不做 | 原因 |
| --- | --- |
| 把实验 flow 循环迁到 Temporal | 本切片只替换通知循环；实验 flow 继续使用现有 Runner 契约 |
| 引入 Temporal Cloud 或外部命名空间 | 默认自托管/本地；未配置时回退 |
| 用 Temporal 重写通知数据模型 | Outbox 与 dedupe 是既有事实；Workflow 只编排 |
| 在测试中 mock workflow 成功 | 使用真实测试环境；不能启动时明确跳过 |

## 2. 用户场景与行为

1. 运维设置 `TEMPORAL_ENABLED=true`、`TEMPORAL_HOST=temporal:7233`，启动 `python -m researchos.temporal_worker`。Worker 轮询 `TEMPORAL_TASK_QUEUE`（默认 `researchos-notifications`）。
2. 运维用 `python -m researchos.temporal_client` 启动唯一持久实例。固定 workflow id `researchos-notifications` + `USE_EXISTING`，重复启动不会产生并行调度器。
3. 每个周期：Activity `researchos.notification_scan` 扫描会议/任务触发；Activity `researchos.notification_deliver` 投递有界批次。两者分别提交数据库事务。
4. 周期间隔默认 `NOTIFICATION_SCAN_SECONDS`；设置 `max_cycles` 可做一次性/测试运行。
5. 运维发送 `stop` signal 或取消 workflow：workflow 在下一个检查点结束，返回已完成周期数和计数；不会在活动中途强杀（Temporal 取消语义）。
6. 未配置 Temporal：`notification_worker.main` 直接运行原 `OutboxWorker.run_forever`，行为与之前完全一致。

## 3. 数据与接口

### 3.1 配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `TEMPORAL_ENABLED` | `false` | 总开关 |
| `TEMPORAL_HOST` | `""` | 如 `localhost:7233`；为空时回退 |
| `TEMPORAL_NAMESPACE` | `default` | 命名空间 |
| `TEMPORAL_TASK_QUEUE` | `researchos-notifications` | Worker 与客户端必须一致 |

可选依赖：`backend/pyproject.toml` 的 `[project.optional-dependencies].temporal = ["temporalio>=1.20"]`；`uv.lock` 已锁定 `temporalio 1.37.0`。

### 3.2 Workflow 与 Activities（`backend/researchos/temporal_workflows.py`）

| 名称 | 类型 | 行为 |
| --- | --- | --- |
| `ResearchOSNotificationCycle` | Workflow | 循环执行 scan → deliver；`max_cycles=None` 为持久模式 |
| `researchos.notification_scan` | Activity（同步） | `notification_triggers.scan(...)` + commit |
| `researchos.notification_deliver` | Activity（同步） | `deliver_batch(...)` + commit |

- `NotificationWorkflowInput`：`max_cycles: int|None`、`interval_seconds: float`、`scan: bool`。
- `NotificationCycleResult`：`cycles`、`scanned`、`delivered` 计数、`stopped`、`cancelled`。
- 重试：`RetryPolicy(initial=1s, backoff=2.0, max_interval=30s, maximum_attempts=5)`，仅对数据库暂时性错误有意义；业务幂等由 dedupe key 与行内状态保证。
- 超时：`start_to_close_timeout=60s`。
- 控制：`stop` signal 置位；workflow `wait_condition` 等待 signal 或间隔超时；捕获 `asyncio.CancelledError` 后返回 `cancelled=true`。
- 同步 activities 由 Worker 的 `ThreadPoolExecutor(max_workers=4)` 执行，因为数据库会话是阻塞的。

### 3.3 入口

| 命令 | 作用 |
| --- | --- |
| `python -m researchos.temporal_worker` | 连接 `TEMPORAL_HOST`，注册 workflow/activities 并长期轮询 task queue |
| `python -m researchos.temporal_client --max-cycles 1 --wait` | 启动一次性周期并等待结果 |
| `python -m researchos.temporal_client` | 启动持久单实例（固定 id，`USE_EXISTING`） |
| `python -m researchos.notification_worker` | 有 Temporal 配置时转交 Temporal，否则运行进程内循环 |

### 3.4 本地运行栈（`docker-compose.temporal.yml`）

| 服务 | 镜像 | 内存上限 |
| --- | --- | --- |
| `temporal-postgres` | `postgres:16-alpine` | 192m |
| `temporal` | `temporalio/auto-setup:1.25.2` | 512m |
| `temporal-ui` | `temporalio/ui:2.31.3` | 128m |

`NUM_HISTORY_SHARDS=1`、`shared_buffers=16MB`、`max_connections=50`，合计约 832 MiB 上限（不含容器运行时开销），适合开发机。UI 位于 <http://localhost:8233>，API 在 `localhost:7233`。

## 4. Runbook

```bash
# 1) 启动本地 Temporal（可选；不使用 Temporal 时跳过）
docker compose -f docker-compose.temporal.yml up -d
# 等待 auto-setup 完成（首次约 30–60 秒），UI http://localhost:8233

# 2) 安装依赖
cd backend && uv sync --extra dev --extra dvc --extra temporal

# 3) 配置
export TEMPORAL_ENABLED=true
export TEMPORAL_HOST=localhost:7233
export TEMPORAL_NAMESPACE=default
export TEMPORAL_TASK_QUEUE=researchos-notifications

# 4) 启动 worker（另一个终端）
cd backend && uv run python -m researchos.temporal_worker

# 5) 启动一个一次性周期并等待
cd backend && uv run python -m researchos.temporal_client --max-cycles 1 --wait
#   或启动持久实例
cd backend && uv run python -m researchos.temporal_client

# 6) 停止/排障
#   - 在 UI 中对 workflow 发送 stop signal 或 terminate
#   - docker compose -f docker-compose.temporal.yml logs -f temporal
#   - docker compose -f docker-compose.temporal.yml down
```

回退：删除/清空 `TEMPORAL_ENABLED` 或 `TEMPORAL_HOST`，直接运行 `python -m researchos.notification_worker`，即恢复原进程内循环。

## 5. 验收标准

- **Given** `temporalio` 已安装，**When** 用 `WorkflowEnvironment.start_time_skipping()` 运行 workflow，**Then** 真实 activities 调用 PostgreSQL，产生/投递通知；第二周期扫描被 dedupe，结果 `scanned=1`、`sent=1`、Outbox 仅一行。
- **Given** 持久模式 workflow 正在等待下一周期，**When** 客户端取消，**Then** workflow 返回 `cancelled=true`，不挂起。
- **Given** `TEMPORAL_ENABLED=false`，**When** 调用 `notification_worker.main`，**Then** 走进程内 `OutboxWorker.run_forever`。
- **Given** `TEMPORAL_ENABLED=true` 且 host 非空，**When** 调用 `notification_worker.main`，**Then** 转交 `temporal_worker.main`。
- **Given** 设置 `TEST_TEMPORAL_HOST` 并启动本地 dev server，**When** 运行集成测试，**Then** 真实客户端/worker 完成一个周期。
- 未启动测试环境时，离线测试明确 skip，不伪造 workflow 已运行。

## 6. 技术决策与风险

- **替换通知循环**：它是现有最有界、最幂等的循环，activities 可直接复用服务函数，风险最小。
- **同步 activities + 线程池**：避免在事件循环里阻塞数据库；与现有 SQLAlchemy 会话工厂兼容。
- **固定 workflow id + `USE_EXISTING`**：天然防止重复调度器；一次性运行用独立 id。
- **风险**：Temporal 增加运维组件与内存占用；因此默认关闭，且 compose 使用低内存设置。
- **风险**：activity 重试与扫描重复执行。两者都幂等（dedupe key + 行内状态），测试覆盖。
- **风险**：Windows 下 time-skipping 测试依赖 SDK 自带 test server；已验证可离线启动。若目标机器禁止本地子进程，使用 env-gated 集成测试。

## 7. 验收证据

2026-12-04：

```bash
cd backend && uv sync --extra dev --extra dvc --extra temporal
RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short -p no:cacheprovider \
  tests/test_temporal_workflows.py
```

实际结果：`tests/test_temporal_workflows.py` 3 passed、1 skipped（skip 为未设置 `TEST_TEMPORAL_HOST` 的本地 server 集成用例）；与通知/实验/评测相关套件合计 `51 passed, 1 skipped`。真实 `temporalio 1.37.0` 的 `WorkflowEnvironment.start_time_skipping()` 离线执行 workflow 与 activities：首个周期扫描并投递任务提醒，第二周期被 dedupe（`scanned=1`、`sent=1`、Outbox 仅一行）；已在至少一个真实周期后通过 `handle.cancel()` 取消并得到 `cancelled=true`；入口回退选择通过。`python -m researchos.temporal_worker` 在未配置时明确报错，`temporal_client`/worker 可导入。未连接 Cloud，未写开发库。内存：compose 三个服务上限合计约 832 MiB；测试进程与 SDK 内置 test server 峰值约 200–300 MiB。
