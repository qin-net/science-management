# IEEE Xplore 与 ACM Digital Library 来源（LIT-07）

- 状态：进行中。实现与静态检查完成，后端 pytest 与 Chromium 用例已写入但未在本轮执行；远端验收待补。
- 需求映射：`LIT-07`。IEEE/ACM 只作为显式选中的来源，省略 `sources` 时仍只请求 arXiv、OpenAlex、Crossref。
- 依赖：`specs/002-p0-literature-search.md` 的来源网关、缓存、去重合并、每用户上限与来源状态；`specs/dblp-source.md` 的按需来源模式。

## 1. 问题、目标、范围

**问题**：IEEE 和 ACM 是计算机与工程领域的主要出版方，但正文与页面受机构订阅限制。直接抓取页面既违反站点条款，也无法区分“没有权限”和“没有命中”。

**目标**：在项目文献检索和文献雷达中提供两个显式来源：

- `ieee`：调用 IEEE Xplore 官方 Metadata API，只取元数据；key 缺失时明确报告不可用，绝不静默跳过或伪造结果。
- `acm`：不调用 ACM 页面或非公开接口，而是用已有的 Crossref 元数据接口筛选 ACM DOI 前缀 `10.1145/`，把结果标注为 ACM Digital Library 视图。

**范围内**

- IEEE Xplore Metadata API 的搜索请求、JSON 解析、字段标准化与外部标识 `ieee_id`
- ACM DOI 前缀视图、结果来源标注、与 Crossref 同 DOI 的去重合并
- 来源状态：成功、缺 key、未授权、限流、超时、坏响应；沿用缓存、跨进程限速与 429 冷却
- 项目文献页与雷达的来源选择、不可用原因、许可说明与外链

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 抓取 IEEE Xplore 或 ACM Digital Library 的 HTML 页面 | 站点条款不允许；机构授权也不等于允许自动化抓取 |
| 下载或代理 IEEE/ACM 的订阅 PDF | 只保存元数据与原页外链；用户凭机构权限在出版方站点打开 |
| 用 IEEE/ACM 专属的全文检索 API | 本切片只验证元数据接口；全文权限与机构身份接入另立任务 |
| 新的数据库表或迁移 | 复用 `search_cache`、`source_state` 与现有记录字段 |
| 未选择时预先查询 IEEE/ACM | 与既有来源一致，只有用户显式选择才发起外部请求 |

## 2. 用户场景与行为

### 2.1 权限与调用时机

检索沿用现有权限：项目 member/owner/admin 可发起，viewer 403，非成员 404，归档项目 409；这些情况都不会产生上游请求。`sources` 省略时仍只有三个默认来源。IEEE 与 ACM 只有在用户勾选后才加入请求。

### 2.2 IEEE Xplore

```
选择 ieee → 有 IEEE_API_KEY?
  否 → 返回 unavailable / reason=ieee_api_key_missing（0 次请求，0 条结果）
  是 → 缓存命中? → 是: 直接用
        否 → 冷却中/未到间隔? → 是: 记录状态，不发请求
        否 → GET /api/v1/search/articles?apikey=…&format=json&querytext=…&max_records=…
             → 解析 articles / total_records → 缓存
```

- 请求参数固定为 `apikey`、`format=json`、`querytext`、`max_records`（即本次 `limit`，最多 25）、`start_record=1`。起始/截止年份分别映射为 `start_year`、`end_year`。
- IEEE 的 key 按官方接口要求放在查询参数里，不能像 OpenAlex 那样只放请求头。应用不把 URL 写进日志：`configure_logging` 将 `httpx`/`httpcore` 的日志级别压到 WARNING，错误消息与响应只包含来源名和状态，不回显 key。
- 只读取标题、作者、年份、出版场所、DOI、摘要与 `article_number`。主链接优先用响应中的 `html_url`，否则由合法的 `article_number` 构造 `https://ieeexplore.ieee.org/document/{n}`。响应中的 `pdf_url` 不当作开放获取信号。
- `article_number` 保留为 `ieee_id`，结果页显示 IEEE 编号与来源页面。

### 2.3 ACM Digital Library 视图

- `acm` 是一个来源视图，不是新的抓取器：请求 Crossref `/works`，固定过滤器 `prefix:10.1145`，再叠加年份的 `from-pub-date` / `until-pub-date`。生产环境使用 `https://api.crossref.org`；测试用独立的本地替身路径。
- 解析后只保留 DOI 以 `10.1145/` 开头的记录，并把这些记录的 `source` 标为 `acm`。若上游无视过滤器返回非 ACM 记录，这些记录被丢弃；若只返回非 ACM 记录，则按 `bad_response` 处理，而不是把它们冒充成 ACM。
- 与同时选择的 `crossref` 结果按 DOI 合并为一条，`sources` 同时列出两个来源，`provenance` 保留实际提供字段的来源。这样既能看到 ACM 视图，也不会丢掉 Crossref 的原始归属。
- 界面在选中 ACM 时说明“记录来自 Crossref 的 10.1145 元数据，不抓取 ACM 页面”。

### 2.4 状态与界面

