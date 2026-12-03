# 文献矩阵趋势与技术演进时间线（MATRIX-03）

- 状态：进行中（远端 PostgreSQL 与 Chromium 验收待补）
- 需求映射：`MATRIX-03` 趋势与技术演进时间线。
- 依赖：[021](./021-p1-literature-matrix.md) 的固定维度单元格、来源快照与权限；[002](./002-p0-literature-search.md) 的 `year`/`venue` 元数据；决策 D-036（不引入图表运行时）。
- 本切片只读取项目文献与矩阵中人工填写的内容，不调用模型、不推断趋势、不生成新事实。

## 1. 问题、目标、范围

**问题**：矩阵能横向对比论文，但看不出「方法/数据集在哪些年份出现、这个项目读的文献集中在哪些年份」。开发文档要求按发表时间与方法标签生成可核对的趋势，并说明样本范围。

**目标**：在文献矩阵面板内提供「趋势时间线」，用真实项目数据和人工填写的矩阵单元格确定性地生成年份桶、各年论文数、方法/数据集首次出现年份；所有标签可回链到论文或原文证据，并明确空样本、未知年份和截断。

**范围内**

- `GET /api/v1/projects/{project_id}/literature-matrix/timeline`（viewer 可读）。
- 年份桶：已知年份升序，未知年份单独一桶放最后；每桶有论文数。
- 每篇论文的方法（第一非空行）、数据集（第一非空行）、创新（整段折叠为一行）标签，仅在该单元格存在且非空时出现。
- 时间线按发表年份统计的论文数、方法/数据集首次出现年份（规范化后首次出现的最早已知年份）。
- 前端在矩阵面板内用原生 CSS 画年份轴、按年展开论文与标签；选择年份高亮并滚动到对应桶。
- 空状态、未知年份、样本截断的显式提示。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 用 LLM 或规则推断趋势、合并同义方法 | 会产生无法核对的说法；只统计人工填写的原文 |
| 自动补全缺失的年份、venue 或矩阵单元格 | 不伪造元数据；缺失就显示未知 |
| 跨项目、全工作区或外部检索样本的趋势 | 只统计当前项目；Radar/检索趋势另计 |
| 引入 ECharts 等图表库 | D-036；年份轴用 CSS 即可 |
| 修改矩阵单元格或新增迁移 | 复用 `literature_matrix_cells` 与 `papers`，本轮只读 |
| 按作者、venue、自定义维度聚合 | 待后续切片，避免扩大本次契约 |

## 2. 用户场景与行为

### 2.1 权限与状态

| 操作 | viewer | member / admin / owner | 非成员 |
| --- | --- | --- | --- |
| 查看趋势时间线 | ✓ | ✓ | 404 |
| 查看归档项目 | ✓（只读） | ✓（只读） | 404 |
| 修改任何内容 | 无写入口 | 无写入口（本轮不做写入） | — |

未登录 401；项目不存在、非成员或其他项目的 ID 统一 404，不泄露存在性。响应 `Cache-Control: private, no-store`。

### 2.2 页面

- 位置：项目页「文献矩阵」面板内、分页按钮下方，标题「趋势时间线」，容器 `data-testid="matrix-trend"`。
- 年份轴：每个已知年份一个按钮，显示年份和论文数，柱高按该年论文数相对最大年份线性缩放；未知年份按钮显示「未知年份」和数量。
- 选择年份：按钮 `aria-pressed` 为真，对应桶高亮并通过 `scrollIntoView` 滚动到视野；再次点击或「显示全部年份」取消选择。
- 每个年份一个可展开的 `<details>`（`data-testid="trend-bucket"`，`data-year`），列出该年论文：标题链接到论文页；venue 与年份作为副标题；方法/数据集以标签显示，创新以标签显示。标签带原文指针时显示「第 N 页」链接；来源已过期则显示「来源 PDF 已换版/已重新解析/来源已不可用」且不链接。
- 方法/数据集首次出现：在年份轴下方显示前 6 项及「还有 N 项」；没有时隐藏。
- 空状态：
  - 项目没有文献：`empty_reason = "no_papers"`，显示「矩阵里还没有文献」。
  - 有文献但都没有年份：`empty_reason = "no_years"`，显示「矩阵里还没有带年份的文献」，仍保留未知年份桶。
