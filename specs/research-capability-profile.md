# 科研能力画像（HOME-12）

- 状态：进行中（远端验收待补，见第 7 节）
- 需求映射：`HOME-12`（科研能力画像）
- 依赖：[001](./001-p0-workspace-paper-import.md)（成员、角色、项目归档）、[005](./005-p0-cockpit.md)（工作区总览与统计口径）、[009](./009-p0-cockpit-reading-activity.md)（个人阅读标记）、[024](./024-p1-writing-workspace.md)（稿件章节状态）、[004](./004-p0-tasks.md)（任务与逾期口径）、[010](./010-p0-meetings.md)（组会）、[025](./025-p1-weekly-report.md)（周报）、[032-p2-experiment-runs.md](./032-p2-experiment-runs.md)（实验运行）

## 1. 问题、目标、范围

**问题**：开发文档要求"复用 DNA，可查看指标定义和自评记录"，但系统里没有 DNA 对象、没有自评表，也没有能直接当作"能力"的客观分数。直接画雷达图或给综合分，会把少量活动包装成能力评判。

**目标**：服务端只用真实工作区数据计算一组**可解释的活动维度**。每个维度都返回分子、分母、样本量、数据窗口、最小样本和计算规则；样本不足时明确显示"数据不足"和原因，不显示百分比、不进入雷达图。首页给出一个面板，用 SVG 雷达图（只画有足够数据的维度）和表格（列出全部维度）展示，表格是完整可读的回退视图。概要是模板文本，只由返回的维度汇总，不调用模型，不生成综合能力分。

**本切片实现**

- 只读接口 `GET /api/v1/workspaces/{id}/capability-profile`
- 首页"科研能力画像"面板：概要、雷达图、维度表（口径、窗口、分母、证据）
- 六个确定性维度：阅读覆盖、笔记与批注、写作进度、任务完成、实验运行、组会与周报参与
- 空工作区、样本不足、归档项目排除

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 综合能力分、排名、与其他人比较 | 没有可验证的定义，任何综合分都是编造；本切片只展示分子/分母 |
| 自评记录与自我打分 | 需要新表和新写入流程；本切片不做数据库变更，自评留给后续切片 |
| 模型生成的能力评语或建议 | 需要模型且容易把推测当事实；概要只用模板拼接维度值 |
| 实验设计、代码实现、方法掌握等没有数据来源的维度 | 系统没有对应记录；只在有数据时返回实验运行，不凭空补维度 |
| 代码仓库、GitHub、MLflow 接入 | 需要外部凭据与同步；见 EXTRA-04 的后续范围 |
| 跨工作区汇总 | 工作区是权限边界（D-003） |

## 2. 用户场景与行为

### 2.1 权限与作用域

- 任何工作区成员（含 viewer）可读；非成员一律 404，不泄露工作区是否存在。
- 响应头 `Cache-Control: private, no-store`；读时计算，不缓存。
- **画像是对当前查看者个人的**：阅读、笔记、任务、实验、组会与周报参与按 `user.id` 统计；写作按活跃项目当前稿件汇总。选择个人视角是因为"科研成长画像"描述的是个人活动，而且阅读标记本身就是私人的。接口不返回任何其他成员的名字、正文或私人标记。
- 归档项目不是进行中的工作：所有维度都不计入归档项目，与总览的"活跃项目"口径一致。

### 2.2 维度定义

所有维度都返回：`key`、`label`、`scope`、`status`、`reason`、`numerator`、`denominator`、`percent`、`sample_size`、`minimum_sample`、`unit`、`window`、`rule`、`evidence`。

`percent = numerator * 100 // denominator`（向下取整），仅当 `status = "ok"` 时返回；否则为 `null`。`sample_size = denominator`。`status` 只有 `ok` 和 `insufficient`；`reason` 在 `ok` 时为 `null`。

