# 文献矩阵多篇论文对比（READ-18）

- 状态：进行中（本地实现完成，远端验收待补，见第 7 节）
- 需求映射：`READ-18`（多篇论文对比，开发文档第 4.2 节「见 MATRIX，区分条件不同导致的不可比」）
- 依赖：[021-p1-literature-matrix.md](./021-p1-literature-matrix.md)（五个固定维度、单元格证据与权限）、[matrix-custom-dimensions.md](./matrix-custom-dimensions.md)（MATRIX-02 自定义维度）、[001-p0-workspace-paper-import.md](./001-p0-workspace-paper-import.md)（项目角色、归档只读）
- 迁移：无。本切片不新增表、不改列、不持久化对比结果。

## 1. 问题、目标、范围

**问题**：矩阵里已经逐篇保存了研究问题、方法、数据集、创新、局限以及自定义维度。读者想做「这几篇论文并排看」时，仍然要自己横向扫表格，并且容易把数据集、评价协议、指标或研究对象不同的结果直接放在一起排名，误以为条件相同。矩阵本身只保存人工填写的事实，没有「可比性」判断。

**目标**：给定一个项目和 2–5 篇文献，按请求的维度（或矩阵全部维度）返回并排对比。每个值只来自已保存的矩阵单元格（含原文证据）；矩阵没有的维度显式返回「未提取」。对每个维度给出确定性的可比性判断：

- 已记录的条件一致 → `comparable`（可比）；
- 已记录的条件不同 → `not_comparable`（不可比），并列出每条不同记录及其证据；
- 条件缺失、只有部分文献记录，或矩阵没有可识别的条件列 → `needs_manual_review`（需人工确认）。

不排序、不打分、不做数值聚合，也绝不从缺失或不可比的数据推断「谁更好」。不调用任何模型或网络服务。

**范围内**

- 只读接口 `GET /projects/{project_id}/literature-comparison`
- `paper_ids` 必填 2–5 个，`dimensions` 可选
- 复用 `literature_matrix_cells` 的文本、证据快照与 `current` / `superseded_*` / `missing` 状态
- 条件维度识别：固定维度 `dataset`，以及名称可识别的自定义维度（数据集、评价协议、指标、研究对象）
- 项目页矩阵下方的「多篇论文对比」面板：文献选择、生成、并排值、证据链接、逐维度可比性结论、加载/错误/空状态
- 后端 pytest 契约用例与 Playwright 用例

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 保存对比结果、历史或分享链接 | 每次按需只读计算；需要留档可引用矩阵本身 |
| 调用模型补全缺失维度或判断语义是否等价 | READ-18 只做矩阵组装；缺失显式标「未提取」 |
| 对指标做数值大小、显著性、排名或「更好」结论 | 条件不同或缺失时排名会掩盖条件差异；实验指标统计另见 LAB-13 |
| 新增维度类型、单位或结构化条件字段 | 本切片不迁移；只按已有维度名称识别条件 |
| 跨项目对比、公开论文或外部来源 | 项目隔离，所有文献必须属于当前项目 |
| 解析论文全文或重新抽取值 | 只读矩阵单元格；抽取质量属于 READ-13/14 与矩阵编辑流程 |

## 2. 用户场景与行为

### 2.1 角色与项目状态

读取走 `require_project`，与矩阵一致：

| 操作 | 非成员 | viewer | member | 归档项目 |
| --- | --- | --- | --- | --- |
| 生成对比 | 404 | ✓ | ✓ | ✓（只读） |

- 非成员和未知项目都返回 404，不泄露项目存在性。
- viewer 可读；本接口不写任何内容，因此归档项目仍可对比。
- 响应头 `Cache-Control: private, no-store`。

### 2.2 选择与校验

`paper_ids` 为重复查询参数，顺序不影响结果。

| 情况 | 结果 |
| --- | --- |
| 少于 2 个或多于 5 个 | 422 `invalid_comparison_papers` |
| 同一 `paper_id` 出现多次 | 422 `duplicate_comparison_papers` |
| 任一文献不存在于该项目（含跨项目） | 404 `not_found`，不区分未知与跨项目 |
| `dimensions` 缺省 | 返回矩阵全部维度：五个固定维度 + 项目自定义维度 |
| `dimensions` 含未知键 | 422 `invalid_comparison_dimension` |
| `dimensions` 重复 | 422 `duplicate_comparison_dimension` |
| 合法 `custom:<uuid>` 但维度不属于该项目 | 422 `invalid_comparison_dimension` |

