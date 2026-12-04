# Research DNA（EXTRA-04）

- 状态：进行中（本地静态检查通过，远端 PostgreSQL/Chromium 验收待补，见第 7 节）
- 需求映射：`EXTRA-04`（Research DNA：阅读、实验、代码、写作、表达、管理、方法等解释性指标与自评）
- 依赖：[001](./001-p0-workspace-paper-import.md)（工作区、项目、成员与角色）、[009](./009-p0-cockpit-reading-activity.md)（个人阅读标记事件）、[003](./003-p0-notes-annotations.md)（笔记与批注）、[032](./032-p2-experiment-runs.md)（实验运行）、[034](./034-p2-experiment-artifacts.md)（实验附件）、[024](./024-p1-writing-workspace.md)（版本化稿件）、[010](./010-p0-meetings.md)（组会）、[025](./025-p1-weekly-report.md)（周报版本）、[004](./004-p0-tasks.md)（任务）、[023](./023-p1-research-plans.md)（版本化研究方案）、[021](./021-p1-literature-matrix.md)（文献矩阵方法列）、[research-capability-profile.md](./research-capability-profile.md)（HOME-12 的可解释口径）

## 1. 问题、目标、范围

**问题**：开发文档要求 Research DNA 给出“阅读、实验、代码、写作、表达、管理、方法等解释性指标与自评”。系统已有真实记录，但没有统一的 0–100 口径、没有证据回查、也没有能安全保存自评的表。若把活动量直接称为“能力”或画成综合分，会把少量记录包装成能力评判；若为了自评新增迁移，又会与其他切片竞争迁移号并引入新的隐私边界。

**目标**：只读工作区或项目范围的 Research DNA。七个维度全部由已存记录按**固定整数公式和上限 100** 计算，逐项返回定义、公式、上限、原始值、归一化值、数据窗口、**有界证据 ID/计数**和**数据覆盖标记**。没有记录的维度返回 `value = null`，不显示 0 分、不进入雷达图，也不存在综合分。自评（每个维度 0–5 + 备注）只在请求/响应中校验并回显，明确标注“未写入数据库”，且**永不并入计算指标**。

**范围内**

- `GET /api/v1/workspaces/{workspace_id}/research-dna`
- `GET /api/v1/projects/{project_id}/research-dna`
- `POST .../research-dna/self-assessment`：仅响应，不落库
- 首页与项目页的 Research DNA 面板：内联 SVG 雷达图、七维定义/证据 `<details>` 列表、自评控件
- 空状态、加载、错误、无数据原因

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 综合能力分、排名、与他人比较 | 没有可验证定义；本切片只给单维解释性活动值 |
| 模型生成的评语、建议或能力推断 | 不调用模型；文案只由维度和固定规则拼接 |
| 新增表、迁移或向 `project_memories` 写入自评 | 现有 `project_memories.kind` 只允许 `fact/context/preference/constraint`，不匹配“自评”；自评保持仅响应 |
| GitHub / GitLab / MLflow / 代码仓库接入 | 当前没有外部凭据与同步；代码维度只统计已有产物记录 |
| 语音、演讲、录音或出勤识别 | 系统没有这些记录；“表达”只统计已登记的组会、PPTX 事件与周报版本 |
| 跨工作区汇总 | 工作区是权限边界（D-003） |

## 2. 用户场景与行为

### 2.1 权限、范围与缓存

- 任何工作区成员（含 viewer）都能读取工作区或项目 DNA；非成员一律 404，不泄露工作区/项目是否存在。
- 响应头 `Cache-Control: private, no-store`；读取时计算，不缓存，不写库。
- 个人维度只统计 `actor_id`/`created_by`/`assignee_id` 为当前查看者的记录；`method` 维度因为文献矩阵单元格没有作者字段而按项目统计，响应中 `scope = "workspace"` 明示。
- 工作区范围只计入 `status = 'active'` 的项目，与总览口径一致；项目范围只计入该项目，归档项目仍可只读查看其历史 DNA。
- 时间一律为 UTC；活动窗口为 `[生成时刻 - 90 天, 生成时刻]`。

### 2.2 七个维度、信号与公式

所有维度都返回：`key`、`label`、`scope`、`definition`、`formula`、`cap`（固定 100）、`target`、`raw`、`value`、`status`（`measured` / `no_data`）、`data_coverage`、`empty_reason`、`window`、`evidence`。

`value = min(100, raw × 100 ÷ target)`（整数除法，`target > 0`）。`raw = 0` 时 `value = null`、`status = "no_data"`、`data_coverage = false`。`evidence[].ids` 最多返回 50 个，超过时 `truncated = true`，计数仍是完整计数。

