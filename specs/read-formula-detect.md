# READ-03：公式识别与解释

- 状态：进行中；本地静态检查通过，远端验收待补
- 需求映射：`READ-03`（公式识别与解释，P1）
- 依赖：[007](./007-p0-cited-qa.md)（模型网关、取块、逐字出处、额度）、[047 张量维度与公式推导](./047-p3-tensor-formula.md)（公式分析、证据构造、版本绑定）、[limitations-analysis.md](./limitations-analysis.md)（作者证据与 AI 推断分离）
- 复用说明：本切片**不复制** READ-20 的模型解释链路。解释端点直接复用 `backend/researchos/api/formula.py` 的 `LEDGER_KIND`、`_focus_sources`、`_quotes` 与 `SYSTEM_PROMPT` 的逐字证据要求；前端复用 `FormulaPanel`、`EvidenceList` 与既有公式/张量展示。新增的是此前缺失的**确定性公式识别（发现/列出/定位）**和**针对单个已识别公式的聚焦 AI 解释**。

## 1. 问题、目标、范围

**问题**：阅读器当前只在用户选中一个文本块或粘贴片段后才调用模型分析公式，用户无法先看到“这一版 PDF 里哪些地方像公式”。若让模型自己做识别，同一版本每次返回的公式集合都可能变化，也无法把公式稳定定位到原文块与字符区间。

**目标**：对指定 `PaperVersion` 的**当前解析任务**产出的文本块做纯本地、确定性的公式区域检测；把结果连同样例证据（块、页码、块内码点区间、可用字符框）返回给阅读器；用户选中一个检测结果后，再用模型网关生成中文“AI 解释”。模型解释中的每处原文证据必须在服务端针对所引块做精确子串校验，伪造/改写引文被丢弃并计数；界面始终显式标注「AI 解释」。

**范围内**

- `GET /projects/{id}/papers/{paper_id}/versions/{version_id}/formulas`：确定性识别并列出公式，不调用模型、不记账、不写库。
- `POST /projects/{id}/papers/{paper_id}/versions/{version_id}/formulas/explain`：对 `formula_id` 指定的检测结果生成聚焦解释，复用模型网关与逐字证据校验。
- 检测只读取该版本 `current_parse_job_id` 的块；版本/解析绑定、UTC、`Cache-Control: private, no-store`、`X-Formula-Version`。
- 阅读页在既有「张量与公式推导」面板内增加「识别到的公式」列表、定位按钮、解释按钮、AI 标签、证据跳转与空状态。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 完整 LaTeX/数学 OCR、手写公式识别、扫描件公式识别 | 本切片只用文本层启发式；扫描件需要 OCR，见第 6 节风险 |
| 多行公式、跨块公式、跨行断开的公式合并 | pdfium 常按行切块；跨块合并会引入无法核对的区间，后续另行设计 |
| 符号计算、量纲校验、公式等价性判定 | READ-19/后续求解器；本切片只识别与解释 |
| 持久化检测结果、新表/迁移/新列 | 禁止改数据库结构；结果由当前解析块按需确定性重算，块本身即持久证据 |
| 执行公式或渲染未知 LaTeX | 前端按纯文本显示，防止注入与不可控渲染 |
| 让模型参与“识别” | 识别必须可复现；模型只参与对单个已识别公式的解释 |

## 2. 检测规则与误报限制

检测器 `backend/researchos/formula_detect.py` 是纯函数，输入块文本，输出按起始位置排序的有限区域。相同文本在任何进程、任何时间得到相同结果。

### 2.1 识别信号

1. **LaTeX 定界符**（高置信）：`$$…$$`、`$…$`、`\(…\)`、`\[…\]`、`\begin{equation|align|gather|multline|eqnarray}…\end{…}`，单个区域最长 400 字符。
2. **关系符扩展**：从 `=`, `≈`, `≃`, `≤`, `≥`, `≠`, `∝`, `:=`, `→`, `←`, `↔`, `\approx`, `\leq`, `\geq` 向左右扩展到数学字符边界；允许拉丁字母、数字、希腊字母、`_ ^ { } ( ) [ ] + - * / < > | = , . ' \ %` 与空格/制表符；遇到换行、中文标点、冒号、分号等即停止。
3. **信号计分**：关系符 2 分；LaTeX 命令 2 分；下标/上标、希腊字母、数学运算符、函数名、数字各 1 分；多个关系符 +1。得分 ≥ 3 接受；仅有关系符时，要求左右操作数都存在、区域 ≤ 80 字符且词数 ≤ 6（例如 `y = x`）。置信度：高（≥ 5 或 LaTeX）、中（≥ 3）、低（短关系式）。

