# 可选 Redis 协调、限流与短缓存

## 1. 问题与目标

开发文档把 Redis 列为可选组件：只承担短期缓存和限流，正式任务状态仍持久化。当前解析 Worker 使用 PostgreSQL `SKIP LOCKED` + `lease_expires_at` 租约，通知 Worker 依赖行锁，协作写入使用进程内固定窗口限流。单机运行正确，但多进程/多机部署时进程内限流无法共享，通知触发扫描也没有跨进程单例保护。

本规格引入真实 `redis-py` 客户端作为**可选协调层**：

- `REDIS_URL` 为空时完全禁用 Redis，解析/通知/限流/读取行为与现状一致。
- 配置后，任务与 Worker 租约使用 `SET key token NX PX ttl`，释放与续租使用 Lua 比较后删除/续期。
- 协作写入限流改为 Redis 滑动窗口（Lua），进程内窗口保留为降级路径。
- 为通知偏好这一确定性读取增加 TTL 缓存，写入成功后显式失效。
- 健康检查与启动日志报告 Redis 状态，不输出 URL、主机或凭据。

PostgreSQL 始终是任务状态、租约归属和通知投递的事实来源；Redis 只减少竞争和重复工作，丢失或重启不会丢任务。

范围外：不迁移任务表、不使用 Redis Streams 替代 outbox、不缓存权限数据、不引入 Redis 集群管理。

需求映射：基础设施改进，不新增或修改 `REQUIREMENTS.md` 功能行。开发文档 11.4 的 Redis 可选定位保持不变。

## 2. 行为

### 2.1 解析 Worker 租约

1. Worker 取得数据库候选行（保留 `FOR UPDATE SKIP LOCKED`）。
2. 若 Redis 启用，先尝试 `SET <prefix>:lock:job:<job_id> <token> NX PX <ttl>`。
   - 成功：继续把 `Job` 标为 `running`，`Claim` 携带 token。
   - 其他 Worker 持有：回滚事务并等待，不更新数据库。
   - Redis 报错：记录异常类型并继续原有数据库路径，避免协调层故障阻塞解析。
3. 运行期间 `renew()` 同时续期数据库租约和 Redis 租约。Redis 键丢失且无法以同 token 重建时抛出 `LeaseLost`；数据库 fencing（`lease_owner` + `attempts`）仍会丢弃迟到结果。
4. 成功、失败、取消、干净退出都使用比较后删除；旧 token 无法删除新持有者的租约。
5. Worker 进程崩溃时数据库租约与 Redis TTL 都会过期，另一 Worker 可接管；不会产生重复块，因为发布仍以数据库归属为栅栏。
6. 心跳还维护 `<prefix>:lock:worker:<worker_id>`，用于跨进程可见的 Worker 标记；数据库 `worker_heartbeats` 仍是健康检查依据。

### 2.2 通知 Worker 租约

`OutboxWorker` 在扫描时间触发器前尝试 `<prefix>:lock:notification:scan`。只有持有者扫描；其他进程跳过本轮扫描但仍可投递 outbox 行（投递本身由 `SKIP LOCKED` 保护）。Redis 未配置或报错时退回现状：每个进程都可扫描，`dedupe_key` 防重。

### 2.3 协作写入限流

`researchos.ratelimit.RateLimiter` 在 `REDIS_URL` 存在时使用单个 Lua 脚本维护 ZSET 滑动窗口：

- 移除窗口外的成员，计数达到上限则拒绝，否则 `ZADD` 并 `PEXPIRE`。
- 键为 `<prefix>:ratelimit:<user_id>:<action>`；用户和动作相互独立。
- 返回 429 的契约不变：`ApiError(429, "collab_rate_limited", "too many collaboration writes; retry later")`。
- Redis 未配置或调用失败时使用进程内窗口；失败只记录异常类型。

### 2.4 短缓存

只缓存 `/notifications/preferences` 的确定性读取，键为 `<prefix>:cache:notification-preferences:<user_id>`，TTL 由 `REDIS_CACHE_TTL_SECONDS` 限制。`PUT /notifications/preferences` 提交成功后显式删除该键；投递路径和内部权限判断始终使用 `cached=False` 读取数据库，避免陈旧授权或退订状态影响投递。Redis 未配置时不缓存。

### 2.5 健康检查与日志

`GET /health/ready` 增加 `checks.redis`：

- `{"status": "disabled"}`：未配置，不影响就绪。
- `{"status": "ok"}`：配置且 `PING` 成功。
- `{"status": "failed", "detail": "unreachable (<异常类型>)"}`：配置但不可用，返回 503。
- 任何分支都不包含 URL、主机、用户名或密码。

API 启动、解析 Worker 和通知 Worker 启动时输出一行 `redis coordination <status>`。

