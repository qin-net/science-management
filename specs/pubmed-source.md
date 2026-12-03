# PubMed 公共文献检索

关联 `LIT-05`。项目文献检索和手动雷达快照可选择 PubMed。省略 `sources` 时仍只请求 arXiv、OpenAlex 和 Crossref，已有查找、缓存、混排、去重和 DOI 导入继续沿用。

## 接口契约

- 对显式选中的 `pubmed`，以用户提交的公共关键词调用 NCBI ESearch，按相关性取得 PMID，沿用每源最多 25 条的上限。可选年份映射为发表日期范围。无命中时返回总数和空结果，无需下一次请求。用一次 ESummary JSON 批量取回已选 PMID 的标题、作者、日期、期刊及 DOI，按 ESearch 顺序提交融合。
- 有合法 DOI 的结果沿用既有 DOI 导入和去重。保留经 ESummary 校验的 `pmid`、以及 `articleids` 中存在的 `pmcid`，DOI 融合后仍标注 PubMed 来源。文献检索显示 PMID 及 PMCID 原页链接。无 PMCID 的文献省略该字段；PMC 页面链接与开放获取状态独立。PubMed 摘要、被引数、开放获取和 PMID 导入不在这次接入范围。
- 公共检索限流记录按来源共享。一次缺失缓存的 PubMed 查询最多发两次 HTTP 请求，间隔至少 0.4 秒，在一次来源耗时预算内完成。无需 API key。已有协作邮箱作为可选联络参数，工具标识固定。遇到限流、超时或不可用时沿用来源失败报告和 429 冷却，其他来源仍可交付结果。
- 复用 `source_state`、`search_cache` 和公共检索账本。API 返回各来源状态、字段来源及可回查页面。此切片无需数据库迁移。
- 按 NCBI 指南，在选择 PubMed 的入口展示可访问的免责声明和著作权链接。运维可通过 `CONTACT_EMAIL` 提供已登记的联络值。

## 验收

离线记录 ESearch、ESummary 请求和响应，检查年份、批处理、空结果、原始次序、字段缺失、标识来源及 DOI 融合。模拟第二个请求 429 后核对公共检索部分失败和共享冷却。验证省略来源时没有任何 PubMed 请求，显式选中后才发送，已有 DOI 导入能取得同一文献。浏览器验证选择、来源提示及 PMID / PMCID 原页链接。

真实接口、跨部署共享出口配额及更大样本年份差异另做部署验收。

参考：[E-utilities 参数](https://www.ncbi.nlm.nih.gov/books/NBK25499/)、[NCBI 使用指南](https://www.ncbi.nlm.nih.gov/books/NBK25497/)。