### 2.2 误报限制

- 只接受拉丁/希腊数学字符；中文正文不会因 `isalnum()` 被吞进公式。
- 去除区域边缘的普通英文单词（保留紧邻关系符的一个操作数），避免把整句英文当成公式。
- 含 `://`、`@`、`doi:` 或明显 URL/邮箱/DOI 的区域直接拒绝。
- 单个区域 3–400 字符；操作数缺失、区域过短或过长拒绝。
- 每块最多 5 个区域，每版最多 60 个；超出时按位置取前 N 个并置 `truncated=true`。
- 重叠区域去重：优先较长/高分区域；同一块按 `(start, end)` 稳定排序。
- 扫描件、图片内公式、无文本层内容不会出现在结果中，响应为空而不是猜测。

### 2.3 位置证据

每个检测结果复用 007 的 `EvidenceOut`：

| 字段 | 含义 |
| --- | --- |
| `formula_id` | 稳定键，形如 `<block_id>:<start>:<end>` |
| `kind` | `latex` / `display` / `inline` |
| `confidence` | `high` / `medium` / `low` |
| `signals` | 命中的信号名，便于解释为何被识别 |
| `evidence.block_id` | 所在文本块 |
| `evidence.page_no` / `evidence.seq` | 页码与块顺序 |
| `evidence.range` | `[start, end)` 块内 **Unicode 码点**区间 |
| `evidence.text` | 该区间原文，逐字返回 |
| `evidence.range_bbox` | 有字符框时返回该区间包围盒，否则 `null` |

## 3. 接口

### 3.1 识别

`GET /projects/{project_id}/papers/{paper_id}/versions/{version_id}/formulas`

- 权限：项目 viewer 及以上。非成员 404，别的项目/文献/版本 404。
- 该版本当前解析为空或未解析：422 `no_readable_papers`，不调用模型。
- 200 响应：

```json
{
  "version_id": "…",
  "parse_job_id": "…",
  "generated_at": "2026-12-03T00:00:00Z",
  "formulas": [{
    "formula_id": "…:12:13",
    "kind": "inline",
    "confidence": "high",
    "signals": ["relation", "sub_sup"],
    "evidence": {
      "block_id": "…", "paper_id": "…", "paper_title": "…",
      "version_id": "…", "seq": 4, "page_no": 1,
      "text": "y = W_q x + b", "range": [12, 13], "range_bbox": null
    }
  }],
  "count": 1,
  "truncated": false
}
```

- 没有公式不是错误：`formulas=[]`, `count=0`。
- 响应头：`Cache-Control: private, no-store`、`X-Formula-Version: <version_id>`。

### 3.2 解释

`POST /projects/{project_id}/papers/{paper_id}/versions/{version_id}/formulas/explain`

请求体 `extra=forbid`：

```json
{ "formula_id": "…:12:13", "language": "zh" }
```

- `formula_id` 必须是本次请求版本当前解析的检测结果；格式错误、找不到、属于旧解析/别的版本均 422 `invalid_selection`，不调用模型。
- `language` 为 `zh` 或 `en`，默认 `zh`；仅影响提问和解释文字，原文引文保持原样。
- 权限：member 及以上（会花费工作区模型额度）；viewer 403、非成员 404。
- 未解析 422 `no_readable_papers`；目标块超过上下文预算 422 `context_too_large`；未配置密钥 503；上游失败沿用 007 的 502/503/504/429。
- 复用 `formula.py` 的相邻窗口：目标块 + 前后最多各 3 个块，总字符数受 `MODEL_CONTEXT_CHARS` 限制；只发送当前解析。
- 模型调用期间该版本被重新解析：409 `version_changed`，不返回按旧解析生成的结果。
- 200 响应：

