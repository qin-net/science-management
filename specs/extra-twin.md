# EXTRA-09 学术数字孪生（Academic Digital Twin）

- 状态：进行中（本地静态检查通过，远端验收待补）
- 需求映射：`EXTRA-09`。只读地从**已记录的活动**计算一个描述性的“学术数字孪生”，展示行为模式、专长/覆盖图、工作节奏和证据 id。
- 本切片只做服务端确定性计算与只读面板；不新增表、不新增迁移、不调用模型、不推断没有记录的信息。

## 1. 问题、目标与范围

**问题**：开发文档要求“构建学者数字孪生”，但系统里没有一个能代表研究者的对象，也没有可信的画像来源。用模型生成人物画像会把推测包装成事实；给一个综合分或排名则没有任何可验证定义。

**目标**：

- 服务端只根据真实落库的记录（文献版本、笔记、实验运行、任务、稿件版本、组会，以及追加的 `research_events`）计算一组**确定性、可解释、带证据 id** 的描述性统计。
- 返回三类视图：**行为模式**（各类记录在固定窗口内的数量与占比）、**专长/覆盖图**（项目内文献按来源与年份的分布）、**工作节奏**（查看者事件按 UTC 星期与小时的分布）。
- 每条统计都返回分子/分母、窗口、最小样本、计算规则和有界证据 id；样本不足时明确“数据不足”，不返回百分比，不输出任何综合分。
- 页面写明“这是只读描述，不是能力评分、排名或预测”，并提供证据链接。

**范围内**：

- `GET /api/v1/workspaces/{workspace_id}/digital-twin`：工作区级，读取该工作区全部项目（含已归档）的记录。
- `GET /api/v1/projects/{project_id}/digital-twin`：项目级，已归档项目也可读。
- 任何工作区成员（含 viewer）可读；非成员 404；`Cache-Control: private, no-store`。
- 所有时间 UTC；固定 90 天窗口；固定上限与证据条数。
- 数字孪生是**当前查看者个人**的：行为模式与工作节奏只统计 `created_by`/`author_id`/`actor_id` 等于查看者的记录；专长/覆盖图使用项目内共享的文献元数据（不含任何人的私人阅读标记）。

**非目标**：

| 不做 | 原因与去向 |
| --- | --- |
| 综合能力分、排名、与他人比较、预测未来表现 | 没有可验证定义；本切片只返回描述统计 |
| 模型生成的人物评语、画像叙事或建议 | 会把推断当事实；不调用模型，不产生模型账本行 |
| 推断研究方向、技能、性格或心理状态 | 系统没有对应记录；只展示文献来源/年份等已记录元数据 |
| 读取他人的私人阅读标记、笔记正文或任务内容 | 个人维度只按查看者过滤；共享视图只用文献元数据 |
| 新增数字孪生表、快照或后台任务 | 计算全部来自现有记录，即席只读 |
| 跨工作区汇总 | 工作区是权限边界（D-003） |

## 2. 用户场景与行为

### 2.1 权限与作用域

- `require_workspace` / `require_project`（`minimum="viewer"`）：非成员与不存在的对象都返回 404，不泄露存在性。
- 响应头固定 `private, no-store`；每次请求现算，不缓存。
- 工作区级作用域包含**活跃与已归档**项目：数字孪生描述已发生的历史，归档不删除记录；响应用 `projects.active` / `projects.archived` 标明构成，并在证据里保留项目 id。项目级作用域对归档项目照常返回数据。
- **个人视角**：行为模式与工作节奏按查看者的 `user.id` 过滤；专长/覆盖图是项目共享的文献元数据。选择个人视角与 HOME-12 能力画像、个人阅读标记的隐私口径一致。
- 一个响应只代表一个研究者（`researcher_id`、`researcher_name` 为当前查看者）。

### 2.2 固定参数与上限

