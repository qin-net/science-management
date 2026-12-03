# 目标拆解与进度调整建议

关联 `PROJ-06`、`PROJ-07`，接续 [004](004-p0-tasks.md)、[046](046-p0-task-dependencies.md)、[project-analytics](project-analytics.md)。日期口径与工作区总览一致。

## 1. 问题、目标与范围

**问题**：项目只有自由文本目标和零散任务，成员需要自己把「三个月后投稿」拆成阶段；进度落后时也没有一处只读、可核对的调整建议，容易静默改期或凭感觉改派。

**目标**：提供两个确定性、只读的计算接口和项目页面板：

- `PROJ-06`：给定目标类型、目标日期和可选约束，生成分期计划**草案**。草案包含阶段、建议里程碑和建议任务，带稳定客户端 ID 和任务依赖；草案不落库，必须在用户明确确认后，才通过既有里程碑/任务 API 创建。
- `PROJ-07`：根据项目现有的任务、依赖、里程碑和投稿事实，生成调整建议，每条带证据 ID/日期和具体修改；应用建议必须由用户逐条触发既有 PATCH，不自动修改。

不调用模型、不联网、不新增表、不做迁移。

**范围内**

- `POST /api/v1/projects/{project_id}/plan-proposals`（viewer 可调用，归档项目拒绝）
- `GET /api/v1/projects/{project_id}/adjustment-suggestions`（viewer 可读，归档项目只读）
- 项目页「目标拆解」与「进度调整建议」两个面板；生成、显式确认创建、逐条应用、加载/失败/空状态
- 后端真实 PostgreSQL 用例与 Chromium E2E

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 保存计划、建议或应用历史 | 需求只要求草案与建议；落库会引入未定义的版本和协商流程。 |
| 模型生成或自然语言理解目标 | 只做固定规则；相同输入必须得到相同输出。 |
| 自动应用建议、自动改期或自动改派 | 需求明确要求用户确认；所有写入走既有 PATCH/POST 及其权限和乐观并发。 |
| 估算工时、成功率或完成概率 | 库内没有工时、产能或历史速度事实，不能编造。 |
| 新建任务/里程碑表、迁移或字段 | 复用 `tasks`、`task_dependencies`、`milestones`、`milestone_versions`。 |
| 跨项目或跨工作区汇总 | 权限边界仍是工作区；非成员返回 404。 |

## 2. 用户场景与行为

### 2.1 权限与只读规则

- 两个接口都用 `require_project(..., "viewer")`：工作区任何角色可读；非成员、跨工作区、不存在一律 404。
- `plan-proposals` 对归档项目返回 `409 project_archived`，因为历史项目不再制定新计划。
- `adjustment-suggestions` 对归档项目仍返回计算好的建议，但 `read_only = true`；面板隐藏应用按钮，后端 PATCH 本来也会拒绝。
- 两个响应都有 `Cache-Control: private, no-store`，每次请求只读一次 `datetime.now(UTC)`。
- 创建里程碑/任务、应用建议需要 member 及以上；权限和版本冲突由既有 API 负责。

### 2.2 目标拆解流程

1. 用户选择目标类型（论文投稿 / 学位论文章节 / 实验冲刺），填写未来 1–365 天内的目标日期和最多 10 条约束。
2. 点击「生成计划草案」调用 `plan-proposals`。响应标明 `kind = "proposal"`、免责声明和日期规则。
3. 面板显示阶段及每阶段理由、将创建的里程碑、将创建的任务（优先级、期限、前置）和约束回显。
4. 用户勾选「我确认按上述内容创建 …」后才可点击「创建里程碑和任务」。面板明确列出数量，不含默认隐藏项。
5. 创建顺序：先按响应顺序创建里程碑；任务按依赖拓扑顺序创建，`dependency_ids` 使用已创建任务的真实 ID。创建成功后提示数量；刷新页面即可在里程碑和任务面板看到。
6. 若中途失败，面板显示已创建数量和错误，不重试、不回滚（跨 HTTP 请求没有事务）。

### 2.3 进度调整流程

1. 打开项目页，面板自动加载只读建议，显示任务进度、逾期、等待前置和逾期里程碑。
2. 每条建议显示规则、严重级别、中文理由、证据（对象 ID/名称/日期/状态）和拟议修改。
3. 有写权限的用户可对单条点击「应用建议」；前端按 `change` 发一次既有 PATCH。成功后重新拉取建议；里程碑/任务面板刷新页面后显示最新值。
4. 版本冲突、归档或权限失败显示 `ErrorNotice`，不自动重试。
5. 没有建议时明确显示「当前没有需要调整的事项」，不显示 NaN/undefined。

