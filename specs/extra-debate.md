# EXTRA-07 研究辩论（Research Debate）

- 状态：进行中（本地静态检查通过，远端验收待补）
- 需求映射：`EXTRA-07`。在项目页围绕用户问题发起一次结构化的多角色研究辩论，只读复用项目已有的已解析文献原文、笔记与研究假设（claims）。
- 无新增表、无迁移、无后台任务。一次请求对应一次模型调用，结果不写入数据库。
- 明确不是同行评审，也不产生“论文分数”或“真理性评分”。

## 1. 问题、目标与范围

**问题**：用户往往只有一个模糊的研究判断（“这个方法在我们的数据上还成立吗？”）。现有问答只给一个带出处的答案，缺少把支持方与质疑方的理由摊开、再由综合方说明证据边界的流程。用户也担心模型编造文献、页码或引文。

**目标**

- 围绕一个用户问题生成固定角色顺序的中文辩论：提议者（proposer）→ 质疑者（challenger）→ 综合者（synthesizer）。
- 输入证据只来自当前项目的真实数据：当前 PDF 解析块、项目/文献笔记、未丢弃的研究假设。服务端把证据编号后发给模型。
- 每条角色发言必须引用证据；服务端逐条核对“编号存在 + 引文是来源文本的逐字子串（空白归一化）”。无法核对的引文丢弃并计数；没有任何可核对证据的发言整段丢弃并计数。
- 不确定度只用 `low / medium / high` 三档定性表达，并附带“仍待确认的问题”；不返回数值置信度、概率、排序或论文分数。
- 中文界面明确标注“AI 模拟辩论，非真实同行评审”，证据可跳回原文/笔记/假设所在区域。
- 模型失败、坏输出和空证据都给出稳定的中文错误；兼容本地 fake model，不依赖真实 API。

**范围内**

- `POST /api/v1/projects/{project_id}/debate`
- 证据池：最多 12 条研究假设、20 条笔记、按问题词面相关性挑出的已解析文本块；总字符数不超过 `MODEL_CONTEXT_CHARS`。
- 可选 `paper_ids` 缩小文献范围；不传时使用项目内全部已解析文献。笔记与假设始终参与。
- viewer、member、admin、owner 均可生成；归档项目也可生成（只读、不写项目数据）；非成员与不存在项目均 404。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 真实同行评审、审稿人身份或审稿结论 | 这是 AI 模拟，界面固定免责声明；真实评审另立流程 |
| 数值置信度、概率、接受率、论文评分 | 避免把模型自评当成事实；只给定性不确定度与待确认问题 |
| 多轮交互式 Agent、持久化辩论记录 | 本切片一次请求一次回复；保存/回看需要新表与迁移 |
| 数据集、代码、实验报告作为证据 | 现有表尚未形成统一文本证据源；后续单独设计 |
| 语义蕴含校验 | 服务端只负责引用真实存在且逐字可核对，不判断引用是否真的支持论点 |
| 自动选择“胜方” | 综合方只说明证据支持什么、缺什么，不打分、不投票 |

## 2. 角色与回合协议

固定 3 个回合，顺序不可变：

| 序号 | role | 中文标签 | 职责 |
| --- | --- | --- | --- |
| 1 | `proposer` | 提议者 | 基于证据给出对问题最强的、可检验的立场，说明理由与预期 |
| 2 | `challenger` | 质疑者 | 攻击提议的假设、证据缺口、反例与替代解释，不得编造证据 |
| 3 | `synthesizer` | 综合者 | 权衡双方，说明当前证据能支持到什么程度、哪些仍不确定、下一步该核实什么；不宣布“胜方” |

- 每个回合至少 1 条通过校验的证据；否则该回合整段丢弃，计入 `dropped_turns`。
- 回合计 `open_questions`（0–6 条）表达仍待确认的问题；综合者也用该字段列出无法由现有证据解决的问题。
- 模型必须一次返回恰好 3 个回合且顺序正确；缺失、重复、乱序或多余回合按 `model_bad_output` 拒绝整份结果。
- 单个回合正文 1–4000 字符；每条发言最多 6 条证据；问题 1–500 字符。

