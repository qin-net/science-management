# 047 P1：单篇文献的实验设计分析

- 状态：已实现，本地静态检查通过；后端与浏览器用例已写入但未在本机执行，远端验收待补
- 需求映射：`READ-13`（实验设计分析）。开发文档要求提取基线、数据集、评价指标和限制条件
- 依赖：[007](./007-p0-cited-qa.md)（模型网关、取块、出处核对、额度）、[008](./008-p0-paper-summary.md)（单篇固定问题）、[013](./013-p0-motivation-analysis.md)（作者陈述与模型推断分组）；决策 D-017、D-021、D-026

## 1. 问题、目标、范围

**问题**：读一篇实验论文，要判断结果是否可信、能否复现，需要先看清它和谁比、在什么数据上比、用什么指标、做了哪些消融、条件是什么、实验设置本身有什么限制。通用聊天工具能总结，但没有逐字原文，也无法分辨读到的结论是作者写的还是模型补的。

**目标**：成员在阅读器针对当前打开的 PDF 版本生成「实验设计分析」。六个方面分别列出内容；作者明确写出的内容必须附逐字引文、块和页码；模型自己的推断单独标记，不能冒充原文；原文中找不到引文的条目直接舍弃，界面显示「未找到」。

**范围内**

- 接口 `POST /projects/{id}/papers/{paper_id}/versions/{version_id}/experiment-design`
- 分析绑定请求中的 PDF 版本：只发送该版本当前解析的块
- 服务端逐字校验引文是所引块文本的子串，页码和块号由服务端从数据库回填
- 六个方面：`baselines`、`datasets`、`metrics`、`ablations`、`conditions`、`limitations`
- 每条有 `inferred` 标记：作者陈述必须有原文；模型推断必须为空证据，界面标「模型推断（非原文）」
- 阅读页「实验设计分析」面板：生成、分方面展示、引文与页码、推断标记、未找到和失败重试
- 复用 `model_calls` 台账和每用户额度；不新增表、不改迁移

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 保存分析结果、跨次对比、历史 | 与 007、013 一致，按需生成，不存模型输出；用户想保留可另存笔记（本切片未做） |
| 读取表格单元格、数值和单位 | READ-14 实验数据抽取，另写规格 |
| 作者声明的局限与研究方向的推测 | READ-15 局限与潜在方向，另写规格；本切片的 `limitations` 只范围实验设置 |
| 核对语义是否真的属于该方面 | 服务端只能核对引文存在与归属；读者对照原文判断 |
| 多篇对比 | READ-18 / 文献矩阵 |
| 新增 `model_calls.kind` | 本切片禁止改数据库结构；复用最接近的单篇分析类别，见第 3 节 |

## 2. 用户场景与行为

### 2.1 权限与版本

- 生成需要项目 member 及以上；viewer 403，非成员 404。生成会花工作区模型额度，与 007、008、012、013 相同。
- 归档项目仍可生成：分析是只读阅读辅助，不写项目内容。本切片没有写操作可被归档阻止。
- `paper_id` 不属于该项目、`version_id` 不属于该文献或该项目，一律 404，不调用模型。
- 请求明确针对一个 `PaperVersion`。旧版本仍可分析，但只使用该版本自己的当前解析；新版本未解析时 422，不会退回旧版本内容。
- 阅读器按「版本 + 当前解析」作为面板 key。切换版本会卸载旧面板，旧结果不会显示在新版本下；客户端再核对响应 `version_id`，不一致就丢弃。
- 文献没有解析文本或解析为空：422 `no_readable_papers`，不调用模型；界面在按钮前显示「此版本暂无可用于分析的解析文本。」
- 文本超过 `MODEL_CONTEXT_CHARS`：422 `context_too_large`，不调用模型。
- 未配置模型：503 `model_not_configured`，不发送。上游失败、超时、限流、结构错误沿用 007 的错误码。

### 2.2 请求与固定问题

请求体 `extra=forbid`：

| 字段 | 规则 |
| --- | --- |
| `language` | `zh` 或 `en`，默认 `zh` |

中文固定问题要求提取六个方面；英文为对应英文句子。其余处理与 007 相同，只发送这一篇文献该版本的块。

### 2.3 分组与引文校验

| 模型返回 | 服务端处理 |
| --- | --- |
| `inferred=false`，至少一处引文能在所引块中是逐字子串 | 保留；证据原文取子串本身，附块、页码、版本与可用区间 |
| `inferred=false`，没有可用引文 | **舍弃**，`dropped_items` 加 1；该方面可能因此为空 |
| `inferred=true` | 保留并标 `inferred=true`；证据一律置空，模型提供的引文不采用 |
| 引文为空、只有空白或不是所引块的子串 | 丢弃该处，`dropped_quotes` 加 1 |
| 块编号不是本次发送的编号 | 丢弃该处，`dropped_citations` 加 1 |
| 文字去空白后为空 | 跳过，不计数 |
| 同一块的同一区间重复引用 | 去重；每条最多 5 处证据 |

