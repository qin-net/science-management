# EXTRA-06：Paper-to-Code（论文到代码草稿）

- 状态：进行中（本地实现与静态检查完成，远端验收待补）
- 需求映射：`EXTRA-06`（Paper-to-Code，P3）。开发文档要求：「算法/结构/设置→工程/配置/测试/README，标明原文与补全假设」，并区分「工程可运行」「指标接近论文」「完成复现」三个状态。
- 依赖：[007](./007-p0-cited-qa.md)（模型网关、取块、逐字出处核对、额度与台账）、[047-p1-reproducibility-guide.md](./047-p1-reproducibility-guide.md)（作者陈述与推断分离、逐字引文校验）、[limitations-analysis.md](./limitations-analysis.md)（当前解析版本、可选文本块、缓存与响应头模式）

## 1. 问题、目标、范围

**问题**：读者读完论文的方法部分后，仍要手工把算法、结构与设置翻译成代码。直接让模型「写一个复现」很容易把没写的超参数、依赖版本和结果指标补出来，甚至把生成代码误当成已复现论文。

**目标**：成员在当前已解析 PDF 版本（或其选中的文本块）上生成一份 **Python/PyTorch 可运行草稿**，服务端对模型声明取自原文的每条细节做**逐字子串核对**，并把「作者原文依据」与「模型补全假设」严格分开：

1. 代码只使用能逐字引用支持的算法、结构、设置；无法引用的细节只能进 `assumptions`。
2. 任何结果/指标只有在**数值本身出现在已核验引文中**时才展示；否则丢弃并计数。
3. 界面永久显示「AI 生成代码，需人工核验」，并明确代码是草稿、服务器不执行、不代表复现。
4. 支持复制与下载 `.py`；不调用外部网络，不新增表或迁移。

**范围内**

- `POST /api/v1/projects/{project_id}/papers/{paper_id}/code`
- 当前解析版本全文，或请求方指定的 1–40 个当前解析块
- 复用 007 的 `Source`、`build_prompt`、`collect_sources`、`evidence_slice`；复用 `paper_summary_cache` 与 `model_calls`
- 阅读页「论文转代码」面板：按需生成、加载/错误/空状态、AI 标签、逐字依据可跳回原文、复制/下载、补全假设与可核验结果分组

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 执行生成的代码 | 本切片不引入沙箱或 Runner；执行与真实指标复现属于后续独立立项 |
| 声称「工程可运行」「指标接近论文」或「完成复现」 | 统一只称「代码草稿」；三项状态留待执行与基准评测 |
| OpenHands / 自主编码循环 | 本轮是单次受控模型调用，不做多步 Agent |
| 自动补全依赖版本、数据下载或外部 API | 不编造；依赖只列文本暗示的包名，版本不写，须人工确认 |
| 多文件工程、测试与 README 生成 | 只输出单文件 `.py` 草稿；更大工程属于后续 |
| 语义判断「这段代码是否真的实现了该方法」 | 服务端只核对逐字子串与块归属；正确性由人工审阅 |
| 修改数据库结构 | 迁移链止于 0042；缓存复用现有 `paper_summary_cache`，模型调用种类复用现有约束值 |

## 2. 用户场景与行为

### 2.1 权限

与 013/READ-15 一致：

- 项目 member 及以上可生成；viewer 403。
- 非成员、不可见项目、其他项目的文献 ID、不存在的文献 ID 均为 404；这些情况不调用模型、不记账。
- 归档项目可以生成（读取已解析文本和模型服务不改变项目数据）。
- 所有证据只来自本项目当前 PDF 版本的成功解析。

### 2.2 请求

`POST /api/v1/projects/{project_id}/papers/{paper_id}/code`，请求体 `extra=forbid`：