## 3. 数据与接口

### 3.1 证据池

按以下顺序编号（`source` 从 1 开始）：

1. **研究假设（claim）**：`research_hypotheses` 中 `status != 'dropped'`、所属 `research_questions.project_id` 匹配的行，按创建时间最多 12 条。发送文本为 `statement` + `\n可证伪条件：` + `falsification`。
2. **笔记（note）**：`notes.project_id` 匹配，最近更新最多 20 条；发送完整 `body`。
3. **文献原文（paper）**：`papers.project_id` 匹配且当前版本有成功解析的任务；从当前解析的 `paper_blocks` 中按问题词面相关性排序，在剩余字符预算内最多选 60 块，再按阅读顺序编号。

规则：

- `paper_ids` 非空时，任一 id 不属于本项目 → 404 `not_found`，不调用模型、不记录调用。
- 没有可解析文献但存在笔记/假设时仍可辩论；三者都没有 → 422 `no_debate_evidence`，不调用模型。
- 笔记与假设的字符数本身超过 `MODEL_CONTEXT_CHARS` → 422 `context_too_large`，`details` 带 `characters` 与 `limit`。
- 所有证据在提示词中写作 `<source n="..." kind="paper|note|claim" label="...">文本</source>`；模型文本一律 XML 转义。

### 3.2 请求

```json
POST /api/v1/projects/{project_id}/debate
{
  "question": "这个结论在我们的数据上还成立吗？",
  "paper_ids": ["<uuid>"]
}
```

- `question`：必填，去首尾空白后 1–500 字符，禁止 NUL。
- `paper_ids`：可选，最多 50 个且不得重复；默认空表示全部已解析文献。
- 额外字段 → 422。

### 3.3 模型输出协议

```json
{
  "turns": [
    {
      "role": "proposer",
      "text": "……",
      "evidence": [{"source": 1, "quote": "逐字引文"}],
      "uncertainty": "medium",
      "open_questions": ["还需要什么数据？"]
    },
    {"role": "challenger", "...": "..."},
    {"role": "synthesizer", "...": "..."}
  ]
}
```

- `role` 只能是 `proposer / challenger / synthesizer`，且顺序固定。
- `uncertainty` 只能是 `low / medium / high`，表示模型自评的不确定度。
- `evidence.source` 必须是已发送的来源编号；`quote` 去空白后必须是该来源文本归一化后的子串。
- 不得输出分数、概率、接受率、页码、论文编号等未提供的标识。

### 3.4 响应

```json
{
  "project_id": "<uuid>",
  "question": "……",
  "turns": [
    {
      "role": "proposer",
      "role_label": "提议者",
      "text": "……",
      "uncertainty": "medium",
      "uncertainty_label": "中",
      "open_questions": ["……"],
      "evidence": [
        {
          "source": 1,
          "kind": "claim",
          "label": "研究假设",
          "quote": "逐字引文",
          "paper_id": null,
          "paper_title": null,
          "version_id": null,
          "block_id": null,
          "page_no": null,
          "object_id": "<uuid>"
        }
      ],
      "dropped_evidence": 0
    }
  ],
  "sources": [
    {"source": 1, "kind": "claim", "label": "研究假设", "characters": 42,
     "paper_id": null, "paper_title": null, "version_id": null,
     "block_id": null, "page_no": null, "object_id": "<uuid>"}
  ],
  "dropped_turns": 0,
  "dropped_evidence": 0,
  "warnings": [],
  "disclaimer": "AI 模拟辩论，非真实同行评审……",
  "generated_at": "2026-12-03T08:00:00+00:00",
  "model": "claude-sonnet-5-5",
  "usage": {"input_tokens": 120, "output_tokens": 300}
}
```

- 响应头：`Cache-Control: private, no-store`、`X-Debate-Generated-At`（UTC ISO 8601）、`X-Debate-Sources`（发送来源数）。
- 不返回证据全文，只返回经校验的 `quote` 与跳转所需 id，避免重复放大响应。
- 证据跳转：paper → `/projects/{project}/papers/{paper}?block=...&version=...`；note → `#notes`；claim → `#project-questions`。
- 警告（中文）：被丢弃的无效引文数、被整段丢弃的回合数、没有任何已解析文献时提示“证据仅来自笔记与假设”。