```json
{
  "version_id": "…",
  "parse_job_id": "…",
  "generated_at": "2026-12-03T00:00:00Z",
  "formula": { "formula_id": "…", "kind": "inline", "confidence": "high",
               "signals": ["relation"], "evidence": { "…": "…" } },
  "segments": [{
    "text": "该式先用 W_q 做线性变换，再加偏置 b。",
    "evidence": [{ "block_id": "…", "paper_id": "…", "paper_title": "…",
                   "version_id": "…", "seq": 4, "page_no": 1,
                   "text": "y = W_q x + b", "range": [12, 13], "range_bbox": null }]
  }],
  "not_found": false,
  "ai_label": "AI 解释",
  "dropped_items": 0,
  "dropped_quotes": 0,
  "dropped_citations": 0,
  "model": "claude-sonnet-5-5",
  "usage": { "input_tokens": 10, "output_tokens": 5 }
}
```

**模型输出契约**：

```json
{ "segments": [{ "text": "string", "evidence": [{ "block_number": 1, "quote": "exact substring" }] }] }
```

- `segments` 必填、允许为空。
- 每条解释是一句 AI 生成文字，因此整段固定标注「AI 解释」；它不是作者原话。
- 每条解释**必须**至少有一处能在所引块中逐字找到的证据，否则整条舍弃并计入 `dropped_items`。
- 引文为空/仅空白/不是所引块精确子串：丢弃该处并计入 `dropped_quotes`。
- 块编号不是本次发送编号：丢弃并计入 `dropped_citations`。
- 同一块同一区间去重；每条最多 5 处证据；最多 20 条解释。
- 没有任何解释存活时 200 且 `not_found=true`，界面显示中文空状态并可重试。
- 结构化输出缺字段、多字段、类型错误或非 JSON：502 `model_bad_output`。
- 台账复用既有 `motivation` kind（不改 schema），成功/失败各落一行，不记录问题、解释或原文。

## 4. 验收标准

后端（F1–F10，均在 `backend/tests/test_read_formula_detect.py`，真实 PostgreSQL + 假模型）：

| ID | Given / When / Then |
| --- | --- |
| F1 | `test_f1_viewers_read_detection_members_explain_and_strangers_get_404`：viewer 可 GET 识别结果；member 可 POST 解释；非成员和别的项目/文献/版本 404；解释权限不足时不调用模型、不记账 |
| F2 | `test_f2_detection_is_deterministic_and_uses_this_versions_current_parse`：同一版本连续 GET 结果完全一致；公式文本、块号、页码、码点偏移与块原文一致；换版后只返回新版本当前解析 |
| F3 | `test_f3_detection_ignores_prose_urls_and_reports_empty_state`：普通正文、URL/邮箱/DOI 不产生公式；无公式版本返回 200、`formulas=[]`、`count=0` |
| F4 | `test_f4_detection_caps_regions_and_marks_truncation`：单块最多 5 个、整版最多 60 个；超限 `truncated=true`；结果按位置稳定排序 |
| F5 | `test_f5_explanation_uses_verbatim_quotes_from_the_database`：合法引文回填块、页码、版本、标题与区间；解释带 `ai_label="AI 解释"` 和 UTC `generated_at` |
| F6 | `test_f6_explanation_drops_unsupported_items_and_citations`：伪造引文/改写引文/无效块号/空解释被丢弃并分别计数；存活解释保留 |
| F7 | `test_f7_invalid_or_stale_formula_ids_never_call_the_model`：格式错误、别的版本、旧解析、不存在的 `formula_id` 422；非法语言/多余字段 422；均不调用模型、不记账 |
| F8 | `test_f8_unparsed_oversized_and_missing_key_fail_before_the_model`：未解析 422、超预算 422、未配置密钥 503；都不调用模型、不记账 |
| F9 | `test_f9_explanation_is_version_bound_and_uses_private_headers`：响应 `version_id`/`parse_job_id` 正确；成功后 `Cache-Control: private, no-store` 与 `X-Formula-Version`；调用期间重新解析返回 409 |
| F10 | `test_f10_empty_model_reply_is_not_found_and_malformed_is_bad_output`：`segments=[]` 返回 200/`not_found=true`；缺字段/多字段/非 JSON 返回 502 `model_bad_output`；台账成功/失败各一行且不含文本 |

浏览器（E1–E4，`web/e2e/read-formula-detect.spec.ts`）：