## 3. 数据与接口

不新增表、不新增迁移、不持久化计划和意见。一个请求内的 `generated_at` 与 `today` 只读取一次；日期都是 UTC 自然日。

### 3.1 计划草案请求

```json
{
  "goal_type": "paper_submission",
  "target_date": "2026-03-01",
  "constraints": ["仅使用公开数据"]
}
```

`goal_type` 限 `paper_submission | thesis_chapter | experiment_campaign`；`constraints` 最多 10 条、每条 1–200 字，前后空白被去掉，空条目拒绝。

### 3.2 日期与饱和规则（PROJ-06）

- `today = generated_at.date()`，`total_days = (target_date - today).days`。
- 目标日期必须 `> today`，否则 `422 goal_target_not_future`，`details.today` 给出服务端日期。
- 目标日期必须 `<= today + 365`，否则 `422 goal_target_out_of_horizon`，`details` 含 `horizon_days = 365` 和 `latest_target_date`。
- 阶段起止日期 = `today + floor(total_days × 百分比 / 100)`。最后阶段结束百分比为 100，因此止于目标日期；任务与里程碑沿用所属阶段结束日期。
- `total_days < 14` 时 `saturated = true`，`saturation_reason_zh` 说明阶段可能压缩到同一天；仍返回合法草案，且始终标注为草案、不是承诺。

固定阶段与模板（每个目标类型 4 个阶段）：

| 目标类型 | 阶段（起止百分比） | 里程碑 | 任务 |
| --- | --- | --- | --- |
| 论文投稿 | 范围与选题 0–20；方法与实验 20–45；论文写作 45–75；修订与投稿 75–100 | 4 | 8 |
| 学位论文章节 | 提纲与文献 0–25；初稿写作 25–65；审阅与修订 65–90；定稿与纳入 90–100 | 4 | 7 |
| 实验冲刺 | 方案与准备 0–25；实验运行与采集 25–65；分析与复核 65–85；复盘与交付 85–100 | 4 | 7 |

稳定客户端 ID 形如 `phase:{goal_type}:{slug}`、`ms:{goal_type}:{n}`、`task:{goal_type}:{n}`。任务依赖只引用同一响应中更早出现的任务客户端 ID，因此前端按顺序创建即可，不需要二次 PATCH。所有任务优先级为 `low/normal/high`，期限在 `[today, target_date]` 内。

### 3.3 草案响应示例

```json
{
  "kind": "proposal",
  "project_id": "…",
  "project_name": "…",
  "goal_type": "paper_submission",
  "target_date": "2026-03-01",
  "today": "2026-12-03",
  "generated_at": "2026-12-03T08:00:00Z",
  "horizon_days": 365,
  "total_days": 88,
  "saturated": false,
  "saturation_reason_zh": null,
  "disclaimer_zh": "这是按固定规则生成的草案，不是承诺。…",
  "basis_zh": "阶段开始/结束日期 = UTC 今天 + floor(…)。",
  "constraints": ["仅使用公开数据"],
  "phases": [{"id": "phase:paper_submission:scope", "title": "范围与选题",
              "rationale_zh": "…", "start_date": "2026-12-03", "due_date": "2026-12-20"}],
  "milestones": [{"client_id": "ms:paper_submission:1", "phase_id": "phase:paper_submission:scope",
                  "title": "范围与问题定义完成", "criteria": "…", "due_date": "2026-12-20",
                  "rationale_zh": "…"}],
  "tasks": [{"client_id": "task:paper_submission:1", "phase_id": "phase:paper_submission:scope",
             "title": "确定研究问题与贡献", "priority": "high", "due_date": "2026-12-20",
             "dependency_client_ids": [], "rationale_zh": "…"}]
}
```

### 3.4 调整建议接口

`GET /api/v1/projects/{project_id}/adjustment-suggestions`：

```json
{
  "project_id": "…", "project_status": "active", "read_only": false,
  "generated_at": "2026-12-03T08:00:00Z", "today": "2026-12-03",
  "basis_zh": "…", "suggestion_limit": 20, "evidence_limit": 5,
  "progress": {
    "completed_tasks": 3, "eligible_tasks": 7, "percent": 42,
    "waiting_tasks": 1, "overdue_tasks": 2,
    "milestones": {"accepted": 1, "planned": 2, "overdue": 1},
    "empty_reason": null
  },
  "suggestions": [{
    "id": "overdue_milestone:…", "kind": "overdue_milestone", "severity": "warning",
    "title_zh": "里程碑「…」已逾期", "rationale_zh": "…",
    "evidence": [{"object_type": "milestone", "id": "…", "name": "…",
                  "due_date": "2026-11-30", "status": "planned", "count": null}],
    "change": {"object_type": "milestone", "object_id": "…", "expected_version": 1,
               "due_date": "2026-12-10", "status": null, "assignee_id": null}
  }],
  "suggestions_empty_reason": null
}
```