| 字段 | 规则 |
| --- | --- |
| `code_language` | 目前仅允许 `python`（默认）；`javascript` 等其余值返回 422 |
| `notes_language` | `zh` 或 `en`，默认 `zh`；控制说明、注释与补全假设的语言，引文保持原文 |
| `block_ids` | 可选；当前解析版本中的文本块 ID，1–40 个，不得重复。缺省表示发送该版本全部解析块 |
| `refresh` | 可选布尔，默认 `false`；为真时绕过缓存重新生成并覆盖缓存 |

`block_ids` 中任一 ID 不属于本文献当前解析版本时返回 422 `invalid_selection`，不调用模型。选定块的文本总长仍受 `MODEL_CONTEXT_CHARS` 限制。

### 2.3 版本绑定与覆盖说明

- 取块只使用 `paper.current_version_id` 指向的版本及其 `current_parse_job_id` 对应的块；换版或重解析后旧缓存键不再命中。
- 响应记录 `paper_id`、`version_id`、`version_no`、`parse_fingerprint`（对本次发送块的版本、解析任务、块 ID、序号与内容哈希做 SHA-256）。
- `coverage` 形如 `基于 v2 解析文本，共 N 个块`；指定 `block_ids` 时 N 为实际发送的块数。

### 2.4 允许的语言

| 维度 | 允许值 | 说明 |
| --- | --- | --- |
| 代码语言 | `python` | 单文件、自包含；在合适时使用 PyTorch。本轮不接受其他代码语言 |
| 说明语言 | `zh`、`en` | `summary`、`detail`、`assumptions` 使用所选语言；`quote` 永远是论文原文字符 |

### 2.5 核验与分组规则

| 模型返回 | 服务端处理 |
| --- | --- |
| `code` 去空白后为空 | 200；`not_found=true`、`code=null`，其余列表为空；**不写缓存** |
| `grounded_details` 条目：块号有效且 `quote` 是所标注块原文的逐字子串 | 保留该条目，`evidence` 只含该匹配片段（含块 ID、页码、区间） |
| 块号无效 | 丢弃该条目，`dropped_citations` 加 1 |
| 块号有效但引文为空、超长或不是逐字子串 | 丢弃该条目，`dropped_details` 加 1 |
| `detail` 去空白后为空 | 跳过，不计数 |
| 代码非空但没有任何经过核验的 `grounded_details` | 整份拒绝：502 `code_not_grounded`，台账记 `failed`；不展示、不缓存 |
| `reported_results`：引文可核验，且 `value` 本身出现在该引文中 | 保留，`evidence` 指向匹配片段 |
| `reported_results`：引文不可核验，或 `value` 不在引文中 | 丢弃，`dropped_results` 加 1；不得把真实引文当作编造指标的点缀 |
| `assumptions` | 保留并显式标注「补全假设（不是原文）」，不参与逐字核验 |
| `dependencies` | 保留并标注「依赖声明（需人工确认）」；服务端不核验版本，界面提示审阅许可与安全 |

代码非空时至少保留一条已核验依据，保证「每条实现依据都可回到原文」。引文核对只做逐字子串与块归属，不判断语义。

### 2.6 结果边界与截断

- 代码超过 `MAX_CODE_CHARS=60000`：按最后一个换行截断，追加 `# ... 代码草稿超过长度上限，已截断；请缩小选中文本块后重试。`，`truncated=true` 并写警告。截断后的代码可能不完整，界面必须提示。
- `grounded_details` 最多 40 条、`reported_results` 最多 20 条、`assumptions` / `dependencies` 各最多 30 条；超出的截断并写警告。
- `detail`、结果名和值各截到 500 字符，假设 500 字符，依赖 160 字符。

### 2.7 缓存

