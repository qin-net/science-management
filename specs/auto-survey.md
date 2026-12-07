# 自动综述：基于选定文献的结构化综述生成

关联开发文档的 `LIT-13`。用户在项目文献页显式选择一组已解析文献，给出主题或问题，服务端只使用这些版本的真实解析文本生成结构化综述，并逐条核对引用与原文摘录。按需生成，不新增持久化表，不做数据库迁移。

## 1. 问题与范围

- 目标：把“读一组论文后写综述”做成可核对的纵向切片：
  1. 请求显式列出文献（可选指定版本），服务端校验项目归属、版本归属与解析状态；
  2. 服务端按请求顺序为文献编号、按页取 `paper_blocks` 构造语料，绝不接受客户端正文；
  3. 模型返回 `标题 + 引言 + N 个主题章节 + 空白与未来方向 + 参考文献`；
  4. 每个章节必须带有至少一条证据（原文摘录 + 页码），且摘录必须是该块文本的精确子串、页码必须等于该块页码；任何一条不满足就拒绝整份结果；
  5. 参考文献与章节引用只接受本次提供的文献编号；不存在的编号被丢弃并计数，正文中的无效 `[n]` 标记被移除并计数。
- 非目标：不自动导入文献、不做多轮 Agent、不做文献下载、不持久化综述版本、不导出 Word/PDF、不检索外部数据库、不做语义检索（使用所选版本的全部已解析文本）。本切片只在有解析全文时生成，不生成“仅摘要级证据”的综述，也不使用 PaperQA2 的段落检索流程。
- 不新增数据库迁移。`model_calls.kind` 的 CHECK 约束没有 `survey` 值，本切片沿用既有 `summary` 类型记录调用；综述本身不缓存、不落库。

## 2. 用户场景与权限

- 项目成员（`member` 及以上）在项目文献页选择已解析文献并生成综述。生成会调用模型并计入模型额度，因此沿用 `/ask`、`/papers/summary` 的成员权限；viewer 返回 403，非项目成员返回 404。综述不写项目数据，已归档项目与总结功能一样仍可生成；归档的只读约束针对写入。
- 非项目文献、未知文献、其他项目的版本 id 一律返回 404，不泄露存在性，也不调用模型。
- 未选择文献、所选文献都没有解析文本、或解析结果没有文本时，返回 `status: "empty"` 与原因，不调用模型、不扣额度。界面显示中文空状态。
- 生成中显示「正在生成综述…」；失败显示统一错误与「重试」；没有可核对证据时显示明确错误，不展示半成品。

## 3. 接口

`POST /api/v1/projects/{project_id}/papers/survey`

请求体（`extra="forbid"`，未知字段 422）：

```json
{
  "papers": [
    {"paper_id": "…", "version_id": "…"},
    {"paper_id": "…"}
  ],
  "topic": "这组论文如何处理…",
  "language": "zh",
  "sections": 4
}
```

- `papers`：0 至 12 项，`paper_id` 必须互不相同；`version_id` 可省略，省略时用当前版本。显式版本必须属于该文献和该项目。
- `topic`：1 至 500 字符，去除首尾空白后非空，拒绝控制字符。
- `language`：`zh` 或 `en`，默认 `zh`。
- `sections`：需要的主题章节数，1 至 6，默认 4。标题、引言、空白与未来方向、参考文献为固定结构。
- 请求没有 corpus/text 字段；客户端不能提交正文。

服务端流程：

1. 鉴权与项目可见性（成员）。
2. 一次性加载全部所选文献；数量不符即 404。逐个校验显式 `version_id`。
3. 按请求顺序筛出可用版本：无 PDF → `no_file`；有版本但 `current_parse_job_id` 为空 → `not_parsed`。全部不可用即返回空状态。
4. 以这些版本的 `current_parse_job_id` 统计块文本长度；为 0 → `no_text` 空状态。超过 `MODEL_CONTEXT_CHARS` 时按请求顺序取能完整放下的最大块前缀，响应带 `truncated=true`、`truncation_reason="context_budget"` 和 `corpus` 计数（选中/可用/使用/部分论文、可用/使用/省略块与字符、上限）；一个完整块都放不下时才 `422 context_too_large`，不调用模型。
5. 按请求顺序与 `seq` 取块，全局编号 `n=1…`，文献编号 `paper=1…`；提示词逐块带上 `paper`、`page`。
6. 调用一次模型；按下面规则校验；成功、失败均写 `model_calls`（kind=`summary`）。
7. 响应头 `Cache-Control: private, no-store`。

