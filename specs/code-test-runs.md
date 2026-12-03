# 项目内测试执行与 TestRun 记录（AUDIT-06 / `code.test`）

- 状态：进行中
- 需求映射：`AUDIT-06`（开发文档 §12.4 “Run Tests”、§20.2）；动作编号 `code.test`。
- 复用来源：`specs/lab-notebook-runner.md` 的外部 Runner 接缝与 `specs/lab-code-workspace.md` 的不可变代码快照。ResearchOS 不新增通用执行系统，也不在 API 进程内执行测试。
- 依赖：[lab-code-workspace](./lab-code-workspace.md) 的 `CodeFileVersion` 与变更集 commit；外部测试 Runner bridge 由部署方实现。

## 1. 问题、目标、范围

**问题**：代码工作区让成员保存测试代码和被测试代码，但没有“运行项目已有测试”的契约。若在 FastAPI 进程内 `subprocess` 执行，既没有隔离，也无法接受超时、资源上限和不可用状态；若新建一套通用执行引擎，则重复已有 Runner 能力。另一个风险是把“测试通过”误当成“科研指标复现成功”。

**目标**：把 `code.test` 实现为项目级动作：成员选择一个**已保存的变更集（commit）**和一条**由语言检测得到的固定测试命令**，提交给外部 Runner bridge；ResearchOS 记录退出码、耗时、通过/失败/跳过数、有界日志、失败用例和版本绑定，并在没有 Runner 时明确返回 `unavailable`。

**范围内**

- 版本化输入：测试命令绑定 `change_set_id` 和该变更集的 40 位内容 commit；发送给 Runner 的文件快照是该 commit 时点的项目文件状态。
- 固定命令标签：`pytest`、`npm_test`、`cargo_test`、`go_test`；不接受任意 shell 字符串。
- 语言/项目标记检测：Python 文件或 pytest 标记、`package.json`、`Cargo.toml`/`.rs`、`go.mod`/`.go`。
- 外部接缝：`CODE_TEST_RUNNER_URL` 配置的 HTTP bridge；为空即 `unavailable`，绝不伪造成功。
- `TestRun` 记录与只读历史：状态、退出码、耗时、计数、有界日志、失败用例、commit、命令、超时、操作者、UTC 时间。
- 明确免责声明：测试通过只代表既定测试通过，不代表科研指标复现成功。
- 权限：viewer 读，member 及以上运行；非成员 404；归档项目只读；所有响应 `private, no-store`。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 在 API/Worker 进程内 `subprocess` 跑命令 | 没有隔离；执行只能走外部 Runner bridge |
| 新建通用测试编排/调度系统 | 复用已有 Runner 接缝；本切片只提交一次有界测试请求 |
| Docker、Kubernetes、镜像构建或 Runner 部署 | 由部署方提供；ResearchOS 只定义契约并记录结果 |
| 任意命令、shell 管道、环境变量注入 | 固定命令标签，避免把 API 变成远程命令执行入口 |
| 解析测试覆盖率、性能基准或科研指标 | 只返回测试命令自身的退出码和计数 |
| 后台轮询/队列/重试 | 本切片同步等待 bridge 返回；超时由请求上限终止并记录 |

## 2. 用户场景与行为

1. 成员在代码工作区保存 `tests/test_calc.py` 与 `src/calc.py`；每次保存产生一个变更集。
2. 打开“代码测试”面板，选择最近的 commit；服务端按该 commit 的文件快照检测可用命令，默认选中 `pytest`。
3. 选择超时（默认 120 秒，1–600 秒），点击“运行测试”。
4. 未配置 `CODE_TEST_RUNNER_URL`：显示 `unavailable`，说明“测试没有执行”，不产生退出码、计数或日志。
5. 已配置 Runner：请求期间记录为 `running`；返回后显示 `succeeded`、`failed`、`timeout` 或 `error`。
6. 失败测试显示非成功状态、失败计数和可解析的失败用例名；无法安全解析时显示日志并明确说明“未解析出失败用例”。
7. viewer 只能查看命令选项、历史运行与日志；非成员统一 404；归档项目运行返回 409。
8. 面板固定显示免责声明：测试通过只说明所选命令在该 commit 上的既定测试通过，不代表科研指标复现成功。