| 常量 | 值 | 含义 |
| --- | --- | --- |
| `WINDOW_DAYS` | 90 | 行为模式与工作节奏的 UTC 窗口 `[generated_at - 90 天, generated_at]` |
| `MIN_ACTIVITY` | 5 | 行为模式进入“有足够数据”的最小记录总数 |
| `MIN_PAPERS` | 5 | 覆盖图进入“有足够数据”的最小文献数 |
| `MIN_RHYTHM_EVENTS` | 5 | 工作节奏进入“有足够数据”的最小事件数 |
| `EVIDENCE_PER_SOURCE` | 5 | 每类行为、每个覆盖分组、节奏证据的最大 id 数 |
| `MAX_EVIDENCE_TOTAL` | 30 | 顶层证据列表的最大条数 |
| `MAX_GROUPS` | 8 | 覆盖图中来源、年份各最多返回的分组数（按数量降序、key 升序） |
| `PAPER_SCAN_LIMIT` | 1000 | 覆盖图最多扫描的文献行数，超出置 `truncated=true` |
| `EVENT_SCAN_LIMIT` | 2000 | 工作节奏最多扫描的事件行数，超出置 `truncated=true` |

所有窗口、比例与排序都只依赖上述常量、服务端单次时钟读数 `generated_at` 和行内容，因此同一数据重复请求结果一致（除 `generated_at` 与随时间为 0 的新记录）。

### 2.3 行为模式（`activity`）

固定顺序：`papers`、`notes`、`experiments`、`tasks`、`manuscripts`、`meetings`。每个来源：

| key | 标签 | 计数来源 | 过滤 |
| --- | --- | --- | --- |
| `papers` | 文献导入 | `paper_versions.created_at` | `created_by = viewer`、窗口内、作用域项目 |
| `notes` | 笔记与批注 | `notes.created_at` | `author_id = viewer`、窗口内、作用域项目 |
| `experiments` | 实验运行 | `experiment_runs.created_at` | `created_by = viewer`、窗口内、作用域项目 |
| `tasks` | 任务 | `tasks.created_at` | `created_by = viewer`、窗口内、作用域项目 |
| `manuscripts` | 稿件版本 | `manuscript_versions.created_at` | `created_by = viewer`、窗口内、作用域项目 |
| `meetings` | 组会 | `meetings.created_at` | `created_by = viewer`、窗口内、作用域项目 |

- `total = 六个来源计数之和`。
- `status = "ok"` 当且仅当 `total >= MIN_ACTIVITY`；否则 `insufficient`，原因 `no_recorded_activity`（`total = 0`）或 `insufficient_activity`。
- 仅当 `status = "ok"` 时每个来源返回 `percent = count * 100 // total`（向下取整）；否则 `percent = null`，避免把少量活动画成误导比例。
- 每个来源最多返回 `EVIDENCE_PER_SOURCE` 条真实记录 id；证据按 `created_at DESC, id DESC` 取，和计数使用同一作用域过滤。

### 2.4 专长/覆盖图（`coverage`）

- 扫描作用域内（工作区全部项目或单个项目）的 `papers`，最多 `PAPER_SCAN_LIMIT` 行，按 `created_at DESC, id DESC`；`truncated` 表示是否还有更多行。
- 按 `venue` 分组：无来源记为 `key = "unknown"`、`label = "未记录来源"`。按 `year` 分组：无年份记为 `key = "unknown"`、`label = "未记录年份"`，其余为 `"YYYY 年"`。
- 每组返回 `count` 与 `percent = count * 100 // total_papers`（仅当 `total_papers >= MIN_PAPERS`）；按 `count DESC, key ASC` 排序，最多 `MAX_GROUPS` 组。
- `status = "ok"` 当且仅当 `total_papers >= MIN_PAPERS`；否则 `insufficient`，原因 `no_papers` 或 `small_sample`。
- 每组最多 `EVIDENCE_PER_SOURCE` 个文献 id。覆盖图不含阅读标记、笔记正文或作者私人数据。

### 2.5 工作节奏（`rhythm`）

- 扫描作用域内 `actor_id = viewer`、`project_id IS NOT NULL`、窗口内的 `research_events`，最多 `EVENT_SCAN_LIMIT + 1` 行，按 `created_at ASC, id ASC`；`truncated` 表示是否超过上限。
- 以 UTC 计算 7 个星期桶（`mon`…`sun`）与 24 个小时桶（`00`…`23`）；`percent = count * 100 // total_events`（仅当 `total_events >= MIN_RHYTHM_EVENTS`）。
- `active_days` 为不同 UTC 日期数，`active_weeks` 为不同 ISO 周数。
- `peak_weekday` / `peak_hour` 为计数最大的桶（并列取先出现者，即星期一到星期日、0 到 23 点）；无事件时为 `null`。
- `status = "ok"` 当且仅当 `total_events >= MIN_RHYTHM_EVENTS`；否则原因 `no_events` 或 `small_sample`。
- 证据为扫描集合中最近 `EVIDENCE_PER_SOURCE` 条事件的 id。节奏只描述事件落库时间，不代表在线时长或考勤。