| `status` | 触发 | 行为 |
| --- | --- | --- |
| `unavailable` + `reason=ieee_api_key_missing` | 选择 IEEE 但未配置 key | 0 次请求，0 条结果，界面显示原因，不显示“返回 0 条” |
| `unauthorized` + `reason=ieee_api_key_invalid` | IEEE 返回 401 或 403 | 不重试，带原因，其他来源不受影响 |
| `rate_limited` | 429 | 不重试，按 `Retry-After` 写冷却 |
| `cooling_down` | 冷却期内再次请求 | 0 次请求，带 `until` |
| `timeout` | 超过来源超时 | 重试一次，仍失败则报告超时 |
| `bad_response` | 非法 JSON、缺少 `articles`、总数与记录矛盾 | 不抛 500，不写缓存 |
| `throttled` | 本地等待超过 `SEARCH_MAX_WAIT_SECONDS` | 0 次请求，不阻塞其他来源 |

界面复用现有来源徽标：非 `ok` 状态只显示原因，不显示伪造的计数；用户可以再次点击“检索”重试。失败状态不写缓存，重试会重新请求。

## 3. 数据与接口

### 3.1 配置

| 变量 | 默认 | 用途 |
| --- | --- | --- |
| `IEEE_API_KEY` | 空 | IEEE Xplore Metadata API 凭据；空即来源不可用 |
| `IEEE_BASE_URL` | `https://ieeexploreapi.ieee.org` | 官方主机；测试指向本地替身 |
| `ACM_BASE_URL` | `https://api.crossref.org` | ACM 视图使用的 Crossref 主机；测试指向本地替身 |

### 3.2 标准化记录

| 字段 | IEEE | ACM 视图 |
| --- | --- | --- |
| `source` | `ieee` | `acm` |
| `title` | `article_title`（兼容 `title`） | Crossref `title[0]` |
| `authors` | `authors.authors[].full_name` | Crossref `author` 的 given + family |
| `year` | `publication_year` | Crossref `issued` / `published` |
| `venue` | `publication_title` | Crossref `container-title[0]` |
| `doi` | `doi`（规范化小写） | Crossref `DOI`，仅 `10.1145/` |
| `abstract` | `abstract`（纯文本） | Crossref JATS 去标签后的纯文本 |
| `citations` | 不提供 | Crossref `is-referenced-by-count`，按 `acm` 口径展示 |
| `landing_url` | `html_url`，否则 IEEE 文档页 | Crossref `URL` |
| 外部标识 | `ieee_id = article_number` | DOI 本身 |

### 3.3 合并与去重

- 继续只按 DOI 与 arXiv ID 合并；IEEE 记录如带 DOI（`10.1109/…`）可与其他来源的同 DOI 记录合并。
- `ieee_id` 与 `pmid`/`pmcid` 一样作为记录级标识保留，合并结果暴露实际提供它的来源。
- IEEE/ACM 不改变默认来源顺序，也不改变 RRF 排序规则。

### 3.4 限速与缓存

- IEEE 使用独立跨进程咨询锁（与现有来源同机制），默认相邻请求间隔 1 秒；ACM 复用 Crossref 的咨询锁与从响应头学到的间隔。
- 两者都沿用响应体 2 MB 上限、来源超时、`search_cache` TTL 和 429 冷却。无需迁移。

## 4. 验收标准

测试方式：后端用例通过真实 HTTP 访问本地假上游（真实 socket），回放合成的 IEEE JSON 与 Crossref 形态 JSON；不访问真实 IEEE/ACM，不消耗真实 key。浏览器用例由 `scripts/e2e.py` 启动本地假上游，默认 `IEEE_API_KEY` 为空。

**IEEE**

- I1 Given 未选择 IEEE，When 检索，Then 请求只含三个默认来源，IEEE 0 次请求。
- I2 Given 选择 IEEE 且未配置 key，Then `status=unavailable`、`reason=ieee_api_key_missing`、`count=0`、`total=null`，0 次上游请求，响应不出现伪造结果或“返回 0 条”。
- I3 Given 配置 key，Then 请求路径 `/api/v1/search/articles`，参数含 `apikey`、`format=json`、`querytext`、`max_records`、`start_record=1` 及可选年份；结果标准化标题、作者、年份、场所、DOI、摘要、主链接与 `ieee_id`，第二次命中缓存。
- I4 Given key 有效，Then key 不出现在响应或应用日志中（假上游请求行是唯一不可避免的副本）。
- I5 Given 401 或 403，Then `status=unauthorized`、`reason=ieee_api_key_invalid`，不重试，其他来源照常返回。
- I6 Given 429，Then `rate_limited` 与 `retry_after`；冷却期内 `cooling_down` 且 0 次请求。
- I7 Given 超时，Then 重试一次后 `timeout`，不崩溃、不写缓存。
- I8 Given 非法 JSON、缺少 `articles`、总数与记录不一致、非 JSON 文档，Then `bad_response`、`count=0`，不抛 500，其他来源照常。

**ACM**