- 截断：`truncated = true` 时显示「项目共有 N 篇文献，时间线只统计最早的 300 篇（上限 300 篇）」。

## 3. 数据与接口

### 3.1 数据来源

只读 `papers`（`id/title/year/venue/created_at`）、`literature_matrix_cells`（`method/dataset/innovation` 的 `text/version/source`）、`paper_versions` 和 `paper_blocks`（仅用于来源状态）。不新增表、列或迁移；链条止于 `0042`。

### 3.2 聚合规则（确定性）

| 规则 | 定义 |
| --- | --- |
| 样本范围 | 当前项目的全部 `papers`，按 `(created_at, id)` 升序取前 300 篇；超过时 `total_papers` 为全量、`included_papers = 300`、`truncated = true`。计数和聚合只覆盖被纳入的论文。 |
| 年份桶 | `year` 原值分组；非空年份升序排列，全部已知年份之后追加一个 `year = null` 的未知桶。桶内论文保持 `(created_at, id)` 升序。 |
| 论文标签维度 | 固定顺序 `method`、`dataset`、`innovation`；单元格不存在或 `strip()` 后为空则跳过。 |
| 方法/数据集文本 | 取单元格 `strip()` 后的第一个非空行，再 `strip()`。 |
| 创新文本 | 把整段按空白折叠成单行（`" ".join(text.split())`）。 |
| 展示截断 | 每个标签展示最多 200 个字符；被截断时 `truncated = true`，前端加「…」。 |
| 规范化键 | 用于去重与首次出现，取展示截断之前的完整文本，`casefold()` 后再 `strip()`（方法与数据集只作用于第一非空行）。大小写和首尾空白不产生新条目。 |
| 首次出现年份 | 规范化键在所有**已知年份**论文中出现的最早 `year`；同年多篇取 `(created_at, id)` 最早者展示原文形态。未知年份论文计入桶和标签，但不参与首次出现年份。输出按 `(year, text.casefold(), text)` 排序。 |
| 来源指针 | 单元格有 `source` 时返回 `block_id/version_id/page_no/status`；状态沿用矩阵接口：块缺失或哈希不匹配 `missing`，版本不同 `superseded_version`，解析不同 `superseded_parse`，否则 `current`。 |

### 3.3 API 契约

`GET /api/v1/projects/{project_id}/literature-matrix/timeline`

```json
{
  "buckets": [
    {
      "year": 2020,
      "count": 1,
      "papers": [
        {
          "paper_id": "uuid",
          "title": "Alpha study",
          "year": 2020,
          "venue": "Nature",
          "labels": [
            {
              "dimension": "method",
              "text": "Logistic regression",
              "truncated": false,
              "cell_version": 1,
              "source": {
                "block_id": "uuid",
                "version_id": "uuid",
                "page_no": 2,
                "status": "current"
              }
            }
          ]
        }
      ]
    },
    { "year": null, "count": 1, "papers": [] }
  ],
  "first_appearances": {
    "method": [{ "text": "Logistic regression", "year": 2020 }],
    "dataset": [{ "text": "ImageNet", "year": 2020 }]
  },
  "total_papers": 2,
  "included_papers": 2,
  "limit": 300,
  "truncated": false,
  "empty_reason": null
}
```

`empty_reason` 取 `"no_papers" | "no_years" | null`。`source` 可为 `null`（未附证据）。

### 3.4 前端类型

`web/src/lib/types.ts` 新增 `TrendSource`、`TrendLabel`、`TrendPaper`、`TrendBucket`、`TrendTimeline`；新组件 `web/src/components/MatrixTrend.tsx` 由 `LiteratureMatrix` 在矩阵面板内渲染。不新增依赖。

## 4. 验收标准