### 2.6 顶层证据与免责声明

- `evidence` 合并行为、覆盖、节奏的证据，按 `(kind, id)` 去重，按 `occurred_at DESC, kind ASC, id ASC` 排序，最多 `MAX_EVIDENCE_TOTAL` 条；每条含 `kind`、`id`、`label`、`occurred_at`、`project_id`、`route`。
- `route` 指向现有页面：文献 `/projects/{project}/papers/{paper}`；笔记 `#notes`；任务 `#tasks`；实验 `#project-experiments`；组会 `#project-meetings`；稿件与其余对象回项目页。没有项目 id 的证据 `route = null`。
- `disclaimer` 为固定中文文本，声明这是已记录活动的只读描述，不是能力评分、排名或预测，不调用模型。
- `limits` 返回本响应用的常量，便于页面展示口径。
- 顶层 `status/reason` 与行为模式一致。

### 2.7 空、加载、失败状态

- 空工作区/空项目：返回全部六个来源（计数 0）、空 `by_venue`/`by_year`、7/24 个零桶；每个部分 `insufficient` 并给出原因；`percent` 全为 `null`；JSON 不出现 `NaN`、`Infinity`。
- 前端加载显示“加载中…”，失败显示可重试的 `role="alert"` 错误提示。
- 页面不显示综合分、排名或模型文字；每个数字旁给出定义或口径。

## 3. 数据与接口

**不新增表、不新增迁移、不写任何行、不调用模型。**

### 3.1 `GET /api/v1/workspaces/{workspace_id}/digital-twin`

### 3.2 `GET /api/v1/projects/{project_id}/digital-twin`

响应结构（两路由一致）：

```json
{
  "scope": "workspace",
  "scope_id": "00000000-0000-0000-0000-000000000000",
  "scope_name": "研究组",
  "generated_at": "2026-12-03T08:00:00Z",
  "researcher_id": "00000000-0000-0000-0000-000000000001",
  "researcher_name": "Tester",
  "status": "ok",
  "reason": null,
  "disclaimer": "这是根据已记录活动生成的只读描述，不是能力评分、排名或预测；不调用模型，不推断没有记录的信息。",
  "projects": {"active": 2, "archived": 1},
  "window": {"since": "2026-09-04T08:00:00Z", "until": "2026-12-03T08:00:00Z", "days": 90, "basis": "last_90_days"},
  "activity": {
    "status": "ok",
    "reason": null,
    "total": 12,
    "minimum_sample": 5,
    "window": {"since": "2026-09-04T08:00:00Z", "until": "2026-12-03T08:00:00Z", "days": 90, "basis": "last_90_days"},
    "rule": "……",
    "sources": [
      {"key": "papers", "label": "文献导入", "count": 4, "percent": 33, "evidence_ids": ["..."]}
    ]
  },
  "coverage": {
    "status": "ok",
    "reason": null,
    "total_papers": 6,
    "minimum_sample": 5,
    "truncated": false,
    "rule": "……",
    "by_venue": [
      {"key": "NeurIPS", "label": "NeurIPS", "count": 3, "percent": 50, "evidence_ids": ["..."]}
    ],
    "by_year": [
      {"key": "2025", "label": "2025 年", "count": 4, "percent": 66, "evidence_ids": ["..."]}
    ]
  },
  "rhythm": {
    "status": "ok",
    "reason": null,
    "total_events": 12,
    "minimum_sample": 5,
    "active_days": 4,
    "active_weeks": 2,
    "truncated": false,
    "peak_weekday": "tue",
    "peak_hour": "14",
    "rule": "……",
    "weekday": [{"key": "mon", "label": "周一", "count": 3, "percent": 25}],
    "hour": [{"key": "00", "label": "00 时", "count": 0, "percent": 0}],
    "evidence_ids": ["..."]
  },
  "evidence": [
    {
      "kind": "paper_version",
      "id": "...",
      "label": "A paper",
      "occurred_at": "2026-11-30T10:00:00Z",
      "project_id": "...",
      "route": "/projects/.../papers/..."
    }
  ],
  "limits": {
    "window_days": 90,
    "minimum_activity": 5,
    "minimum_papers": 5,
    "minimum_rhythm_events": 5,
    "evidence_per_source": 5,
    "evidence_total": 30,
    "group_limit": 8,
    "paper_scan_limit": 1000,
    "event_scan_limit": 2000
  }
}
```

