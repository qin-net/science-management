# EXTRA-03：代码、数据集与会议来源

## 实现选择

| 来源名 | 真实上游 | 说明 |
| --- | --- | --- |
| `github` | GitHub REST `GET /search/repositories` | 只检索公开仓库题录，不抓取 HTML，不执行代码。默认不发送令牌；可选 `GITHUB_TOKEN` 只提高限流额度。`SEMANTIC_SCHOLAR_API_KEY` 明确不复用。 |
| `zenodo` | Zenodo REST `GET /api/records`，`type=dataset` | 返回数据集的题录、作者、年份、DOI 与落地页，不下载数据文件。 |
| `conference` | OpenAlex `GET /works`，`filter=type:proceedings-article` | 不新增外部依赖，复用既有 OpenAlex 适配器、解析器、缓存、额度与超时；结果来源标记为 `conference`。 |

选择理由：GitHub 与 Zenodo 的公开 REST 接口都是无密钥 JSON，形状简单且无需抓取页面；会议视图用 OpenAlex 避免再引入一个会议数据库。三者都沿用现有 `fetch()` 的 2 MiB 响应上限、连接/总超时、重试与 PostgreSQL 限速锁，不会在无超时的情况下访问网络。

## 兼容性与验证

- `SearchIn.sources`、`MultiRoundSearchIn.sources` 与 Radar 的保存范围校验都从 `SOURCES` 读取，因此自动接受三个新名字。
- 默认来源仍是 arXiv、OpenAlex、Crossref；新来源必须显式选择，不改变既有检索成本。
- `github`、`zenodo` 与现有 `dblp` 一样不接受年份范围；校验在任何上游请求前返回 422。`conference` 支持年份。
- `GET /api/v1/projects/{project_id}/literature-sources` 返回确定性的来源可用性报告（不访问网络，viewer 可读）；IEEE 未配置 key 时报告 `ieee_api_key_missing` 并保持显式 `unavailable`，不产生假结果。
- 测试使用 `tests/fake_upstream.py` 的本地真实 socket 假上游；新增 `/github/search/repositories` 与 `/zenodo/api/records` 路由。会议视图请求 `/openalex/works`，测试检查其 `filter`。
- 生产默认 URL 由 `GITHUB_API_BASE_URL`、`ZENODO_BASE_URL` 环境变量覆盖（默认官方地址），未改动 `config.py`。

## 已知限制

- GitHub 未认证搜索的配额很低，因此使用 6 秒发送间隔；达到配额时按现有 gateway 的 429 冷却逻辑如实显示。
- Zenodo 与 GitHub 的题录不是论文元数据；它们不参与按 DOI/arXiv 的既有合并优先级，但在仅选择该来源时会作为回退字段显示。
- 会议视图共享 OpenAlex 额度与锁；其配额状态记录在 `conference` 自己的 `source_state` 行，不与 `openalex` 行的余额合并。
