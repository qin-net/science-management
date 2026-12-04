# DBLP 计算机科学文献检索

关联 `LIT-06`。项目文献检索和文献雷达可显式选择 DBLP，支持单独检索和多源混合。省略 `sources` 时仍只使用 arXiv、OpenAlex、Crossref。

## 接口和限制

- 应用调用 DBLP 的公共出版物接口 `/search/publ/api`，使用 `q`、`format=json`、`h` 和 `c=0`。只读取第一页，沿用每源最多 25 条的上限。此接口未指定认证凭据，应用只发送公共检索词和现有服务标识。
- DBLP 文档未提供可依赖的日期范围参数。选择 DBLP 时，界面说明需要清除年份范围或取消选择 DBLP；带年份的请求在发出任何上游请求前拒绝。其他来源的日期过滤继续适用。
- 按官方建议，同一部署跨进程共享限速，相邻请求间隔至少两秒。使用现有来源缓存与 HTTP 响应体限制。遇到 429 沿用 `Retry-After` 冷却，与其他来源并行时仍返回其他可用结果。
- 读取标题、作者、发表年、期刊或会议和 DOI。作者可以是单条记录或列表。主要链接从合法的 DBLP 出版物标识构造为 `https://dblp.org/rec/{key}`，不把外链当作 DBLP 页面，不将电子全文链接当作可见开放获取信号。
- DOI 走现有融合和元数据导入。没有 DOI 或 arXiv ID 的结果仍可打开 DBLP 原页。DBLP 本接口不提供本文所用的摘要、引文计数或开放获取下载信号，无对应数据时保持缺失。无需迁移。

## 验收

使用本地替身回放 JSON，验证默认来源、DBLP 单源、固定 URL 参数、排序、空结果、数据形状、主链接及 DOI 融合。超时或 429 不应影响另一个选定来源的结果。同一进程组的第二次请求须等候共享冷却。测试年份冲突在发出任何上游请求前拒绝，文献页和雷达均可选择 DBLP。

参考：[出版物检索接口](https://dblp.org/faq/How%2Bto%2Buse%2Bthe%2Bdblp%2Bsearch%2BAPI.html) · [DBLP 访问规则](https://dblp.org/faq/Am%2BI%2Ballowed%2Bto%2Bcrawl%2Bthe%2Bdblp%2Bwebsite.html) · [出版物标识与链接](https://blog.dblp.org/2020/08/18/new-dblp-url-scheme-and-api-changes/)。