- 固定维度键：`question`、`method`、`dataset`、`innovation`、`limitations`。
- 自定义维度键：`custom:<dimension_id>`，与矩阵单元格键一致。
- 文献按 `created_at, id` 升序输出；维度先按五个固定维度的固定顺序，再按自定义维度的 `position, id`。调用方传入的顺序被规范化，因此同一组文献与维度总是得到相同顺序。
- 请求不改变任何数据。

### 2.3 单元格与「未提取」

- 文本取矩阵单元格保存的原文，不截断、不摘要。
- 单元格无记录、文本去空白后为空 → `text = null`、`missing = true`，界面显示「未提取」。
- 有文本 → 原样返回；有证据快照时返回 `source`，含块、版本、解析、页码、哈希与服务端计算的 `status`。
- 证据状态为 `current` 时界面提供「原文第 N 页」链接，跳到该文献阅读器并定位块；`superseded_version` / `superseded_parse` / `missing` 显示对应中文提示，不提供可点击链接。
- 不补造值，不把旧版本原文当作当前证据。

### 2.4 条件的识别与可比性

矩阵没有专门的条件字段，因此只按维度键与名称做确定性识别，不读取文本语义：

| 条件种类 | 识别规则（按优先级 dataset → protocol → metric → subject，命中第一个） |
| --- | --- |
| `dataset` 数据集 | 固定维度 `dataset`；自定义名称含「数据集」「数据」「语料」「dataset」 |
| `protocol` 评价协议 | 自定义名称含「评价协议」「评估协议」「评测协议」「实验协议」「评估方案」「评价方案」「protocol」 |
| `metric` 评价指标 | 自定义名称含「评价指标」「指标」「度量」「metric」 |
| `subject` 研究对象 | 自定义名称含「研究对象」「受试对象」「受试者」「被试」「实验对象」「样本」「subject」「population」 |

- 固定维度中的 `question` / `method` / `innovation` / `limitations` 不视为条件；只有 `dataset` 是固定条件。
- 条件识别只看项目已定义的维度和名称，不看单元格文字；未识别的维度不能悄悄当作条件。
- 条件维度自身也要出现在对比中（若被请求），并带同样的值、证据与结论。

每个条件的结论：

| 情况 | 状态 |
| --- | --- |
| 所有选中文献都有非空记录，且规范化文本（去首尾空白、折叠空白、casefold）相同 | `comparable` |
| 所有选中文献都有非空记录，但规范化文本不完全相同 | `not_comparable` |
| 至少一篇文献没有记录 | `needs_manual_review` |
| 所有文献都没有记录 | `needs_manual_review` |

文本相同只表示「人工填写的记录一致」，不表示语义经模型或人工核对。

每个被展示维度的结论：

- 该维度本身是条件维度 → 使用该条件的结论。
- 非条件维度若自身有任一单元格 `missing`，但条件结论本会为「可比」→ 降为 `needs_manual_review`，原因写明本维度有未提取项；条件不同导致的 `not_comparable` 仍优先，条件缺失导致的 `needs_manual_review` 保留条件原因。
- 其他维度 → 汇总所有识别到的条件：
  - 任一条件 `not_comparable` → 本维度 `not_comparable`，原因列出不同的条件名称；
  - 否则任一条 `needs_manual_review` → 本维度 `needs_manual_review`；
  - 全部条件 `comparable` → 本维度 `comparable`。
- 固定 `dataset` 始终被识别为条件，所以项目通常至少有一个条件；若所有文献都没有记录数据集，结论是 `needs_manual_review`，而不是视为可比。代码另保留「没有任何条件」的防御分支，正常项目不会走到。
- `differences` 列出导致结论的单元格（值 + 证据），便于读者核对；不生成差值、百分比或排名。
- 顶层固定 `ranking = "none"`，并在界面明示「不做排序、打分或聚合」。

### 2.5 空状态

- 项目没有文献：不进入对比接口（前端显示「这个项目还没有文献」）。
- 选中文献在请求维度上全部没有内容：`state = "no_cells"`，界面显示「所选文献的矩阵还没有内容，请先在文献矩阵中填写」。
- 一部分维度有内容：`state = "partial"`，界面提示「部分维度未提取」；每个缺失单元格仍显示「未提取」。
- 每个请求维度在每篇选中文献上都有非空内容：`state = "complete"`。
- 条件缺失不会阻断对比：仍返回值和「需人工确认」，只是不给出可比结论。

### 2.6 页面行为

项目页文献矩阵下方新增「多篇论文对比」区域：

