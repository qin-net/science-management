# READ-07 P1：全文双语对照

- 状态：实现完成（本地静态检查通过）；后端 PostgreSQL 用例与浏览器用例已写，远端验收待补
- 需求映射：`READ-07`（全文双语对照）
- 依赖：[012](./012-p0-block-translation.md)（按块翻译、内容哈希复用、预算）、[014](./014-p0-translation-glossary.md)（项目术语表、过时标记）、[001](./001-p0-workspace-paper-import.md)（解析块与内容哈希）
- 决策：沿用 D-025（翻译是派生数据、按内容复用）、D-027（术语指纹）

## 1. 问题、目标、范围

**问题**：`READ-06` 只翻译「当前页」，读者要在中英文之间来回切换，也看不出整篇还有多少没译。需要一个以当前 PDF 版本为单位、按解析块逐行对齐的双语视图，并能在视图里继续生成缺失译文。

**目标**：阅读页增加「全文双语」模式，用两列显示当前版本的全部解析块：左列原文、右列中文（或英文）译文。数据来自与 012/014 完全相同的译文缓存、预算和术语指纹；缺失的译文显示为「未翻译」，不编造。生成时按批调用模型，未完成的部分如实显示。

**范围内**

- 以 `version.current_parse_job_id` 的解析块为唯一对齐单元，按 `seq` 升序排列
- 每个块返回 `source` 原文、`translation`（可能为 null）、`state`、`stale`、模型与时间
- 版本级进度：总块数、可翻译块数、当前译文、过时、未译、无文本
- `POST` 生成当前批次缺失/过时的译文；单批受 012 的输出预算与 60 块上限约束
- 只读角色可查看；非成员 404；归档项目可生成（默认已经是派生数据）
- 复用的规则与 012/014 一致：`(paper_id, content_hash, language)` 唯一键、术语指纹、`ON CONFLICT` 保留先到者

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| PDF 版式级对照（左右两个 PDF 页面） | 需要 PDFMathTranslate 之类的版面重排，许可证与坐标映射未定；本切片做解析块级对齐 |
| 新表、新迁移 | 现有 `block_translations`、`glossary_terms` 足够；加列或新表需要迁移，超出本切片 |
| 合并跨行块后再翻译 | 012 已记录：pdfium 的块是行，合并会失去块级对齐 |
| 自动重试全部失败块 | 每次生成只发一批；失败与剩余由用户再点一次，避免一次请求无界重试 |
| 编辑单条译文、导出双语文件 | 派生数据；需求未要求 |
| OCR / 扫描页识别 | 无文本块只标 `no_text`，不生成、不猜 |

## 2. 用户场景与行为

### 2.1 权限

| 角色 | 查看双语视图 | 生成缺失译文 |
| --- | --- | --- |
| owner / admin / member | 可以 | 可以 |
| viewer | 可以 | 不可以（403） |
| 非成员 | 404 | 404 |

错误版本、别的文献下的版本：404。归档项目仍可生成，与 012 的页面翻译一致。

### 2.2 对齐与排序

- 块集合 = 该版本**当前**解析任务产出的 `paper_blocks`，不含旧解析。
- 排序按 `seq` 升序；同一版本的每次读取顺序稳定。
- 每个 payload 行与一个块一一对应：`block_id`、`seq`、`page_no`、`kind`、`source` 直接来自该块。
- 译文按 `content_hash` 取该文献同语言的缓存，不按块 ID，因此重新解析或换版本后仍能复用。
- 空白或纯空白的块（扫描页、空页）`state="no_text"`、`translation=null`，且不会发送给模型。
- 页面窗口：`offset`、`limit`（1..500，默认 200）只截取返回的 `items`；`progress`、`total` 始终覆盖整个版本。

### 2.3 状态

| `state` | 含义 | 译文列 |
| --- | --- | --- |
| `current` | 有译文且术语指纹与当前术语表一致 | 显示译文 |
| `stale` | 有译文，但术语表已变 | 显示旧译文并标「术语表已变，可重新生成」 |
| `untranslated` | 可翻译，但没有译文 | 显示「未翻译」 |
| `no_text` | 块没有可翻译文本 | 显示「无可翻译文本」 |

`complete` 为真当且仅当版本已解析，且 `untranslated` 与 `stale` 都为 0。

### 2.4 生成

1. 用户打开「全文双语」；阅读器请求第一页块并显示进度。
2. 点「生成缺失译文」。服务端只把 `untranslated` 与 `stale` 的非空块交给 012 的预算逻辑：按 `seq` 取前缀，最多 60 块；第一块超预算也单独发出。
3. 成功返回后，视图重新读取；`progress` 如实变化。若模型只回答了部分块，返回的 `missing` 列出这些块，界面提示「可以再点一次」。
4. 若还剩未译或过时块，`complete=false`，界面显示「还有 N 块没有译文、M 块因术语表变化而过时」。
5. 再次生成只发剩余的块；命中缓存不调用模型。

