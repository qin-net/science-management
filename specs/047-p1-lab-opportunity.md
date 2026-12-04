# 047 研究方向与机会报告（LAB-01、LAB-02、LAB-03）

- 状态：进行中
- 需求映射：`LAB-01` 研究方向分析、代表论文与技术路线；`LAB-02` 空白、候选问题、创新性/可行性评估；`LAB-03` Research Opportunity Report。
- 依赖：[020](./020-p1-literature-analysis.md)、[021](./021-p1-literature-matrix.md)、[022](./022-p1-research-questions.md)；模型网关与证据校验沿用 [007](./007-p0-cited-qa.md)。

## 1. 问题、目标、范围

**问题**：项目已有文献库、解析文本和文献矩阵，但这些材料只被单篇总结和人工矩阵使用，成员仍要手工拼出「这个方向有哪些代表工作、技术怎么演进、哪里是空白、下一步做什么」。模型容易编造论文、年份和引文，报告若不能回溯到项目真实文献就不可用。

**目标**：按需从当前项目的文献库（真实论文 ID、当前 PDF 版本与成功解析结果）和文献矩阵生成一份 Research Opportunity Report：研究方向摘要、每个方向的代表论文与理由、可核对的技术演进路线、由语料支持的空白、带显式评分依据的候选研究问题、风险与下一步行动。所有论文引用和引文必须能在项目数据中校验；不足或不可解析时明确显示空状态，不调用模型。

**范围内**

- 只读当前项目：论文元数据、当前版本、当前解析块、固定矩阵维度与自定义矩阵维度。
- 新增只读的语料就绪接口，供 viewer 查看「有没有足够材料」。
- 新增按需生成接口；报告不持久化，每次请求重新计算，响应即报告。
- 模型只提出方向、空白、问题和文字理由；**分数由服务端按固定公式计算**，输入逐项返回给前端。
- 前端实验室面板：加载、错误、重试、语料不足、报告各区块、Rubric 明细、真实文献链接、Markdown 导出。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 保存报告历史、版本和分享链接 | 本切片按需生成；若需要缓存，复用已有分析产物或另写归档规格 |
| 自动运行后台任务 | 单次同步请求，沿用现有模型额度与超时 |
| 用模型输出替代人工新颖性判断 | 需求明确「新颖性需人工判断」；评分只作排序提示 |
| 外部检索、补全缺失文献 | 只使用项目内材料；外部检索属于 Radar / LIT 系列 |
| 迁移、新的持久化表 | 生成式读取，不需要新表；避免与其他切片竞争迁移号 |

## 2. 用户场景与行为

### 2.1 权限与状态

| 操作 | viewer | member | admin / owner | 非成员 |
| --- | --- | --- | --- | --- |
| 查看语料就绪状态 | ✓ | ✓ | ✓ | 404 |
| 生成报告 | 403 | ✓ | ✓ | 404 |
| 归档项目查看就绪状态 | ✓ | ✓ | ✓ | 404 |
| 归档项目生成报告 | 409 `project_archived` | 409 | 409 | 404 |

- 读取接口 `GET /projects/{id}/lab/corpus` 与生成接口 `POST /projects/{id}/lab/opportunity-report` 都带 `Cache-Control: private, no-store`。
- 生成是只读计算，但仍消耗模型额度，因此要求成员角色；归档项目只读，生成被拒绝。viewer 能查看就绪状态和空状态说明，不能触发模型调用。
- 未登录 401；跨项目或不可见项目 404，不泄露存在性。

### 2.2 语料就绪与空状态

- 纳入当前项目的前 40 篇论文（按创建时间、ID 固定排序），超过时 `truncated=true`；更早之外的论文不送模型，也不出现在引用中。
- 「已解析」定义为当前版本存在且 `current_parse_job_id` 非空。**至少 3 篇已解析论文**才可生成；少于 3 篇返回 `200` 且 `status="insufficient_corpus"`，不调用模型，不写模型调用记录。
- 无解析文本、无 PDF 的论文列入 `unavailable`，前端显示原因；它们仍可在已生成的报告中作为元数据引用，但不能作为引文来源。
- 语料不足、全部论文未解析、项目为空共用同一空状态结构：`code`、中文 `message`、`required_parsed_papers`、`available_parsed_papers`。报告生成接口不会返回假的方向或问题。

### 2.3 报告结构

