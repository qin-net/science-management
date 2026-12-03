# WRITE-09 / WRITE-13：论文质量报告与修改建议

- 状态：进行中
- 需求映射：`WRITE-09`（结构、逻辑、创新论证、全文一致性）、`WRITE-13`（论文质量报告与修改建议）。
- 依赖：[024](./024-p1-writing-workspace.md)（不可变稿件版本、大纲/草稿、章节、引用绑定与权限）、[manuscript-format-check](./manuscript-format-check.md)（确定性写作检查的边界）、[047](./047-p2-mock-review-committee.md)（模型网关、调用记账、锚点校验与错误契约）。
- 决策：确定性规则逐版本计算；可选一次模型调用只审查逻辑与创新论证；AI 意见必须引用当前版本原文，无法核对即丢弃并计数；报告不落库，复查状态只保存在浏览器。

## 1. 问题、目标、范围 / 非目标

**问题**：作者在投稿前需要一份可定位、可复查、可解释的质量报告，而不是一个笼统的分数。结构缺失、重复论断、引用/编号不一致、标题或术语写法不统一，都能用确定性规则查；逻辑与创新论证的薄弱点需要模型辅助，但模型很容易编造原文，若把无法核对的引文当作证据展示，作者会被误导。

**目标**：对当前保存的稿件版本生成结构化质量报告，把确定性规则和可选的模型辅助意见合并为固定顺序的问题列表。每条问题都有稳定 ID、类别、严重程度、精确位置、理由、原文证据和一个具体修改建议；覆盖清单明确哪些规则已检查、哪些无法检查；稿件为空时显式说明不可检查；报告与版本绑定，版本变化后旧报告失效。

**范围**

- `POST /projects/{project_id}/manuscripts/{manuscript_id}/quality-report`，请求可指定确切 `version` 与 `include_model`。
- 七条确定性规则：章节结构、标题层级、重复论断、引用与参考文献、数字交叉引用、标题一致性、术语一致性。
- 可选一次模型调用，只允许 `logic` / `innovation` 两类意见；每条意见带一个精确原文引文。
- 报告按 `structure`、`logic`、`innovation`、`consistency`、`expression` 分组；严重程度固定为 `high` / `medium` / `low`。
- 写作工作区面板：AI 辅助标签、严重程度、精确位置、证据链接、修改建议、客户端复查状态。
- 新增后端 pytest 与 Playwright 用例；不执行真实付费模型或外网。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 录用概率、质量分数、评分排名 | 需求明确禁止伪精确；只给类别化严重程度和可核对问题 |
| 语义判断论断是否真的被文献支持 | 仍属 WRITE-08 / READ 系列；本切片只核对引用键与项目内原文引文 |
| 数值/实验结果与原始数据一致性 | WRITE-10 / BRAIN-13；本切片只检查图注/表注和编号引用 |
| 把报告、问题状态或复查结果写入数据库 | 本次禁止迁移与持久化；复查状态只存在 localStorage |
| 自动修改稿件、生成修订版或审稿回复 | 报告只读；修改由作者在编辑器中决定 |
| 自定义规则表达式或模型角色 | 固定规则与固定提示词，避免不可复现；扩展需另写规格 |
| 多轮模型对话或对每条问题反复调用模型 | 单次调用、有界输出；更多交互留给后续规格 |

## 2. 用户场景与行为

### 2.1 页面流程

写作工作区在存在当前稿件版本时显示“论文质量报告”面板：

1. 用户可勾选 `data-testid="quality-include-model"` 的“包含 AI 辅助的逻辑与创新论证审查”。
2. 点击 `data-testid="quality-run"` 的“生成质量报告”。
3. 面板请求 `POST /api/v1/projects/{project_id}/manuscripts/{manuscript_id}/quality-report`。
4. 报告显示：AI 辅助标签、版本号与 UTC 生成时间、严重程度桶、按类别分组的问题、覆盖清单。
5. 每条 `data-testid="quality-issue"` 显示严重程度、来源（规则/AI 模拟）、位置（章节路径、第 N 段、字符区间）、理由、`查看证据` 链接、证据引文和建议修改。
6. 每条问题有 `data-testid="quality-triage"` 的复查状态：`待处理`、`已修复`、`已忽略`。

面板只读，不修改稿件。没有当前稿件时显示“还没有可检查的稿件”；当前版本没有大纲或草稿时显示明确的不可检查状态；模型失败显示中文错误和重试。

### 2.2 权限与状态