| key | 标签 | 作用域 | 分子 | 分母 | 最小样本 | 数据窗口 | 不足原因 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `reading` | 阅读覆盖 | user | 当前 PDF 版本中查看者标记读过的数量 | 活跃项目中当前 PDF 版本总数 | 5 | 当前版本（`current_versions`，截至生成时刻） | `no_current_pdfs`、`small_sample` |
| `notes` | 笔记与批注 | user | 近 90 天查看者在活跃项目里留下笔记或批注的当前 PDF 文献数（按文献去重） | 活跃项目中当前 PDF 版本总数 | 5 | 近 90 天（UTC） | `no_current_pdfs`、`small_sample` |
| `writing` | 写作进度 | workspace | 活跃项目当前稿件版本中人工确认的章节数 | 这些版本记录的章节总数 | 3 | 当前稿件版本（`current_manuscripts`） | `no_tracked_chapters`、`small_sample` |
| `tasks` | 任务完成 | user | 分给查看者、在活跃项目中已完成的任务数 | 分给查看者且未取消的任务数（待办 + 进行中 + 受阻 + 已完成） | 3 | 当前任务列表（`current_tasks`） | `no_assigned_tasks`、`all_tasks_cancelled`、`small_sample` |
| `experiments` | 实验运行 | user | 近 90 天查看者在活跃项目登记且结果为 completed 的运行数 | 同期 completed + failed 运行数 | 2 | 近 90 天（UTC） | `no_experiments`、`small_sample` |
| `collaboration` | 组会与周报参与 | user | 近 90 天查看者在其中登记过组会或保存过周报版本的活跃项目数 | 活跃项目数 | 3 | 近 90 天（UTC） | `no_active_projects`、`small_sample` |

补充口径：

- **小样本不等于 100%**：分母小于最小样本时 `status = "insufficient"`、`reason = "small_sample"`，`percent = null`；页面仍显示"分子 / 分母"和"数据不足"，但该维度不进入雷达图。
- **笔记**：项目笔记（`paper_id` 为空）计入证据条数，但不计入"有笔记的文献"分子。分子只统计当前 PDF 文献，避免分子大于分母。
- **写作**：复用总览的 `writing_progress` 口径；只统计有草稿或确认过章节的当前稿件版本。字数不等于完成度。
- **任务**：逾期数只作证据，不进入分子或分母。分母为 0 时区分"没有分给你的任务"与"分给你的任务都已取消"。
- **实验**：只在有实验记录时出现数据；没有记录时明确写 `no_experiments`，不推测实验能力。
- **组会与周报参与**：系统没有签到或出勤记录，只统计查看者登记组会、保存周报版本这两类有记录的行为；同名项目按项目去重。
- 所有时间均为 UTC；"近 90 天"为 `[生成时刻 - 90 天, 生成时刻]`。归档项目在每条查询里都通过项目状态排除。

### 2.3 概要与页面

- `summary` 只由 `dimensions` 派生：`total`、`measured`（`status = ok` 的数量）、`insufficient`、模板 `headline`（列出有足够数据的维度及其百分比，再说明其余维度数据不足）、固定 `rule` 文本。没有综合分，没有模型。
- 首页新增"科研能力画像"面板：
  - 概要行显示已测/数据不足的维度数量，并声明"不是能力评分"。
  - 雷达图只用 `status = ok` 的维度，轴数为这些维度；少于 3 个有数据维度时不画雷达图，显示一句说明（避免用少量样本画误导形状）。
  - 表格列出全部维度：标签、状态、分子/分母、百分比（数据不足时为"数据不足"）、最小样本、数据窗口、计算规则、证据条数。
  - 空工作区：每个维度显示"数据不足"及原因，页面不出现 `NaN`、`Infinity`、`undefined` 或空白图。
  - 加载时显示"加载中…"，失败显示可重试的错误提示。

## 3. 数据与接口

不新增表，不新增迁移，不调用模型。

### 3.1 `GET /api/v1/workspaces/{id}/capability-profile`