1. **概览**：生成时间（UTC）、纳入论文数、已解析数、矩阵字段数、截断提示、模型名与用量、被丢弃的不可校验引用数。
2. **研究方向**：方向名、摘要、代表论文（真实论文 ID、标题、年份、选择理由）与技术演进路线（按真实年份升序，只有数据库有年份的论文才进入路线）。
3. **空白与开放问题**：类型 `stated_limitation` / `missing_comparison`、描述、逐条证据（真实论文 ID、标题、原文引文、页码）。
4. **候选研究问题**：按 Rubric 排名；问题、理由、关联空白、证据论文、未知项、验证路径、创新性与可行性评分及其输入。
5. **风险与下一步**：模型给出的文字项，标注为模型生成，需人工核对。
6. **Rubric 说明**：公式、输入含义与「启发式、不是客观结论」的声明。

### 2.4 加载、失败与重试

- 面板打开时加载就绪状态；加载中显示「加载中」，失败显示仓库统一的错误提示和重试按钮。
- 生成中按钮禁用并显示「正在生成…」；成功后同一面板显示报告；再次生成覆盖当前展示，不写历史。
- 模型未配置、服务不可用、超时、拒绝、输出非法分别沿用既有错误码与中文提示；失败时保留上一次成功报告，不把它伪装成新结果。
- 报告中的 Markdown 导出在浏览器本地生成文件，不回传服务器。

## 3. 数据与接口

### 3.1 读取

`GET /projects/{id}/lab/corpus`：

```json
{
  "paper_count": 6,
  "parsed_paper_count": 3,
  "matrix_cell_count": 4,
  "papers_with_matrix": 2,
  "minimum_parsed_papers": 3,
  "ready": true,
  "truncated": false,
  "unavailable": [{"paper_id": "...", "title": "...", "reason": "not_parsed"}],
  "empty": null
}
```

`reason` ∈ `no_file`、`not_parsed`。`empty` 在 `ready=false` 时给出 2.2 的结构。

### 3.2 生成

`POST /projects/{id}/lab/opportunity-report`，请求体为空对象。响应核心字段：

| 字段 | 说明 |
| --- | --- |
| `status` | `ok` 或 `insufficient_corpus` |
| `generated_at` | UTC 时间 |
| `scope` | 论文数、已解析数、矩阵字段数、纳入数、截断 |
| `directions[]` | `name`、`summary`、`representative_papers[]`、`evolution[]` |
| `gaps[]` | `description`、`kind`、`evidence[]`（含 `paper_id`、`title`、`quote`、`page_no`） |
| `candidate_questions[]` | `rank`、问题与理由、`gap_index`、证据论文、`novelty`、`feasibility`、`rank_score`、`unknowns`、`validation_path` |
| `risks[]`、`next_actions[]` | 文字项 |
| `rubric` | `version`、两个公式与说明 |
| `dropped_references` | 被丢弃的论文 ID、引文、无真实年份的演进项计数 |
| `empty` | 不足时的空状态，否则 `null` |
| `model`、`usage` | 成功调用时存在；空状态为 `null` |

### 3.3 模型输出校验

- 使用与仓库现有模型网关相同的 JSON schema 和严格 Pydantic 模型；任何缺字段、额外字段、类型错误、超长文本都视为 `model_bad_output`，不重试、不自动修补结构。
- 引用修复：只保留 `<corpus>` 中真实存在的论文 ID；不存在的 ID 计入 `dropped_references`。方向的论文和理由全部无效时丢弃该方向；空白的引文必须与同一论文的当前解析文本在归一化空白与大小写后匹配，否则丢弃该条证据；空白没有有效证据时丢弃该空白。
- 年份修复：演进项只使用数据库中的真实年份，模型给出的年份不采信；数据库无年份的演进项丢弃。
- 候选问题至少有一条有效证据论文才保留；无关联空白时创新性标为 `evidence_insufficient`，但可行性仍可按证据计算。
- 若结构合法但校验后没有任何方向或任何候选问题，返回 `502 lab_unsupported_output`，并记录调用失败。
- 模型调用沿用 `model_calls.kind="summary"` 的既有额度与检查约束，不新增迁移；报告本身仍按需计算、不持久化。

### 3.4 Rubric（版本 `lab-rubric-v1`）

**创新性**（1–5，整数；越高表示语料中围绕同一空白的工作越少）：

```
novelty_score = 5 - min(4, max(0, gap_evidence_papers - 1))
```

- 输入：`gap_evidence_papers`（关联空白去重后的有效证据论文数）、`support_papers`、`corpus_papers`。
- 无关联空白时：`score=null`、`status="evidence_insufficient"`、`reason="no_linked_gap"`。
- 说明：这是「拥挤度」启发式，不代表真实新颖性；需要领域专家判断。

**可行性**（1–5，整数）：

