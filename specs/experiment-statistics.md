# LAB-13 续：实验指标的统计检验（specs/experiment-statistics）

## 1. 问题、目标、范围/非目标、需求映射

已登记的实验指标在 specs/036 中只能按名称/单位做两次运行的点值对比，无法回答“差异是否可能只是抽样波动”。本切片为同名同单位的指标增加双侧统计检验、效应量与均值差区间，并把不能检验的情况明确说明，不把 `NaN`/`inf` 或凭空生成的 p 值交给界面。

- 需求映射：LAB-13（数据分析、统计检验与科学图表）。
- 目标：
  - 纯标准库实现 Welch t 检验（Welch–Satterthwaite 自由度、正则化不完全 Beta 的双侧 p 值）、合并方差 Cohen's d、固定种子的 percentile bootstrap 95% 均值差区间，以及带并列校正和正态近似的 Mann–Whitney U。
  - 对 n<2、非有限值、零方差、完全相同的样本、极小样本返回显式状态/警告。
  - 在现有实验对比/图表区域增加“统计检验”表，允许切换 Welch 与 Mann–Whitney，保留原表格和横条图。
- 非目标：
  - 只对同一响应内的多个指标做 Holm–Bonferroni 校正，不推算趋势、不做等效性/优效性检验、不自动选择检验方法。
  - 不执行外部实验，不新增数据库迁移，不引入 scipy/numpy/统计第三方包或 LLM 调用。
  - 不改变 specs/036 已冻结的指标登记与点值对比契约。

## 2. 用户场景与行为

1. 研究者在项目页登记至少两条已完成实验，选择了基线组和对比组（每组当前界面各一条）。
2. 点击“比较指标”后，原有差值表、横条图和输入对照保持不变；下方新增“统计检验”表。
3. 表格逐指标显示：指标名/单位、两组 n、两组“均值 ± 样本标准差”、差值（对比 − 基线）、95% bootstrap 置信区间、p 值及所用方法、Cohen's d、逐指标警告。
4. 用户可在“检验方法”下拉框切换 Welch t 检验 / Mann–Whitney U 检验；切换后重新请求同一组数据，表格即时更新。
5. 只有一条记录时：差值仍显示，p 值、置信区间和效应量为“—”，并提示“样本量不足，仅描述”。零方差时 p 值为“—”，提示“方差为零”。任一指标存在警告时逐行展示；表下方固定展示顶层警告：有多个可计算 p 值时说明已按 Holm–Bonferroni 在同一响应内校正，只有一个时说明未发生校正，没有可计算 p 值时不声称校正。
6. 空/加载/失败状态：加载中显示既有 `Loading`；请求失败显示 `ErrorNotice` 并可重试；所选记录没有指标时表格显示空提示。
7. 权限：项目 viewer 可读，归档项目仍可读；项目外成员得到 404。记录失败（failed）的运行不参与样本，接口在 `excluded_failed_ids` 和顶层警告中说明。
8. 页面文案为中文，沿用现有 className（`stack`/`row`/`muted small`/`list`）和 `data-testid` 约定，新表使用 `data-testid="experiment-stats"`。

## 3. 数据与接口

不新增表或迁移。每条实验运行的 `record.metrics` 仍是一组 `{name, unit, value}`；统计检验把同组内多条运行的同名同单位值视为一个样本，缺指标的运行只是不贡献样本。

### 纯模块 `backend/researchos/experiment_stats.py`

