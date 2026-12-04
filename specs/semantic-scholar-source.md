# Semantic Scholar 文献检索

关联 `LIT-04`。项目文献检索和雷达可显式选择 Semantic Scholar。省略 `sources` 时仍只使用 arXiv、OpenAlex、Crossref。

## 接口和限制

- 调用 Graph API `/graph/v1/paper/search` 的第一页，沿用每来源最多 25 条的限制。使用 `query` 和 `limit`，按需发送 `year`。同年发送单一年份，两端年份都包含，单端范围使用 `2020-` 或 `-2020`。
- `SEMANTIC_SCHOLAR_API_KEY` 由服务端持有，通过 `x-api-key` 请求头发给 Graph API。留空使用公共额度。部署内跨进程间隔至少一秒，沿用限时、响应体限制、缓存和 429 冷却。公共额度由服务商共享，可能受限。上游错误以本地状态和消息表示。
- 读取标题、作者、年份、出版场所、DOI、arXiv ID 和独立的被引次数。主链接从 Graph API 稳定的 `paperId` 生成并标注来源。DOI 和 arXiv ID 沿用融合及标识符导入。当前不获取摘要或开放下载地址。
- 本接入用于经授权的项目内部研究。界面提供来源署名及 API 条款链接。包含 Semantic Scholar 的检索使用部署内排序，避免将该来源的数据发送至第三方嵌入服务。超出 API 协议授权范围的部署需向 AI2 取得相应许可。

## 验收

隔离替身覆盖默认三源、显式单源、限定年份、公共与请求头密钥、数据融合及来源、空结果、异常响应和跨请求 429 冷却。浏览器验证项目文献页和雷达均可选用并打开来源页面。这些验收不依赖真实配额或密钥。

远端候选 `7fb8f27` 在隔离数据库与回环假源完成上述 API 回归及 Chromium 单独来源场景。该场景断言选择 Semantic Scholar 后在本地排序。真实 NCBI、DBLP 与 Graph API 的在线配额、延迟和密钥仍在独立验证范围内。

参考 [Graph API](https://api.semanticscholar.org/api-docs)、[API 配额](https://www.semanticscholar.org/product/api) 和 [API 条款](https://api.semanticscholar.org/license/)。
