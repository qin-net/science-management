# 047 模拟审稿委员会（WRITE-12）

- 状态：进行中
- 需求映射：`WRITE-12`（模拟审稿委员会）。本切片只做一次针对已保存稿件版本的模拟评审，不做真实审稿、质量报告或投稿回复。
- 依赖：[024](./024-p1-writing-workspace.md)（不可变稿件版本、结构化大纲/草稿、权限）、[007](./007-p0-cited-qa.md)（模型网关、调用记账与错误契约）。
- 决策：固定五类评审角色、单次模型调用；审稿结果不落库；复用 `model_calls.kind='summary'`，因为本次不改数据库结构/迁移。

## 1. 问题、目标与范围

**问题**：写作工作区能保存版本并核对引用，但作者在投稿前需要一个可解释的“审稿委员会”视角：创新、方法、实验、表达、伦理/可复现性分别会提出什么质疑，意见是否冲突。若把冲突平均成一个分数，作者会看不到真正分歧，也容易把模型编造的内容当成稿件原文。

**目标**：对一个确切的稿件版本生成五类结构化模拟评审；每条意见带可回查的稿件锚点；总体建议只由各评审的严重程度按固定规则推导；评审之间的分歧显式呈现；不把结果写回稿件。

**范围内**

- `POST /projects/{project_id}/research-questions/{question_id}/manuscript/mock-review`。
- 请求可指定确切 `version`（缺省为当前版本）和评审角色子集；缺省五类全选。
- 每位评审返回：总结、优点、不足、具体问题、严重程度、稿件锚点、被丢弃锚点数。
- 服务端校验锚点；无效锚点丢弃并计数，不以“无出处”形式展示。
- 确定性总体建议与严重程度统计；存在不同严重程度时标记分歧。
- 仓库现有模型网关、调用限额和错误契约；新增后端 pytest 与 Playwright 用例。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 真实审稿结论、录用概率、数值打分 | 需求明确禁止伪精确；只给出类别化严重程度 |
| 多轮审稿对话、作者回复、反驳 | WRITE-14；本切片只生成一次委员会意见 |
| 把意见写回稿件、自动修改或生成修订版 | 写作工作区是人工不可变版本；本切片只读 |
| 审稿结果持久化、历史列表 | 本次不改 schema；结果只存在于当前页面会话，模型调用日志不存文本 |
| 自由输入评审角色名称 | 固定五类便于稳定提示词与确定性聚合；新增角色需另写规格 |
| 数值分数、概率、平均分 | 需求要求不虚构分数；分歧必须可见 |
| 新增 Alembic 迁移或 `model_calls` 新 kind | 本次任务约束禁止 schema 变更；见第 5 节 |

## 2. 角色与权限

| 操作 | viewer | member | admin / owner | 非成员 |
| --- | --- | --- | --- | --- |
| 生成模拟评审 | ✓ | ✓ | ✓ | 404 |
| 查看/选择稿件版本 | ✓ | ✓ | ✓ | 404 |
| 修改稿件 | 不出现编辑按钮 | ✓ | ✓ | 404 |

- 生成只读取项目内的问题、稿件与版本，并写入一行模型调用记录，不写稿件内容；因此 viewer 和归档项目都可生成。
- 非成员、跨项目的 question id 一律 404，不泄露存在性。
- 归档项目仍可生成；`project_archived` 只限制写稿件。
- 生成不会触发稿件版本号变化，也不会自动修订任何内容。

## 3. 接口与数据

### 3.1 请求

```json
{
  "version": 2,
  "reviewers": ["innovation", "method", "experiment", "writing", "ethics"]
}
```

- `version` 可选，1 到 2147483647 的整数；缺省使用稿件 `latest_version`。指定不存在的版本返回 404 `not_found`。
- `reviewers` 可选；缺省为全部五类，最多 5 个且不得重复；空列表、未知角色、重复角色返回 422 `validation_error`。
- 角色固定为：`innovation`（创新性）、`method`（方法严谨性）、`experiment`（实验充分性）、`writing`（写作表达）、`ethics`（伦理/可复现性）。