## 3. 数据与接口

### 3.1 表（迁移 `0060`，`down_revision = "0059"`）

`code_test_runs`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | 主键 |
| `project_id` | UUID | 所属项目，外键 |
| `change_set_id` | UUID | 被测代码的变更集；与 `commit` 共同构成版本绑定 |
| `commit` | varchar(64) | 变更集确定性 40 位内容标识，不是真实 Git 对象 |
| `input_file_count` | integer | 该 commit 快照中的文件数（0–500） |
| `command_label` | varchar(32) | `pytest` / `npm_test` / `cargo_test` / `go_test` |
| `command_text` | varchar(200) | 实际命令文本，如 `pytest -q` |
| `language` | varchar(32) | 命令对应语言 |
| `timeout_seconds` | integer | 1–600 |
| `status` | varchar(16) | `unavailable` / `running` / `succeeded` / `failed` / `timeout` / `error` |
| `runner_name` | varchar(64) | 配置的 bridge 名称 |
| `exit_code` | integer | 退出码；未知为 null |
| `duration_ms` | integer | 实测或 bridge 返回的耗时 |
| `passed_count` | integer | 通过数；未知为 null，绝不填 0 |
| `failed_count` | integer | 失败数；未知为 null |
| `skipped_count` | integer | 跳过数；未知为 null |
| `failed_cases` | jsonb | 从日志安全解析的失败用例名，最多 50 条 |
| `log` | text | 有界日志，最多 64 KiB（UTF-8） |
| `log_truncated` | boolean | 是否发生截断 |
| `log_parsed` | boolean | 是否从日志解析出计数或失败用例 |
| `error_code` | varchar(64) | `code_test_runner_unavailable` / `code_test_runner_error` / `code_test_timeout` |
| `error_message` | varchar(500) | 有界错误说明 |
| `requested_by` | UUID | 执行者，外键 |
| `created_at` | timestamptz | 创建时间（UTC） |
| `started_at` | timestamptz | 送入 Runner 的时间；`unavailable` 为 null |
| `finished_at` | timestamptz | 终态时间 |

约束与索引：`status` 白名单；`timeout_seconds between 1 and 600`；计数非负；`input_file_count between 0 and 500`；`(project_id, created_at, id)` 与 `(project_id, change_set_id)` 索引。

### 3.2 API

前缀：`/api/v1/projects/{project_id}/code/test`。

`GET /commands?change_set_id={uuid}` → 该 commit 的固定命令选项：

```json
{
  "change_set_id": "uuid",
  "commit": "<40 hex>",
  "items": [
    {"label":"pytest","command":"pytest -q","language":"python","available":true,"reason":null},
    {"label":"npm_test","command":"npm test","language":"javascript","available":false,
     "reason":"此提交没有 package.json"}
  ],
  "default_timeout_seconds": 120,
  "max_timeout_seconds": 600,
  "caveat": "测试通过只表示所选测试命令在该提交上的既定测试通过，不代表科研指标复现成功。"
}
```

`POST /runs`：

```json
{"change_set_id":"uuid","command":"pytest","timeout_seconds":120}
```

→ 201 `TestRunOut`：

```json
{
  "id":"uuid","project_id":"uuid","change_set_id":"uuid","commit":"<40 hex>",
  "input_file_count":2,"command":"pytest","command_text":"pytest -q","language":"python",
  "timeout_seconds":120,"status":"failed","runner_name":"test-runner",
  "exit_code":1,"duration_ms":812,"passed":2,"failed":1,"skipped":0,
  "failed_cases":["tests/test_calc.py::test_add"],"log":"...","log_truncated":false,
  "log_parsed":true,"failed_cases_note":null,
  "error_code":null,"error_message":null,
  "requested_by":"uuid","created_at":"...","started_at":"...","finished_at":"...",
  "caveat":"测试通过只表示所选测试命令在该提交上的既定测试通过，不代表科研指标复现成功。"
}
```