- 缓存键包含：`feature=paper_code`、`prompt_version`、项目、文献、版本、解析任务、`parse_fingerprint`、所选块 ID、`code_language`、`notes_language`、渲染后的完整提示、系统提示、输出 schema、模型名、输出上限、网关地址与协议版本。任一变化即未命中。
- 复用 `paper_summary_cache`（JSONB `answer` 与模型/token/时间字段）和同一 PostgreSQL upsert；不新增表、不加迁移。该表没有 `kind` 列，区分靠键内的 `feature` 字段。
- 只缓存 `not_found=false` 且至少一条已核验依据的回复；空回复不缓存。
- 命中时按当前块重新组装证据，`cached=true`；`refresh=true` 跳过读取并覆盖写回。
- 响应头：`X-Paper-Code-Cache: hit|miss`、`X-Paper-Code-Version`、`X-Paper-Code-Generated-At`（UTC ISO 8601）、`Cache-Control: private, no-store`。

### 2.8 失败

- 无解析文本 → 422 `no_readable_papers`，不调用模型。
- 文本过长 → 422 `context_too_large`，不调用模型。
- 模型未配置 → 503 `model_not_configured`。
- 额度 → 429 `model_rate_limited`，与问答、总结、动机、翻译、复现指南共用。
- 模型失败码同 007（502/503/504 等）；结构不合法或没有可核验依据 → 502 `model_bad_output` / `code_not_grounded`。
- 每次真实调用写一行 `model_calls` 台账；失败记 `failed`。台账与日志不记录任何文献、引文、代码或提示文字。

### 2.9 界面状态

阅读页右栏，与「局限与方向」「复现指南」并列：

- 标题「论文转代码」，面板 `data-testid="paper-code-panel"`。
- 常驻免责声明 `paper-code-disclaimer`，其中 `paper-code-ai-label` **必须**显示「AI 生成代码，需人工核验」：说明生成会把解析文本发给 Anthropic 并使用额度；代码是可运行草稿，服务器不执行、不代表复现；依据带逐字引文，补全假设单列。
- 若阅读器有选区，显示 `paper-code-scope`「仅使用选中的 N 个文本块」勾选框，默认勾选；勾选时请求发送这些块 ID。
- 说明语言选择、「生成代码草稿」按钮（`paper-code-generate`，生成中显示「生成中…」）、结果后的「重新生成」按钮（`paper-code-refresh`）。
- 加载 `paper-code-loading`；错误 `paper-code-error`（中文消息来自 `web/src/lib/api.ts`）；旧版本结果 `paper-code-stale` 隐藏。
- 结果 `paper-code-result`：AI 标签 `paper-code-label`、覆盖说明 `paper-code-coverage`、元数据 `paper-code-meta`、摘要 `paper-code-summary`、文件名 `paper-code-filename`。
- 代码块 `paper-code-source` / `paper-code-block`；「复制代码」`paper-code-copy`（成功显示 `paper-code-copy-note`「已复制代码」）；「下载 .py」`paper-code-download`（文件名安全化）。
- 「原文依据（逐字核验）」`paper-code-grounding`，每条 `paper-code-detail`，引文可通过 `EvidenceList` 跳回原文块/页。
- 「依赖声明（需人工确认）」`paper-code-dependencies`；「补全假设（不是原文）」`paper-code-assumptions`，每条带「假设」标记。
- 「论文中可核验的结果」`paper-code-results`，每条 `paper-code-result-item`；为空时 `paper-code-results-empty` 显示「未找到可核验的实验结果；这份代码草稿不包含已复现的指标。」
- 截断 `paper-code-truncated`、警告 `paper-code-warnings`、舍弃计数 `paper-code-dropped`；空回复 `paper-code-not-found`。
- viewer 不渲染该面板。

## 3. 数据与接口

无迁移。复用 `paper_summary_cache` 与 `model_calls`（kind 复用 `motivation`）。

请求示例：

```json
{
  "code_language": "python",
  "notes_language": "zh",
  "block_ids": ["…"],
  "refresh": false
}
```

响应示例：

