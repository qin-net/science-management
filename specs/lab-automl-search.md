# LAB-14..17：有界超参搜索、AutoML 候选、主动学习与预算预警

## 1. 问题、目标、范围与非目标

**问题**：实验中心已经能登记外部运行、指标和产物（specs/032–036），但没有一个统一的搜索定义来记录“试了哪些参数、读了哪些指标、下一步建议是什么”，也没有按研究维度阻止超预算登记。开发文档 LAB-14 要求接入 [Optuna](https://github.com/optuna/optuna)；LAB-15/16 只允许限定任务、确定性的候选与采样规则；LAB-17 要求 GPU 时、运行时、轮数、费用任一超限即停止继续派发（见 `ResearchOS开发文档.md` 第 7 节与开源复用表）。

**目标**：

- 用一次迁移 `0052` 保存搜索研究、参数空间、目标、试验账本、预算和预警。
- 以 Optuna 作为搜索引擎：单目标用 TPE，多目标用 NSGA-II；没有安装 Optuna 时使用文档化的确定性网格回退，并在研究上标记 `engine=fallback`。
- 试验读数只来自请求中显式提供的已测值，或本项目已登记实验运行的指标；服务端不生成、不插值、不补造 trial。
- AutoML 只生成有界候选配置与固定优先级选择，不训练模型。
- 主动学习只对用户提交的未标注条目做确定性排序与启发式标签，不训练模型。
- 预算按真实 trial 账本求和，登记前先做上限校验，跨过 80%/100% 阈值时留下预警。

**非目标**：

- 不执行训练、超参搜索作业、GPU 调度或容器。
- 不测量真实 GPU 秒、耗时或 Token；这些值来自调用方登记的 trial 账本，缺省为 0，不做估算。
- 不承诺通用 AutoML 一键适配所有研究；不评估候选质量。
- 不调用模型服务，不产生模型费用。
- 不实现 LAB-18 的自动实验循环。

**需求映射**：LAB-14（搜索空间、Optuna、多目标 Pareto、失败 trial）、LAB-15（候选配置与确定性选择）、LAB-16（不确定性/覆盖度队列与启发式标签）、LAB-17（预算上限、预检拒绝、阈值预警）。

## 2. 用户场景与行为

1. 成员在项目页“AutoML 与超参搜索”表单定义研究名、种子、搜索引擎、数值/枚举/分类参数、1–4 个目标、预算上限。创建后研究为 `ready`。
2. 成员在试验表单填写参数与目标读数，并可附本次真实耗时、Token、GPU 秒；也可通过 API 传 `run_id` 把读数绑定到本项目已登记且已完成的实验运行。提交后 trial 依序编号，研究变为 `completed`。
3. 服务端先做预算预检：已有账本加上本次提交的任何一项（试验数、秒、Token、GPU 秒）超上限时，整批拒绝并返回 `409 lab_budget_exceeded`，不写入任何 trial。
4. 登记后立即用选定引擎分析：返回引擎、采样器、下一组建议参数（只是建议）、最优 trial、Pareto 前沿 trial 编号。
5. 预算面板显示四项资源的已用/上限/比例；达到 80% 留 `warning`，达到 100% 留 `critical`，同一资源同一级别只保留一条。预警只由真实账本触发。
6. AutoML 面板生成 1–20 个候选：固定算法优先级，数值参数取中位网格点、枚举/分类取首值；每步流水线标“未执行”，响应明确 `training_started=false`。
7. 主动学习面板输入 `key,不确定性,标签1|标签2`，选择不确定性或覆盖度策略；服务端确定性排序并返回 `label_source="heuristic"` 的标签，响应明确 `model_training=false`。
8. 只读成员可以看研究、试验、图和预警，不能创建、登记或生成候选；归档项目全部只读。所有成功响应带 `Cache-Control: private, no-store`；时间按 UTC 返回。

## 3. 数据与接口

### 3.1 迁移与表（`0052`，`down_revision = "0051"`）

| 表 | 关键列与约束 |
| --- | --- |
| `lab_search_studies` | `project_id`、`created_by`、`name`(1–200)、`engine`(optuna/fallback)、`status`(ready/completed)、`seed`(0–2³¹−1) |
| `lab_search_spaces` | `study_id`、`position`(0–19)、`name`(1–80)、`kind`(numeric/enum/categorical)、`config` JSONB；同一研究的名称/位置唯一 |
| `lab_search_objectives` | `study_id`、`position`(0–3)、`name`、`metric_name`、`unit`(≤40)、`direction`(minimize/maximize)；名称/位置唯一 |
| `lab_search_trials` | `study_id`、`project_id`、`number`(≥1)、`params`/`readings` JSONB、`run_id` 可空外键、`source`(injected/experiment_run)、`status`(completed/failed)、`duration_seconds`/`tokens`/`gpu_seconds` 非负；同一研究编号唯一 |
| `lab_study_budgets` | `max_trials`(1–1000)、`max_seconds`/`max_tokens`/`max_gpu_seconds` 可空、`warning_ratio`(0,1) |
| `lab_budget_alerts` | `resource`(trials/seconds/tokens/gpu_seconds)、`severity`(warning/critical)、`measured`/`limit_value`/`ratio`/`threshold`、`message`；同一研究+资源+级别唯一 |

模型定义追加在 `backend/researchos/models.py` 末尾。API 输入再限制：参数最多 20 个、目标最多 4 个、单次最多 50 条 trial、网格组合最多 1000、自动学习条目最多 200、单次选择最多 50。

### 3.2 API（`/api/v1/projects/{project_id}/lab/search-studies`）

| 方法与路径 | 权限 | 说明 |
| --- | --- | --- |
| `GET ""` | viewer | 最近 20 个研究摘要 |
| `POST ""` | member | 创建空间/目标/预算；`engine=auto` 时按 Optuna 可用性解析 |
| `GET "/{study_id}"` | viewer | 详情、trial、预算、预警、Pareto、最优 |
| `POST "/{study_id}/trials"` | member | 预检 + 登记 + 引擎分析；body `{evaluations:[…]}` |
| `POST "/{study_id}/automl/candidates"` | member | `{algorithms?, max_candidates}`，只生成配置 |
| `POST "/{study_id}/active-learning/queue"` | member | `{strategy, items:[{key,uncertainty,tags}], limit}` |

`evaluations[]`：`params`（必须与空间完全一致，数值在范围内且在步长网格上）、`readings`（completed 时每个目标一个有限值，failed 时必须为空）、`run_id`（可选；从 `experiment_runs` 推导读数并要求与填写值一致）、`status`、`failure_reason`、`duration_seconds`、`tokens`、`gpu_seconds`。

错误码（前端中文文案在 `web/src/lib/api.ts`）：`lab_search_space_invalid`、`lab_trial_params_invalid`、`lab_trial_reading_invalid`、`lab_budget_exceeded`、`lab_run_not_completed`、`lab_run_metric_missing`、`lab_reading_mismatch`、`lab_automl_algorithm_invalid`；其余复用 `not_found`、`forbidden`、`project_archived`、`validation_error`。

### 3.3 Optuna 适配器与确定性回退（`backend/researchos/lab_automl.py`）

- `import optuna` 成功时：构造 `FloatDistribution`/`CategoricalDistribution`；单目标 `TPESampler(seed)`，多目标 `NSGAIISampler(seed)`；把每条已完成的真实 trial 通过 `optuna.trial.create_trial(...)` + `study.add_trial` 回放进 study；用 `study.ask()` 取下一组建议参数，再以 `TrialState.FAIL` 结束这个未执行的 pending trial。建议不是结果。
- 未安装、研究显式选择回退或 Optuna 抛错时：使用确定性网格（数值无步长时取 5 个等距点，有步长时按网格，枚举/分类取全部值）。下一组建议是“首个尚未登记”的网格点；Pareto 与最优由确定性非支配排序计算。
- 无论哪个引擎，最优/Pareto 都来自已登记 trial；失败 trial 保留在账本中但不参与目标比较。响应 `engine` 可能因运行期回退而改为 `fallback`。

## 4. 验收标准（A1–A10）

| 编号 | Given / When / Then | 覆盖 |
| --- | --- | --- |
| A1 | 非成员访问 → 404；viewer 写 → 403、读 → 200；归档后写 → 409、读 → 200 | `test_permissions_space_validation_and_archived` |
| A2 | 非法空间（空、下界≥上界、步长≤0、log 非正下界、重复值/名称、组合>1000、空目标）→ 422；成功响应 UTC 且 `private, no-store` | 同上 |
| A3 | 参数越界/缺项/多值、失败 trial 带读数、缺目标读数 → 422 且不写入；回退引擎两次相同输入得到相同最优、Pareto 与建议 | `test_trial_validation_and_fallback_determinism` |
| A4 | 两目标非支配点只保留前沿；最优取编号最小的前沿点 | `test_multi_objective_pareto_front` |
| A5 | 关联本项目已完成运行的指标可推导读数；不一致/单位不匹配/跨项目运行分别拒绝；失败不写账本 | `test_readings_come_from_recorded_experiment_runs` |
| A6 | 注入假 Optuna 时单目标用 TPE、多目标用 NSGA-II，建议参数来自假采样器；真实 Optuna 未安装时该用例跳过 | `test_injected_optuna_fake_drives_the_sampler`、`test_real_optuna_is_optional` |
| A7 | AutoML 候选固定顺序、参数中位/首值、流水线未执行、`training_started=false`，重复调用结果一致 | `test_automl_candidates_are_bounded_and_deterministic` |
| A8 | 主动学习不确定性/覆盖度排序确定、标签来源为 heuristic、`model_training=false`，重复调用一致 | `test_active_learning_is_deterministic_and_heuristic` |
| A9 | 预检超限整批 409；80% 留 warning、100% 留 critical；缺省计量按 0；不重复预警 | `test_budget_preflight_denial_and_real_ledger_alerts`、`test_missing_cost_fields_are_zero_not_estimated` |
| A10 | 浏览器创建研究、登记含两项目标的 trial、查看 Pareto SVG 与预警、第二次写入被拒、生成 AutoML 候选和主动学习队列、刷新后仍可见 | `web/e2e/lab-automl.spec.ts` |

## 5. 技术决策与风险

- **D-1 Optuna 为可选依赖**：`pyproject.toml` 增加 `optuna` extra，但默认安装和测试不要求；未安装时走回退。风险：不同 Optuna 版本的分布/采样器签名可能变化，适配器捕获异常并回退，同时响应给出原因；真实版本只在本地验证，远端需补。
- **D-2 不训练、不执行**：trial 只是外部已发生结果的登记，服务端不运行训练，也不证明可复现。AutoML 只组装配置；主动学习只排序。
- **D-3 不测量 GPU/费用**：预算账本使用请求中的 `duration_seconds`/`tokens`/`gpu_seconds`，缺省 0。系统不推算、不按参数量估算费用。风险：调用方可能少报，预警只能反映登记值。
- **D-4 回退是确定性的**：固定种子只影响 Optuna 采样器；回退网格不使用随机数，避免相同输入产生不同建议。
- **D-5 一次迁移**：本工作树基线的最后迁移是 `0044`，而协调任务指定 `revision=0052`、`down_revision=0051`。本分支未包含 `0051`，因此本地 `alembic upgrade head` 需要合并主线中 `0050/0051` 后才能运行；提交前已用临时未跟踪的 `0051` 链接验证模型与迁移无漂移，链接随后删除。远端合并时不要重复创建 `0052`。
- **D-6 前端 ECharts**：`echarts@6.1.0` 加入 `web/package.json`（原有共享依赖中没有 ECharts）。Pareto 使用 SVG 渲染；只展示前两个目标，更多目标仍可在表格和编号中查看。
- **风险**：没有真实训练指标，演示数据必须由用户提供；多目标 Pareto 的前端图只画两个维度；Optuna 建议落在连续空间时可能不是已测点，界面明确标为“建议下一组参数”，不当作结果。

## 6. 实施计划与完成定义

1. `0052` 迁移与末尾模型；`lab_automl.py` 纯函数引擎（空间、网格、Pareto、Optuna 适配、AutoML、主动学习、预算）。
2. API 路由注册到 `main.py`；权限、归档、私有缓存头、UTC。
3. 项目页组件 `LabAutoml.tsx`：研究表单、详情、Pareto、预算/预警、trial 表、AutoML、主动学习。
4. 后端测试、前端 e2e、中文错误文案、README 与需求映射。
5. 完成定义：A1–A9 在本工作树通过；A10 用例已写但远端栈未跑；静态检查通过；工作树干净并提交。

## 7. 验收证据

2026-12-03 本工作树（Windows，真实 PostgreSQL `researchos_test`）：

- `backend/.venv/Scripts/python.exe -m pytest -q tests/test_lab_automl.py`：安装 Optuna 5.1.0 后 **10 passed**；未安装时 **9 passed, 1 skipped**（真实 Optuna 用例跳过）。
- `pytest -q tests/test_lab_automl.py tests/test_foundation.py::test_models_and_migrations_do_not_drift`：**11 passed**。
- `python -m compileall -q backend/researchos backend/tests backend/migrations/versions`：通过。
- `python -m pyflakes`（涉及文件）：通过。
- `npx tsc --noEmit`：通过。
- `web/e2e/lab-automl.spec.ts`：已编写，未在本工作树启动完整栈运行；远端验收待补。
- 临时 `0051` 链接仅用于本地迁移链验证，已删除；最终依赖主线提供 `0051`。