`progress` 与工作区总览同口径：`completed_tasks = done`，`eligible_tasks = done + todo + doing + blocked`，`percent = done × 100 // eligible`（分母为 0 时 null）；`waiting_tasks` 为存在未完成前置的未完成任务数；`overdue_tasks` 为未完成且 `due_date < today`；里程碑只读当前版本，仅 `planned` 且目标日期早于今天计为逾期。`empty_reason` 为 `no_tasks` / `all_cancelled` / null。

### 3.5 调整规则（PROJ-07）

只有规则命中时才输出；每条建议的 `id` 稳定，`evidence` 最多 5 条（关键路径任务额外含被阻塞任务本身，最多 6 条），按严重级别、规则顺序、ID 排序，每类最多 10 条，总数最多 20 条。

| kind | 严重级别 | 触发条件 | 拟议修改（既有 API） |
| --- | --- | --- | --- |
| `overdue_milestone` | warning | 当前版本 `planned` 且 `due_date < today` | `PATCH /milestones/{id}`：`due_date = today + 7` |
| `overdue_task` | warning | 未完成任务且 `due_date < today` | `PATCH /tasks/{id}`：`due_date = today + 3` |
| `critical_path_task` | critical | 任务 `blocked`，且至少有一个未完成后续任务依赖它 | `PATCH /tasks/{id}`：`status = doing`（原有实现会清除受阻原因） |
| `slipping_target` | warning | 项目最近未过期投稿的 UTC 截止日期早于某个未完成任务期限 | `PATCH /tasks/{id}`：把该任务期限改到截止日期 |
| `workload_imbalance` | info | 某成员在本项目有 ≥5 个未完成任务，且另一非 viewer 工作区成员更少 | `PATCH /tasks/{id}`：把该成员期限最晚的未完成任务改派给该成员 |

边界：期限等于 UTC 今天不算逾期；受阻任务没有未完成后续任务不触发关键路径建议；未完成任务数为 4 时不触发负载建议；任务期限等于投稿截止日期不触发滑移建议。`expected_version` 取读取时的当前版本，应用时若已被他人修改则返回既有 409 冲突。

## 4. 验收标准

后端用真实 PostgreSQL，不用 mock，不启动模型。每条草案请求都不写库。

**PROJ-06**

- A1 Given 目标为未来 90 天的论文投稿，Then 4 个阶段首尾锚定 UTC 今天与目标日期、里程碑 4 个、任务 8 个，所有截止日期在区间内，阶段理由非空。
- A2 Given 目标为过去、今天、366 天后、365 天后，Then 前两者 `goal_target_not_future`、366 天 `goal_target_out_of_horizon`、365 天成功；未知目标类型、11 条约束、201 字约束和空约束均 422。
- A3 Given 100 天目标连续调用两次，Then 阶段日期按 20/45/75/100 天计算且两次响应一致；项目任务和里程碑数量仍为 0。
- A4 Given 5 天目标，Then `saturated = true` 且理由含 14 天和「草案」；14 天目标为 false。
- A5 Given viewer、外部工作区和归档项目，Then viewer 可生成，外部 404，归档 409；响应只含本项目名称，不含另一工作区标题。
- A6 Given 三种目标类型，Then 均有 4 阶段、≥4 里程碑、≥6 任务；依赖只指向更早的任务客户端 ID，形成可顺序创建的无环序列。

**PROJ-07**

