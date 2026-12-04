# 文献矩阵相关工作初稿（MATRIX-04）

- 状态：进行中（本地实现与静态检查完成，远端验收待补，见第 7 节）
- 需求映射：`MATRIX-04`（Related Work 初稿）
- 依赖：[021-p1-literature-matrix.md](./021-p1-literature-matrix.md)（固定维度、单元格文本与原文快照）、[matrix-custom-dimensions.md](./matrix-custom-dimensions.md)（自定义维度）、[006-p0-citation-export.md](./006-p0-citation-export.md)（项目内引用键）、[024-p1-writing-workspace.md](./024-p1-writing-workspace.md)（稿件版本与引用绑定）、[021 第 5 节](021-p1-literature-matrix.md)（原文定位与失效状态）
- 迁移：无。`model_calls.kind` 没有新值，模型调用沿用既有 `summary` 审计类型。

## 1. 问题、目标、范围

**问题**：矩阵已经保存了每篇文献在每个维度上的陈述和原文快照，但用户仍要手工把这些单元格改写成 Related Work。手工复制容易漏掉引用，也无法说明每句话来自哪一个单元格或哪一页原文。

**目标**：在文献矩阵面板中显式选择 2–8 篇项目文献和 1–8 个矩阵维度，服务端只用这些单元格生成结构化 Related Work 初稿：

1. 初稿包含标题、若干章节和段落；
2. 每个段落至少绑定一个所选单元格，并带回该单元格的原文快照与页码；
3. 正文中的引用标记使用项目内真实引用键；引用键不可用为稿件标记时，按本文档定义的规则从 DOI / arXiv ID 派生；
4. 参考文献只列出被引用的所选文献，不生成任何未选择的条目；
5. 模型是可选增强：未配置、上游失败或输出不合法时，返回标明的确定性模板初稿，而不是让整个功能不可用；
6. 生成只读、不落库；用户通过既有稿件接口显式复制或追加，追加需要写权限。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 新增数据库表、缓存或初稿版本 | 本切片只返回响应；历史由用户追加后的稿件版本保存 |
| 自动补全矩阵单元格或自动推断维度值 | 单元格内容仍由人工维护（`021`） |
| 模型语义正确性校验 | 服务端只校验单元格 ID、引用键和长度；论断是否真的得到原文支持仍需人工核对 |
| 直接写入稿件或替代写作工作区 | 追加复用既有 `PUT .../manuscript`，保留版本、引用绑定和冲突检查 |
| 用模型生成引用键或题录 | 引用键来自项目数据或 DOI / arXiv ID 的确定性派生 |

## 2. 用户场景与行为

### 2.1 角色、项目状态与范围

| 操作 | 非成员 | viewer | member/admin/owner | 归档项目 |
| --- | --- | --- | --- | --- |
| 生成初稿、读取证据 | 404 | ✓ | ✓ | ✓（只读生成） |
| 复制初稿到剪贴板 | 404 | ✓ | ✓ | ✓ |
| 追加到稿件 | 404 | 403（稿件写接口） | ✓ | 409 `project_archived` |

- 生成接口走 `require_project(..., "viewer")`；它不写项目数据，所以 viewer 与归档项目仍可生成。非成员、未知文献、其他项目文献都返回 404，不泄露存在性。
- 未知维度、其他项目的自定义维度、重复维度、非法维度键返回 422，不调用模型。
- 追加由前端调用既有稿件写接口。viewer 的写入返回 403；归档项目返回 409；追加成功后产生新的稿件版本，矩阵单元格不变。

### 2.2 选择与空状态

- 一次最多 8 篇、至少 2 篇，`paper_ids` 必须互不相同；一次 1–8 个维度，`dimensions` 必须互不相同。
- 固定维度键为 `question`、`method`、`dataset`、`innovation`、`limitations`；自定义维度键为 `custom:<dimension_id>`。
- 矩阵没有任何文献或少于两篇可生成文献时，面板显示空状态。
- 所选文献在所选维度上没有任何单元格：返回 `status=empty`、`empty_reason=no_cells`，不调用模型。
- 有单元格行但文本全为空：`empty_reason=empty_cells`。
- 有文本但所有选中文献都没有可用引用键：`empty_reason=no_citation_key`。
- 部分文献或单元格缺失、或某篇文献没有引用键时仍生成其余内容：`status=partial`，同时返回 `missing_cells` 和 `unavailable`，面板明确列出未使用原因。

### 2.3 交互状态

- 生成中显示「正在生成相关工作初稿，请稍候…」；失败显示统一错误并可重试。
- 结果标明来源：「模型合成 · 模型名」或「确定性模板组装」；回退时说明原因（未配置模型、模型不可用、模型输出不可用）。
- 每段显示引用键、绑定单元格和原文页码。来源为当前版本时链接到阅读器中的块；换版、重解析或缺失时显示失效原因，不伪装成可用链接。
- 模型丢弃了无法对应所选单元格的论断或引用键时显示计数。
- 超过输出上限时标记「已截断」。
- 「复制初稿」为显式只读操作；「追加到稿件」需要选择研究问题并二次确认。

