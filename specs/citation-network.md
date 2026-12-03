# 文献引用与被引网络

关联开发文档的 `LIT-11`。读者需要从项目文献定位其引用和被引文献，并核对每条方向和来源。

## 使用流程

- 活动项目的成员和管理员可在文献详情点击「查询引文网络」。打开文献时不会查询上游。只有项目文献持有合法 DOI 或 arXiv ID 时才有查询入口。arXiv ID 转换为对应的 `10.48550/arXiv.*` DOI。访客和其他项目成员在发出任何请求或扣减配额之前被拒绝。
- 以当前文献为中心，只获取一跳。界面按方向显示「本文引用 →」与「← 引用本文」，每个方向可按已返回文献的发表年展开，年份缺失单列。每条边标注 OpenAlex 和其原始记录链接。语义相似关系不参加此接口。
- 每个方向最多 20 条。参考方向按 `referenced_works` 取首批有效标识，再批量补题名和年份。被引方向取 OpenAlex 最近发表的第一页。界面分别显示各方向来源状态、返回数量与可用的来源总数，标注窗口截断。参考边已经由 `referenced_works` 确认时，即使补全失败仍可显示标识和链接。
- 本次优先交付可键盘访问的双向列表和独立的节点、边数据。可拖拽图视图是后续图形呈现，已有图形导出可基于同一接口复用。

## 接口

`POST /api/v1/projects/{project_id}/papers/{paper_id}/citation-network` 无请求体。后端复用项目检索的用户额度和 OpenAlex 缓存、限速、429 冷却与最大响应限制。查询只向固定来源发送公开 DOI 或经校验的 OpenAlex ID、字段名及分页参数。不会输出包含私有标题、章节、笔记或 PDF 内容的上游请求。

先以 `/works/doi:{doi}` 查找中心文献。主 DOI 或上游 `locations[].doi` 必须与项目文献公开 DOI 一致。参考方向直接使用中心文献的 `referenced_works`，用 `filter=openalex:W1|W2…` 补元数据，忽略批量响应里的额外记录。被引方向使用 `filter=cites:W…`，在每条返回记录的 `referenced_works` 中校验中心标识。固定生成 `https://openalex.org/W…` 链接。相同方向的重复、自环和无法识别的标识忽略。OpenAlex 的覆盖受来源和引用匹配限制，窗口为空只代表该方向未返回已索引边。

响应含 `source`、中心 `root`、公开 `nodes`、有向 `edges`，以及按方向分别提供状态、总数、截断或异常消息的报告。根节点未找到或来源限流时依旧如实返回来源状态。现有文献、搜索缓存和用户额度结构无需迁移。

## 验收

使用本地替身复现中心 DOI/预印本 DOI 匹配、两个方向的真实边组合、乱序/重复/异常 ID、年份展开和可追溯链接。验证首次页面加载、无标识、越权或跨项目情况下不访问上游。上游只收到受控公开参数。模拟缺失、429 和补全失败，确认独立方向仍可用且非法边未加入网络。离线验收通过后记录远端用例，真实数据范围按之后的部署验收确认。

参考 [OpenAlex Works 属性](https://help.openalex.org/data/works/attributes/)、[引用与参考文献](https://help.openalex.org/data/works/citations/)、[单文献 DOI 查找](https://help.openalex.org/data/works/dois/) 和 [按 ID 批量检索](https://help.openalex.org/how-to/api-recipes/)。