| key | 标签 | 范围 | 真实信号 | raw 公式 | target | 无记录原因 |
| --- | --- | --- | --- | --- | --- | --- |
| `reading` | 阅读 | user | 当前 PDF 上查看者最近的 `reader.marked_read` 事件；近 90 天查看者的笔记/批注（当前 PDF） | 已读当前 PDF ∪ 有笔记的当前 PDF（按论文去重） | 20 | `no_current_pdfs` / `no_reading_or_notes` |
| `experiment` | 实验 | user | 近 90 天查看者登记、活跃项目内的实验运行 | completed + failed 运行数 | 10 | `no_experiment_runs` |
| `code` | 代码与产物 | user | 近 90 天查看者创建/登记的实验附件与 Agent 产物版本 | 实验附件数 + Agent 产物版本数 | 5 | `no_code_or_artifacts` |
| `writing` | 写作 | user | 近 90 天查看者保存的稿件版本；查看者当前稿件的最新草稿 | 版本数 × 20 + 草稿词数 ÷ 10 | 100（直接封顶） | `no_authored_manuscripts` |
| `expression` | 表达 | user | 近 90 天查看者登记的组会、`meeting.pptx` 事件、周报版本 | 登记组会数 + 生成 PPTX 次数 + 周报版本数 | 10 | `no_meeting_or_report_records` |
| `management` | 管理 | user | 近 90 天查看者创建且未取消的任务；查看者保存的研究方案版本；分给查看者已完成的任务只作证据 | 管理任务数 + 研究方案版本数 | 20 | `no_managed_tasks_or_plans` |
| `method` | 方法 | workspace | 项目文献矩阵固定 `method` 列的非空单元格；查看者保存且 `method` 非空的研究方案版本 | 方法矩阵单元格数 + 方法方案版本数 | 10 | `no_method_records` |

补充口径：

- **阅读**：只使用当前 PDF 版本；换版后旧标记不计入。个人阅读事件 `project_id` 为空，但通过 `paper_version → paper → project` 限定范围。
- **实验**：completed 与 failed 都算“有记录”，指标描述活动量，不描述成功率或实验能力。
- **代码与产物**：实验附件来自 `experiment_artifacts`；Agent 产物来自 `artifact_versions`。系统没有代码仓库接入，指标不代表代码质量或可运行性。
- **写作**：中文按字、英文/数字按词计；`word_units` 把 CJK 字符与拉丁/数字串分别计数。当前草稿内容最多扫描 200 个版本，超出时标记截断；版本数仍为完整计数。
- **表达**：没有演讲、录音、出勤记录；只统计有记录的登记、PPTX 事件与周报版本。
- **管理**：分给查看者且完成的任务只作证据，避免与“创建任务”重复计入 raw。
- **方法**：文献矩阵单元格没有作者字段，因此该维度按项目统计；不把用户自定义列猜测为“方法”。
- **归档**：工作区范围排除归档项目；项目范围仍返回该归档项目的历史记录，但界面标注只读项目。

### 2.3 响应示例

```json
{
  "generated_at": "2026-12-03T08:00:00Z",
  "scope": "workspace",
  "project_id": null,
  "dimensions": [
    {
      "key": "experiment",
      "label": "实验",
      "scope": "user",
      "definition": "……",
      "formula": "raw = completed 运行数 + failed 运行数；value = min(100, raw × 100 ÷ 10)",
      "cap": 100,
      "target": 10,
      "raw": 4,
      "value": 40,
      "status": "measured",
      "data_coverage": true,
      "empty_reason": null,
      "window": {"since": "2026-09-04T08:00:00Z", "until": "2026-12-03T08:00:00Z", "basis": "last_90_days"},
      "evidence": [
        {"key": "completed_runs", "label": "completed", "count": 3, "ids": [], "truncated": false},
        {"key": "failed_runs", "label": "failed", "count": 1, "ids": [], "truncated": false},
        {"key": "experiment_runs", "label": "登记的运行", "count": 4, "ids": ["..."], "truncated": false}
      ]
    }
  ],
  "summary": {"total": 7, "measured": 1, "no_data": 6, "headline": "……", "rule": "……"},
  "self_assessment": {"persisted": false, "range_min": 0, "range_max": 5, "note": "……"},
  "disclaimer": "……不是能力评分、排名或模型判断……"
}
```

`dimensions` 顺序固定为 `reading`、`experiment`、`code`、`writing`、`expression`、`management`、`method`；空范围也返回全部七项。

### 2.4 自评（仅响应）

