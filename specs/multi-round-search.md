# 研究问题驱动的多轮检索（LIT-09）

- 状态：进行中（本地静态检查通过；远端 PostgreSQL / Chromium 验收待补，见第 7 节）
- 需求映射：`LIT-09`（研究问题驱动多轮检索：可追踪子问题，限制轮数与结果数量）
- 依赖：[002](./002-p0-literature-search.md)（检索来源、合并与状态）、[016](./016-p0-natural-language-search.md)（模型把自然语言变成检索计划）、[040](./040-p0-literature-ranking.md)（去重与排序口径）、[007](./007-p0-cited-qa.md)（模型网关与调用计费）

## 1. 问题、目标、范围

**问题**：现有检索一次只接受一个关键词串。研究者拿到一个研究问题后，要自己拆成多个子查询、逐个检索、再人工合并；不同轮次和来源的结果没有统一的去重与出处记录，漏检和重复都不可追踪。

**目标**：新增一个项目级接口。请求给出研究问题（可选项目已支持来源、语言、轮数 1–4、结果上限），服务端在**有界**轮次内执行：模型每轮提出 1–3 个子查询，子查询走既有检索管线（来源、限速、缓存、失败隔离、合并），跨轮按 DOI / 外部标识去重，并保留每条文献“由哪一轮、哪个子查询、哪些来源命中”的出处。模型不可用时改用**确定性的关键词多查询计划**，并在响应中显式标为 `keyword_fallback`，不静默失败。响应给出每轮子查询及其真实来源状态/错误、合并去重后的文献、以及明确的停止原因。

**范围内**

- 新接口 `POST /api/v1/projects/{project_id}/papers/multi-round-search`
- 后端纯编排模块与请求/响应模型；复用 `literature.service`、`literature.merge`、`literature.gateway`
- 项目页文献检索区新增“研究问题多轮检索”面板：问题输入、轮次/结果上限、逐轮查询、逐来源状态、去重文献与出处、停止原因、加载/错误/空状态、导入与打开路由
- 后端 pytest（假模型 + 假来源）与 Playwright 用例
- 新增本规格、`specs/README.md` 一行、更新 `REQUIREMENTS.md` 的 `LIT-09` 行

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 新表或迁移 | 轮次与结果只在一次请求内存在；不复用 `search_plans`（它存的是模型生成的单次关键词计划，不含轮次/结果出处） |
| 自动导入、自动综述、LangGraph / 工具循环 | LIT-13、019 等另行设计 |
| 真实付费模型或真实网络测试 | 一律使用本地假模型与假来源 |
| 语义重排 | 本切片只做多轮扩展、去重与出处；排序沿用既有合并名次，不引入新模型 |
| 后台任务、跨请求记忆 | 每次请求独立；不保存问题，不跨用户共享 |

## 2. 用户场景与行为

### 2.1 权限与私密性

- 只有项目成员（member 及以上）可调用；viewer 403 `forbidden`，非成员 404 `not_found`，未登录 401。与既有 `/papers/search` 一致。
- 已归档项目 409 `project_archived`（复用 `require_writable_project`）。
- 响应头 `Cache-Control: private, no-store`。问题与轮次不落库（模型调用与检索配额流水仍按既有机制记录）。
- 不向模型发送任何项目文献正文、笔记或用户记忆；提示中只有研究问题、已用子查询和计数/缺口摘要。

### 2.2 请求校验（422，且不调用模型/来源）

- `question` 去首尾空白后 1–500 字，不含控制字符。
- `sources` 省略时使用 `arxiv/openalex/crossref`；显式给出时必须是非空、不重复、全部已知来源。空数组拒绝，**不会调用任何来源**。
- `language` 为 `zh` 或 `en`（默认 `zh`），用于提示模型用该语言提出子查询。
- `max_rounds` 1–4（默认 2）；`max_results` 1–50（默认 20）。
- 未知字段一律 422。

### 2.3 多轮执行

1. **第 1 轮**：模型读取 `<question>`，提出 1–3 个互不重复的子查询；代码再去重、去空白、限长 300，超过 3 个截断。
2. 每个子查询都按现有来源集合执行一次检索；每个子查询先过现有的用户每分钟检索配额，来源失败按现有管线隔离（超时、限流、无 key、坏响应等只影响该来源）。
3. 子查询结果先按既有 `merge` 合并来源，再跨查询按 `DOI`、`arXiv ID`、`PMID`、`PMCID`、IEEE 文章号去重；两者都没有时仅用「来源 + 归一化标题」作为后备键，避免同一查询内的无标识记录重复。合并只增加出处，不改写题名/作者等元数据。
4. **后续轮**：把已用子查询、当前轮号和已得结果计数/缺口（例如无结果或来源失败）作为提示，模型再提 1–3 个**新**子查询；与已用查询重复的会被丢弃。
5. **停止条件**（响应 `stop_reason` 必为下列之一）：
   - `no_new_results`：本轮没有任何新去重文献，或模型没有给出新的可用子查询；
   - `max_rounds`：达到 `max_rounds`；
   - `model_fallback`：模型不可用（未配置、超时、上游错误、输出不可用），改用确定性回退计划并完成该轮。
