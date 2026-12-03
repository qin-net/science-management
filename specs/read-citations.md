# READ-05：参考文献与正文引文识别

- 状态：进行中（本地实现、后端用例与浏览器用例已写，远端验收待补）
- 需求映射：`READ-05`。开发文档交付要求：「TEI 转换、引用匹配、DOI 校验」
- 依赖：[001](./001-p0-workspace-paper-import.md)（PDF 版本与解析任务）、[002](./002-p0-literature-search.md)（外部来源连接器与测试替身的模式）、[006](./006-p0-citation-export.md)（既有元数据与 DOI 规范化）、[007](./007-p0-cited-qa.md)（原文块、页码与证据的形状）

## 1. 问题、目标、范围

**问题**：读者需要知道这篇 PDF 的参考文献列表有哪些条目、正文在哪里引用它们、哪些正文标记找不到条目、哪些条目从未被正文引用。直接让模型总结会虚构条目；只做正则又容易把正文编号当成参考文献。结果还必须绑定到当次解析的 PDF 版本，换版或重新解析后不能张冠李戴。

**目标**：在阅读页按当前 `PaperVersion` 的解析文本，给出一份可核对的确定性结果：

1. 识别参考文献区和条目，尽量拆出编号、作者、标题、出处、年份、DOI；拿不准的字段留空，绝不补造。
2. 识别正文中的编号引用（`[1]`、`[2-4]`、`[1,3]`）与作者-年份引用（`(Author, 2020)`、`Author (2020)`）。
3. 确定性地把标记匹配到条目，报告未匹配标记与未被引用条目，并保留每条原文的证据块、页码和精确区间。
4. DOI 只在本地标注状态：未提供 / 格式无效 / **未核验**。本切片不向 Crossref 或任何外部服务查询。
5. GROBID 是可选增强：配置且可用时读取 TEI 参考文献；任何失败都回退到上面的确定性解析，并在响应与界面标明模式。

**范围内**

- `GET /api/v1/projects/{project_id}/papers/{paper_id}/versions/{version_id}/references`
- 纯函数 `researchos.reference_analysis`（条目切分、标记识别、匹配）与 `researchos.grobid`（可选 TEI）
- 阅读页「参考文献与正文引文」面板：加载、错误与重试、空状态、条目列表、正文引用列表、未匹配与未引用分组、页码/块链接
- 后端 pytest 用例与 Playwright 浏览器用例

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 外部 DOI 核验、Crossref 查询 | 本切片只做确定性与离线可复现；需要真实联网核验时另写规格，复用检索连接器的配额与缓存 |
| 持久化分析结果或新增表/迁移 | 结果按请求计算并绑定当次解析；重新解析后自然重算 |
| 让模型补全参考文献 | 任何条目都来自真实解析块或 GROBID TEI；缺失字段保持未找到 |
| GROBID 作为必需依赖 | 未配置时完全离线；配置失败回退并标注 |
| 解析引文语义是否支持正文论点 | 只做引用标记与条目的确定性对应 |
| 跨版本合并、多篇论文的引文网络 | 单版本；引文网络属于 LIT-11 |

## 2. 用户场景与行为

### 2.1 权限与版本

- 项目 viewer 及以上可读；非成员、不可见项目、其他项目的文献或版本一律 404，不泄露存在性。
- 归档项目可读（只读操作）。
- 只读 `version.current_parse_job_id` 对应的块；版本或解析任务不匹配的块不参与。
- 版本尚未成功解析（`current_parse_job_id is None`）返回 422 `references_not_parsed`，不调用 GROBID，也不读取块。
- 响应带 `version_id`、`version_no`、`parse_job_id` 与 UTC `generated_at`；`Cache-Control: private, no-store`。
- 任何响应都不写入数据库。

### 2.2 确定性解析

**参考文献区**