### 2.5 失败与部分状态

| 情况 | 行为 |
| --- | --- |
| 没有配置模型，且全部命中缓存 | 200，不调用模型，`model`、`usage` 为 null |
| 没有配置模型，且需要生成 | 503 `model_not_configured` |
| 额度用完 | 429 `model_rate_limited`，不写译文 |
| 模型 5xx / 超时 / 截断 | 与 012 相同的错误码；本批不写任何译文 |
| 模型只返回部分编号 | 可用的存下，其余进 `missing`，200 |
| 一个可用译文都没有 | 502 `model_bad_output`，不写译文 |
| 版本尚未解析 | 200，`parsed=false`，`items=[]`，`complete=false` |
| 全部块都没有文本 | 200，`items` 有行但都是 `no_text`，`translatable=0`，`complete=true`（没有可译内容） |

## 3. 数据与接口

### 3.1 数据

不新增表、不新增迁移。读取：

- `paper_blocks`（当前 `parse_job_id`，按 `seq`）
- `block_translations`（`paper_id` + `content_hash` + `language`）
- `glossary_terms`（项目 + 目标语言，用于命中与指纹；与 012/014 同一实现）

写入只发生在已有的 `block_translations`，使用 012 的 `ON CONFLICT` 更新策略。台账仍记 `model_calls.kind="translate"`。

### 3.2 接口

```
GET  /api/v1/projects/{project_id}/papers/{paper_id}/versions/{version_id}/bilingual
       ?language=zh&offset=0&limit=200
POST /api/v1/projects/{project_id}/papers/{paper_id}/versions/{version_id}/bilingual
       ?offset=0&limit=200
       {"language": "zh"}
```

响应（GET 与 POST 相同结构；POST 的 `missing`、`model`、`usage` 反映本批调用）：

```json
{
  "version_id": "…",
  "parse_job_id": "…",
  "language": "zh",
  "parsed": true,
  "items": [
    {
      "block_id": "…",
      "seq": 1,
      "page_no": 1,
      "kind": "text_line",
      "source": "原文",
      "translation": "译文或 null",
      "state": "current | stale | untranslated | no_text",
      "stale": false,
      "model": "claude-… 或 null",
      "created_at": "2026-…+00:00 或 null"
    }
  ],
  "total": 120,
  "offset": 0,
  "limit": 200,
  "progress": {
    "blocks": 120,
    "translatable": 118,
    "current": 100,
    "stale": 3,
    "untranslated": 15,
    "no_text": 2
  },
  "complete": false,
  "missing": ["本批发出了但没有可用译文的块 id"],
  "model": null,
  "usage": null
}
```

- `language` 只能是 `zh` 或 `en`；`offset >= 0`，`1 <= limit <= 500`；多余字段 422。
- 两个端点都返回 `Cache-Control: private, no-store`。
- `created_at` 统一为 UTC（数据库时间转 `UTC` 后序列化，偏移为 `+00:00`）。
- GET 不调用模型，`missing=[]`、`model=usage=null`。

## 4. 验收标准

后端用例在 `backend/tests/test_read_bilingual.py`（真实 PostgreSQL、真实解析块、本地假模型）；浏览器用例在 `web/e2e/read-bilingual.spec.ts`。