- A1 Given 未选择 ACM，Then 0 次请求。
- A2 Given 选择 ACM，Then 请求 Crossref `/works`，过滤器含 `prefix:10.1145`，年份映射为 `from-pub-date` / `until-pub-date`；返回结果全部为 `10.1145/` DOI，`source=acm`，外部记录被丢弃，`total` 不虚增。
- A3 Given ACM 与 Crossref 返回同一 DOI，Then 合并为一条，`sources` 同时列出两者，`provenance` 保留实际字段来源。
- A4 Given 上游返回的全部记录都不在 `10.1145/` 前缀下，Then `bad_response`，不冒充 ACM。
- A5 Given 空结果，Then `ok` 且 0 条，与“失败”区分。

**界面**

- J1 Given 默认测试环境（无 IEEE key），选择 IEEE 检索，Then 来源状态显示不可用与 `ieee_api_key_missing` 原因，没有结果或假计数；再次点击检索仍可重试且不产生 IEEE 请求。
- J2 Given 选择 ACM，Then 可以看到许可说明、`ok` 来源状态和带“ACM Digital Library”来源标注的种子记录，非 ACM 记录不出现；把 ACM 来源改为故障后原因可见，恢复后可重试成功。

## 5. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| IEEE 把 key 放在查询参数，容易进日志 | 关闭 httpx 的 URL 日志；错误与响应不回显参数；测试扫描响应、日志与请求行 |
| 未配置 key 被误当成“没有结果” | 独立 `unavailable` + `reason=ieee_api_key_missing`；服务层在发请求前返回，界面显示原因 |
| 401 与一般 5xx 混淆 | IEEE 401/403 映射为 `unauthorized`，不重试，提示检查 `IEEE_API_KEY` |
| 把 ACM 页面抓取当作接入 | 明确只使用 Crossref 的 `10.1145` 元数据；非 ACM 记录被丢弃或报坏响应 |
| Metal 代理或条目字段变化 | 防御性解析；缺字段保持未知；坏结构为 `bad_response`，不崩溃 |
| 机构订阅与全文权限 | 本切片只取元数据与外链，不代理订阅 PDF；未获授权时用户仍需在出版方站点登录 |
| ACM 视图与 Crossref 重复请求 | 两者各自使用缓存与 Crossref 咨询锁；合并按 DOI，来源仍可见 |

**未验证的假设**：真实 IEEE key 与真实 ACM 记录形态（本轮只用合成响应）；IEEE 的真实速率限制；ACM 记录在 Crossref 中的字段完整度。均需远端验收。

## 6. 实施计划与完成定义

1. 配置与类型：`IEEE_API_KEY`、IEEE/ACM 基础地址、`ieee_id` 与来源枚举。
2. 适配器：IEEE 请求/解析/错误分类；ACM 的 Crossref 前缀过滤与来源标注。
3. 网关：IEEE 咨询锁与间隔、ACM 复用 Crossref 限速、401 状态、缺 key 短路。
4. 合并：`ieee_id` 保留，ACM 与 Crossref 同 DOI 合并。
5. 前端：来源选项、不可用原因、许可说明与外链、错误可重试。
6. 测试：后端假 HTTP 用例、浏览器用例；更新规格、README、需求映射。

**完成定义**：第 4 节每条有自动化证据；后端用例不访问真实 IEEE/ACM；浏览器默认无 key 场景可复现；`IEEE_API_KEY` 与配置说明进入 `.env.example` 和 README；第 7 节记录实际执行结果。远端真实接口验收单独执行。

## 7. 验收证据

### 7.1 静态检查（本轮实际执行）

| 命令 | 结果 |
| --- | --- |
| `python -m compileall -q`（全部改动的 Python 文件） | 退出码 0 |
| `python scripts/check_requirements.py` | `requirements: 152 ids, 152 rows, 0 problems` |
| `npx tsc --noEmit`（web） | 退出码 0，无输出 |
| `python scripts/check_secrets.py` | `secrets: 456 files, 0 problems` |

按分工本轮未运行后端 pytest 与 Playwright；`.venv` 不在该 worktree 内，因此只做编译与类型检查。

### 7.2 已写入但未执行的自动化用例

- 后端：`backend/tests/test_ieee_acm.py`（缺 key、正常查询与请求参数、key 不泄漏、401/403、429 冷却、超时重试、坏响应、解析边界、ACM 前缀过滤与来源合并）。
- 浏览器：`web/e2e/literature.spec.ts` 中 “IEEE is explicitly unavailable…” 用例（默认无 key、原因可见、可重试、ACM 种子记录、故障与恢复）。
- 假上游：`backend/tests/fake_upstream.py` 新增 `/ieee/api/v1/search/articles` 与 `/acm/works`；夹具 `ieee-search.json`、`acm-search.json`。

### 7.3 未验证与已知限制

- 本轮按分工只运行静态检查，未运行 pytest 与 Playwright；远端 API 与 Chromium 验收待补。
- 真实 IEEE Xplore key、机构授权与真实响应字段未验证；真实 ACM/Crossref 前缀记录形态未验证。
- IEEE 的 key 必须出现在查询参数中，这是接口契约的已知暴露面；应用通过关闭 URL 日志降低泄漏风险，但本机代理或外部日志系统仍需自行脱敏。