| 角色 / 状态 | 行为 |
| --- | --- |
| 项目 viewer、member、admin、owner | 可生成确定性报告；可选模型报告 |
| 非工作区成员 | 404，不泄露稿件是否存在 |
| 稿件属于其他项目 | 404 |
| 项目已归档 | 可读、可生成；不写稿件内容 |
| 稿件存在但没有当前版本 | 200，`available=false`、`reason` 明确，问题为空，覆盖清单全部未检查 |
| 当前版本大纲与草稿都为空 | 200，`available=false`、`reason` 明确；即使 `include_model=true` 也不调用模型 |

模型生成沿用现有写作分析口径（模拟审稿、润色）允许 viewer 与归档项目使用：服务端不修改稿件，只追加一条模型调用记录。未配置模型时返回 503；启用模型但稿件超长返回 422，且两者都在调用前拒绝。

### 2.3 复查状态（triage）

- 状态只保存在浏览器 `localStorage`，键为 `researchos:quality-triage:{manuscript_id}:{version_no}`，值为问题 ID 到 `open|fixed|ignored` 的映射。
- 刷新或重新生成同一版本时读回该状态；换版本后键变化，旧报告和旧状态都不再显示。
- 界面明确写出“只保存在此浏览器，不会写入服务器；换设备、清理浏览器数据或稿件版本变化后会丢失”。
- 服务端没有任何 triage 字段、接口或持久化；不得伪装成服务器状态。

## 3. 数据与接口

### 3.1 请求

```json
{
  "version": 3,
  "include_model": false
}
```

- `version` 可选，1 到 2147483647 的整数；缺省使用稿件 `latest_version`。指定不存在的版本返回 404；缺省且当前版本行不存在时返回 200 不可检查报告。
- `include_model` 可选，严格布尔，缺省 false。false 时不产生模型调用。
- 多余字段、类型错误的版本号或非布尔 `include_model` 返回 422。

### 3.2 确定性规则

所有规则只读取该版本保存的 `title`、`outline`、`draft`、`chapters`、`citations` 和项目术语表。Markdown ATX 标题（行首 `#` 至 `######`）被解释为章节/小节；非标题行归属最近标题路径。段落序号是同一来源内非空文本行的 0 基序号。字符区间是该来源文本内的绝对偏移。

| 规则 | 类别 | 严重程度 | 行为 |
| --- | --- | --- | --- |
| `missing_sections` | structure | high / low | 无标题且无章节列表时报告无法核对结构；有至少两个标题时，按摘要/方法/结果/结论的中英文别名启发式报告缺失的常见章节（low）。 |
| `heading_levels` | structure | medium | 空标题、同来源内标题层级跳级（如 H1→H3）。无标题时规则标为 `not_checkable`。 |
| `duplicated_claims` | logic | medium | 折叠空白、忽略引用键差异后，长度至少 12 个字符的同一句子在第 2 次及以后出现时报告；证据同时给出当前和首次位置。没有长句时 `not_checkable`。 |
| `citation_reference_consistency` | consistency | high | 复用 WRITE-08 的 `[[cite:key]]` 键格式：键未绑定当前版本的项目内引用，或标记格式非法。不做 DOI/语义验证。 |
| `numeric_cross_reference` | consistency | medium | 正文引用了 `图/表/Figure/Table N` 但没有对应图注/表注；`第 N 节` / `Section N` 在没有编号标题或没有该编号标题时报告。没有图注、编号或章节引用时 `not_checkable`。 |
| `heading_inconsistency` | consistency | low | 去掉编号和标点后相同的标题出现不同写法或不同层级。 |
| `terminology_inconsistency` | expression | low | 项目术语表中的词在正文里出现大小写或空格不一致的写法。没有术语时 `not_checkable`。 |

规则按固定顺序输出；规则内先按来源（大纲、草稿）再按段落和字符偏移。每条问题有稳定 ID：由规则、来源、段落、偏移和匹配内容派生 `det-` 前缀的短哈希，同一输入重复运行得到相同 ID。

### 3.3 模型辅助（可选）

启用后只调用一次模型，输入仅包含该版本的标题、大纲和草稿（非空者），并标注版本号。提示词要求：

- 只审查 `logic`（推理不成立、前提缺失、因果无支撑）和 `innovation`（贡献与已有工作没有区分、创新点空泛或方法不支持）两类问题。
- 不审查格式、引用绑定、术语或数字交叉引用；这些已由确定性规则负责。
- 每条意见包含 `category`、`severity`、`reason`、`suggested_fix`，以及一个 `evidence`：`section_id`、`section_title`、`quote`。
- `quote` 必须是该 section 原文的逐字子串；无法逐字复制就不要输出该意见。
- 禁止输出分数、概率、录用可能性、排名或预测评审结果。

服务端逐条校验：