- `sample_summary(values)`：返回 `values`、`n`、`mean`、样本 `sd`、`status`。空样本/单值 → `insufficient`；含 `NaN`/`inf` → `non_finite`；`mean`/`sd` 不会是非有限数。
- `regularized_incomplete_beta(a, b, x)`：Numerical Recipes 连分式 `betacf`/`betai`。
- `student_t_two_sided_p(t, df) = I_{df/(df+t²)}(df/2, 1/2)`，`t=0` 返回 1，非法 df 返回 `None`。
- `welch_t_test(a, b)`：返回 `statistic`、Welch–Satterthwaite `df`、双侧 `p_value`、`status`。n<2 → `insufficient`；两组方差同时为 0 → `degenerate`（不产生 inf）。
- `cohens_d(a, b)`：合并方差、方向为“对比 − 基线”；样本不足或合并 SD 为 0 时返回 `None`。
- `bootstrap_mean_difference_ci(a, b, seed=20261203, iterations=2000)`：先排序再以 `random.Random(seed)` 有放回重采样，取 2.5%/97.5% 分位，故同种子同数据完全可复现；n<2 或非有限值返回 `None`。
- `mann_whitney_u(a, b)`：平均秩、并列校正 `Σ(t³−t)/(N(N−1))`、连续性校正的正态近似；样本不足返回 `insufficient`，全并列/方差为 0 返回 `degenerate`。近似 p 不是精确置换 p。
- `compare_samples(..., method="welch"|"mann_whitney", seed=...)`：汇总以上结果并给出 `status`（`ok`/`descriptive`/`insufficient`/`non_finite`）与警告元组。

### API `GET /api/v1/projects/{project_id}/experiment-runs/statistics`

只读；`require_project` 默认 viewer，归档项目可读。查询参数：

- `baseline_id`：可重复，1–20 个 UUID；`candidate_id`：可重复，1–20 个 UUID；两组必须互不重叠且组内不重复，否则 422。
- `method`：`welch`（默认）或 `mann_whitney`；其他值 422。
- `seed`：bootstrap 种子，默认 `20261203`，范围 int32。

任一所选运行不存在或属于其他项目 → 404；失败运行从样本中排除并在 `excluded_failed_ids` 中返回。响应字段：

```json
{
  "baseline_ids": ["..."], "candidate_ids": ["..."], "excluded_failed_ids": [],
  "method": "welch", "method_label": "Welch t 检验", "seed": 20261203,
  "warnings": [],
  "metrics": [{
    "name": "Accuracy", "unit": "%",
    "baseline": {"run_ids": ["..."], "values": [80.0], "n": 1, "mean": 80.0, "sd": null, "status": "insufficient"},
    "candidate": {"run_ids": ["..."], "values": [87.0], "n": 1, "mean": 87.0, "sd": null, "status": "insufficient"},
    "difference": 7.0, "ci_low": null, "ci_high": null,
    "statistic": null, "df": null, "p_value": null, "adjusted_p_value": null,
    "method": "welch", "method_label": "Welch t 检验", "effect_size": null,
    "status": "descriptive", "warnings": ["无法计算效应量", "样本量不足，仅描述"]
  }]
}
```

`Cache-Control: private, no-store`。不编造 p 值：n<2、非有限值、Welch 两组方差同时为 0 等统计量无定义时相应字段为 `null`。Mann–Whitney 不除以合并方差，组内零方差仍可做秩检验，但保留“方差为零”警告。

### Web

`web/src/components/ExperimentRuns.tsx` 在 `ExperimentMetricCharts` 之后渲染 `ExperimentStatistics`：方法选择器、`data-testid="experiment-stats"` 表格、逐行警告、`data-testid="experiment-stats-warnings"` 的顶层警告和可展开的样本来源。方法切换通过重设 `useResource` key 重新请求；不新增 npm 依赖。

## 4. 验收标准

