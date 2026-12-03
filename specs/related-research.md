# 相关研究：同作者、同主题与关键论文

关联开发文档的 `LIT-12`。读者需要从项目文献出发，按作者、主题和参考文献得到可核对的候选论文，并看到每条推荐的理由。推荐按需计算，不新增持久化表。

## 1. 问题与范围

- 目标：在文献详情页显式点击后，用 OpenAlex 公开元数据生成最多约 30 条候选，分三组展示：
  1. `same_author` 同作者其他论文；
  2. `same_topic` 同主题高被引；
  3. `key_reference` 关键论文（本切片取“参考文献中 OpenAlex 被引次数最高者”）。
- 非目标：不做作者消歧服务、不下载全文、不把候选自动导入项目、不持久化外部事实、不做语义相似推荐。“同方法”在本切片用 OpenAlex `primary_topic` 近似，未做方法名抽取。
- 不新增数据库迁移。候选每次按需查询，复用既有 OpenAlex 缓存、限速、429 冷却、用户额度与响应大小限制。

## 2. 用户场景与权限

- 项目的查看者（viewer）及以上角色在文献详情点击「查找相关研究」。只读推荐对已归档项目同样可用。打开文献不会查询上游。
- 只有文献元数据已有合法公开 DOI 或 OpenAlex ID 时才有查询入口。缺标识时接口返回 `422 public_identifier_required`，且不访问上游。
- 非项目成员访问项目返回 404；其他项目的文献在该项目路径下返回 404；未登录返回 401。本接口是只读推荐，允许 viewer（与引文网络的“成员及以上”不同，差异记录在 §5）。
- 加载中显示「正在查找相关研究…」；失败显示统一错误；无结果时按组显示空状态；来源部分失败时其余组仍展示，并保留来源状态。

## 3. 接口

`GET /api/v1/projects/{project_id}/papers/{paper_id}/related-research` 无请求体和查询参数。先完成鉴权与项目可见性检查，再检查标识，最后扣减一次 OpenAlex 用户额度并发起上游请求。

上游请求只包含固定源地址、公开标识符（DOI 或 OpenAlex ID）以及字段名、过滤器、排序和分页参数。不会发送项目名、私有标题、章节、笔记、PDF 内容、用户或工作区标识。

查询顺序与契约：

1. 中心文献：`GET /works/doi:{doi}` 或 `/works/{openalex_id}`，`select` 含 id、doi、title、publication_year、authorships、cited_by_count、primary_location、primary_topic、locations、referenced_works、referenced_works_count。按 DOI 查询时，主 DOI 或上游 `locations[].doi` 必须与项目文献的公开 DOI 一致；按 OpenAlex ID 查询时必须与返回 id 一致，否则视为不可用中心文献，不生成候选。
2. 同作者：使用中心文献 `authorships[].author.id`（`A…`），过滤器 `authorships.author.id:A1|A2…`，不使用姓名匹配。最多取前 10 个作者 ID 组成过滤器。候选按 `cited_by_count:desc` 排序。理由中的作者名取自中心文献同一 `authorships` 的 `author.display_name`。
3. 同主题：使用中心文献 `primary_topic.id`（`T…`），过滤器 `primary_topic.id:T…`，按 `cited_by_count:desc` 排序。缺失 primary topic 时该组为空并说明。
4. 关键论文：使用中心文献 `referenced_works` 中首批有效 OpenAlex 工作 ID（最多 30 个，剔除自身与非法 ID），以 `filter=openalex:W1|W2…` 批量补元数据并按 `cited_by_count:desc` 取最高者。中心文献没有参考文献标识时该组为空。这是本切片选定的唯一解释；不额外查询“引用中心主题的高被引工作”。若 `referenced_works_count` 大于实际取用的 ID 数，响应报告该窗口截断。

每组最多 10 条（`limit`）。`truncated` 表示上游 `meta.count` 大于本次实际取用的条数。上游的额外记录、重复 ID、自环和无法识别的 ID 忽略。候选按 OpenAlex ID 去重并合并理由：同一候选可属于多组，`buckets` 列出全部组，`reasons` 合并全部人类可读理由（组理由 + 「被引 N 次」）。响应顶层 `items` 是去重后的候选。

响应结构：

```json
{
  "source": "openalex",
  "status": "ok",
  "message": null,
  "limit": 10,
  "root": {"id": "W1001", "title": "...", "doi": "...", "author_ids": ["A..."], "topic": {...}},
  "items": [
    {
      "openalex_id": "W2003", "title": "...", "authors": ["..."], "year": 2020,
      "venue": "...", "doi": "10.1234/x", "cited_by_count": 500,
      "url": "https://openalex.org/W2003",
      "buckets": ["same_topic", "key_reference"],
      "reasons": ["同主题：Deep learning", "关键参考文献", "被引 500 次"]
    }
  ],
  "buckets": [
    {
      "key": "same_author", "label": "同作者其他论文",
      "status": "ok", "count": 2, "total": 25, "fetched": 4,
      "considered": 4, "truncated": true, "message": null,
      "items": ["...同 items 中属于该组的对象..."]
    }
  ]
}
```