```
parsed_ratio     = parsed_support_papers / support_papers
matrix_ratio     = matrix_cells_filled / (support_papers * 5)
limitation_ratio = limitation_cells / support_papers
feasibility_score = 1 + round(4 * (0.5 * parsed_ratio + 0.3 * matrix_ratio + 0.2 * limitation_ratio))
```

- 输入：`support_papers`、`parsed_support_papers`、`matrix_cells_filled`、`matrix_cells_total`、`limitation_cells`。
- 没有已解析的证据论文时：`score=null`、`status="evidence_insufficient"`、`reason="no_parsed_evidence"`。
- 矩阵字段指固定五维 `question`、`method`、`dataset`、`innovation`、`limitations`；空文本不计。
- 排序：两项都有分时 `rank_score = novelty_score + feasibility_score`；否则 `rank_score=null` 并排在后面。同分按创新性、问题文本固定排序。
- 所有输入原样返回，前端显示公式和分母，不把分数写成客观结论。

### 3.5 输入上限

- 纳入论文最多 40 篇；每篇解析摘录最多 1,400 字，矩阵字段每条最多 600 字；送入模型的总字符不超过 `min(settings.model_context_chars, 40,000)`。
- 引文最多 600 字；由服务端在返回前截断到上限。
- 项目为空、不足 3 篇已解析论文时不构造提示词、不调用模型。

## 4. 验收标准

- D1 3 篇已解析论文生成成功报告；研究方向代表论文、空白证据和候选问题证据的 `paper_id` 全部属于当前项目，前端链接到真实文献页。
- D2 假模型给出一个不存在的论文 ID、一个与原文不符的引文和一条无真实年份的演进项；响应丢弃这些内容并计入 `dropped_references`，其余内容仍可用。
- D3 假模型全部引用无效：响应 502 `lab_unsupported_output`，模型调用记录为失败，前端显示中文错误。
- D4 0–2 篇论文或全部未解析：`status=insufficient_corpus`，方向/空白/问题为空，模型调用次数为 0；归档、viewer 和跨项目的权限符合 2.1。
- D5 模型服务返回非 JSON、缺字段或额外字段：502 `model_bad_output`，不写入报告。
- D6 响应可被 `json.dumps` 序列化且不含 `NaN`/`Infinity`；评分分母为 0 的情况返回 `null` 而非异常。
- D7 演进路线按数据库真实年份升序；年份被模型篡改时以数据库为准。
- D8 读取接口 viewer 可访问、缓存头为 `private, no-store`；生成接口 viewer 403、非成员 404、归档 409，均不产生模型调用。
- D9 浏览器：语料不足显示空状态；生成后显示方向、代表论文链接、候选问题 Rubric 输入；模型失败显示错误，切回正常后可重试成功；Markdown 导出含真实论文链接。
- D10 无迁移、无 schema 变化；既有文献矩阵、研究问题和分析用例不受影响。

## 5. 技术决策与风险

- **不持久化**：报告是项目当前语料的派生结果，缓存会带来失效和权限回溯问题；本切片按需返回，导出由浏览器完成。
- **服务端评分**：模型只负责提出问题和文字理由，分数与排名由可见输入计算，避免把模型自评伪装成客观结论。
- **证据优先**：论文 ID 与引文校验失败时宁可丢弃，不向用户展示无法回溯的引用；代价是报告可能截短，`dropped_references` 明示。
- **英文原文**：引文直接来自解析文本，不翻译引文；其余界面中文。方向摘要与理由为模型生成，前端标注需人工核对。
- **风险**：语料小、解析质量差会降低报告价值；Rubric 只是排序提示，不能替代专家评审；同步模型请求可能较慢，沿用现有超时并显示加载状态。

## 6. 实施顺序与完成定义

规格 → 语料读取与就绪接口 → 模型 schema/提示词 → 校验、Rubric 与报告接口 → 前端面板与导出 → 后端/浏览器用例。第 4 节全部有证据后才能标「完成」。

## 7. 验收证据

- 2026-12-03：新增 `backend/tests/test_lab_opportunity.py`，覆盖 D1–D8、D10；新增 `web/e2e/lab-opportunity.spec.ts` 覆盖 D9。按任务约束未在本地运行 pytest 或 Playwright，远端验收待补。
- 静态检查：`python -m compileall -q backend/researchos backend/tests/test_lab_opportunity.py scripts/e2e.py` 通过；`python scripts/check_requirements.py` 输出 152 ids / 152 rows / 0 problems；`npm --prefix web run typecheck` 通过。未执行迁移、未调用收费模型。
- 已实现但待远端验证：真实模型生成质量、长语料延迟和中文表述；本地仅用假模型验证请求结构、校验和错误处理。