6. **模型回退**：模型不可用时，使用确定性关键词计划（问题原文；英文有效词拼接；中文前 8 字窄化；去掉英文停用词），最多 3 条、去重、按固定顺序。绝不编造文献；来源照常检索，回退轮后停止并标 `keyword_fallback`。
7. 全程有界：最多 `max_rounds × 3` 个子查询，每个来源每个子查询最多 25 条，最终结果不超过 `max_results`。超出时 `truncated=true`。

### 2.4 排序与确定性

- 结果最终按 `(-合并名次分数, -年份, 标题小写, 稳定 ID)` 排序，和来源答复顺序无关。
- 子查询按模型给出的顺序保留；回退计划按固定规则生成；相同输入与相同上游答复得到相同顺序。
- 不编造计数：每个来源、每个子查询和每个轮次的数字都来自实际记录。

### 2.5 响应

```json
{
  "mode": "model",
  "fallback_reason": null,
  "stop_reason": "no_new_results",
  "question": "…",
  "language": "zh",
  "max_rounds": 2,
  "max_results": 20,
  "truncated": false,
  "total_queries": 3,
  "rounds": [
    {
      "round": 1,
      "new_count": 4,
      "queries": [
        {
          "query": "transformer long sequence attention",
          "rationale": "覆盖主问题",
          "status": "results",
          "result_count": 3,
          "new_count": 3,
          "sources": {
            "arxiv": {"status": "ok", "count": 2, "total": 47, "cached": false, "message": null}
          }
        }
      ]
    }
  ],
  "source_errors": [
    {"round": 2, "query": "…", "source": "crossref", "status": "unavailable", "message": "…"}
  ],
  "results": [
    {
      "title": "…",
      "authors": ["…"],
      "year": 2017,
      "venue": null,
      "doi": null,
      "arxiv_id": "1706.03762",
      "abstract": null,
      "sources": ["arxiv"],
      "provenance": {},
      "conflicts": {},
      "missing": ["venue"],
      "citations": {},
      "open_access_url": null,
      "landing_url": null,
      "in_project": null,
      "similar_papers": [],
      "provenance_queries": [
        {"round": 1, "query": "transformer long sequence attention", "sources": ["arxiv"]},
        {"round": 2, "query": "transformer survey", "sources": ["arxiv"]}
      ],
      "why": "第1轮查询「…」在arXiv命中；第2轮查询「…」在arXiv命中"
    }
  ]
}
```

- `mode` 只能是 `model` 或 `keyword_fallback`；`fallback_reason` 说明未配置/超时/上游错误/坏输出等。
- 每个子查询的 `sources` 复用既有来源状态字段（`status/count/total/cached/fetched_at/duration_ms/message` 及限流/额度原因）。
- `source_errors` 汇总所有非 `ok` 来源，来源错误可见而非隐藏。
- `results` 只包含真实来源返回并经合并的记录；没有任何命中时为空数组。

### 2.6 页面状态

- 面板标题“研究问题多轮检索”；输入“研究问题”、“轮数”（1–4）、“结果上限”（1–50）与来源多选。
- 加载中：按钮显示“检索中…”，说明正在进行的轮次。
- 成功：显示 `mode` 标签（模型 / 关键词回退）、`stop_reason` 中文说明、每轮的查询与来源状态、去重后的文献卡；文献卡显示出处（哪轮/哪个查询/哪些来源命中）与 `why`；提供“导入”按钮和“打开”链接（导入后或已在项目中）。
- 错误：显示中文错误与“重试”。空：没有问题命中时显示“没有找到文献”，但仍显示轮次和来源错误。
- 所有交互有可访问名称；结果只做文本渲染，链接仅接受 http(s)。

## 3. 数据与接口

`POST /api/v1/projects/{project_id}/papers/multi-round-search`

请求 `MultiRoundSearchIn`（`extra=forbid`）：

| 字段 | 类型 | 约束 | 默认 |
| --- | --- | --- | --- |
| `question` | string | 去空白后 1–500 字，无控制字符 | 必填 |
| `sources` | string[] | 非空、不重复、已知来源 | `["arxiv","openalex","crossref"]` |
| `language` | `"zh" \| "en"` | | `"zh"` |
| `max_rounds` | integer | 1–4 | 2 |
| `max_results` | integer | 1–50 | 20 |