| ID | Given / When / Then | 用例 |
| --- | --- | --- |
| B1 | member GET 已解析版本：`items` 与当前解析块按 `seq` 一一对应，`source` 等于块原文，无译文时 `translation=null`、`state=untranslated`，进度计数正确，`complete=false`，响应头 `Cache-Control: private, no-store` | `test_b1_blocks_are_aligned_in_order_and_missing_text_stays_missing` |
| B2 | viewer 可 GET、不可 POST；非成员 404；错误版本/别的文献下的版本 404；同一文献换版本后各自返回自己的块与原顺序 | `test_b2_viewers_read_strangers_and_other_versions_see_nothing` |
| B3 | member 生成：只发生一次 `translate` 调用，模型收到带编号的原文与目标语言；所有块变为 `current`，`complete=true`；`created_at` 为 UTC；再次 POST 与 GET 不调用模型；重新解析后按内容哈希复用且块 ID 已更新 | `test_b3_generation_is_numbered_stored_and_reused`、`test_b3_a_new_parse_reuses_translations_by_content` |
| B4 | 术语未变时不调用模型；命中术语的块在术语改动后变 `stale`（旧译文保留、`complete=false`），其余块不受影响；再次生成只发受影响的块并恢复 `current` | `test_b4_glossary_terms_are_reused_and_changes_mark_blocks_stale` |
| B5 | 模型只回部分编号：可用译文存下，其余进 `missing`、`state=untranslated`、`complete=false`；全部不可用时 502 `model_bad_output`，不写任何译文 | `test_b5_a_partial_reply_reports_the_blocks_it_missed` |
| B6 | 未解析版本 `parsed=false`、`items=[]`、`complete=false`；空白块 `no_text`、不发送给模型；其余块可生成，完成后 `complete=true` | `test_b6_unparsed_empty_and_blank_blocks_have_honest_states` |
| B7 | `offset/limit` 只截取 `items` 且 `progress` 覆盖全版本；越界参数 422；单次生成受输出预算限制，剩余块留在 `untranslated`，下一次继续 | `test_b7_pages_are_bounded_and_batches_leave_the_rest_for_next_time` |
| B8 | 中英译文按语言分开存储与返回；两次生成各用对应目标语言，互不覆盖 | `test_b8_languages_are_separate` |
| B9 | 归档项目仍可 GET/POST；两个响应都带私有缓存头；`created_at` 为 UTC | `test_b9_an_archived_project_still_translates_privately` |
| BW1 | 浏览器：打开全文双语，4 行按序显示；生成后全部有译文、进度为 4/4、部分提示消失；刷新不再次调用模型 | `B-1` |
| BW2 | 浏览器：模型只回一块时，其余显示「未翻译」并提示缺失；viewer 能看但没有生成按钮与隐私提示 | `B-2` |
| BW3 | 浏览器：模型失败显示中文错误，块仍为「未翻译」，不编造译文 | `B-3` |
| BW4 | 浏览器：译文中的标记按文本显示，不执行 | `B-4` |

## 5. 技术决策、风险与限制

- **复用而非复制**：`api/translations.py` 抽出 `translate_blocks`，页面翻译与全文生成共用缓存、术语指纹、预算和台账；`api/bilingual.py` 只负责分组、状态与分页。
- **不编造**：`translation` 只可能来自 `block_translations.text`；缺失与无文本是显式状态，前端显示「未翻译」「无可翻译文本」。
- **扫描件/无文本块**：没有文本层的页只产生 `no_text`（或根本没有块），不会被发送给模型，也不显示为已翻译。
- **长文档**：接口按 `limit` 分页（默认 200，最大 500），进度覆盖全篇；前端逐页抓取后再渲染。很长的文档会发多次 GET，且表格一次性渲染，尚未虚拟化。
- **术语表变化**：沿用 014 的指纹规则；只有命中变更术语的块标 `stale`，生成时只重译这些块。子串匹配的已知误差（`net` 命中 `network`）同样存在。
- **计数口径**：`translatable` 不含纯空白块；`complete` 同时要求 `untranslated` 与 `stale` 为 0。`stale` 不计入 `current`，避免把旧译法说成最新。
- **并发**：同一内容哈希的并发写入仍按 012 的 `ON CONFLICT` 保留先到者。
- **未验证**：真实模型下的长文、扫描件混排和术语大面积变更只由本地静态检查与假模型用例覆盖，远端 PostgreSQL/Chromium 执行待补。

## 6. 实施计划与完成定义

1. 规格（本文）、`specs/README.md` 登记、`REQUIREMENTS.md` 标「进行中」。
2. 抽取 `translate_blocks`，保持 012 接口行为不变。
3. `api/bilingual.py`、末尾追加的 schemas、注册路由。
4. `backend/tests/test_read_bilingual.py` B1–B9。
5. `BilingualView` 组件、阅读器「PDF 阅读 / 全文双语」切换、语言与权限状态。
6. `web/e2e/read-bilingual.spec.ts` 与假模型 `translate_all` 模式。
7. 本地静态检查：`compileall`、`pyflakes`、`scripts/check_requirements.py`、`npx tsc --noEmit`、`git diff --check`。

**完成定义**：B1–B9、BW1–BW4 有可执行用例；本地静态检查通过；远端 PostgreSQL 与 Chromium 执行通过后，`READ-07` 才可改为「完成」并补第 7 节证据。

## 7. 验收证据

### 7.1 本地静态检查（本轮）

- `python -m compileall backend/researchos backend/tests`：通过。
- `pyflakes` 检查改动的 Python 文件：通过。
- `python scripts/check_requirements.py`：通过（需求映射无缺失）。
- `cd web && npx tsc --noEmit`：通过。
- `git diff --check`：通过。
- 未执行 pytest、Playwright、alembic 或真实数据库；B1–B9、BW1–BW4 的状态为「用例已写，待执行」。

### 7.2 未验证与限制

- 真实模型上的长文生成、扫描件混排、术语大面积变更没有实测。
- 前端一次性渲染全部块，未做虚拟滚动；超长文献的浏览器性能待验证。
- `offset/limit` 只裁 `items`，`progress` 每次全量扫描；十万级块以上的性能未测。