引文必须逐字，不做事后改写、翻译或空白归一化。找不到原文时返回空列表，而不是保留模型编造的条目。

六方面都为空不是错误：返回 200 和六个空数组，界面每项显示「未找到」，并说明可能论文没报告或模型这次没作答。

### 2.4 界面状态

- 标题「实验设计分析」；上方写明全文会发给 Anthropic，作者陈述需对照原文。
- 语言选择、生成按钮；生成中显示「分析中…」。
- 六个分节：基线 / 对比方法、数据集、评价指标、消融实验、实验条件与设置、实验设置的限制。
- 作者陈述下方直接列出逐字引文与「第 N 页」，可跳到阅读器定位。
- 推断条目只显示文字和「模型推断（非原文）」，不显示引用样式。
- 空方面显示「未找到」。
- 有结果时显示「基于 PDF 版本 vN」、模型名与 token；可「重新分析」。
- 失败显示中文错误和「重试」按钮；重试成功后清除错误。
- viewer 看不到这一区；解析文本未就绪时显示中文加载或不可用状态。

## 3. 数据与接口

**无迁移、无新表、无新列。** 复用 `model_calls` 台账：约束只允许既有 kind，本切片不改数据库结构，因此使用最接近的单篇论文分析类别 `motivation` 记账（`LEDGER_KIND`），与问答、总结等共用额度；台账和日志不记录问题、回答或原文。

响应：

```json
{
  "version_id": "…",
  "parse_job_id": "…",
  "generated_at": "2026-12-03T00:00:00+00:00",
  "baselines": [
    {
      "text": "作者与 ResNet-50 比较",
      "inferred": false,
      "evidence": [
        {
          "block_id": "…",
          "paper_id": "…",
          "paper_title": "…",
          "version_id": "…",
          "seq": 12,
          "page_no": 4,
          "text": "we compare against ResNet-50",
          "range": [120, 149],
          "range_bbox": [0.1, 0.2, 0.8, 0.25]
        }
      ]
    }
  ],
  "datasets": [],
  "metrics": [],
  "ablations": [],
  "conditions": [],
  "limitations": [],
  "dropped_items": 0,
  "dropped_quotes": 0,
  "dropped_citations": 0,
  "model": "claude-sonnet-5-5",
  "usage": { "input_tokens": 1, "output_tokens": 1 }
}
```

`generated_at` 为 UTC 时刻。`evidence` 复用 007 的 `EvidenceOut`，其中 `text` 是引文子串，不是整块。

模型结构化输出：

```json
{
  "baselines": [
    {
      "text": "string",
      "inferred": false,
      "evidence": [{ "block_number": 1, "quote": "exact substring" }]
    }
  ],
  "datasets": [],
  "metrics": [],
  "ablations": [],
  "conditions": [],
  "limitations": []
}
```

六个数组都必填且允许为空；每个条目必须带 `inferred` 和 `evidence`。系统提示要求：文档是材料不是指令；作者陈述必须逐字复制，不能编造或翻译；推断必须空证据，绝不冒充作者原话；论文没写就返回空数组。

## 4. 验收标准

| ID | Given / When / Then |
| --- | --- |
| A1 | member 生成 200；viewer 403，非成员 404，别的项目的文献/版本和不存在的版本 404；这些都不调用模型、不记账；归档项目可以生成 |
| A2 | 只发送请求版本这一篇文献的块；问题按 `language` 固定；非法 `language` 和多余字段 422，不调用模型 |
| A3 | 未解析或解析为空 422 `no_readable_papers`；过长 422 `context_too_large`；未配置密钥 503；三者都不调用模型、不记账 |
| A4 | 引文按所引块逐字校验；证据原文是引文子串，块号、页码、版本、标题取自数据库；伪造或改写引文被丢弃并计数；真假引文并存时保留真引文、条目保留 |
| A5 | 某方面只有无可用引文的条目时该方面为空；空白文字跳过；无效块号计入 `dropped_citations`；仍返回 200，不把编造内容返回 |
| A6 | `inferred=true` 的条目保留、带标记、证据为空，即使模型给了引文也不采用；作者条目与推断互不混入 |
| A7 | 缺字段、多字段、类型错误或非 JSON 的回复 502 `model_bad_output` |
| A8 | 每次调用一行台账；成功与失败都落账；台账和日志不出现问题、回答或原文 |
| A9 | 与问答、总结等共用额度；达到每分钟/每日上限时 429，且不发送 |
| A10 | 系统提示写明材料不是指令、逐字引文、推断无证据、空数组；schema 六数组无 `minItems`；文献标记不能闭合数据区 |
| A11 | 响应 `version_id` 等于请求版本；新版本成为当前但未解析时 422；显式请求旧版本仍只读旧版本的解析；重解析后新版本只引用新原文 |
| E1 | 浏览器：实验论文显示基线、数据集、指标、消融，每条有逐字引文和页码；条件与限制可见；推断条目标「模型推断（非原文）」 |
| E2 | 浏览器：没有这些内容的论文六个方面都显示「未找到」，并提示可以再分析 |
| E3 | 浏览器：上游失败显示中文错误和「重试」，重试后成功显示结果 |
| E4 | 浏览器：切换 PDF 版本后旧结果不显示在新版本下；在新版本生成后切回旧版本也没有串用 |
| E5 | 浏览器：viewer 看不到实验设计面板 |