`buckets[].items` 与 `items` 中的对象内容一致；各组的 `count` 是该组包含的去重候选数。中心文献不可用时返回 `root: null`、空 `buckets` 与真实来源状态。单个组的失败不阻断其他组。

## 4. 验收标准

- S1 有效 DOI 的中心文献返回三组；同作者组的上游过滤器使用 `A…` 作者 ID，请求行不出现作者姓名或私有标题。同作者理由显示 OpenAlex `display_name`。
- S2 中心文献按 OpenAlex ID 或 DOI 与数据库论文核对，根论文自身（同 OpenAlex ID 或同 DOI）不出现在任何组。
- S3 同时出现在多组的候选只在顶层 `items` 出现一次，`buckets` 与 `reasons` 合并；各组 `items` 展示同一合并对象。
- S4 上游 `meta.count` 超过本次取用条数时 `truncated=true` 并保留 `total`；单组 429/503 或响应不可用时该组 `status` 如实报告，其他组仍返回。
- S5 无 DOI/OpenAlex ID 返回 422 `public_identifier_required`；非成员 404；跨项目 404；未登录 401；这些情况不访问上游。viewer 返回 200。
- S6 浏览器：打开文献不自动请求；点击「查找相关研究」后显示三组、理由、外部 `doi.org` 链接和截断说明；请求数在加载后保持稳定。

## 5. 技术决策与风险

- 复用 `gateway.call_source`、OpenAlex 缓存键、跨进程限速与额度；不新表、不迁移。`search_cache` 保存的规范化记录新增可选作者 ID 与主题字段，旧缓存 JSON 缺少这些键时按空值读取。
- 按作者 ID 过滤，绝不按姓名合并；同名不同作者即使显示名相同也保持独立。
- 关键论文取“参考文献中高被引者”，因为 `referenced_works` 与中心文献同一次查询返回，成本最低；不声称覆盖全部参考文献，只覆盖首批 30 个有效 ID。
- 只读推荐允许 viewer，但仍扣减一次 OpenAlex 用户额度，并沿用来源限速与冷却。这是与 `citation-network`（要求 member 且为 POST）的有意差异；如后续统一权限，需同时更新两份规格。
- 风险：OpenAlex `primary_topic` 覆盖有限；作者 ID 可能把机构合并错误带到候选；高被引偏置。界面与响应只陈述上游事实，不补造缺失字段。

## 6. 实施计划

1. 新增请求构造与解析：OpenAlex 相关研究根文献、作者/主题/参考文献候选。
2. 新增 `related_research` 计算模块：三组、去重合并理由、截断与来源状态。
3. 新增 GET 路由、权限与标识校验。
4. 新增面板并挂到文献详情页，新增后端契约测试与 Playwright 用例。
5. 运行本地静态检查与契约脚本；远端 pytest/Playwright 由协调方执行，本节记录待验证项。

## 7. 验收证据

本地已执行（2026-12-03，未启动数据库、未运行 pytest/Playwright）：

- `python -m compileall -q backend`：通过。
- `cd web && npm run typecheck`：通过（`tsc --noEmit` 无输出，退出码 0）。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`。
- `python scripts/spec_graph.py --check`：退出码 1；仅输出既有提示 `graph: unfinished features without follow-up: HOME-07`，与本次改动无关（本次未改任务图；LIT-12 已被任务图中的未完成节点覆盖）。
- 纯解析脚本读取四个新 OpenAlex 替身文件：根文献 1 条（4 个有效参考文献标识），作者组 4 条/上游 25，主题组 3 条/上游 3，参考文献组 4 条/上游 4。
- 纯契约脚本以替身 gateway 运行真实 `related_research.load`：三组顺序与过滤器（`authorships.author.id:A1001|A1002`、`primary_topic.id:T10001`、`openalex:W3001|W3002|W3003|W2003`）正确；根论文 W1001 与同名异作者 W2004 被排除；顶层 6 条候选唯一，W2001 合并 `same_author`/`same_topic` 且理由顺序为「同一作者（Jane Doe）、同主题：Deep learning、被引 50 次」，W2003 合并 `same_topic`/`key_reference`；作者组 25 条上游总数报告截断。

待远端验收（协调方执行）：

- `python -m pytest -q tests/test_related_research.py tests/test_citation_network.py tests/test_literature_search.py`；
- Playwright `literature.spec.ts` 新增相关研究用例；
- 真实 OpenAlex 上的作者/主题/参考文献窗口、429 与额度行为。远端验收完成前 LIT-12 只标“进行中”。