`GET /runs?limit=20` → `{"items":[TestRunOut],"has_more":false}`，按 `created_at` 降序。
`GET /runs/{run_id}` → `TestRunOut`；跨项目 404。

错误：

| 情况 | 状态 |
| --- | --- |
| 非成员 / 跨项目 / 未知变更集 | 404 |
| viewer 运行 | 403 |
| 归档项目运行 | 409 `project_archived` |
| 未知命令标签或该 commit 不可用命令 | 422 `code_test_command_invalid` |
| 超时不在 1–600 | 422 校验错误 |
| 快照超过 500 文件或 8 MiB | 422 `code_test_snapshot_too_large` |

### 3.3 命令选择

命令标签与检测规则（在所选 commit 的文件快照上判断）：

| 标签 | 命令文本 | 语言 | 可用条件 |
| --- | --- | --- | --- |
| `pytest` | `pytest -q` | python | 存在 `.py` 文件，或 `pytest.ini` / `pyproject.toml` / `setup.py` / `setup.cfg` / `tox.ini` |
| `npm_test` | `npm test` | javascript | 存在 `package.json` |
| `cargo_test` | `cargo test` | rust | 存在 `Cargo.toml` 或 `.rs` 文件 |
| `go_test` | `go test ./...` | go | 存在 `go.mod` 或 `.go` 文件 |

服务端只接受表中四个标签；不接受调用方传入任意命令字符串。`GET /commands` 返回全部四项及可用原因，界面禁用不可用项。

### 3.4 状态语义

```text
POST /runs
 ├─ 未配置 CODE_TEST_RUNNER_URL ──────────────→ unavailable（未执行，无退出码/计数/日志）
 └─ 已配置
     ├─ 创建记录 → running → 调用 bridge
     ├─ bridge succeeded 且 exit_code ∈ {0,null} → succeeded
     ├─ bridge failed 或 exit_code ≠ 0 ────────→ failed（非成功）
     ├─ bridge/HTTP 超时 ─────────────────────→ timeout（已终止）
     └─ 连接失败/响应不合法 ───────────────────→ error（结果未知）
```

- `unavailable`、`failed`、`timeout`、`error` 都是非成功状态。
- `running` 是调用期间的瞬时记录；同步 POST 返回终态。进程中断可能留下 `running`，读取时应视为未完成，不推断成功。
- 任何情况下都不在 API 进程内执行用户测试命令。

### 3.5 Runner bridge 契约

`POST {CODE_TEST_RUNNER_URL}/test-runs`，可选 `Authorization: Bearer <CODE_TEST_RUNNER_TOKEN>`：

```json
{
  "kind": "code_test",
  "project_id": "uuid",
  "change_set_id": "uuid",
  "commit": "<40 hex>",
  "language": "python",
  "command": {"label": "pytest", "text": "pytest -q"},
  "timeout_seconds": 120,
  "files": [{"path": "tests/test_calc.py", "content": "..."}]
}
```

→ 200：

```json
{
  "status": "succeeded|failed|timeout|error",
  "exit_code": 0,
  "duration_ms": 812,
  "passed": 3,
  "failed": 0,
  "skipped": 1,
  "failed_cases": ["tests/test_calc.py::test_add"],
  "log": "3 passed, 1 skipped in 0.81s",
  "error_code": null,
  "error_message": null
}
```

约束：

- `files` 是该 `change_set_id` 时点的项目文件快照（最多 500 个、合计 ≤8 MiB）；bridge 负责在隔离环境中落盘并执行固定命令。
- 响应中 `status` 必填且必须属于四种终态；未知状态视为 `error`。
- 计数、退出码、耗时必须是合法整数（布尔、负数、越界值忽略为 null）。
- 非 2xx、连接失败、超时、响应过大或非 JSON 都不得返回成功。