## 3. 配置

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `REDIS_URL` | 空 | 空禁用；例如 `redis://127.0.0.1:6379/0`。可含密码，但不会记录。 |
| `REDIS_PREFIX` | `researchos` | 所有键的前缀，便于多环境共用实例。 |
| `REDIS_LOCK_TTL_SECONDS` | `60` | 任务/Worker/通知扫描租约 TTL；崩溃后最多阻塞这么久。 |
| `REDIS_RATE_LIMIT_REQUESTS` | `120` | 协作写入滑动窗口请求数。 |
| `REDIS_RATE_LIMIT_WINDOW_SECONDS` | `60` | 协作写入滑动窗口长度。 |
| `REDIS_CACHE_TTL_SECONDS` | `60` | 通知偏好缓存上限。 |

安装：`uv sync --extra redis`；开发/测试额外安装 `--extra dev`（含 `fakeredis[lua]`）。

### 本机运行 Redis

```bash
docker compose -f docker-compose.redis.yml up -d
export REDIS_URL=redis://127.0.0.1:6379/0
docker compose -f docker-compose.redis.yml ps
```

无 Docker 时可用系统包启动仅监听环回的实例，例如
`redis-server --bind 127.0.0.1 --port 6379 --save "" --appendonly no`。
生产环境使用私有网络，并按需启用密码/TLS；应用不需要持久化 Redis 数据。

## 4. 验收标准

- R1 租约互斥：同一 job key 第二次 `acquire` 返回空；不同 job/worker 相互独立。
- R2 崩溃恢复：TTL 到期后另一 Worker 可取得租约；数据库租约未到期时不得抢占。
- R3 比较删除：错误 token 不能删除或续期；正确 token 删除后键不存在。
- R4 限流计数：窗口内第 `limit+1` 次被拒绝；窗口过期后恢复；不同用户/动作独立。
- R5 回退：`REDIS_URL` 为空时解析、通知、限流全部走原数据库/进程内路径。
- R6 缓存失效：偏好 PUT 后 GET 立即返回新值；TTL 到期后即使未显式失效也回源。
- R7 事实来源：Redis 启用时，失败/成功/取消后 `jobs` 表的 `status`、`attempts`、`lease_owner` 仍正确；无重复块。
- R8 健康与日志：`/health/ready` 的 Redis 状态正确且不泄露凭据；未配置时整体仍为 ready。

## 5. 决策与风险

- **数据库优先**：Redis 锁是附加保护，不作为任务事实。Redis 不可用时降级而不是拒绝服务；但健康检查会明确报 failed，提醒运维。
- **Lua 比较删除**：避免过期 Worker 删除新租约。续租失败先尝试同 token 重建，仍失败才停止。
- **通知扫描单例**：只减少重复扫描，不承担投递正确性；`dedupe_key` 与行锁继续兜底。
- **缓存边界**：只缓存用户偏好展示，不缓存成员、角色、项目可见性或任务状态。投递路径不走缓存。
- **时钟**：滑动窗口使用应用进程毫秒时间；多机时钟偏差会带来窗口边界误差，但不改变 429 语义。可后续改用 Redis `TIME`。
- **Redis 重启**：租约、窗口、缓存丢失；数据库租约和 outbox 会自然恢复。可以接受，因为未启用持久化。

## 6. 实施与完成定义

1. 新增 `redis_client.py`、`redis_lease.py`、`ratelimit.py`、`redis_cache.py`。
2. 接入 `worker.py`、`notification_worker.py`、`api/write_collab.py`、`notifications.py`、`api/notifications.py`、`api/health.py`、`main.py`。
3. 增加配置项、可选依赖、`docker-compose.redis.yml`、`.env.example` 说明。
4. 用 fakeredis 服务 + 真实 redis-py 调用验证租约、TTL、比较删除、限流、回退、缓存失效和 PostgreSQL 状态。
5. 完成定义：新增测试与既有 Worker/通知/限流测试通过，应用可导入，规格与索引更新。

## 7. 验收证据

2026-12-04，分支 `local/oss-redis`（基于 `29466c8`），Windows 11 + Python 3.12 虚拟环境。

```bash
cd backend
uv sync --extra dev --extra redis
RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short -p no:cacheprovider \
  tests/test_redis_coordination.py tests/test_jobs.py tests/test_notifications.py \
  tests/test_write_collab.py tests/test_foundation.py
```

结果：`78 passed, 1 skipped`。跳过项是 POSIX 进程组专属的
`test_c6_timeout_kills_child_processes_too`（Windows 无 `killpg`）；Redis 用例使用
fakeredis 2.41 + lupa 执行与生产相同的 Lua 脚本，覆盖 R1-R8：租约互斥、TTL 到期接管、
错误 token 无法删除/续租、通知扫描单例、限流计数与窗口、429 契约、偏好缓存显式失效与
TTL、PostgreSQL 任务状态以及健康检查不泄露凭据。

应用导入：

```bash
REDIS_URL= uv run python -c "import researchos.main; print('import ok')"
# redis coordination disabled
# import ok ResearchOS

REDIS_URL=redis://127.0.0.1:6399/0 uv run python -c "..."
# redis coordination failed
# redis health: {'status': 'failed', 'detail': 'unreachable (TimeoutError)'}
```

`REDIS_URL` 为空时，Worker 的 `Claim.lock_token` 为 `None`，`get_lease()` 返回 `None`，
通知 Worker 直接扫描，限流使用进程内窗口；健康检查返回 `disabled` 且整体仍为 ready。