### 3.3 实现位置

- `researchos/digital_twin.py`：确定性查询、公式、上限、证据与路由拼接。
- `researchos/api/digital_twin.py`：两个 GET 路由、`require_workspace` / `require_project`、`private, no-store`。
- `researchos/schemas.py` 末尾追加 Pydantic 响应模型；`researchos/main.py` 注册路由。
- 前端：`web/src/components/DigitalTwinPanel.tsx`（+ CSS module），类型追加到 `web/src/lib/types.ts`，挂载到工作区首页与项目页。
- 不修改 `model.py`；测试断言 `model_calls` 没有新增行。

## 4. 验收标准

后端使用真实 PostgreSQL，不用 mock。前端使用 Playwright（本分支不本地运行，见第 7 节）。

- T1 权限与缓存：非成员 GET 工作区/项目孪生均为 404；viewer、member 均 200；响应头为 `private, no-store`；响应不含模型账本新增行。
  - `test_t1_viewers_read_members_and_strangers_do_not_and_no_model_rows`
- T2 空工作区：返回全部六个来源且计数为 0；`activity.reason = "no_recorded_activity"`；`coverage.reason = "no_papers"`；`rhythm.reason = "no_events"`；所有 `percent = null`；JSON 无 `NaN`/`Infinity`。
  - `test_t2_empty_workspace_is_explicit_not_zero_filled`
- T3 行为模式公式与上限：构造 5 条以上本人记录后 `status = "ok"`，来源顺序固定，`percent = count * 100 // total`；每来源证据不超过 5、总数不超过 30，所有证据 id 在库中存在。
  - `test_t3_activity_formula_order_and_bounded_evidence`
- T4 覆盖图：直接写入 10 篇不同来源/年份的文献后 `total_papers = 10`、`status = "ok"`，`by_venue`/`by_year` 各最多 8 组、按数量降序；无来源/年份记为 `unknown`；分组证据不超过 5；少于 5 篇时 `small_sample` 且 `percent = null`。
  - `test_t4_coverage_groups_are_capped_and_deterministic`
- T5 工作节奏：直接写入指定 UTC 时间的本人事件后，7 个星期桶与 24 个小时桶的数量、`active_days`、`active_weeks`、`peak_weekday`、`peak_hour` 与输入一致；少于 5 条时 `small_sample`。
  - `test_t5_rhythm_uses_utc_buckets_and_peaks`
- T6 窗口边界：早于 90 天窗口的笔记不计入行为模式，窗口内的才计入。
  - `test_t6_window_excludes_old_activity`
- T7 归档可读：归档项目的行为模式记录仍出现在工作区级孪生中；项目级孪生对归档项目返回 200 且数据一致。
  - `test_t7_archived_projects_remain_readable`
- T8 工作区隔离：另一个工作区无法读取本项目孪生；本工作区查询不含其他工作区数据。
  - `test_t8_workspace_isolation`
- T9 个人视角：owner 与 viewer 读取同一工作区时，viewer 的行为模式只计 viewer 自己的记录；共享覆盖图一致；`researcher_id` 为调用者。
  - `test_t9_twin_is_personal_and_coverage_is_shared`
- T10 项目作用域：项目级孪生的行为模式与覆盖图只包含该项目，总数不超过工作区级对应部分。
  - `test_t10_project_scope_is_a_subset`

**界面（真实浏览器）**

- V1 有数据的工作区：面板显示免责声明、行为模式、覆盖图、工作节奏和证据链接；来源/分组行可读。
- V2 空工作区：三个部分都显示明确的数据不足原因，页面无 `NaN`、`Infinity`、`undefined`。
- V3 归档项目：工作区面板仍显示已归档记录；项目页孪生显示“已归档，只读”标记且可读。
- V4 个人与共享：viewer 打开工作区时只看到自己的行为计数，覆盖图仍来自项目共享文献。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 把活动描述包装成能力评分 | 不计算综合分；每个部分显示计数、分母、窗口、最小样本和规则；页面固定免责声明 |
| 模型编造人物画像 | 完全不调用 `researchos.model`；测试断言没有新增 `model_calls` 行 |
| 小样本画成满格比例 | 低于最小样本时 `status = "insufficient"`、`percent = null` |
| 证据 id 无限增长 | 每来源/每分组最多 5 条、顶层最多 30 条，且有明确排序 |
| 大工作区扫描过多 | 覆盖图最多 1000 篇、节奏最多 2000 条事件，响应 `truncated` 明示不完整 |
| 归档数据被误删或隐藏 | 工作区级与项目级都读取归档项目，`projects.archived` 明示构成 |
| 泄露他人私人数据 | 行为与节奏只按查看者过滤；覆盖图只用文献元数据；无笔记正文 |
| 跨工作区探测 | 两个路由都走 `require_workspace`/`require_project`，非成员 404 |
| 时间口径漂移 | 全部 UTC；单一 `generated_at`；窗口与周/小时桶固定 |

