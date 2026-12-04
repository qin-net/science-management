# 数据集与产物版本：DVC 集成（LAB-21 / LAB-12 / AUDIT-09 补充）

- 状态：进行中
- 需求映射：`LAB-21`（开发文档 §实验：DVC 数据版本）、`LAB-12`（实验产物附件）、`AUDIT-09`（Agent 评测数据集）。
- 复用来源：实验运行/输入版本（specs/032–036）、不可变实验附件（specs/034）、冻结评测修订（specs/agent-evaluation.md）。
- 结论：接入真实 `dvc` 包/CLI（`dvc>=3.50`，锁定 3.67.1），本地模式使用 `Repo.init(no_scm=True)`，不需要 Git 远端、DVC remote 或网络。

## 1. 问题、目标、范围

**问题**：实验输入版本、结果附件和评测数据集目前只保存在 PostgreSQL。开发文档要求大数据版本使用 DVC，但仓库里既没有 `dvc` 依赖，也没有 hash/pointer 记录；仅声称“支持 DVC”不能算完成。

**目标**：

- 可选依赖 `dvc`，只有安装 extra 并显式开启 `DVC_ENABLED=true` 才生效；未开启时 API 返回 503 `dvc_unavailable`，绝不伪造导出。
- 在 `DVC_REPO_DIR` 初始化本地 DVC 仓库（`no_scm=True`），写入确定性 JSON/原始产物字节，执行 `dvc add`。
- 把 `dvc add` 得到的 hash、`.dvc` pointer、路径、大小和内容 SHA-256 写回现有记录：
  - 项目实验数据集 → `experiment_input_versions.dvc_metadata`（kind=`dataset`）；
  - 实验附件 → `experiment_artifacts.dvc_metadata`；
  - Agent 评测冻结修订 → `agent_eval_dataset_revisions.dvc_metadata`。
- 读回统一走 `dvc.api.read`，不直接读源文件，也不使用缓存目录内部结构。
- 可通过 API 导出并读回，权限与现有项目一致：viewer 只读、member 可导出、归档项目只读、非成员 404。

**非目标**：

| 不做 | 原因 |
| --- | --- |
| 配置 DVC remote、推送对象或需要凭据 | 本地模式明确无远端要求；远端是后续部署选项 |
| 在数据库保存文件字节的第二份副本 | DVC 仓库保存内容，数据库只保存 pointer/hash |
| 自动改写已有实验输入版本 | 导出只新增/复用 `dvc-experiment-dataset` 版本，不改历史记录 |
| 执行或解析附件 | 附件是不透明字节，只做哈希与复制 |
| 把 DVC 当作任务调度器 | 仅做数据/产物版本，调度仍是数据库队列或 Temporal |

## 2. 用户场景与行为

1. 成员在项目实验页点击“导出到 DVC”。服务端把该项目的运行记录和附件元数据组装为确定性 JSON，写入 `experiment-datasets/<project_id>/dataset.json` 并 `dvc add`。
2. 服务端返回 `hash`、`pointer`、`version`、`input_version_id`。相同内容再次导出命中同一版本（`created=false`），不新增输入版本。
3. 成员对某个实验附件执行“导出到 DVC”，原字节写入 `experiment-artifacts/...`，附件行的 `dvc_metadata` 更新。
4. 成员对冻结评测修订执行导出，修订与用例写入 `agent-eval-datasets/.../r<N>.json`，修订行记录 pointer。
5. 任何项目 viewer 可读取已导出的内容；读取通过 `dvc.api.read` 返回原始字节（JSON 为 `application/json`，附件为 `application/octet-stream`）。
6. 未开启 DVC 或未安装 extra：所有导出/读取返回 503，状态接口显示 `enabled/available=false`。不会创建目录或记录。

## 3. 数据与接口

### 3.1 配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DVC_ENABLED` | `false` | 总开关 |
| `DVC_REPO_DIR` | `<repo>/data/dvc` | 本地仓库目录；不存在时创建 |

可选依赖：`backend/pyproject.toml` 的 `[project.optional-dependencies].dvc = ["dvc>=3.50"]`；`uv.lock` 已锁定 `dvc 3.67.1` 及其依赖。

### 3.2 迁移 `0062`（`down_revision = "0061"`）

在以下表增加可空 JSONB 列 `dvc_metadata`，不回填：

- `experiment_input_versions`
- `experiment_artifacts`
- `agent_eval_dataset_revisions`

`dvc_metadata` 示例：

```json
{
  "backend": "dvc",
  "hash": "b202f3...",
  "hash_name": "md5",
  "path": "experiment-datasets/<uuid>/dataset.json",
  "pointer": "experiment-datasets/<uuid>/dataset.json.dvc",
  "size_bytes": 1234,
  "sha256": "<content sha256>"
}
```

### 3.3 服务 `backend/researchos/dvc_store.py`