响应（成功）：

```json
{
  "status": "completed",
  "empty_reason": null,
  "unavailable": [],
  "topic": "…",
  "survey": {
    "title": "…",
    "introduction": {"heading": "…", "text": "… [1]", "references": ["…"], "evidence": ["…"]},
    "sections": [{"heading": "…", "text": "…", "references": ["…"], "evidence": ["…"]}],
    "future_directions": {"heading": "…", "text": "…", "references": ["…"], "evidence": ["…"]},
    "references": ["…"]
  },
  "dropped_references": 0,
  "dropped_citations": 0,
  "model": "…",
  "usage": {"input_tokens": 1, "output_tokens": 1},
  "generated_at": "2026-12-03T00:00:00Z"
}
```

- `sections[].references` 与顶层 `references` 的元素为 `{paper_id, paper_title, authors, year, doi, arxiv_id, version_id}`；顶层按所提供文献的编号升序排列。
- `evidence` 元素为 `{paper_id, paper_title, version_id, block_id, seq, page_no, quote, range, range_bbox}`；`range` 是 `quote` 在该块文本中的码点区间。
- `empty_reason`：`no_papers`、`no_parsed_papers`、`no_text`。空状态时 `survey=null`、`model=null`。
- `generated_at` 由服务端 `utcnow().astimezone(UTC)` 生成，接口只返回 UTC。

模型输出契约（`model.RawSurvey`，`extra="forbid"`）：`title`、`introduction`、`sections[]`、`future_directions`、`references[]`；每个 section 含 `heading`、`text`、`papers[]`、`evidence[]`；每条 evidence 含 `paper`、`block`、`quote`、`page`。一次调用、不重试。

校验与修复规则（服务端唯一权威）：

1. `introduction`、每个主题章节、`future_directions` 的 `heading` 与 `text` 去除空白后必须非空。
2. 章节的 `evidence` 必须非空；每条证据：
   - `block` 必须属于本次语料，且该块的文献编号等于 `paper`，否则拒绝（`unknown_block`）；
   - `page` 必须等于该块的服务端页码，否则拒绝（`page_mismatch`）；
   - `quote.strip()` 必须非空且是该块文本的精确子串，否则拒绝（`quote_not_in_block`）。
   任一证据不合法、或章节没有证据，整份结果返回 `502 survey_evidence_invalid`，`details` 带 `section` 与 `reason`，并记录失败调用。
3. 主题章节数必须等于请求的 `sections`，否则 `502 survey_evidence_invalid`（`details.reason=section_count`）；标题为空或没有主题章节同样拒绝（`empty_output`）。
4. 顶层 `references` 与各 section 的 `papers`：只接受 1 至本次可用文献数的编号；不存在的编号丢弃。顶层丢弃数计入 `dropped_references`，section 丢弃数与标记修复数计入 `dropped_citations`。
5. 正文中的 `[n]` 标记：`n` 是本次提供的文献编号时保留；否则移除该标记并计入 `dropped_citations`。
6. 若某 section 的 `papers` 全部无效但证据合法，则用该 section 证据涉及的文献修复引用；顶层不添加未被任何 section 引用的文献。

模型未配置、上游失败、超时、拒绝、JSON 或字段不合法时，返回既有 `ApiError` 契约（`model_not_configured`、`model_unavailable`、`model_busy`、`model_timeout`、`model_refused`、`model_bad_output`），界面可重试。

## 4. 验收标准