| ID | Given / When / Then |
| --- | --- |
| E1 | 含公式样张打开后「识别到的公式」列出公式与页码；点击条目生成解释，显示「AI 解释」、逐字证据和「第 N 页」，点击定位跳到对应页/块 |
| E2 | 无公式论文显示「未识别到公式」空状态，解释按钮不存在或禁用 |
| E3 | 切换 PDF 版本后旧识别列表与解释都不显示，新版本重新识别 |
| E4 | 模型失败显示中文错误与「重试」；viewer 看不到该面板 |

## 5. 前端行为

- 复用 `FormulaPanel`，在「张量与公式推导」顶部增加「识别到的公式」区；不改动既有 READ-20 分析流程。
- 加载中「正在识别公式…」；失败显示中文错误并可重试；空列表「未识别到公式」。
- 每条公式显示原文、第 N 页、置信度/类型的中文说明；「在阅读器中定位」调用 `onLocate` 跳转并选中块。
- 「解释这个公式」调用解释端点；生成中「解释中…」。
- 解释区标题带固定 `AI 解释` 标签（`data-testid="formula-ai-label"`），每条解释下用既有 `EvidenceList` 显示逐字证据与定位链接。
- 返回的 `version_id`/`formula_id` 与当前面板不一致时丢弃结果并中文提示。
- 展示 `dropped_items`/`dropped_quotes`/`dropped_citations` 的中文计数提示。
- 所有新增错误码优先复用 `invalid_selection`、`no_readable_papers`、`context_too_large`、`model_*`、`version_changed` 的既有中文文案。

## 6. 风险与限制

- **扫描件/OCR**：无文本层或公式被渲染成图片时检测为空；本切片不猜测、不调用 OCR。扫描件需要单独的 OCR 解析器。
- **多行/跨块公式**：pdfium 按行成块，跨行或跨块等式只能识别到局部；跨块合并留待后续规格。
- **不是 LaTeX OCR**：`y = W_q x + b` 这类文本公式可识别；复杂排版、上下标布局、矩阵/分式在纯文本中可能丢失结构。模型解释可能读错，故所有证据都回到原文核对。
- **启发式误报**：短英文句子里的 `=` 可能被标为公式；通过信号计分、操作数检查、词数上限、每块/整版上限降低误报，界面显示 `confidence` 供用户判断。
- **模型语义误标**：服务端只能保证引文逐字存在，不能保证它支持该解释；解释固定标「AI 解释」，逐字原文直接展示给用户核对。
- **隐私与计费**：解释会发送目标块附近当前版本解析文本并计费；识别本身不发送、不计费。响应 `private, no-store`。
- **无迁移/无缓存**：识别按需重算，避免旧解析结果冒充当版本；解析指纹变化时旧 `formula_id` 自然失效并返回 422。

## 7. 实施计划与完成定义

1. 新增纯检测模块 `backend/researchos/formula_detect.py`。
2. 新增 `backend/researchos/api/formula_detect.py`，复用 `formula.py` 的相邻窗口、证据校验、台账与失败契约；在 `main.py` 注册。
3. 在 `schemas.py` 末尾追加识别/解释请求与响应模型；前端类型追加到 `types.ts` 末尾，中文错误补到 `api.ts`。
4. 扩展 `FormulaPanel` 增加识别列表与解释区；阅读页传入 `onLocate`。
5. 新增 `backend/tests/test_read_formula_detect.py` 与 `web/e2e/read-formula-detect.spec.ts`；假模型模式只写在 `scripts/e2e.py`。
6. 更新 `specs/README.md` 与 `specs/REQUIREMENTS.md`。
7. 只做静态检查：`compileall`、`pyflakes`、`check_requirements.py`、`npx tsc --noEmit`、`git diff --check`；不在本机运行 pytest/Playwright/数据库。

**完成定义**：F1–F10 与 E1–E4 均有对应用例；本地静态检查通过；远端 PostgreSQL pytest 与 Chromium 验收通过后 READ-03 才可标「完成」。当前远端验收未跑，状态为「进行中」。

## 8. 验收证据

### 8.1 静态检查

见任务交付报告；本机未连接数据库、未启动浏览器、未调用模型或外部网络。

### 8.2 未验证与限制

- 后端与浏览器用例尚未在本机执行，远端 PostgreSQL/Chromium 待补。
- 公式检测质量未用真实论文大规模评估；误报/漏报率待测。
- 跨行、扫描件、矩阵/分式等复杂排版未覆盖。