```json
{
  "paper_id": "…",
  "version_id": "…",
  "version_no": 2,
  "parse_fingerprint": "…",
  "coverage": "基于 v2 解析文本，共 12 个块",
  "code_language": "python",
  "notes_language": "zh",
  "filename": "method.py",
  "code": "# AI-generated sketch; needs human verification.\nimport torch\n…",
  "summary": "论文方法的单文件草稿。",
  "grounded_details": [
    {
      "detail": "作者使用两层编码器。",
      "evidence": [
        {
          "block_id": "…", "paper_id": "…", "paper_title": "…", "version_id": "…",
          "seq": 3, "page_no": 2, "text": "we use two encoder layers",
          "range": [0, 26], "range_bbox": [80.0, 120.0, 400.0, 140.0]
        }
      ]
    }
  ],
  "dependencies": ["torch"],
  "assumptions": ["论文未说明批量大小，草稿暂用 32。"],
  "reported_results": [
    {
      "name": "Accuracy", "value": "71%",
      "evidence": [{"block_id": "…", "text": "achieves 71% accuracy", "range": [0, 21], "…": "…"}]
    }
  ],
  "dropped_details": 1,
  "dropped_citations": 0,
  "dropped_results": 1,
  "truncated": false,
  "not_found": false,
  "warnings": ["有 1 条代码说明的引文未能在所标注的原文块中逐字找到，已舍弃。"],
  "disclaimer": "AI 生成代码，需人工核验",
  "prompt_version": 1,
  "model": "claude-…",
  "model_settings": "claude-…",
  "generated_at": "2026-12-03T00:00:00+00:00",
  "cached": false,
  "usage": {"input_tokens": 1200, "output_tokens": 900}
}
```

## 4. 验收标准

| ID | Given / When / Then | 后端用例 |
| --- | --- | --- |
| P1 | member 生成 200；viewer 403，非成员 404，别的项目的文献/不存在文献 404；都不调用模型、不记账；归档项目可以生成 | `test_p1_members_generate_viewers_and_strangers_do_not`、`test_p1_an_archived_project_can_still_generate` |
| P2 | 只发送当前解析版本或选中的块；跨解析块 422 `invalid_selection`；说明语言切换生效；新版本改变版本号与指纹 | `test_p2_only_the_current_version_or_selected_blocks_are_sent`、`test_p2_a_new_version_misses_the_cache_and_is_reported` |
| P3 | 逐字引文可核验的细节与结果保留；错误引文、无效块号、数值不在引文中的结果分别计数并丢弃；响应不泄露被丢弃内容 | `test_p3_every_detail_and_result_needs_a_verbatim_quote` |
| P4 | 空代码 200 `not_found` 且不缓存；代码非空但零核验依据 502 `code_not_grounded`，台账 `failed` | `test_p4_an_empty_reply_is_not_found_and_is_not_cached` |
| P5 | 无密钥 503 且不发送；结构不合法 502 `model_bad_output`；上游 500 → 502 `model_unavailable` | `test_p5_missing_key_bad_output_and_upstream_failure` |
| P6 | 每次调用一行台账、kind 复用 `motivation`、失败记 `failed`；台账与日志不含问题、引文、代码或文献原文 | `test_p6_ledger_records_the_kind_and_never_the_content` |
| P7 | 缓存命中/未命中、刷新覆盖、模型名隔离；`Cache-Control: private, no-store`；`X-Paper-Code-Generated-At` 为 UTC | `test_p7_cache_headers_refresh_and_model_isolation` |
| P8 | 超长代码按行截断并 `truncated=true`；细节/结果/假设/依赖列表均有上限并警告 | `test_p8_code_and_lists_are_bounded` |
| P9 | 非法代码语言、说明语言、空/重复/超量块、畸形刷新值、未知字段均 422，不调用模型 | `test_p9_invalid_requests_are_refused_before_the_model` |
| P10 | 系统提示、输出 schema、提示版本、AI 标签、允许语言与用量均按契约记录 | `test_p10_prompt_schema_and_disclaimer_are_recorded` |
| P11 | 文件名只能是安全的单层 basename 且以 `.py` 结尾 | `test_p11_filenames_cannot_escape_or_lose_the_extension` |
| P12 | `not_found` 结果永不缓存，重复请求仍走模型 | `test_p12_not_found_and_ungrounded_results_are_not_cached` |