### 3.5 模型调用与账本

- 复用 `model.call` 与 JSON schema；`kind="summary"`（现有 `model_calls` CHECK 没有辩论值，本切片不新增迁移）。
- 模型未配置 → 503 `model_not_configured`；上游失败/超时/拒绝/坏输出沿用现有 `model_*` 错误码并记录 `model_calls`。
- `model_calls` 只记录模型、状态、token 与错误类别，不存问题、回答或证据文本。

## 4. 验收标准

> 以下 pytest id 位于 `backend/tests/test_extra_debate.py`，使用真实 PostgreSQL 与 `tests/fake_model.py`。前端用 Playwright 对本地 fake model。

**D1 权限与范围**（`test_d1_permissions_and_scope`）：Given 项目有已解析文献，When owner/viewer 调用，Then 200；When 非成员或不存在项目，Then 404；When `paper_ids` 含其他项目文献，Then 404 且无模型调用；When 项目归档，Then 仍可生成。

**D2 回合结构**（`test_d2_roles_and_order`）：Given 模型返回 proposer→challenger→synthesizer，Then 响应按序返回 3 个角色及中文标签；When 角色缺失、重复、乱序或超过 3 个，Then 502 `model_bad_output`。

**D3 证据强制校验与丢弃计数**（`test_d3_evidence_validated_and_dropped_counted`）：Given 一条发言含有效引文、未知来源编号、无法逐字匹配的引文，Then 只保留有效证据，`dropped_evidence` 与警告准确；When 某回合所有证据均无效，Then 整段丢弃并计入 `dropped_turns`；响应中不出现未核对的引文。

**D4 空证据**（`test_d4_empty_context_without_model_call`）：Given 项目没有文献、笔记或假设，Then 422 `no_debate_evidence` 且 `model_api.calls` 与 `model_calls` 均为空；Given 只有未解析文献，Then 同样 422。

**D5 模型失败与坏输出**（`test_d5_model_failures_and_bad_output`）：Given 上游 500、非 JSON、`max_tokens` 截断、未配置密钥，Then 分别 502/502/502/503，账本记录失败类别，错误响应不泄露密钥；坏 JSON 不产生部分结果。

**D6 UTC 与缓存头**（`test_d6_utc_and_cache_headers`）：Given 成功响应，Then `Cache-Control: private, no-store`、`X-Debate-Generated-At` 可解析为带 UTC 偏移的时间、`X-Debate-Sources` 等于 `sources` 数量，`generated_at` 为 UTC。

**D7 有界输入与上下文**（`test_d7_bounded_input_and_context`）：Given 空问题、超长问题、重复或超过 50 个 `paper_ids`、额外字段，Then 422 且不调用模型；Given `MODEL_CONTEXT_CHARS` 小于笔记/假设文本，Then 422 `context_too_large`；Given 模型返回 4 个回合，Then 502。

**D8 证据池包含论文、笔记与假设**（`test_d8_evidence_pool_includes_papers_notes_claims`）：Given 项目同时有已解析文献、项目笔记与假设，When 生成，Then 发送提示词包含三类 `<source>`，响应 `sources.kind` 覆盖 `paper/note/claim`，笔记与假设的逐字引文可通过校验；系统提示要求中文、固定角色、无分数。

**D9 无文献时笔记/假设仍可辩论**（`test_d9_notes_and_claims_without_papers`）：Given 项目只有笔记与假设，Then 200，证据来源仅为 note/claim；Given 只有未解析文献和一条笔记，Then 仍 200 且警告说明没有已解析文献。

**D10 账本与只读**（`test_d10_ledger_and_read_only`）：Given 成功生成，Then `model_calls.kind="summary"`、状态 succeeded、token 已记录；项目、笔记与假设行未被修改；响应不含数值分数或概率字段。