- 请求体最多 7 条，每条 `key` 属于七个维度、`score` 为严格整数 0–5、`note` 最多 500 字；重复 key、越界分数、未知维度、超长备注都返回 422。
- 响应回显规范化后的条目，并固定 `persisted = false` 与说明：现有表没有可表示自评的受约束类型（`project_memories.kind` 只允许 fact/context/preference/constraint），因此不写库、刷新后丢失、不并入任何指标。
- 面板只把回显结果展示为“已应用自评（未保存）”；不调用模型，不改变计算值。
- 自评与计算指标在类型、存储和渲染上都分离；后端 `compute()` 不接收自评输入。

### 2.5 页面

- 首页与项目页新增面板，标题“Research DNA（科研 DNA）”，概要声明“不是能力判断”。
- 雷达图只画 `data_coverage = true` 的维度；少于 3 个时有记录维度时不画，显示说明。没有真实记录的维度不变成 0。
- 七个维度以可展开列表呈现：标签、`value / 100` 或“无记录”、个人/项目范围；展开后显示定义、公式与上限、数据窗口、无记录原因、证据计数与最多 50 个证据 ID。
- 空范围显示明确空状态；页面不出现 `NaN`、`Infinity`、`undefined` 或 0 分伪造。
- 加载显示“加载中”，失败显示可重试错误提示。

## 3. 数据与接口

不新增表、不新增迁移、不调用模型、不访问网络。

### 3.1 实现位置

- `researchos/research_dna.py`：纯确定性计算、公式、词数、证据与上限。
- `researchos/api/research_dna.py`：路由、权限、`private, no-store`、自评回显。
- `researchos/schemas.py`：`ResearchDna`、`DnaDimension`、`DnaEvidence`、`DnaSelfAssessment*`。
- `web/src/components/ResearchDna.tsx`：面板、内联 SVG 雷达、定义/证据列表、自评控件。

### 3.2 有界查询

- 每个维度使用聚合计数；证据 ID 查询最多取 `50 + 1` 行。
- 写作草稿内容最多扫描 200 个当前版本，响应标记截断。
- 不按项目逐项循环；工作区范围一次聚合。时间窗口固定 90 天。

## 4. 验收标准

后端用例使用真实 PostgreSQL，不用 mock。

- S1 权限：viewer、member 可读工作区与项目 DNA；非成员 404；响应头 `private, no-store`；维度顺序固定。
- S2 空工作区：七维均为 `no_data`、`value = null`、`raw = 0`、`data_coverage = false`，定义/公式/证据存在；响应无 `NaN`/`Infinity`/`undefined`；自评策略为未持久化。
- S3 阅读：当前版本已读与近 90 天笔记按论文并集；证据计数与 ID 正确；其他成员看不到调用者的私人标记/笔记。
- S4 实验：completed 与 failed 都进入 raw；计数与 ID 有界。
- S5 代码与产物：只统计调用者的实验附件/Agent 产物；其他成员不共享。
- S6 写作：版本数 × 20 + 当前草稿词数 ÷ 10；中文按字、英文按词；其他成员无个人写作记录。
- S7 表达：组会、PPTX 事件、周报版本分别计数；没有演讲/录音记录时不推测。
- S8 管理：创建且未取消的任务 + 研究方案版本；完成但未创建的任务只作证据。
- S9 方法：固定 `method` 矩阵单元格 + 非空方法方案；矩阵维度按项目统计。
- S10 自评：0–5 与备注回显、`persisted = false`；POST 前后计算值不变；越界、重复、未知维度、超长备注均 422。
- S11 UTC：`generated_at` 与窗口结束时刻为 UTC；90 天窗口精确等于生成时刻减 90 天。
- S12 非能力判断：维度有定义、公式、上限；没有综合分字段；响应声明“不是能力判断”。
- S13 范围隔离：工作区 DNA 汇总多个项目，项目 DNA 只统计该项目。
- S14 归档：工作区范围排除归档项目；项目范围仍可只读查看归档项目历史 DNA。
- 公式边界（纯函数）：`raw = 0`、`target - 1`、`target`、`target + 1`、极大值都封顶 100；词数对空串/非字符串/中英文混合确定。

**界面（真实浏览器）**