### 3.6 配置

| 变量 | 含义 |
| --- | --- |
| `CODE_TEST_RUNNER_URL` | 测试 Runner bridge 基地址；为空即 `unavailable`。 |
| `CODE_TEST_RUNNER_TOKEN` | 可选 Bearer token，只从环境读取，不返回前端。 |
| `CODE_TEST_RUNNER_NAME` | 记录到运行行的名称，默认 `test-runner`。 |

**不自动回退到 `NOTEBOOK_RUNNER_URL`**：Notebook 单元格契约（`/jobs`）与本测试契约（`/test-runs`）不同，静默回退会把测试请求发给不兼容的 bridge，因此必须显式配置；此决定写入风险记录。

## 4. 计数、日志与解析边界

- **计数不臆造**：优先使用 bridge 显式返回的合法整数；缺失字段保持 `null`。仅当计数字段为 `null` 时，才从日志中用语言相关正则提取明确出现的数字；仍缺则保持 `null`。界面不把 `null` 显示为 0。
- **日志上限**：按 UTF-8 字节截断到 64 KiB，追加 `\n...[truncated N bytes]` 标记，并置 `log_truncated=true`。响应和数据库都只保存截断后的文本。
- **失败用例**：按命令/语言安全解析：
  - pytest：`FAILED <case>` 行；
  - go：`--- FAIL: <name>`；
  - cargo：`test <name> ... FAILED`；
  - npm/jest：`✕ <name>` 或 `FAIL <path>`。
  去重后最多 50 条、每条 ≤300 字符。解析不到时返回空数组、`log_parsed=false`，并给 `failed_cases_note` 提示“未能从日志中安全解析失败用例，请查看日志”；日志照常返回。
- 日志和计数都只是 Runner 报告，不是 ResearchOS 的复现证明。

## 5. 权限、状态与缓存

| 操作 | viewer | member / admin / owner | 非成员 | 归档项目 |
| --- | --- | --- | --- | --- |
| 命令选项、运行历史、单次运行 | ✓ | ✓ | 404 | ✓ 只读 |
| 运行测试 | 403 | ✓ | 404 | 409 `project_archived` |

- 未登录 401；跨项目、未知变更集和未知运行统一 404，不泄露存在性。
- 所有响应 `Cache-Control: private, no-store`；时间字段 UTC。
- 请求体严格：未知字段、未知标签、超时越界均 422。

## 6. 验收标准

后端用例 `backend/tests/test_code_test.py`（真实 PostgreSQL + 注入 fake runner，无网络）：

| 编号 | Given/When/Then | 证据 |
| --- | --- | --- |
| T1 | viewer 可读命令/历史，不可运行；非成员 404；归档后运行 409；读取仍可用；响应 `private, no-store`；时间为 UTC。 | `test_code_test_permissions_archived_and_unavailable` |
| T2 | 未配置 Runner 时运行记录 `unavailable`：无退出码、计数、日志、失败用例；不伪造成功。 | 同上 |
| T3 | 注入 fake runner 后绑定 `change_set_id`/`commit`；job 含固定命令、超时和该 commit 的文件快照；结果计数与退出码正确。 | `test_code_test_result_counts_and_version_binding` |
| T4 | 失败测试返回非成功 `failed`；从日志解析失败用例；无法解析时 `failed_cases=[]`、`log_parsed=false`、给出提示且保留日志。 | `test_code_test_failure_timeout_and_unparsable_log` |
| T5 | fake runner 超时 → `timeout`；连接失败/非法响应 → `error`；两者都有 `finished_at` 且非成功。 | 同上 |
| T6 | 日志超过 64 KiB 被截断并带标记；失败用例最多 50 条；计数不从空白日志臆造。 | `test_code_test_log_bounds_and_no_invented_counts` |
| T7 | 未知命令标签、不可用命令、超时越界均 422；未知变更集 404；后续提交不改变旧 commit 的快照。 | `test_code_test_command_validation_and_snapshot` |