```json
{
  "generated_at": "2026-12-03T08:00:00Z",
  "dimensions": [
    {
      "key": "reading",
      "label": "阅读覆盖",
      "scope": "user",
      "status": "ok",
      "reason": null,
      "numerator": 4,
      "denominator": 6,
      "percent": 66,
      "sample_size": 6,
      "minimum_sample": 5,
      "unit": "篇当前 PDF",
      "window": {"since": null, "until": "2026-12-03T08:00:00Z", "basis": "current_versions"},
      "rule": "分子：……",
      "evidence": [
        {"key": "read_versions", "label": "已读当前 PDF", "count": 4},
        {"key": "current_versions", "label": "当前 PDF", "count": 6}
      ]
    }
  ],
  "summary": {
    "total": 6,
    "measured": 1,
    "insufficient": 5,
    "headline": "共 6 个维度，1 个有足够数据，5 个数据不足。有足够数据：阅读覆盖 66%（4/6 篇当前 PDF）。其余维度未参与任何汇总；本概要不是能力评分。",
    "rule": "概要先按维度自身状态分类，再只汇总有足够数据的维度；不使用模型，不计算综合分。"
  }
}
```

`dimensions` 顺序固定为 `reading`、`notes`、`writing`、`tasks`、`experiments`、`collaboration`。没有数据时也返回全部六项，而不是省略。

### 3.2 实现位置

- `researchos/capability_profile.py`：确定性计算，只读查询。
- `researchos/api/capability.py`：路由、权限、`private, no-store`。
- 复用 `reading.coverage_by_project`、`writing_progress.by_project`、`api.tasks.overdue_condition`，与总览口径保持一致。

## 4. 验收标准

后端用例使用真实 PostgreSQL，不用 mock。

- S1 权限：非成员 GET 404；viewer、member 都能读，且除个人维度外内容一致；响应头为 `private, no-store`。
- S2 空工作区：返回全部六个维度，`status = insufficient`，原因分别是 `no_current_pdfs`、`no_current_pdfs`、`no_tracked_chapters`、`no_assigned_tasks`、`no_experiments`、`no_active_projects`；所有 `percent` 为 `null`；JSON 中没有 `NaN`、`Infinity`。
- S3 阅读：只统计当前 PDF 版本和查看者自己的阅读标记；换版后旧标记不计入；样本少于 5 时 `small_sample`、`percent = null`。
- S4 笔记：按作者和近 90 天过滤；同一文献多条笔记只计一次；项目笔记只计入 `notes_authored`，不计入分子；分子不超过分母。
- S5 写作：只统计活跃项目当前稿件版本的章节，已确认数来自章节状态；归档项目不计入；章节少于 3 时 `small_sample`。
- S6 任务：只统计分给查看者的任务；取消任务不进分母；逾期数作为证据；分母为 0 时区分 `no_assigned_tasks` 与 `all_tasks_cancelled`；少于 3 时 `small_sample`。
- S7 实验：只统计查看者登记、活跃项目、近 90 天内的运行；completed 为分子，completed + failed 为分母；没有运行时为 `no_experiments`；少于 2 次为 `small_sample`。
- S8 组会与周报：按查看者在活跃项目中登记组会或保存周报版本的项目去重计数；归档项目不计入；少于 3 个活跃项目为 `small_sample`。
- S9 归档项目不影响任何维度：把同样的数据放进归档项目后，所有维度的分子、分母和证据不变。
- S10 百分比与概要：`percent = numerator * 100 // denominator`；小样本不返回百分比，因此不会被显示为 100%；`summary.measured + summary.insufficient == 6`，`headline` 只由维度值拼接，不包含模型输出。

**界面（真实浏览器）**

- V1 Given 有阅读、写作、任务、实验、组会和周报数据的种子工作区，Then 首页每个维度显示标签、数据窗口、分母/样本量、百分比或"数据不足"、证据条数；表格可读。
- V2 Given 空工作区，Then 每个维度显示"数据不足"和原因，雷达图不出现，页面文字没有 `NaN`、`Infinity`、`undefined`。
- V3 Given 归档项目里有任务、文献和稿件，Then 画像中的活跃项目分母与证据不包含它们。
- V4 Given 维度恢复到足够样本后，Then 雷达图出现且只包含 `status = ok` 的维度；少于 3 个有数据维度时显示不绘制雷达图的说明。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 把活动量包装成能力评分 | 不计算综合分；每个维度都显示分子/分母、窗口、最小样本和规则；页面声明"不是能力评分" |
| 小样本被画成满格雷达 | 分母小于最小样本时状态为数据不足、不返回百分比、不进入雷达图 |
| 百分比没有分母 | 响应必须带 `numerator`、`denominator`、`sample_size`；页面统一显示"分子 / 分母" |
| 归档项目抬高指标 | 所有查询 join 项目并限定 `status = 'active'`；S9 专门验证 |
| 个人阅读标记泄露 | 只按当前查看者查询；不返回其他成员标记或正文 |
| 没有签到数据却声称参与 | 规则明确写"只统计登记组会/保存周报版本"，不把无记录当作出勤 |
| 雷达图引入新依赖 | 使用仓库已有的 React + 内联 SVG，不新增 npm 包；表格是完整回退 |
| 查询次数随项目数增长 | 每个维度一次聚合查询，不逐项目循环；当前规模不做分页 |