- B1 Given 新项目，Then 进度为零、百分比 null、`empty_reason = no_tasks`、建议为空且 `no_suggestions`。
- B2 Given 昨天和今天到期的待验收里程碑，Then 只有昨天触发 `overdue_milestone`，建议改为今天 +7；应用 PATCH 成功后建议消失。
- B3 Given 昨天和今天到期的未完成任务，Then 只有昨天触发 `overdue_task`，改为今天 +3，PATCH 成功。
- B4 Given 受阻前置任务有未完成后续任务，Then 产生 critical 建议并改为进行中；无后续的受阻任务和已完成前置不触发。
- B5 Given 某成员 5 个未完成任务且有另一成员，Then 产生负载建议并改派期限最晚的任务；4 个时不触发。
- B6 Given 10 天后投稿且任务期限 20 天后，Then 产生滑移建议并改到截止日期；任务早于截止日期不触发。
- B7 Given 归档项目，Then owner/member/viewer 都可读且 `read_only = true`，应用建议的 PATCH 返回 `project_archived`；外部成员 404。
- B8 Given 多个状态、前置、完成和当前版本里程碑，Then `progress` 与工作区总览逐项一致；全部取消时 `percent = null`、`empty_reason = all_cancelled`。
- B9 Given 12 个逾期任务和关键路径任务，Then 每类上限 10、总数不超过 20、按严重级别排序、证据有上限，且不泄露另一工作区标题。

**界面（Chromium）**

- N1 Given 生成 90 天论文计划，Then 显示 4 阶段/4 里程碑/8 任务；确认前数据库为空；勾选确认并创建后，刷新能看到里程碑、任务和任务依赖。
- N2 Given 逾期里程碑，Then 面板显示建议；应用前期限不变，应用后期限改为今天 +7，刷新后建议消失。
- N3 Given 空项目、过去日期和归档项目，Then 空状态明确、无 NaN/undefined；过去日期显示「目标日期必须晚于今天」；归档项目只读且没有应用按钮，生成草案返回归档错误。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 草案被误当成承诺 | 响应 `kind = "proposal"`，固定免责声明；饱和时额外提示；UI 用「草案」徽标和显式确认复选框。 |
| 日期随本地时区漂移 | 服务端只用 `datetime.now(UTC)` 取日期，响应日期为 UTC 自然日；测试固定比较服务端 `today` 与相对日期。 |
| 应用过程中的部分创建 | 跨多个 HTTP 请求没有事务；按里程碑、任务顺序创建，失败时显示已创建数量，不自动重试或回滚。 |
| 建议被自动执行 | 后端只读，没有任何写路径；应用由前端对单条建议发一次 PATCH，版本冲突交给既有 409。 |
| 编造进度或任务间关联 | 建议只用现有行；没有工时/速度，因此不做完成概率；滑移规则明确以投稿截止日期和任务期限为证据。 |
| 负载建议改派给不存在或只读的人 | 候选人只来自 `workspace_members` 中非 viewer 的成员，应用 PATCH 仍会校验成员身份。 |
| 大项目响应过大 | 每类建议上限 10、总数 20、证据 5；只输出 ID、名称、日期和状态，不含正文。 |
| 归档项目被修改 | 生成草案 409；调整建议只读；所有写入 API 原有归档检查不变。 |

**未验证的假设**：项目任务和依赖规模在数千以内；跨请求创建不是原子的，作为已知限制记录。

## 6. 实施计划与完成定义

1. 新增 `backend/researchos/api/planning.py` 并在 `main.py` 注册；响应/请求模型同文件。
2. `backend/tests/test_goal_planning.py` 覆盖 A1–A6；`backend/tests/test_project_adjustments.py` 覆盖 B1–B9。
3. 前端：`web/src/components/ProjectPlanning.tsx`、`types.ts`、`api.ts` 错误文案，项目页最小接入。
4. `web/e2e/project-planning.spec.ts` 覆盖 N1–N3。
5. 文档：本规格、README 注册、REQUIREMENTS 仅改 PROJ-06 与 PROJ-07。

**完成定义**：第 4 节每条有自动化用例；`compileall`、`check_requirements`、`tsc --noEmit` 通过；远端 PostgreSQL/Chromium 由协调者执行。`PROJ-06`、`PROJ-07` 标「进行中」，注明远端验收待补。

## 7. 验收证据

记录日期 2026-12-03，本地 Windows 工作副本；按协调要求不启动 PostgreSQL、不运行 pytest/Playwright，远端验收待补。

### 7.1 本地自动检查

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend` | 退出码 0 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems`，退出码 0 |
| `cd web; npx tsc --noEmit` | 退出码 0（含 `e2e/**/*.ts`） |

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| A1–A6 | `backend/tests/test_goal_planning.py` |
| B1–B9 | `backend/tests/test_project_adjustments.py` |
| N1–N3 | `web/e2e/project-planning.spec.ts` |

### 7.3 未验证与已知限制

- 远端真实 PostgreSQL 用例与 Chromium 运行待协调者执行。
- 计划应用跨多个请求，不是原子操作；失败后可能留下部分里程碑/任务，需要人工处理。
- 负载建议只在同一项目内比较未完成任务数，不评估工时或技能。