| 函数 | 行为 |
| --- | --- |
| `require_enabled()` | 检查开关、extra 与目录可写，否则抛 `DvcUnavailable` |
| `init_repo()` | 首次 `Repo.init(no_scm=True)`，之后打开同一仓库 |
| `add_file()` | `repo.add(path)`，从 output 读取 hash，返回 pointer 元数据 |
| `export_project_experiment_dataset()` | 确定性 JSON → `dvc add` → 复用/新增 `ExperimentInputVersion` |
| `export_artifact()` | 原字节 → `dvc add` → 更新 `ExperimentArtifact.dvc_metadata` |
| `export_agent_eval_revision()` | 修订+用例 JSON → `dvc add` → 更新修订行 |
| `read_metadata()` | 校验相对路径不越界后调用 `dvc.api.read(..., mode="rb")` |

导出 JSON 不含导出时间戳，运行按 `(created_at, id)`、附件按 `(created_at, id)` 排序，因此相同数据库内容得到相同 DVC hash。

### 3.4 API（前缀 `/api/v1/projects/{project_id}/dvc`）

| 方法 | 路径 | 权限 | 行为 |
| --- | --- | --- | --- |
| GET | `/status` | viewer | `enabled/available/repository/repo_dir/initialized` |
| POST | `/experiment-dataset` | member + 活跃项目 | 导出项目实验数据集，201 |
| GET | `/experiment-dataset/{input_version_id}` | viewer | 通过 DVC 读回 JSON |
| POST | `/experiment-runs/{run_id}/artifacts/{artifact_id}` | member + 活跃项目 | 导出附件 |
| GET | `/experiment-runs/{run_id}/artifacts/{artifact_id}` | viewer | 通过 DVC 读回附件原始字节 |
| POST | `/agent-eval/{revision_id}` | member + 活跃项目 | 导出冻结评测修订 |
| GET | `/agent-eval/{revision_id}` | viewer | 读回评测 JSON |

所有响应带 `Cache-Control: private, no-store`。

## 4. 验收标准

- **Given** 临时目录和 `dvc` extra，**When** `Repo.init(no_scm=True)`、写文件并 `dvc add`，**Then** 生成 `.dvc` pointer、hash 非空，`dvc.api.read` 读回完全相同的字节，`.dvc/config` 无 remote。
- **Given** `DVC_ENABLED=false`，**When** 调用导出，**Then** 明确失败，不创建记录。
- **Given** 一个项目、一次实验运行和一份附件，**When** 通过 API 导出数据集/附件，**Then** 返回 hash/pointer 并写回现有记录；viewer 可读回、member 可导出、非成员 404、viewer 导出 403。
- **Given** 内容未变化，**When** 重复导出数据集，**Then** 版本相同且 `created=false`。
- **Given** 已配置 DVC，**When** 读取没有 pointer 的记录，**Then** 404 而不是猜测路径。

## 5. 技术决策与风险

- **`no_scm=True`**：满足“本地模式不需要 Git 远端”，且实测 `dvc.api.read` 可离线读取。若未来需要跨机器共享，改为普通 Git 仓库或添加 remote 即可，`dvc_metadata` 不受影响。
- **写回现有行而不是新表**：符合“prefer storing hash in the existing artifact record”；只有三个可空 JSONB 列，迁移可逆。
- **确定性导出**：不在哈希内容中包含时间戳；运行/附件排序固定。
- **风险**：DVC 首次 add 会在仓库写入缓存；磁盘用量随导出增长。当前没有自动 GC 或配额，后续可加清理任务。
- **风险**：Windows 路径与非 ASCII 文件名。附件路径使用 UUID 前缀 + basename；测试覆盖 ASCII，DVC 自身支持 UTF-8 路径。

## 6. 实施计划与完成定义

1. 增加 optional extra 并锁定依赖。
2. 增加配置、模型列和迁移 `0062`。
3. 实现 `dvc_store` 与 API，注册路由。
4. 用临时仓库和隔离 PostgreSQL 测试离线 round-trip、权限与幂等。
5. 完成定义：上述验收标准全部有自动化证据；未安装 extra/未开启开关时明确失败。

## 7. 验收证据

2026-12-04：

```bash
cd backend && uv sync --extra dev --extra dvc --extra temporal
RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short -p no:cacheprovider \
  tests/test_dvc_versioning.py tests/test_temporal_workflows.py
```

实际结果：`tests/test_dvc_versioning.py` 5/5 通过。真实 `dvc 3.67.1` 在临时目录执行 `Repo.init(no_scm=True)` 与 `dvc add`；断言 `.dvc` pointer/hash、`dvc.api.read` 读回、API 导出/读回、viewer/member/非成员权限和重复导出幂等。`.dvc/config` 无 remote，未联网、未写开发库。与通知/实验/评测相关既有套件合计 `51 passed, 1 skipped`。