- 加载项目文献（最多 200 篇）；每篇一个复选框，标题为空时显示「未命名文献」。
- 选择 2–5 篇；少于 2 篇时「生成对比」按钮禁用并提示「请选择 2 至 5 篇不同文献」；超过 5 篇时多余复选框禁用。
- 点击后显示「正在对比…」；失败显示中文错误与「重试」。
- 结果按维度分组，每行一个维度：维度名、每篇文献的值（或「未提取」）、证据链接、右侧可比性徽标与原因。
- 任一维度 `not_comparable` 时顶部显示醒目警告「条件不同，以下维度不可直接比较」，并列出条件差异；不显示任何排名。
- 条件区域显示每个识别到的条件在各文献的记录与证据。
- 只读用户（viewer / 归档项目）同样可以使用；本面板没有写操作。

## 3. 数据与接口

**无迁移、无新表、无新列、无写入。** 只读 `papers`、`paper_versions`、`literature_matrix_cells`、`matrix_dimensions`、`paper_blocks`。

`GET /api/v1/projects/{project_id}/literature-comparison?paper_ids=…&paper_ids=…&dimensions=method&dimensions=dataset`

- `paper_ids`：2–5 个 UUID，重复查询参数。
- `dimensions`：可选，重复查询参数；缺省为全部维度。

响应：

```json
{
  "project_id": "…",
  "generated_at": "2026-12-03T00:00:00+00:00",
  "state": "partial",
  "state_label": "部分维度未提取",
  "paper_count": 2,
  "papers": [
    {"paper_id": "…", "title": "Alpha study", "year": 2020, "version_id": "…"}
  ],
  "dimensions": [
    {
      "key": "method",
      "label": "方法",
      "kind": "fixed",
      "is_condition": false,
      "condition_kind": null,
      "missing_count": 0,
      "cells": [
        {
          "paper_id": "…",
          "text": "Logistic regression",
          "missing": false,
          "source": {
            "block_id": "…", "version_id": "…", "parse_job_id": "…",
            "page_no": 2, "content_hash": "sha256:…", "status": "current"
          }
        }
      ],
      "comparability": {
        "status": "not_comparable",
        "status_label": "不可比",
        "reason": "记录的条件不同（数据集），本维度不可直接比较。",
        "condition_keys": ["dataset"],
        "differences": [
          {"paper_id": "…", "text": "ImageNet", "missing": false, "source": null}
        ]
      }
    }
  ],
  "conditions": [
    {
      "kind": "dataset", "label": "数据集",
      "dimension_key": "dataset", "dimension_label": "数据集",
      "status": "not_comparable", "status_label": "不可比",
      "reason": "数据集记录不一致，不能把这些结果当作同一条件。",
      "cells": []
    }
  ],
  "ranking": "none",
  "notice": "仅依据已保存的矩阵单元格组装，不调用模型，不排序、不打分、不做数值聚合。"
}
```

- `generated_at` 为 UTC 时刻。
- `cells` 按顶层 `papers` 顺序排列。
- `state` ∈ `no_cells` / `partial` / `complete`；`state_label` 为对应中文。
- `comparability.status` ∈ `comparable` / `not_comparable` / `needs_manual_review`；`status_label` 为「可比」/「不可比」/「需人工确认」。
- `conditions` 包含项目内识别到的全部条件维度，即使调用方只请求了其他维度；这样其他维度的结论可解释。
- `dimensions` 默认包含五个固定维度与全部自定义维度；即使全部为空也返回显式未提取。
- 不返回分数、排名、平均值或任何推断字段。

## 4. 验收标准

| ID | Given / When / Then |
| --- | --- |
| C1 | 两篇已保存矩阵单元格的论文，`GET` 返回各自的值和 `current` 证据（块、页码、版本、解析），值原样、无摘要 |
| C2 | 请求的维度在某篇文献没有单元格或文本为空 → 该单元格 `missing = true`、`text = null`；维度仍出现，`state = "partial"` |
| C3 | 条件维度（如 `dataset`）文本不同 → 该维度 `not_comparable`，其他维度也为 `not_comparable`；`conditions` 与 `differences` 列出不同值和证据；不出现排名、分数或「更好」 |
| C4 | 条件文本仅大小写/空白不同 → `comparable`；条件在任一文献缺失 → `needs_manual_review`；项目无可识别条件 → 非条件维度 `needs_manual_review` |
| C5 | 少于 2 篇、超过 5 篇 → 422 `invalid_comparison_papers`；重复 ID → 422 `duplicate_comparison_papers`；未知/跨项目 ID → 404 `not_found` |
| C6 | 未知维度、重复维度、其他项目的自定义维度 → 422；合法自定义维度可对比；缺省维度返回固定 + 自定义的规范顺序 |
| C7 | 非成员 404；viewer 200；归档项目 200 且只读；响应 `Cache-Control: private, no-store` |
| C8 | 交换 `paper_ids` 请求顺序，文献、维度、单元格与结论顺序不变；重复请求除 `generated_at` 外结构相同 |
| C9 | `generated_at` 为 UTC；矩阵全空时 `state = "no_cells"`、所有单元格显式未提取；不引用未保存的论文内容 |
| C10 | 对比不写数据库、不调用模型或网络；仅使用本项目矩阵单元格与原文块状态 |
| E1 | 浏览器：两篇文献的矩阵有方法/数据集内容且数据集不同 → 生成对比后看到并排值、原文证据链接和「不可比」警告 |
| E2 | 浏览器：未填写的维度显示「未提取」，并出现「部分维度未提取」提示 |
| E3 | 浏览器：少于 2 篇时按钮禁用并提示；直接请求 1 篇或未知 ID 时显示中文错误；viewer 可用 |