1. Docling 的 `reference` / `bibliography` 块直接视为参考条目。
2. 否则找最后一个独立的标题块：`References`、`Bibliography`、`Works Cited`、`Literature Cited`、`参考文献`、`引用文献`、`參考文獻`（允许前导编号）。标题后的块进入参考区，遇到 `Appendix` / `附录` 标题停止。
3. 没有标题时，只有在文档后半段出现至少两条以 `[n]` 或 `n.` 开头的条目时才把它当作参考区，并给出警告。

**条目切分与字段**

- 参考区按行切分：编号开头或「姓氏, 首字母 + 年份」开头的行开始新条目，其余行续接上一条。
- `number` 来自行首 `[n]` / `n.`；`label` 保留「[n]」或「n.」的显示形式。
- `doi` 只从正文中的 DOI 候选串读取，并按 `^10\.\d{4,9}/\S+$` 标注 `unverified` 或 `invalid_format`；找不到为 `missing`。不请求外部服务。
- `year` 取条目中最后一个合理的 19xx/20xx 年份。
- `authors`、`title`、`venue` 只在能识别出作者列表并以句号结束后才拆出；识别不出就留空，并列入 `missing_fields`。标题、出处均为原文子串。
- 每条 `raw_text` 等于其 `evidence` 各切片用换行连接的原文，绝不改写。切片保存块 ID、页码、`[start, end)`，可用 `block.text[start:end]` 逐字核对。

**正文标记**

- 编号：`[1]`、`[2-4]`、`[1,3]`、`[1, 3-5]`；范围按闭区间展开，单个标记最多 100 个编号，单个范围最多 50。
- 作者-年份：`(Author, 2020)`、`(Author et al., 2020)`、`(Author & Other, 2020)`、`Author (2020)`。
- 参考区内的块不参与正文标记识别。每个标记保留所在块、页码、原文区间与显示文本。

**匹配**

| 标记 | 条目 | 置信度 |
| --- | --- | --- |
| 编号 `n` 与条目 `number` 相等 | 匹配 | 高 |
| 作者-年份：姓氏（折叠 ASCII）与年份同时命中唯一一个条目 | 匹配 | 高 |
| 同年条目唯一，但解析出的作者姓氏不匹配 | 匹配 | 中 |
| 同年有多个条目，其中姓氏命中一个 | 匹配第一条 | 低（并警告） |
| 同年有多个条目且姓氏都不命中 | 不匹配 | — |

- 编号范围中找不到的编号列入 `unresolved_numbers`；`matched` 表示至少命中一个条目。
- `uncited_references` 是所有未被任何正文标记命中的条目序号。

### 2.3 GROBID（可选）

- 配置 `GROBID_BASE_URL` 后，服务端把当前版本的 PDF POST 到 `/api/processFulltextDocument`（`consolidateHeader=1`、`consolidateCitations=0`、`includeRawCitations=1`，`Accept: application/xml`）。
- 响应最大 4 MiB，超时由 `GROBID_TIMEOUT_SECONDS` 控制；TEI 使用标准库 `ElementTree` 解析，不接受实体扩展。
- 规范化 `biblStruct` / `bibl`：作者、标题、出处、年份、DOI、可选 `coords` 页码与原始文本。没有印刷编号的条目 `number` 为空，不按顺序臆造编号。
- GROBID 条目替换参考文献列表；正文标记与证据仍来自解析块，因此仍可回到原文。
- 连接失败、非 200、空响应、超过上限、XML 非法、没有条目时：回退到确定性解析，`mode=parsed_blocks`，`grobid.status` 为 `failed` 或 `empty`，并给出中文警告。任何失败都不返回 5xx。
- S3 存储时通过既有 `materialize_pdf` 复制到临时目录，请求后删除临时副本。

### 2.4 规模上限