- Given 两条已完成运行、每组仅一条指标值，When 点击“比较指标”，Then 统计检验表显示 n=1/1、差值、`—` 的 CI/p/校正后 p/效应量，且含“样本量不足，仅描述”；顶层警告不声称做过校正。
- Given 每组两条同值运行，When 用默认 Welch 请求统计接口，Then 两组 `sd=0.0`、`p_value` 为 `null`、含“方差为零”，响应中不含 NaN/inf；切换到 Mann–Whitney 时秩检验可给出近似 p 值，但仍保留该警告。
- Given 某指标只在一侧登记，Then 该指标仍出现，另一侧 n=0、差值为 `null`，并提示样本不足。
- Given 失败运行被选中，Then 它不出现在样本值中，`excluded_failed_ids` 列出它并带排除警告。
- Given 方法=`mann_whitney`，Then `method`/`method_label` 改变、秩统计量返回，小样本/并列时带近似警告。
- Given viewer，Then 可读；给定归档项目，Then 仍可读；给定 outsider 或跨项目运行，Then 404。
- Given 同一条运行同时用于两组、组内重复或 0/21+ 条，Then 422。
- Given 纯模块参考样本，Then Welch 与 t 分布 p 值与公开表/闭式值在 1e-12 内一致，bootstrap 在同种子下逐位一致。
- Given 原对比流程，Then 原指标表与横条图仍显示。

## 5. 技术决策与风险

- 方法选择：Welch 不假设等方差，适合两组 n 不等；Mann–Whitney 提供秩检验选项。p 值不自动择优；同一响应内的多个指标用 Holm–Bonferroni 校正并同时展示原始与校正后 p 值，避免掩盖假阳性；显著性与样本量一起展示。
- Cohen's d 使用合并方差，方向与差值一致；它是描述性效应量，不因切换到 Mann–Whitney 而变成秩效应量。
- bootstrap 使用固定默认种子和 2000 次重采样，保证可复现；它只描述均值差的不确定性，不替代假设检验。
- Mann–Whitney 只有正态近似（含连续性/并列校正），极小样本或有大量并列时 p 值可能明显偏离精确置换 p；规格与警告均写明这一限制。
- 样本来自同一项目内多条已登记运行；不把不同指标混为一个样本，也不因手填标签相同就假定可复现。
- 风险：用户可能把统计显著性误读为复现成功；界面保留“外部登记、不验证复现”的既有说明。bootstrap 在极大样本或极多指标时有计算成本，故每组限制 20 条、指标沿用 20 条上限。

## 6. 实施计划与完成定义

1. 先写本规格并登记 README，更新 LAB-13 行。
2. 实现 `researchos/experiment_stats.py` 的分布函数、描述统计、检验、效应量与 bootstrap。
3. 在 `api/experiment_runs.py` 增加 `/statistics` 只读接口、请求校验与响应模型；无迁移。
4. 在 `ExperimentRuns.tsx` 增加统计检验表和方法切换，保留原表与图；补充错误码中文提示。
5. 增加 `backend/tests/test_experiment_stats.py`（纯单测 + API）与 `web/e2e/lab-stats.spec.ts`。
6. 本地验证：`python -m compileall -q backend`、纯模块测试、`cd web; npm run typecheck`、`python scripts/check_requirements.py`。数据库 pytest、Playwright、Ruff/mypy 由协调者远端执行。

完成定义：规格与代码/测试一致，纯模块与类型检查本地通过，远端数据库和浏览器验收通过后才可把 LAB-13 升至“完成”。

## 7. 验收证据（阶段结束时填写）

2026-12-03 本地（无 PostgreSQL、无 Chromium）：

- `python -m compileall -q backend` → 通过。
- `cd web; npm run typecheck` → `tsc --noEmit` 通过。
- `python scripts/check_requirements.py` → `requirements: 152 ids, 152 rows, 0 problems`。
- 纯模块测试（直接调用 `backend/tests/test_experiment_stats.py` 中无数据库的用例）→ 全部通过。参考值另行用高精度正则化不完全 Beta（mpmath，40 位）与 df=1/2 闭式公式离线核对，误差约 1e-16；bootstrap 同种子逐位一致。
- 未执行：PostgreSQL 端 API 权限/归档/零方差用例、Playwright `lab-stats.spec.ts`、Ruff/mypy。远端验收待补。