## 5. 技术决策与风险

- **决策：只读计算，不持久化。** 对比是矩阵的派生视图；保存会引入陈旧结果和版本问题。每次按需查询，复现矩阵的权限与证据状态。
- **决策：条件只按维度名称识别。** 矩阵没有结构化条件字段，而本切片禁止迁移。按固定键与中文/英文名称白名单识别，规则公开、可测试；不分析单元格文字，避免把「数据集：ImageNet」之外的普通句子误当条件。
- **决策：文本相等用 `strip + 折叠空白 + casefold`。** 只判定「记录是否一致」，不判定语义等价；不一致就标不可比，把判断交给读者。
- **决策：维度顺序规范化。** 固定维度按 `021` 的顺序，自定义维度按 `position, id`；调用方顺序不改变输出，便于缓存与测试。
- **决策：非条件维度的结论汇总全部条件。** 例如方法对比在数据集、指标不一致时不可比，即使方法维度自身有值。
- **风险：** 名称识别是启发式，可能漏掉命名不规范的维度；遗漏时表现为「需人工确认」，不会误报「可比」。自定义维度可被重命名，条件含义随名称变化；对比每次按当前名称计算，不保存判断。
- **风险：** 文本完全一致不代表底层条件真的相同（例如缩写、单位不同）；界面明示这是「已记录记录一致」，不是语义核验。
- **隐私：** 响应只包含项目内矩阵文本与证据元数据，`private, no-store`；不调用模型、不访问外网。

## 6. 实施计划与完成定义

1. 新增 `researchos/api/literature_comparison.py`：只读查询、校验、条件识别与确定性组装。
2. 在 `main.py` 注册路由；前端 `api.ts` 增加错误码中文文案。
3. 新增 `web/src/components/LiteratureComparison.tsx`，在项目页矩阵下方最小接入。
4. 后端用例 `backend/tests/test_literature_comparison.py` 覆盖 C1–C10；Playwright `web/e2e/literature-comparison.spec.ts` 覆盖 E1–E3。
5. 更新 `specs/README.md`、`specs/REQUIREMENTS.md` 的 READ-18 行与本规格第 7 节。

**完成定义**：第 4 节全部有用例并通过，本地静态检查通过，远端 PostgreSQL pytest 与 Chromium 通过后，READ-18 才可标「完成」。当前只完成实现与用例编写，标「进行中」。

## 7. 验收证据

远端验收待补。按协调约定，本工作副本不启动 PostgreSQL、不运行 pytest、不运行 Playwright。协调者在远端执行：

- `cd backend && python -m pytest tests/test_literature_comparison.py tests/test_literature_matrix.py tests/test_literature_matrix_custom.py`
- `cd web && npx playwright test e2e/literature-comparison.spec.ts e2e/matrix.spec.ts`

本地静态验证（2026-12-03，工作副本 `local/read-compare`，未启动数据库、未运行 pytest/Playwright）：

- `python -m compileall -q backend`：退出码 0，无输出。
- `cd web && npx tsc --noEmit`：退出码 0，无输出。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`，退出码 0。
- `python scripts/spec_graph.py --check`：退出码 1；输出 `graph: specs missing from graph: 047` 与 `unfinished features without follow-up: HOME-07`。前者是既有问题：`specs/047-*.md` 有四个文件、编号都截断为 `047`，任务图未覆盖全部；本次未改 `DEVELOPMENT-DAG.md`、`task-graph.toml` 或 `spec_graph.py`，新规格使用非编号 slug，不进入该检查。

已写入、未执行的用例见第 4 节与 `backend/tests/test_literature_comparison.py`、`web/e2e/literature-comparison.spec.ts`。后端用例覆盖 C1–C10，浏览器用例覆盖 E1–E3。