浏览器用例 `web/e2e/code-test.spec.ts`（无 Runner 环境）：

| 编号 | 验收 |
| --- | --- |
| E1 | 注册、建项目、保存 `.py` 文件后打开代码测试面板，能看到最近 commit 与 `pytest` 选项。 |
| E2 | 运行测试显示 `unavailable`、说明“测试没有执行”，固定免责声明可见。 |
| E3 | 面板显示命令、超时、commit、状态徽标，历史运行可查看；不可用/错误状态不显示伪造计数。 |

## 7. 技术决策与风险

- **外部执行**：与 Notebook 一致，API 进程只做 HTTP bridge 调用；没有 URL 即 `unavailable`。部署方负责容器、镜像、网络和资源限制；本切片不提供 Docker/编排。
- **不同 bridge 路径**：`/test-runs` 与 Notebook 的 `/jobs` 分离，且不自动回退 `NOTEBOOK_RUNNER_URL`，避免把测试发进不兼容的单元格 runner。
- **同步调用**：一次 POST 等待终态；超时由请求的 1–600 秒上限终止。没有后台 Worker、队列或重试；长测试会占用一个请求连接，这是当前切片的已知限制。
- **flaky 测试**：Runner 返回什么就记录什么；ResearchOS 不自动重跑、不把失败解释为环境问题，也不声称复现科研指标。需要时由成员重新运行并比较历史。
- **日志解析**：只用保守正则解析明确格式；解析不到就留空并提示，绝不填伪计数。不同测试框架的自定义 reporter 可能无法解析。
- **快照语义**：commit 时点的项目文件为每个路径在 `created_at <= 变更集时间`（外加该变更集自身）的最新版本；同一微秒内的并发提交存在歧义，属于已知边界。
- **迁移链**：按协调分配固定为 `0060` ← `0059`；本分支基线只到 `0051`，远端集成链补齐 `0059` 后必须确认 Alembic 单头并执行 `upgrade head`。本切片未运行迁移。
- **日志大小**：数据库只存截断后的 64 KiB，不保留完整日志；需要完整日志时由 Runner 侧持久化。

## 8. 实施计划与完成定义

1. 规格 → `config.py` 配置 → `models.py` 末尾 `CodeTestRun` → 迁移 `0060`。
2. `researchos/code_test.py`：命令检测、commit 快照、日志/计数/失败用例解析、HTTP adapter。
3. `api/code_test.py` 路由、权限、状态机；`schemas.py` 末尾响应模型；注册 `main.py`。
4. `types.ts`、`api.ts` 中文错误、`CodeWorkspace.tsx` 测试面板、`code-test.spec.ts`。
5. `test_code_test.py`；静态检查与提交。

完成定义：T1–T7 有后端用例、E1–E3 有浏览器用例；未配置 Runner 时不执行且不伪造；静态检查通过；工作树干净。当前只完成本地静态检查，远端 PostgreSQL/Chromium 验收待补。

## 9. 验收证据

- 2026-12-03：新增迁移 `0060`、`CodeTestRun` 模型、`researchos/code_test.py`、`api/code_test.py`、`backend/tests/test_code_test.py`、`web/src/components/CodeWorkspace.tsx` 测试面板、`web/e2e/code-test.spec.ts`。
- 按任务约束未运行 pytest、Playwright、应用、Alembic 或数据库；只运行静态检查：
  - `python -m compileall -q backend` → 通过；
  - `python -m pyflakes`（新增/改动 Python 文件）→ 无新增问题。`schemas.py` 在 HEAD
    已存在与本次无关的 `StrictStr` / `ExperimentMemory*` 未定义告警，未在本切片修复；
  - `python scripts/check_requirements.py` → `152 ids, 152 rows, 0 problems`；
  - `cd web && npx tsc --noEmit` → 通过；
  - `git diff --check` → 通过。
- 待远端补：迁移链 `0059 → 0060`、真实 PostgreSQL 用例（注入 fake runner，无网络）、Chromium 流程、真实测试 Runner bridge 契约联调。