## 3. 数据与接口

### 3.1 请求

`POST /api/v1/projects/{project_id}/literature-matrix/related-work`

```json
{
  "paper_ids": ["…", "…"],
  "dimensions": ["method", "custom:…"],
  "language": "zh"
}
```

- `paper_ids`：2–8 个不重复的项目文献 ID。
- `dimensions`：1–8 个不重复的维度键；字符串最长 48 个字符，不含 NUL。
- `language`：`zh` 或 `en`，默认 `zh`。
- 额外字段返回 422；请求体没有正文、单元格内容或引用键字段。

### 3.2 响应

```json
{
  "status": "completed | partial | empty",
  "empty_reason": "no_cells | empty_cells | no_citation_key | null",
  "missing_cells": 0,
  "unavailable": [{"paper_id": "…", "paper_title": "…", "reason": "no_cells | no_citation_key"}],
  "draft": {
    "title": "…",
    "sections": [
      {
        "heading": "…",
        "paragraphs": [
          {
            "text": "… [[cite:key]] …",
            "citation_keys": ["key"],
            "cells": [
              {
                "cell_id": "<paper_id>:<dimension>",
                "paper_id": "…",
                "paper_title": "…",
                "dimension": "method",
                "dimension_label": "方法",
                "text": "…",
                "version": 1,
                "source": {
                  "block_id": "…",
                  "version_id": "…",
                  "page_no": 2,
                  "status": "current | superseded_version | superseded_parse | missing"
                }
              }
            ]
          }
        ]
      }
    ],
    "references": [
      {
        "key": "…",
        "key_source": "citation_key | doi | arxiv_id",
        "paper_id": "…",
        "paper_title": "…",
        "authors": ["…"],
        "year": 2026,
        "doi": "…",
        "arxiv_id": null
      }
    ]
  },
  "mode": "template | model",
  "fallback_reason": "model_not_configured | model_error | invalid_output | null",
  "dropped_citations": 0,
  "dropped_claims": 0,
  "truncated": false,
  "model": null,
  "usage": null,
  "generated_at": "2026-12-03T00:00:00Z"
}
```

- `cell_id` 是稳定的 `paper_id:dimension` 字符串；同一单元格在同一请求内只出现一次。
- `source` 是保存时的快照加上当前状态，状态计算与 `021` 的矩阵接口一致。
- `references` 只包含被至少一个段落引用的所选文献，顺序与请求的 `paper_ids` 一致。
- `generated_at` 由服务端以 UTC 生成；响应头为 `Cache-Control: private, no-store`。

### 3.3 引用键规则

1. 文献已有 `citation_key` 且符合稿件标记 `^[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}$`（1–32 字符）时直接使用，`key_source=citation_key`。
2. 否则用 DOI 派生：`doi-` + 小写、把非 `[a-z0-9_-]` 替换为 `-`、合并连续 `-`、去掉首尾 `-`、截断到 32 字符；同名冲突追加 `-2`、`-3`。`key_source=doi`。
3. 没有可用 DOI 时用 arXiv ID 派生：`arxiv-` + 同样的清洗规则。`key_source=arxiv_id`。
4. 三者都没有时该文献不可引用，列入 `unavailable` 的 `no_citation_key`，绝不编造引用键。
5. 键只在本次所选文献内唯一；同一请求用相同顺序和相同数据得到相同键。

### 3.4 确定性模板

- 标题为「项目名 · 相关工作初稿」（英文项目显示 Related Work Draft）。
- 章节按请求的维度顺序；每个维度内按请求的文献顺序。
- 每个非空单元格生成一段：`《标题》在「维度」方面记录：<单元格文本> [[cite:键]]`（英文为对应表述）。单元格文本只取前 500 字符并压缩空白。
- 每段绑定该单元格，并附带其原文快照；参考文献列出所有被引用的所选文献。

### 3.5 模型合成与校验

- 只有配置了模型时才调用；提示词接收所选文献的标题、引用键，以及所选单元格的 ID、文本、页码和维度标签，不接收未选择的矩阵内容或客户端正文。
- 模型输出契约：标题、章节数组；章节含标题和段落数组；段落含 `text`、`cell_ids`、`citation_keys`。
- 服务端逐段校验：`cell_ids` 只能包含本次所选单元格；一个都不能对应时整段丢弃并计入 `dropped_claims`。
- 正文中 `[[cite:key]]` 只保留所选引用键，其余标记移除并计入 `dropped_citations`；模型声明的 `citation_keys` 同样只保留所选键，非所选键计数。
- 段落引用的单元格所属文献自动补入该段的 `citation_keys`，使每段都有可回查的文献。
- 模型标题为空、没有任何合法段落或输出 JSON/字段不合法时，整份输出不使用；返回确定性模板并标明 `fallback_reason`。
- 模型未配置、连接失败、超时、429/5xx 等上游错误时同样回退模板。模型调用成功或被拒绝仍写 `model_calls`（kind=`summary`）；回退本身不报 5xx。
- 输出上限 12000 字符、单段 2000 字符；超出时按顺序截断并标记 `truncated=true`。