### 3.2 审阅内容与长度

可审阅 section 只看稿件版本中已保存的文本字段：

| section id | 标题 | 来源 |
| --- | --- | --- |
| `outline` | 大纲 | `ManuscriptVersion.content["outline"]`，非空时发送 |
| `draft` | 草稿 | `ManuscriptVersion.content["draft"]`，非空时发送 |

- `chapters` 只记录章节标题与确认状态，不保存逐节正文，因此不单独作为可锚定 section；章节确认信息不会送进提示词。
- 用户消息只包含该版本的标题、上述非空 section 原文以及版本号；不包含项目、任务、笔记、其他文献或其他稿件版本。
- 字符数按标题 + 所有发送 section 原文计算；超过 `MODEL_CONTEXT_CHARS` 返回 422 `context_too_large`（带 `characters` 与 `limit`）。
- 没有任何非空 section 返回 422 `empty_manuscript`。两种情况都在调用模型前拒绝，不产生模型调用。

### 3.3 模型输出与锚点校验

模型必须返回 `reviewers`，每个请求角色恰好一次，字段为 `persona`、`summary`、`strengths`、`weaknesses`、`questions`、`severity`、`anchors`。一个锚点包含 `section_id`、`section_title`、`quote`。

服务端对每个锚点执行全部校验；任一失败即丢弃该锚点并计入该评审的 `dropped_anchors`：

1. `section_id` 必须是该版本实际发送的 section（`outline` 或 `draft`）；
2. `section_title` 必须等于该 section 的服务端标题（去除首尾空白后精确匹配）；
3. `quote` 非空，且在把连续空白折叠为单个空格后，必须是该 section 原文的子串。

- 丢弃锚点不导致整个请求失败；评审仍返回其总结、优点、不足、问题和严重程度。
- 若模型返回的 JSON 无法解析、角色集合与请求不一致、同一角色重复、必填字段为空或 `severity` 越界，返回 502 `model_bad_output`，本次调用记为失败，不把半成品展示给用户。
- `quote` 只用于界面核对，不回写、不建立新引用。

### 3.4 严重程度与总体建议

`severity` 固定为 `blocking`（阻断）、`major`（重大）、`minor`（轻微）、`none`（无）。

总体建议是固定映射，不做平均、不引入分数：

| 规则（按顺序匹配） | `recommendation` |
| --- | --- |
| 任一位 `blocking` | `reject`（拒稿） |
| 否则任一位 `major` | `major_revision`（大修） |
| 否则任一位 `minor` | `minor_revision`（小修） |
| 全部 `none` | `accept`（接受） |

- 响应同时给出 `severity_counts`。
- 至少存在两种不同严重程度时 `disagreement=true`；界面明确提示分歧，不把它平均掉。
- 不输出任何数值分数或录用概率。

### 3.5 响应

```json
{
  "manuscript_id": "uuid",
  "version_no": 2,
  "sections": [{"id": "draft", "title": "草稿", "characters": 25}],
  "reviewers": [{
    "persona": "innovation",
    "persona_label": "创新性",
    "summary": "…",
    "strengths": ["…"],
    "weaknesses": ["…"],
    "questions": ["…"],
    "severity": "major",
    "anchors": [{"section_id": "draft", "section_title": "草稿", "quote": "…"}],
    "dropped_anchors": 1
  }],
  "severity_counts": {"blocking": 0, "major": 1, "minor": 3, "none": 1},
  "disagreement": true,
  "recommendation": "major_revision",
  "model": "claude-sonnet-5-5",
  "usage": {"input_tokens": 100, "output_tokens": 200}
}
```

- 结果不绑定缓存键、不持久化；同一版本再次请求会重新调用模型。
- 前端把结果与发起时的 `version_no` 绑定；切换版本会清空结果，绝不把旧版本意见显示在新版本上。
- 时间相关的服务端字段沿用仓库 UTC 口径；本响应不新增时间字段。

## 4. 错误契约