- 解析块数超过 `MAX_BLOCKS=5000` 或文本总字符超过 `MAX_TOTAL_CHARS=2_000_000`：422 `document_too_large`，不读块、不调用 GROBID。响应 details 只含数量与上限。
- 参考条目最多 300 条、正文标记最多 1000 个；超出时截断并在 `warnings` 说明。

### 2.5 界面

阅读页右栏新增「参考文献与正文引文」：

- 首次进入自动请求；`data-testid="references-panel"`。
- 加载：`references-loading`；失败：`references-error`，显示服务端错误并提供「重试」。
- 摘要：`references-counts`「参考文献 N 条 · 正文引文 N 处 · 已匹配 N · 未匹配 N · 未被引用 N」。
- 条目：编号、是否被正文引用、DOI 状态、作者/标题/出处/年份、逐字原文、页码与「在阅读器中定位该条」。字段缺失显示「未识别」而不是空白造值。
- 正文引用：标记、编号/作者-年份类型、是否匹配、置信度、对应条目、未匹配编号、页码与定位链接。
- 未匹配标记与未被引用条目分别成组；没有内容时给出明确说明。
- 没有任何参考文献时显示 `references-empty`「未识别到参考文献列表」，并说明不会虚构文献；正文若有标记则说明其数量。
- 面板对 viewer 也可见；不提供修改入口。
- 所有链接使用 `block` / `version` / `start` / `end` 查询参数或页内 `onLocate`，与既有阅读器跳转一致。

## 3. 数据与接口

`GET /api/v1/projects/{project_id}/papers/{paper_id}/versions/{version_id}/references`

响应（节选）：

```json
{
  "paper_id": "…", "version_id": "…", "version_no": 2,
  "parse_job_id": "…", "generated_at": "2026-12-03T00:00:00Z",
  "mode": "parsed_blocks",
  "grobid": {"configured": false, "status": "not_configured", "detail": null},
  "references": [{
    "index": 1, "number": 1, "label": "[1]",
    "authors": ["Smith, J"], "title": "Scaling laws",
    "venue": "Tests Journal", "year": 2020,
    "doi": "10.1234/abc.1", "doi_status": "unverified",
    "raw_text": "[1] Smith, J. Scaling laws. Tests Journal, 2020. doi:10.1234/abc.1",
    "missing_fields": [], "cited": true, "page_no": 2,
    "evidence": [{"block_id": "…", "page_no": 2, "text": "…", "range": [0, 71]}]
  }],
  "citations": [{
    "raw_marker": "[2-3]", "style": "numeric", "page_no": 1,
    "matched": true, "confidence": "high", "ambiguous": false,
    "reference_indices": [2, 3], "reference_labels": ["[2]", "[3]"],
    "unresolved_numbers": [], "evidence": [{"block_id": "…", "range": [10, 15]}]
  }],
  "unmatched_markers": [], "uncited_references": [4],
  "counts": {"references": 4, "citations": 4, "matched_citations": 3,
             "unmatched_citations": 1, "uncited_references": 1},
  "truncated": false, "empty_reason": null, "warnings": []
}
```

- `empty_reason`: `null`（有结果）、`no_references`（解析成功但没有参考区）、`no_text`（解析任务没有文本块）。
- 响应头：`Cache-Control: private, no-store`、`X-References-Version`、`X-References-Mode`、`X-References-Grobid`。
- 无迁移、无 schema 变更、无持久化。

## 4. 验收标准