**未验证的假设**：90 天窗口足够反映近期活动；"登记组会/保存周报"能代表参与；当前稿件版本的章节统计方法与总览一致。

## 6. 实施计划与完成定义

1. 写本规格，更新 `specs/README.md` 索引与 `specs/REQUIREMENTS.md` 的 HOME-12 行。
2. 实现 `capability_profile.py`、`api/capability.py`、Pydantic 响应模型，注册路由。
3. 后端用例 S1–S10。
4. 前端类型、`CapabilityProfile` 面板、首页接入、SVG 雷达图与表格。
5. Playwright V1–V4。
6. 本地静态检查：`python -m compileall`、`npx tsc --noEmit`；远端 PostgreSQL pytest 与 Chromium 由协调者执行。

**完成定义**：第 4 节每条有自动化证据；本地静态检查通过；远端 PostgreSQL、pytest 和 Chromium 验收后把 HOME-12 标为完成。本阶段只标"进行中"并注明远端验收待补。

## 7. 验收证据

记录日期 2026-12-03，Windows 工作副本 `local/home-capability`，基线 `c92068f`。**远端验收待补**：协调者负责 PostgreSQL pytest 与 Playwright；本工作副本只做本地静态验证，未运行 pytest/Playwright/app/DB。

### 7.1 本地已执行

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend/researchos/capability_profile.py backend/researchos/api/capability.py backend/researchos/schemas.py backend/researchos/main.py backend/tests/test_capability_profile.py` | 退出码 0，语法通过 |
| `cd web; npx tsc --noEmit` | 退出码 0，TypeScript 通过 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| S1 | `backend/tests/test_capability_profile.py::test_s1_members_read_strangers_do_not_and_response_is_private` |
| S2 | `test_s2_an_empty_workspace_is_insufficient_not_zero_filled` |
| S3 | `test_s3_reading_uses_current_versions_and_my_marks`、`test_s3_a_small_reading_sample_is_insufficient_not_100_percent` |
| S4 | `test_s4_notes_are_deduplicated_by_paper_and_count_project_notes_only_as_evidence` |
| S5 | `test_s5_writing_uses_confirmed_current_chapters` |
| S6 | `test_s6_tasks_are_mine_with_overdue_evidence_and_clear_empty_reasons`、`test_s6_a_small_task_sample_has_no_percentage` |
| S7 | `test_s7_experiments_need_recorded_runs` |
| S8 | `test_s8_collaboration_counts_projects_with_recorded_meetings_or_reports` |
| S9 | `test_s9_archived_projects_do_not_change_any_dimension` |
| S10 | `test_s10_percentages_and_summary_are_derived_from_dimensions` |
| V1–V4 | `web/e2e/capability-profile.spec.ts`（远端 Chromium 待跑） |

### 7.3 未验证与已知限制

- 远端 PostgreSQL 上的 `test_capability_profile.py` 尚未运行。
- Chromium 上的 V1–V4 尚未运行。
- 没有自评记录、综合评分、排名或模型评语；后续若做自评需要新表与写入接口。
- 组会与周报参与没有签到/出勤记录，只按登记和周报版本计数。
- 实验维度只统计手工登记的运行，不接 Runner/MLflow；没有实验记录的工作区明确显示数据不足。
- 近 90 天窗口和最小样本阈值是固定常量，未做按工作区配置。