后端使用真实 PostgreSQL，前端用 Playwright 对生产构建。

- S1 Given 同一项目有已知年份和未知年份的论文，When viewer 请求时间线，Then 200、`no-store`，已知年份升序且未知桶在最后，各桶计数正确。
- S2 Given 方法单元格为 `"  Logistic Regression  \n第二行"`，When 生成标签，Then 只取第一非空行且去首尾空白；数据集同样处理；创新折叠为一行。
- S3 Given 两篇不同年份论文的方法为 `"logistic regression"` 与 `"Logistic Regression"`，When 聚合，Then 首次出现只有一项且年份取较早者；未知年份论文的同名文本不参与。
- S4 Given 单元格附有当前原文块，When 请求时间线，Then 返回 `block_id/version_id/page_no/status=current`；换版/重解析/删除时状态与矩阵接口一致。
- S5 Given 项目没有文献，Then `empty_reason="no_papers"` 且桶为空；Given 有文献但均无年份，Then `empty_reason="no_years"` 且只有未知桶。
- S6 Given viewer、归档项目、非成员，Then 分别 200、200、404；不出现写入口。
- S7 Given 项目有 302 篇论文，Then `total_papers=302`、`included_papers=300`、`truncated=true`，桶计数合计 300，顺序稳定。
- S8 Given 标签超过 200 字符，Then 文本截为 200 且 `truncated=true`。
- S9 Given 浏览器中两篇带年份和矩阵单元格的论文，When 打开趋势时间线，Then 年份轴显示两个年份及数量；选择年份展开并高亮该桶；论文行显示方法与数据集标签；首次出现行显示较早年份。
- S10 既有矩阵用例、权限和来源状态回归不受影响。

## 5. 技术决策与风险

- **只读派生**：不写 `research_events`，不缓存聚合结果；每次请求按当前数据计算，避免与矩阵编辑产生第二份真相。
- **样本上限 300**：与矩阵分页解耦，单次响应有界；截断时明确告知，低报而不是高报。
- **首次出现不是「首次使用」**：它只表示本项目已收录文献中该规范化文本的最早发表年份，不能外推为领域首创。前端文案「首次出现」并在规格固定该口径。
- **大小写折叠**：`casefold()` 只用于去重；展示保留最早年份论文的原文形态，可能不是用户预期的规范拼写。
- **来源过期**：仍返回指针但前端不链接，状态由矩阵的既有校验口径决定，避免把过期块当作当前原文。
- **风险**：项目文献很多时只统计最早 300 篇，最新趋势可能不在样本内；通过截断提示缓解，后续若需要窗口查询再单独设计分页。

## 6. 实施计划

1. 本规格与需求映射更新。
2. 后端只读接口、响应模型、聚合规则与权限。
3. 前端类型、`MatrixTrend` 组件、矩阵面板接入与 CSS。
4. 后端隔离用例与 Playwright 用例。
5. 本地静态检查与证据记录；远端验收由协调者执行。

完成定义：S1–S10 有可复现代码和测试；不新增迁移、依赖、LLM 调用或伪造数据。

## 7. 验收证据

本地（Windows 工作副本，2026-12-03）已执行：

- `cd web; npm run typecheck`：通过（`tsc --noEmit`，退出 0）。
- `python -m compileall -q backend`：通过（退出 0）。
- `python scripts/check_requirements.py`：通过，`requirements: 152 ids, 152 rows, 0 problems`。
- `python scripts/spec_graph.py --check`：未通过，报 `graph: unfinished features without follow-up: HOME-07`；该问题来自既有任务图，本切片未修改 `specs/task-graph.toml`、`specs/DEVELOPMENT-DAG.md` 或 `scripts/spec_graph.py`。
- 后端 mypy/ruff 未能在本工作副本运行（无项目虚拟环境）；未把系统解释器的旧版本告警当作本切片结果。

未执行：PostgreSQL pytest、Playwright（按分工由协调者在远端运行）；因此 S1–S10 的远端验收仍待补，MATRIX-03 保持「进行中」。