- V1 有任务、实验与附件、组会/周报、稿件的种子工作区：显示雷达图、七维定义列表、证据计数/ID；管理维度有值，方法维度明确无记录；自评填写后显示“未写入数据库”，刷新后消失。
- V2 空工作区：显示明确空状态，七维均“无记录”，无雷达图，页面无 `NaN`/`Infinity`/`undefined`，不显示 0 / 100。
- V3 项目页使用项目范围接口并显示“项目视角”。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 活动量被误读为能力 | 固定免责声明；单维公式透明；无综合分、排名、模型评语；无记录不显示 0 |
| 自评被伪装成客观指标 | 自评仅回显，`persisted=false`；计算函数不接收自评；文案写明不并入指标 |
| 越权读取私人记录 | 个人维度按 `user_id` 过滤；非成员 404；`private, no-store` |
| 归档项目抬高工作区指标 | 工作区范围统一 `status='active'`；项目范围显式只读历史 |
| 证据 ID 过大 | 最多 50 个 ID 并标记 `truncated`；计数仍完整 |
| 写作内容扫描成本 | 最多 200 个当前版本，超出标记截断 |
| “代码”无仓库数据却假装能力 | 只统计实验附件/Agent 产物，定义与限制写在响应和规格里 |
| 自评需要新表 | 不新增迁移；明确记录为仅响应，后续若持久化另写规格与决策 |

**未验证的假设**：90 天窗口能代表近期活动；版本数 × 20 + 词数 ÷ 10 是合理的解释性权重；固定方法矩阵列能代表方法记录。

## 6. 实施计划与完成定义

1. 写本规格，更新 `specs/README.md` 索引与 `specs/REQUIREMENTS.md` 的 EXTRA-04 行。
2. 实现 `research_dna.py`、`api/research_dna.py`、Pydantic 模型，注册路由。
3. 后端用例 S1–S14 与公式边界。
4. 前端类型、`ResearchDna` 面板、首页与项目页接入、内联 SVG 雷达与证据展开。
5. Playwright V1–V3。
6. 本地静态检查：`python -m compileall`、`scripts/check_requirements.py`、`npx tsc --noEmit`；pytest 与 Chromium 由协调者远端执行。

**完成定义**：第 4 节每条有自动化证据；本地静态检查通过；远端 PostgreSQL、pytest 和 Chromium 验收后把 EXTRA-04 标为完成。本阶段只标“进行中”并注明远端验收待补。

## 7. 验收证据

记录日期 2026-12-03，Windows 工作副本 `local-workers/extra-research-dna`，基线 `c4174c0`。**远端验收待补**：本工作副本只做本地静态验证，未运行 pytest/Playwright/app/DB。

### 7.1 本地已执行

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend/researchos/research_dna.py backend/researchos/api/research_dna.py backend/researchos/schemas.py backend/researchos/main.py backend/tests/test_research_dna.py` | 退出码 0，语法通过 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |
| `cd web; npx tsc --noEmit` | 退出码 0，TypeScript 通过 |

（以上命令在实现完成后重新执行，结果以最终报告为准。）

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| S1 | `backend/tests/test_research_dna.py::test_s1_members_read_strangers_do_not_and_response_is_private` |
| S2 | `test_s2_an_empty_workspace_has_no_data_not_zero_scores` |
| S3 | `test_s3_reading_unions_my_current_reads_and_notes` |
| S4 | `test_s4_experiment_counts_recorded_runs_both_outcomes` |
| S5 | `test_s5_code_counts_my_experiment_artifacts` |
| S6 | `test_s6_writing_counts_my_versions_and_current_draft_words` |
| S7 | `test_s7_expression_counts_recorded_meetings_and_reports` |
| S8 | `test_s8_management_counts_my_tasks_and_plan_versions` |
| S9 | `test_s9_method_counts_matrix_cells_and_plan_methods` |
| S10 | `test_s10_self_assessment_round_trips_in_response_but_is_never_persisted` |
| S11 | `test_s11_instants_are_utc_and_windows_match_the_generation_time` |
| S12 | `test_s12_response_declares_explanatory_indicators_not_ability` |
| S13 | `test_s13_workspace_dna_sums_projects_but_project_dna_stays_scoped` |
| S14 | `test_s14_workspace_omits_archived_but_project_dna_remains_readable` |
| 公式边界 | `test_formula_boundaries_cap_and_word_units` |
| V1–V3 | `web/e2e/research-dna.spec.ts`（远端 Chromium 待跑） |

### 7.3 未验证与已知限制

- 远端 PostgreSQL 上的 `test_research_dna.py` 尚未运行。
- Chromium 上的 V1–V3 尚未运行。
- 自评不持久化：现有表没有受约束的自评类型；刷新后丢失。
- 代码维度没有 GitHub/仓库接入，只统计实验附件与 Agent 产物。
- 表达维度没有演讲/录音/出勤数据，只统计登记组会、PPTX 事件与周报版本。
- 方法矩阵单元格没有作者字段，按项目统计。
- 90 天窗口、target 与写作权重是固定常量，未做工作区配置。