1. `category` 必须是 `logic` 或 `innovation`；`severity` 必须是 `high` / `medium` / `low`。
2. `reason` 与 `suggested_fix` 非空；`section_id` 必须是本版本实际发送的 `outline` 或 `draft`。
3. `section_title` 必须等于服务端标题；`quote` 非空且是该 section 原文的精确子串。
4. 同一意见 ID 重复只保留一项。

任一校验失败只丢弃该条意见并计入 `dropped_model_claims`，不影响其他意见。模型返回的 JSON 无法解析、顶层字段缺失或数组越界返回 502 `model_bad_output`，本次调用记为失败，不展示半成品。被丢弃的引文不会出现在响应的任何字段中。

模型部分只以 `model_logic` / `model_innovation` 两条规则进入覆盖清单，响应 `ai_assisted=true`，每条 `source="model"`、`ai_assisted=true`，并明确为 AI 模拟/辅助。

### 3.4 合并、排序与上限

- 类别顺序固定为 `structure`、`logic`、`innovation`、`consistency`、`expression`。
- 类别内先按 `high`、`medium`、`low`，再按来源、段落、字符偏移、规则和稳定 ID 排序。
- 最多返回 200 条；`total_issues` 是截断前总数，`truncated` 表示是否截断。`severity_counts` 与 `category_counts` 按截断前全部问题统计。
- 覆盖清单始终包含全部 9 条规则（7 条确定性 + 2 条模型），`issues` 是该规则截断前数量；`status` 为 `ran` 或 `not_checkable`，并给出原因。
- 报告不含分数、概率、录用可能性或任何未列出的评估字段。

### 3.5 响应

```json
{
  "manuscript_id": "uuid",
  "question_id": "uuid",
  "version_no": 3,
  "available": true,
  "reason": null,
  "generated_at": "2026-12-03T12:00:00+00:00",
  "ai_assisted": true,
  "model": "claude-sonnet-5-5",
  "usage": {"input_tokens": 100, "output_tokens": 200},
  "issues": [{
    "id": "ai-abc123def456",
    "source": "model",
    "category": "logic",
    "rule": "model_logic",
    "severity": "high",
    "location": {
      "section": "draft",
      "path": ["草稿", "方法"],
      "paragraph_index": 2,
      "offset_start": 120,
      "offset_end": 145
    },
    "reason": "这一结论依赖未说明的前提。",
    "evidence": [{
      "section": "draft",
      "section_title": "草稿",
      "quote": "Seed claim with details.",
      "offset_start": 120,
      "offset_end": 145,
      "note": "模型意见的原文证据，已由服务端在本版本核对"
    }],
    "suggested_fix": "补上前提并重写这一句。",
    "ai_assisted": true,
    "dropped_evidence": 0
  }],
  "total_issues": 1,
  "truncated": false,
  "dropped_model_claims": 0,
  "severity_counts": {"high": 1, "medium": 0, "low": 0},
  "category_counts": {
    "structure": 0, "logic": 1, "innovation": 0, "consistency": 0, "expression": 0
  },
  "coverage": [
    {
      "rule": "missing_sections",
      "category": "structure",
      "label": "章节结构",
      "status": "ran",
      "issues": 0,
      "note": null
    }
  ]
}
```

`generated_at` 是 UTC ISO 时间。响应头为 `Cache-Control: private, no-store`。结果不缓存、不落库；同一版本再次请求会重新计算或重新调用模型。

### 3.6 纯函数边界

`backend/researchos/manuscript_quality.py` 不依赖数据库、FastAPI 或项目模型：

- `assess_manuscript(title, outline, draft, chapters, bound_keys, glossary_terms, model_claims, include_model, limit) -> QualityResult`
- `validate_model_claims(claims, sections, parsed) -> (issues, dropped)`。

输入是普通字符串、章节字典列表、引用键集合、术语字典和模型原始意见；返回不可变 dataclass。端点只负责取版本、鉴权、查询术语表、调用模型和转换响应。

## 4. 验收标准

### Given / When / Then