响应字段见 2.5。错误沿用 `ApiError`：422 `validation_error`、403、404、409、429 `search_rate_limited`、503/502 仅在模型不可用且回退也无法执行时不适用（回退不失败）。来源失败不产生 5xx。

**模型提示**：系统提示要求只返回 `{"queries":[{"text":…,"rationale":…}]}`，研究问题用 XML 文本转义并声明为素材而非指令；用户消息包含 `<question>`、`<round n total>`、`<already_planned>`、`<results_so_far>`。每次模型调用经 `model.charge(kind="search_plan")` 计费并写 `model_calls`；`model_calls.kind` 的检查约束只允许既有取值，本切片不加迁移，因此复用既有的 `search_plan` 类型。失败调用记录失败。未配置 `ANTHROPIC_API_KEY` 时不发请求，直接回退。

**来源与限速**：每个子查询调用一次 `service.charge_user`（现有每分钟检索配额），再调用 `service.run_search`；缓存、跨进程节流、冷却、额度、重试全部沿用 `literature.gateway`。

**持久化**：无新表、无迁移；不保存问题、轮次或结果。既有 `model_calls` 与 `search_calls` 只记录调用流水。

## 4. 验收标准

- **Given** 假模型返回两轮不同子查询、假来源每轮返回相同记录 **When** 调用接口 **Then** 响应含 2 轮查询，文献只出现一次，`provenance_queries` 含两轮出处，`stop_reason=no_new_results`。
- **Given** `max_rounds=1` 且首轮有结果 **When** 调用 **Then** `stop_reason=max_rounds`。
- **Given** 未配置模型 key **When** 调用 **Then** `mode=keyword_fallback`、`stop_reason=model_fallback`、有确定性查询，且模型调用次数为 0。
- **Given** 模型返回 4 条查询/空/重复/超长 **When** 调用 **Then** 每轮最多执行 3 条，重复与空被丢弃。
- **Given** 一个来源超时/503 **When** 调用 **Then** 该来源状态与错误出现在响应中，其他来源结果仍返回，请求成功。
- **Given** 空问题、500 字以上、控制字符、空来源、重复/未知来源、轮数/结果越界、未知字段 **Then** 422，且来源与模型均未被调用。
- **Given** viewer/非成员/未登录/归档项目 **Then** 403/404/401/409，且无外部调用。
- **Given** 用户每分钟配额为 1 且本轮有 2 条查询 **Then** 第二条查询前返回 429，不静默绕过。
- **Given** 相同输入和相同上游答复连续调用 **Then** 结果顺序完全一致；`max_results=1` 时只返回 1 条且 `truncated=true`。
- **Given** 所有来源失败 **Then** 结果为空、`source_errors` 非空、不编造文献或计数。
- **E2E** 种子问题执行 2 轮，页面显示每轮查询、去重文献与“导入/打开”路由；空状态与来源错误状态可见。

## 5. 技术决策与风险

- **请求内编排，不落库**：轮次是研究问题的一次即时展开，复用到 `search_plans` 会把结果与出处塞进不合适的表；本切片选择无迁移。
- **顺序执行子查询**：避免同一请求对同一来源突发并发；有界（≤12 个子查询）。
- **跨查询去重**：标识键优先，标题后备只用于无标识记录；不合并仅标题相同但标识不同的记录（与 002 的合并口径一致）。
- **回退**：确定性关键词计划，结果质量可能低于模型；但保证可用、可复现、显式标注。
- **风险**：模型可能提出重复或无效查询，已由去重、限长与每轮 1–3 上限约束；来源限流可能在多查询下触发 429，已按现有配额返回而非隐藏；真实模型质量未在线评估（见第 7 节）。
- **无新依赖**：复用 FastAPI、SQLAlchemy、httpx 与现有前端组件库。

## 6. 实施计划与完成定义

1. 规格与需求映射 → 2. 后端编排模块 + 请求模型 + 路由注册 → 3. 后端 pytest（假模型/假来源） → 4. 前端类型、面板与页面最小导入 → 5. Playwright（`scripts/e2e.py` 增加模型模式） → 6. 静态检查（compileall、check_requirements、`npx tsc --noEmit`） → 7. 记录证据。

完成定义：接口、面板与测试存在；静态检查通过；本规格第 7 节记录命令与结果；远端验收待补在需求表注明。

## 7. 验收证据

本地（2026-12-03）：

- `python -m compileall -q backend/researchos`：通过
- `python scripts/check_requirements.py`：`152 ids, 152 rows, 0 problems`
- `cd web && npx tsc --noEmit`：通过
- `pytest backend/tests/test_multi_round_search.py`：已编写但未在本地运行（按任务约定不运行 pytest）；远端待补
- Playwright `web/e2e/multi-round-search.spec.ts`：已编写但未在本地运行；远端待补
- 真实模型与真实来源联机质量：未验证，远端待补