| 场景 | HTTP | code |
| --- | --- | --- |
| 未配置模型密钥 | 503 | `model_not_configured` |
| 上游不可用/拒绝/超时 | 502/503/504 | 既有 `model_unavailable`、`model_rejected`、`model_busy`、`model_timeout` |
| JSON 非法、字段不全、角色不匹配 | 502 | `model_bad_output` |
| 空稿件版本 | 422 | `empty_manuscript` |
| 超长 | 422 | `context_too_large` |
| 版本/问题/稿件不存在或跨项目 | 404 | `not_found` |
| 角色列表非法 | 422 | `validation_error` |
| 频率/日额度 | 429 | `model_rate_limited` |

所有错误沿用仓库 `{"error": {code, message, details, request_id}}` 结构。前端显示中文错误并可重试；结果和保存按钮不会在失败时出现。

## 5. 取舍

- **单次调用而非 LangGraph 多角色并行**：五类角色在同一提示词中一次返回，减少付费调用次数并使聚合确定性可测。开发文档的 LangGraph 组装留作后续；本切片先验证接地与冲突展示。
- **固定角色**：避免用户自定义标签导致提示词不可控；新增角色需改规格。
- **丢弃无效锚点**：比整单拒绝更能保留评审意见，同时绝不把无法回查的原文当证据。被丢弃数量显式返回。
- **不落库**：遵守本次“无迁移、除模型调用日志外不持久化审稿输出”的约束。代价是刷新后结果消失；界面明确说明。
- **复用 `kind='summary'`**：`model_calls` 的 CHECK 约束没有 review 值，本次不改 schema。调用记录仍只含计数、状态、错误类别与上游请求 ID，不含稿件或意见文本。

## 6. 验收清单

- [ ] R1：缺省请求返回五位评审，顺序与 `innovation, method, experiment, writing, ethics` 一致，含中文角色名、总结、优点、不足、问题、严重程度和锚点。
- [ ] R2：指定 `version=1` 时，模型请求只含第 1 版标题、大纲、草稿，不含第 2 版文本；`sections` 只列出非空字段。
- [ ] R3：锚点能指向真实 section 并回查原文；错误 section、错误标题、稿件中不存在的引文、空白引文均被丢弃并计数，不显示为证据。
- [ ] R4：空稿件版本与超长版本返回 422，且没有模型调用；请求非法返回 422。
- [ ] R5：总体建议严格按严重程度映射；有分歧时 `disagreement=true` 且界面显示；不出现数值分数。
- [ ] R6：viewer 与归档项目可生成，非成员和跨项目 404；生成不改变稿件版本或内容。
- [ ] R7：未配置模型、上游失败、非法 JSON/角色不匹配分别按错误契约返回；每次尝试只产生一条模型调用记录，失败记录有 `error_class`，不记录文本。
- [ ] R8：浏览器用本地假模型看到五张评审卡、真实 section 锚点、可见分歧与一致建议；失败和空状态有中文提示与重试；切换版本后旧结果不显示。
- [ ] R9：`compileall` 与 `npx tsc --noEmit` 通过；后端 pytest 与 Playwright 用例已添加（本次未在本工作树执行）。

## 7. 验收证据

2026-12-03：实现于 `local/writing-mock-review`。

- 后端新增 `researchos/api/mock_review.py`：固定五角色、版本绑定、原文/长度检查、单次网关调用、锚点校验与丢弃计数、确定性建议映射、`model_calls.kind='summary'` 记录。无迁移、无稿件写入、除既有模型调用日志外无持久化。
- 前端新增 `components/MockReview.tsx`，在写作工作区版本视图下挂载：中文加载/错误/空状态、角色选择、重试、五张评审卡、严重程度与分歧展示；按 `version_no` 作为 React key，切换版本清空结果。
- 新增 `tests/test_mock_review.py`（权限与版本、提示词接地、空/超长、锚点丢弃、聚合映射、子集、错误契约）与 `web/e2e/mock-review.spec.ts`（五卡与锚点、分歧与建议、失败/空状态、版本切换）。
- 本次仅做静态检查：`python -m compileall` 覆盖新增/修改的后端文件；`npx tsc --noEmit` 覆盖前端。后端 pytest 与 Playwright 按任务约束未在本工作树执行，远端验收待补。