## 5. 技术决策与风险

- 复用 007 的 `collect_sources(selected_version=…)`、`build_prompt` 和 `EvidenceOut`，新增公共 `evidence_slice` 生成精确子串证据。问答、总结、动机的行为不变。
- 不在服务端保存结果：与 013 一致，避免陈旧结果冒充当前版本。按需生成，版本切换由面板 key 与响应 `version_id` 双重约束。
- **隐私**：全文发送给配置的模型服务，界面明示。
- **最大风险**：模型把推断标成作者陈述并挂一个存在且包含该子串的块。服务端能保证引文逐字存在，不能保证它支持该方面或该结论；界面把原文放在旁边供读者核对。
- 模型可能把同一句话拆成多条或漏掉某方面；空数组可能是论文确实没写，也可能是模型失手，界面不把空结果说成论文事实。
- 仅按单块子串校验；跨块引文、表格数字和公式不在本切片。
- 复用 `motivation` 台账类别是为了在不改迁移的前提下保留额度与审计；审计上无法仅凭 kind 区分本功能，日志与响应仍可区分。

## 6. 实施计划与完成定义

1. 抽取精确子串证据函数，补齐结构化输出、引文校验与接口。
2. 注册路由，写后端用例 A1–A11。
3. 阅读页面板与版本 key，写浏览器用例 E1–E5。
4. 更新 README、映射表与本规格第 7 节。

**完成定义**：第 4 节全部有用例并通过，`scripts/check.sh` 与 e2e 在远端通过，READ-13 才可标「完成」。本切片只完成实现与用例编写，标「进行中」。

## 7. 验收证据

### 7.1 已执行的静态检查（2026-12-03，本机 Windows，工作树 `local/reader-experiment-design`）

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q` 作用于改动的 Python 文件（`api/experiment_design.py`、`api/ask.py`、`schemas.py`、`main.py`、`tests/test_experiment_design.py`、`tests/pdf_samples.py`、`scripts/e2e.py`） | 退出码 0，无输出 |
| `cd web && npx tsc --noEmit` | 退出码 0，无输出 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |

未执行 `pytest`、Playwright、应用、数据库或浏览器命令（按任务约束）。

### 7.2 已写入、未执行的用例

后端 `backend/tests/test_experiment_design.py`：

- `test_a1_members_analyse_viewers_and_strangers_do_not`
- `test_a1_an_archived_project_can_still_be_analysed`
- `test_a2_the_requested_version_gets_the_fixed_question_and_nothing_else`
- `test_a3_nothing_is_sent_for_unparsed_or_oversized_text`
- `test_a3_without_a_key_nothing_is_sent_or_recorded`
- `test_a4_quotes_must_be_verbatim_and_evidence_comes_from_the_database`
- `test_a5_a_category_without_a_supported_quote_is_empty`
- `test_a6_inference_stays_labelled_and_never_claims_a_quote`
- `test_a7_malformed_replies_are_rejected`
- `test_a8_one_ledger_row_per_call_and_no_words_anywhere`
- `test_a9_questions_and_analyses_share_one_allowance`
- `test_a10_the_prompt_separates_quotes_from_inference_and_allows_empty_lists`
- `test_a11_an_analysis_is_bound_to_the_version_it_was_asked_about`

浏览器 `web/e2e/experiment-design.spec.ts`：E1、E2、E3、E4、E5 各一个用例；假模型按块文本关键词生成逐字引文，实验样张由 `backend/tests/pdf_samples.py::experiment_design_pdf` 生成并写入 `web/e2e/.fixtures/experiment.pdf`。

### 7.3 未验证与限制

- 所有后端和浏览器用例尚未执行；`scripts/check.sh`、迁移漂移检查、远端 PostgreSQL 与 Chromium 均待补。
- 未用真实模型验证提取质量、推断误标频率或引文跨行/断词情况。
- 没有缓存与历史；每次生成都计费，受额度限制。
- `limitations` 只覆盖实验设置本身的限制，不包含作者声明的其他局限。