- **A1 条目解析**：Given 已解析版本含 `References` 标题与编号条目，When 读取，Then 条目数、编号、作者、标题、出处、年份、DOI 与原文切片一致；缺失字段不编造。
- **A2 编号与范围**：`[1]`、`[2-4]`、`[1,3]` 展开正确；部分编号无条目时进入 `unresolved_numbers`，其余照常匹配。
- **A3 作者-年份**：`(Smith, 2020)` 与 `Smith (2020)` 命中同姓同年条目；同年唯一但姓氏未识别时为中置信度；同年多条且不唯一时不匹配并警告。
- **A4 未匹配与未引用**：未命中的编号标记与从未被正文引用的条目分别列出，互不混淆。
- **A5 证据逐字**：每条 `raw_text` 等于证据切片按换行连接；每个标记 `raw_marker` 等于其块内区间原文；越界切片不产生证据。
- **A6 版本绑定**：只读指定 `PaperVersion` 的 `current_parse_job_id` 块；换版后旧条目不会出现在新版本结果中；响应记录实际版本与解析任务。
- **A7 未解析**：`current_parse_job_id` 为空时 422 `references_not_parsed`，不调用 GROBID、不读块。
- **A8 权限与归档**：viewer 可读；非成员 404；归档项目可读；其他项目的文献/版本 404。
- **A9 GROBID**：成功时 `mode=grobid` 且条目来自 TEI；连接失败、非 200、非法 XML、空条目时回退 `mode=parsed_blocks` 并标注 `failed`/`empty`；回退结果与未配置 GROBID 时一致。
- **A10 规模**：超过块数或字符上限返回 422 `document_too_large`，不读块；条目/标记超限时截断并警告。
- **A11 UTC 与私密**：`generated_at` 为带时区 UTC；响应 `private, no-store`。
- **A12 界面**：浏览器中带引文的样本显示参考条目、匹配计数、未匹配/未引用与可点击页码；无参考文献的样本显示明确空状态；加载失败显示错误且「重试」后恢复。

## 5. 技术决策与风险

- **确定性优先**：不调用任何模型，也不请求 DOI 服务。字段抽取是保守启发式，宁可留空。条目原文始终可核对。
- **GROBID 条目无块证据**：TEI 文本与 PDF 文本不保证逐字一致，因此不伪造 `block_id`；页码取 TEI `coords`（若存在）。正文标记仍带解析块证据。
- **英文/中文标题**：标题、作者抽取对非拉丁姓名不完整，`missing_fields` 会显示缺项；这是已知限制。
- **编号可能来自正文**：没有参考标题时只在文档后半段、至少两条编号条目时推断，并明确警告。
- **GROBID 安全**：只发当前版本 PDF；响应限长；无实体扩展；不记录响应内容；失败回退，不影响阅读。
- **风险**：真实复杂版面（双栏、跨页、上标引用）与 GROBID 实际部署仍需远端样本验收；本地用例只覆盖构造块与 TEI 替身。

## 6. 实施计划与完成定义

1. `reference_analysis.py`：参考区、条目、标记、匹配与证据切片（完成）。
2. `grobid.py`：可选 TEI 客户端与规范化（完成）。
3. `api/references.py` + 路由注册 + 配置项（完成）。
4. 阅读页面板与类型（完成）。
5. pytest：纯解析、匹配、证据、GROBID、权限、版本、边界、UTC（已写，未在本地执行）。
6. Playwright：带引文样本、无参考文献、错误与重试（已写，未在本地执行）。
7. 静态检查：`compileall`、`check_requirements`、`npx tsc --noEmit`。
8. 完成定义：上述本地检查通过，并在远端环境跑通 pytest 与 Playwright；远端证据补入第 7 节后才可改为「完成」。

## 7. 验收证据

- 已写用例：`backend/tests/test_references.py`（纯解析、编号范围、作者-年份、证据、GROBID 回退与非法 XML、权限、归档、版本绑定、边界、UTC）与 `web/e2e/references.spec.ts`（条目/计数/页码链接、无参考文献空状态、错误与重试）。
- 2026-12-03 本地静态检查：`python -m compileall -q backend` 通过；`python scripts/check_requirements.py` → `152 ids, 152 rows, 0 problems`；`cd web && npx tsc --noEmit` 通过。
- 待补：按任务约束，本工作树未运行 pytest、Playwright、应用或数据库。远端环境跑通后把实际命令与结果补入本节，READ-05 才能标为「完成」。