## 4. 验收标准

- **S1 选择边界**：1 篇、9 篇、重复文献、0 个维度、9 个维度、重复维度返回 422；未知维度、其他项目自定义维度返回 422；未知/外部文献返回 404；都不调用模型。
- **S2 只用所选内容**：项目里有第三篇文献和单元格，但未选中时不出现在章节、段落、单元格或参考文献中；请求顺序决定模板的章节和段落顺序。
- **S3 引用与证据**：每段至少一个 `cell_id`；引用键来自所选文献的 `citation_key` 或 DOI/arXiv 派生；`references` 不含未选择文献；证据带块 ID、版本、页码和当前/失效状态。
- **S4 空与部分**：无单元格、全空单元格、无引用键分别返回明确空状态；部分文献或单元格缺失返回 `partial`、`missing_cells` 和 `unavailable`，不调用模型时仍给出模板或空状态。
- **S5 模型校验**：模型给出未选择单元格、未选择引用键、正文虚构标记时，段落或标记被丢弃并计数；不合法输出或上游错误回退模板且 `mode=template` 标明原因。
- **S6 权限与归档**：viewer 和归档项目可生成、不可写稿件；非成员 404；追加后稿件出现新版本且矩阵不变。
- **S7 静态与浏览器**：后端 `compileall`、需求映射、前端 `tsc --noEmit` 通过；Playwright 覆盖生成、反向证据链接、空选择、viewer 无追加控件、二次确认追加和矩阵不变。

## 5. 技术决策与风险

- **不持久化初稿**：矩阵保存人工事实，稿件保存带版本的用户文本；初稿只是两者之间的可复核建议。这样避免再引入一张需要权限、保留期和清理策略的表。
- **引用键不信任模型**：模型只看见键，所有正文标记和声明键都要回到所选集合验证；不符合的移除并计数。比整份拒绝更保留有用内容，同时不把虚构引用展示给读者。
- **回退模板优先于报错**：未配置模型是完全正常的部署状态；模板即使表达朴素，也保持“引用来自所选矩阵、每段可回查”的契约。模型故障时用户仍能完成初稿。
- **引用键回退到 DOI/arXiv**：稿件标记只接受 1–32 个安全字符；已有引用键可能更长或含不允许字符。确定性派生可预测且可核对，并在响应中通过 `key_source` 说明来源。
- **风险**：模型可能以看似合理的措辞组合单元格，服务端不验证论断语义；用户需点开证据核对。长单元格文本被截断到 500 字，可能漏掉限定条件。模型模式每用户计入既有额度（kind=`summary`）。
- **限制**：每页最多展示 50 篇文献用于选择；超出的项目需要先缩小矩阵。追加只把文本接到草稿末尾，不自动分章或调整标题。

## 6. 实施计划与完成定义

1. 响应/请求模型与模型输出契约（无迁移）。
2. 确定性装配、引用键派生、证据状态与空/部分状态。
3. 模型合成、逐段/逐键校验、模板回退与计数。
4. 矩阵页面板：选择文献/维度、生成、证据链接、复制、二次确认追加；viewer 不显示追加。
5. 后端 pytest、Playwright、规格、README 与需求映射。
6. 完成定义：第 4 节本地可重复的静态检查和用例都具备；远端 PostgreSQL/Chromium 验收另记第 7 节。

## 7. 验收证据

2026-12-03 本地实现：

- `python -m compileall -q backend`：通过。
- `python scripts/check_requirements.py`：152 个需求 ID、152 行、0 个问题。
- `npx tsc --noEmit`（`web/`）：通过。
- 新增 `backend/tests/test_related_work.py`：覆盖选择边界、只引用所选文献、确定性顺序、空/部分状态、引用键校验与丢弃计数、模型回退、DOI/arXiv 回退键、证据失效状态、viewer/归档权限、显式追加与矩阵不变。按任务约定未在本机执行 pytest。
- 新增 `web/e2e/related-work.spec.ts`：覆盖 seeded 矩阵生成、引用与反向证据链接、空选择、追加确认与矩阵不变、viewer 可生成但无追加控件且写稿件返回 403。按任务约定未在本机执行 Playwright。
- 远端 Ubuntu PostgreSQL 与 Chromium 验收待补。