- S1 非成员返回 404、viewer 返回 403；任何越权请求都不调用模型、不写 `model_calls`。
- S2 空 `papers` 返回 200 `status=empty`、`empty_reason=no_papers`；全部未解析返回 `no_parsed_papers` 并列出 `not_parsed`/`no_file` 原因；两种情况都不调用模型。
- S3 提示词中的块文本、页码与编号全部来自数据库，顺序为请求顺序；客户端无法通过额外字段注入正文（422）。显式 `version_id` 使用该版本的解析块，而不是当前版本。
- S4 成功响应包含标题、引言、指定数量的主题章节、空白与未来方向、参考文献；每条证据的 `quote` 是块文本子串、`page_no` 为服务端页码、`range` 指向该子串。
- S5 不存在的参考文献编号被丢弃并计数；正文无效 `[n]` 标记被移除并计数；有效标记保留。
- S6 证据摘录不在原文、页码不符、章节无证据或章节数不符时返回 502 `survey_evidence_invalid`，并记录失败调用；界面显示明确错误且不显示结果。
- S7 模型未配置、上游 500、非 JSON 输出分别返回既有错误码；界面显示错误并可重试。
- S8 浏览器：选择已解析文献、填写主题、生成后渲染结构化综述；证据与参考文献链接到真实文献路由；脏造引用被丢弃；坏证据显示错误；空文献集显示空状态且模型请求数为 0。

## 5. 技术决策与风险

- 不复用 `collect_sources` 的检索分支，也不接受客户端语料。综述使用所选版本的全部块；超出预算时只发送完整块前缀，块本身绝不切片，逐字引用校验保持有效，截断状态和省略计数必须返回给客户端，不允许静默截断证据。
- 不走 PaperQA2 段落问答：本功能要一次生成结构化 JSON，并要求每条章节证据逐字可核对；段落检索会改变编号与证据来源，且 PaperQA2 适配器返回的是问答片段，不匹配综述结构。直接复用既有模型网关与 `ModelCall` 审计。
- 证据校验比问答更严：问答把无效块号丢弃，综述把无法核对的证据视为整份输出失败，因为综述的每个章节都声称有原文依据。
- 引用修复采用“丢弃 + 补全”而非让模型重写：不存在的编号丢弃；section 未列出但证据已证明的文献补回引用；未使用的提供文献不强行加入参考文献。
- 复用既有模型网关、`ModelCall` 额度与错误映射；不新增 `model_calls.kind`，因此不需要迁移。代价是调用审计里显示为 `summary`。
- 生成需要成员权限并消耗模型额度；viewer 可读的项目资料未受影响。综述不落库，所以“viewer 可读”在本切片体现为不新增仅成员可见的持久对象。
- 风险：长文可能超过上下文上限；模型可能给出语义正确但无法逐字匹配的摘录，此时按契约失败并可重试；RAG/检索式综述不在本切片。

## 6. 实施计划

1. 在 `model.py` 增加综述系统提示、JSON schema、`RawSurvey` 与 `survey()` 调用，记录 `SURVEY_PROMPT_VERSION`。
2. 在 `schemas.py` 增加请求与响应模型、在 `api/survey.py` 增加语料构造、提示词、证据校验、引用修复与路由。
3. 注册路由；前端新增 `SurveyPanel` 并挂到项目文献页。
4. 新增后端契约测试 `tests/test_survey.py` 与 Playwright `e2e/survey.spec.ts`，在 `scripts/e2e.py` 增加 `survey`/`survey_bad_evidence` 替身模式。
5. 运行静态检查；远端 pytest/Playwright 由协调方执行。

## 7. 验收证据

本地已执行（2026-12-03，未启动数据库、未运行 pytest/Playwright）：

- `python -m compileall -q backend/researchos/model.py backend/researchos/schemas.py backend/researchos/api/survey.py backend/researchos/main.py backend/tests/test_survey.py scripts/e2e.py`：通过。
- `cd web && npx tsc --noEmit`：通过（无输出，退出码 0）。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`。
- `python scripts/spec_graph.py --check`：退出码 1，仅既有提示 `graph: unfinished features without follow-up: HOME-07`；本次未改任务图与依赖图。

新增但未执行：

- 后端 `tests/test_survey.py`：权限与成员校验、空/未解析集合、请求顺序语料与引用计数、显式版本绑定、证据子串/页码/缺失拒绝、章节数不符、模型失败与未配置。
- Playwright `e2e/survey.spec.ts`：结构化渲染与真实文献链接、脏造引用丢弃、坏证据错误、模型失败重试、空集合不调用模型。

待远端验收（协调方执行）：

- `python -m pytest -q tests/test_survey.py`；
- Playwright `e2e/survey.spec.ts`；
- 真实模型下综述长度、证据逐字匹配率与超长文献的截断计数；一个块都放不下的退化情形仍验证 422。远端验收完成前 LIT-13 只标“进行中”。