**未验证的假设**：90 天窗口足以描述近期节奏；`created_by`/`author_id`/`actor_id` 能代表本人记录；来源与年份足以构成可解释的覆盖图。

## 6. 实施计划与完成定义

1. 写本规格，更新 `specs/README.md` 索引与 `specs/REQUIREMENTS.md` 的 EXTRA-09 行。
2. 实现 `digital_twin.py`、`api/digital_twin.py`、Pydantic 响应模型，注册路由。
3. 后端用例 T1–T10。
4. 前端类型、`DigitalTwinPanel` 面板、工作区首页与项目页接入。
5. Playwright V1–V4。
6. 本地静态检查：`python -m compileall`、`pyflakes`、`python scripts/check_requirements.py`、`cd web && npx tsc --noEmit`、`git diff --check`；远端 PostgreSQL pytest 与 Chromium 由协调者执行。

**完成定义**：第 4 节每条有自动化证据；本地静态检查通过；远端 PostgreSQL、pytest 和 Chromium 验收后把 EXTRA-09 标为完成。本阶段只标“进行中”并注明“本地静态检查通过，远端验收待补”。

## 7. 验收证据

记录日期 2026-12-03，Windows 工作副本 `local-workers/extra-twin`，分支 `local/extra-twin`，基线 `c4174c0`。**远端验收待补**：协调者负责 PostgreSQL pytest 与 Playwright；本工作副本只做本地静态验证，未运行 pytest/Playwright/app/DB。

### 7.1 本地已执行

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q backend/researchos/digital_twin.py backend/researchos/api/digital_twin.py backend/researchos/schemas.py backend/researchos/main.py backend/tests/test_extra_twin.py` | 退出码 0，语法通过 |
| `python -m pyflakes backend/researchos/digital_twin.py backend/researchos/api/digital_twin.py backend/tests/test_extra_twin.py backend/researchos/schemas.py backend/researchos/main.py` | 退出码 0，无告警 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |
| `cd web && npx tsc --noEmit` | 退出码 0，TypeScript 通过 |
| `git diff --check` | 退出码 0（仅提示工作副本 LF/CRLF 转换） |

### 7.2 用例与标准

| 标准 | 证据 |
| --- | --- |
| T1 | `backend/tests/test_extra_twin.py::test_t1_viewers_read_members_and_strangers_do_not_and_no_model_rows` |
| T2 | `test_t2_empty_workspace_is_explicit_not_zero_filled` |
| T3 | `test_t3_activity_formula_order_and_bounded_evidence` |
| T4 | `test_t4_coverage_groups_are_capped_and_deterministic` |
| T5 | `test_t5_rhythm_uses_utc_buckets_and_peaks` |
| T6 | `test_t6_window_excludes_old_activity` |
| T7 | `test_t7_archived_projects_remain_readable` |
| T8 | `test_t8_workspace_isolation` |
| T9 | `test_t9_twin_is_personal_and_coverage_is_shared` |
| T10 | `test_t10_project_scope_is_a_subset` |
| V1–V4 | `web/e2e/extra-twin.spec.ts`（远端 Chromium 待跑） |

### 7.3 未验证与已知限制

- 远端 PostgreSQL 上的 `test_extra_twin.py` 尚未运行。
- Chromium 上的 V1–V4 尚未运行。
- 覆盖图只使用文献的来源与年份，不推断主题或技能；没有读过的标记不参与。
- 工作节奏只来自 `research_events`，实验运行与稿件版本没有事件行，因此不会出现在节奏桶里（它们仍计入行为模式）。
- 超过 1000 篇文献或 2000 条事件时，覆盖图/节奏会标记 `truncated=true`，数字是扫描子集而非全量。