浏览器验收（`web/e2e/extra-paper-code.spec.ts`）：

| ID | 场景 |
| --- | --- |
| E1 | AI 标签常驻；生成后代码块、已核验依据、补全假设、可核验结果、舍弃计数存在；复制成功；下载文件名为 `method.py` |
| E2 | 模型服务失败显示中文错误且无结果 |
| E3 | 空回复显示「未找到」且可再次生成 |
| E4 | viewer 看不到面板 |

## 5. 技术决策与风险

- **台账种类**：`ck_model_call_kind` 不接受 `paper_code` 且本轮不得新增迁移；沿用 `motivation`（同为单篇结构化分析），额度与审计行为不变。见 §3。
- **草稿而非复现**：服务器不执行代码、不接收指标回填。开发文档要求的三个状态在此只到「代码草稿」；不得在 UI 或文档中声称可运行或复现。
- **逐字不等于语义**：服务端只确认引文确在块中、数值确在引文里。代码是否正确实现方法、依赖是否合适、许可是否允许，均需人工核验。
- **补全假设必须显式**：论文未写的超参数、默认值、环境选择只能进 `assumptions`，不能出现在「原文依据」里；依赖版本不生成，只列包名。
- **无外部网络**：模型只收到解析文本；生成的代码不得包含网络请求或数据下载，服务端从不执行它。提示词明确禁止。
- **许可与安全**：生成的代码可能包含第三方库用法或数据集名称；用户在运行前必须核对依赖许可、数据授权与安全风险。UI 的「依赖声明（需人工确认）」是提示，不是保证。
- **已知限制**：跨行/断词引文可能被逐字核对误杀；超长代码截断后可能不完整；模型可能提出可运行的错误算法；块选择只支持整块，不支持块内区间。
- **缓存复用**：与总结共用 `paper_summary_cache`，键内 `feature=paper_code` 区分；不新增表。

## 6. 实施计划与完成定义

1. 新增 `backend/researchos/api/paper_code.py`：请求校验、取块、提示、模型调用、逐字核验、结果边界、缓存、响应头。
2. 在 `schemas.py` 末尾追加 `PaperCodeRequest` / `PaperCodeDetailOut` / `PaperCodeResultOut` / `PaperCodeOut`；在 `main.py` 注册路由。
3. 新增 `backend/tests/test_extra_paper_code.py`（P1–P12）。
4. 新增 `web/src/components/PaperCodePanel.tsx`；阅读页挂载；`types.ts` 末尾追加类型；`api.ts` 增加中文错误；`web/e2e/extra-paper-code.spec.ts` 与 `scripts/e2e.py` 的 `paper_code` / `paper_code_empty` 假模式。
5. 静态检查：`compileall`、`pyflakes`、`check_requirements.py`、`npx tsc --noEmit`、`git diff --check`。

完成定义：P1–P12 与 E1–E4 在远端 PostgreSQL + fake model + Chromium 环境全部通过，EXTRA-06 才能标「完成」。本切片只完成实现与本地静态检查，因此映射表标「进行中」。

## 7. 验收证据

本轮为静态检查切片，按任务约束**未启动 PostgreSQL、未运行 pytest/Playwright、未调用真实模型**：

| 检查 | 结果 |
| --- | --- |
| `python -m compileall`（改动的后端文件） | 通过 |
| `python -m pyflakes`（改动的 Python 文件） | 通过 |
| `python scripts/check_requirements.py` | 通过 |
| `cd web && npx tsc --noEmit` | 通过 |
| `git diff --check` | 通过 |

P1–P12 与 E1–E4 的执行结果待远端验收补录。