**E1 前端成功路径**（`web/e2e/extra-debate.spec.ts`）：注册、创建项目、添加项目笔记；输入问题并提交，显示免责声明、3 个角色标签、证据链接、定性不确定度；无效引文计数可见。

**E2 空证据状态**（同文件）：没有证据的项目提交后显示中文空状态，不出现模型结果。

**E3 错误与重试**（同文件）：fake model 不可用时显示中文错误和重试；切回 `debate` 模式后重试成功。

## 5. 技术决策、风险与限制

- **一次调用生成整场辩论**：不引入多 Agent 编排、队列或新表；代价是角色之间的“互动”由模型在一次生成中完成，服务端只校验结构与引用。后续若需真正多轮交互，应另立规格。
- **服务端逐字校验**：沿用 mock review / limitations 的空白归一化子串校验。它保证引文真实存在，但不保证语义支持；这是本功能最重要的已知限制，界面用“模型自评”和“仍待确认”降低误读。
- **不返回证据全文**：响应只给 quote 与跳转 id，避免一次辩论把整个证据池再放大一遍；原文仍在阅读器和笔记面板。
- **无持久化**：刷新页面即丢失结果，符合“一次只读分析”的定位；不做历史记录、分享或导出。
- **字符预算**：按问题词面相关性挑选文本块，不做向量检索；结果可重复但可能漏掉语义相关但用词不同的段落。预算不足时优先保留笔记/假设，若它们本身超限则明确 422。
- **定性不确定度**：`low/medium/high` 是模型自评，不是统计置信度；不映射为分数，也不用于排序或“胜方”。
- **AI 模拟免责**：界面固定显示“AI 模拟辩论，非真实同行评审”，响应也带 `disclaimer`；不得把角色发言当成真实审稿意见。
- **无迁移**：`model_calls.kind` 复用 `summary`；若未来需要独立账本类别，必须另写迁移并更新本规格。
- **风险**：相关性挑选可能只覆盖每篇论文的开头块；用户可用 `paper_ids` 缩小范围，后续可增加显式块选择。
- **风险**：模型可能给出“正确引用但错误推论”的内容；服务端不做语义判断，综合方的“仍待确认”只是模型自述，不能替代人工核查。

## 6. 实施计划与完成定义

1. 新增 `backend/researchos/api/debate.py`：证据收集、提示词、schema、逐字校验、丢弃计数、UTC/缓存头。
2. 在 `backend/researchos/main.py` 注册路由；不新增迁移。
3. 新增 `backend/tests/test_extra_debate.py`，覆盖 D1–D10；在 `scripts/e2e.py` 增加 `debate` / `debate_bad` fake 模式。
4. 前端：追加 `Debate` 类型到 `web/src/lib/types.ts`，新增中文 `DebatePanel.tsx`，挂到项目页；在 `web/src/lib/api.ts` 增加 `no_debate_evidence` 中文消息。
5. 新增 `web/e2e/extra-debate.spec.ts`，覆盖 E1–E3。
6. 静态检查：`python -m compileall backend`、`pyflakes` 变更 Python 文件、`python scripts/check_requirements.py`、`cd web && npx tsc --noEmit`、`git diff --check`。

**完成定义**：D1–D10 与 E1–E3 全部有证据；本分支只完成本地静态检查，远端 PostgreSQL/Chromium 验收通过前状态保持“进行中”。

## 7. 验收证据

本分支（基线 `c4174c0`）只执行静态检查，未运行 pytest、Playwright、应用或数据库迁移。

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| Python 语法 | `python -m compileall -q backend` | 通过 |
| Python 静态检查 | `python -m pyflakes backend/researchos/api/debate.py backend/researchos/main.py backend/tests/test_extra_debate.py scripts/e2e.py` | 通过，无输出 |
| 需求映射 | `python scripts/check_requirements.py` | `152 ids, 152 rows, 0 problems` |
| TypeScript | `cd web && npx tsc --noEmit` | 通过，退出码 0 |
| 空白检查 | `git diff --check` | 通过 |

待补：远端 PostgreSQL + fake model 的 D1–D10 运行结果，以及 Chromium E1–E3 结果。