1. 给定含无标题、跳级标题、重复长句、未绑定引用、无图注的数字引用和标题/术语写法不一致的版本，每条规则出现在覆盖清单并给出对应问题和具体修改建议。
2. 给定机械合规且使用核心章节标题的版本，确定性规则无问题，界面显示“未发现可报告的质量问题”。
3. 给定超过 200 条问题的版本，接口返回 200 条、`truncated=true`、`total_issues` 为真实总数，严重程度和类别计数按截断前统计。
4. 相同版本重复运行得到相同问题 ID 与顺序；问题 ID 在客户端可稳定用作复查键。
5. 给定 viewer、member、admin、owner，可生成报告；非工作区成员与其他项目稿件 ID 返回 404；归档项目仍可读。
6. 指定历史版本时，报告只使用该版本内容；指定不存在的版本返回 404；缺省使用最新版本。
7. 当前版本大纲和草稿都为空时，`available=false`、`reason` 明确、问题为空、全部覆盖为未检查；`include_model=true` 也不产生模型调用。
8. 启用模型且模型返回带精确原文引文的逻辑/创新意见时，意见进入报告并标为 AI 辅助；section、标题、引文、严重程度或类别不合法的意见被丢弃并计入 `dropped_model_claims`，被丢弃引文不出现在响应中。
9. 响应和每条问题都不含分数、概率或录用可能性字段。
10. 未配置模型、上游失败、非法 JSON 按既有错误契约返回；每次模型尝试只产生一条调用记录，失败记录带 `error_class`，不记录稿件全文。
11. 页面切换版本后旧报告立即消失；重新生成后 `data-version` 指向新版本，旧 triage 状态不显示。
12. 页面把 triage 状态写入 localStorage 并在同一浏览器重新加载同一版本后读回；界面明确它不是服务器持久化。
13. `generated_at` 为 UTC；报告最多 200 条；空态、加载态、错误态和重试均有中文提示。

## 5. 技术决策与风险

- **规则与模型分工固定。** 结构、引用、编号、术语可以机械核对，因此不交给模型；模型只处理逻辑和创新论证，降低编造动机并让确定性部分可重复。
- **模型意见逐条丢弃而非整单拒绝。** 与模拟审稿一致，保留有用意见，同时绝不把无法核对的原文当证据展示；丢弃数量显式可见。
- **精确引文而非容忍空白差异。** 模型必须复制逐字子串，服务端才能在版本内计算精确字符区间；相比折叠空白后匹配，误报位置的风险更低。
- **稳定 ID 由内容位置派生。** 复查状态是纯客户端的，ID 只需在同一版本内稳定；版本变化会更换 localStorage 键，避免把旧版状态套到新版。
- **不新增迁移或持久化。** 报告完全由不可变版本内容决定；模型调用日志沿用既有 `summary` kind，因为本次约束禁止 schema 变更。
- **启发式规则显式标注。** 常见章节、图注/表注和编号标题都是启发式识别；覆盖清单写清 `not_checkable` 和原因，避免在普通文本上制造大量误报。
- **上限 200 条。** 防止长文本拖垮界面；截断标志、总数和规则计数保证信息不静默丢失。
- **风险：模型仍可能写出看似合理但未被核对的内容。** 证据校验只能保证引文存在，不能保证推理正确；提示词、AI 辅助标签和“模拟”文案共同降低误用。

## 6. 实施计划与完成定义

1. 写本规格并登记到 `specs/README.md`；更新需求映射表 WRITE-09、WRITE-13。
2. 实现 `manuscript_quality.py` 的七条确定性规则、模型意见校验、合并排序、稳定 ID、严重程度桶、覆盖清单与上限。
3. 新增 `researchos/api/quality_report.py` 并注册路由；复用模型网关、调用限额、版本读取和 `private, no-store`。
4. 新增 `components/QualityReport.tsx` 并只在 `Manuscript.tsx` 增加导入挂载；实现分组、证据链接、建议、AI 标签、空/加载/错误和 localStorage triage。
5. 增加 `backend/tests/test_manuscript_quality.py` 与 `web/e2e/quality-report.spec.ts`；在 `scripts/e2e.py` 增加本地假模型的 `quality` 模式。
6. 本地运行 `compileall`、`check_requirements`、`npx tsc --noEmit`；后端 pytest 与 Playwright 由协调者在 PostgreSQL/Chromium 环境执行。

完成定义：本地静态检查通过；规格、接口、面板和测试一致；未执行远端数据库或浏览器套件时在本节明确标注待验收，需求状态只标“进行中”。

## 7. 验收证据

2026-12-03：按规格实现确定性质量引擎、模型辅助校验、版本绑定接口、写作工作区面板、后端用例、Playwright 用例和假模型模式。

本地实际命令与结果：

- `python -m compileall -q backend`：退出 0。
- `cd web; npx tsc --noEmit`：退出 0。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`。
- 纯函数冒烟（直接调用 `assess_manuscript`，无数据库）：触发无结构、跳级、重复论断、未绑定引用、无图注数字引用与标题/术语不一致；同一输入的稳定 ID 一致；250 条问题返回 200 条、`total_issues=251`、`truncated=true`；模型精确引文保留、错误引文丢弃并计数；空版本返回 `checkable=false` 且全部规则未检查。

**远端 `pytest backend/tests/test_manuscript_quality.py` 与 Playwright `web/e2e/quality-report.spec.ts` 尚待协调者在 PostgreSQL/Chromium 环境执行；在获得通过记录前 WRITE-09、WRITE-13 只标“进行中”。**
