# 结构导图（READ-16）

- 状态：进行中，远端浏览器验收待补（见第 7 节）
- 需求映射：`READ-16` 思维导图
- 依赖：[001](./001-p0-workspace-paper-import.md)（版本、解析任务与文本块）、[pdf-structure-contract.md](./pdf-structure-contract.md)（Docling 章节与表格定位）、[018](./018-p0-paper-figures.md)（原页跳转约定）、[043](./043-p0-pdf-annotation-geometry.md)（阅读器三栏布局）

## 1. 问题、目标、范围

**问题**：阅读器能按页列出文本块，也能列出 Docling 识别出的章节，但两者是彼此独立的入口。读者看完一篇论文后，无法在一屏内看到「这篇论文由哪些章节组成、每个章节里有哪些关键段落」，也无法从结构总览直接回到原文。

**目标**：在当前 PDF 版本的解析结果之上确定性地生成一棵结构导图。根节点是文献标题（没有标题时用文件名），第一层是 Docling 识别出的章节标题；没有章节结构时，第一层按 PDF 页码分组。第二层节点只能来自真实的章节标题或文本块原文。点击任意节点跳到对应的 PDF 页；若是文本块节点，同时选中该块并沿用阅读器现有的高亮逻辑。

**范围内**

- 阅读器新增「结构导图」面板，提供显式的「生成结构导图」动作。
- 读取当前版本的 `GET .../versions/{version_id}/structure`（章节标题）和已有的解析文本块。
- 纯函数 `web/src/lib/mindmap.ts` 负责分组、排序、截断和节点引用。
- React Flow 树形展示，节点不可拖动；节点点击回查原文。
- 加载、错误、空结果和截断提示。
- 纯逻辑契约测试与浏览器验收用例。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 模型生成摘要、主题或新标题 | 导图只重组真实解析结果，不引入模型调用；语义摘要见 READ-11/READ-12 |
| 新后端端点、新的解析或数据库迁移 | 现有 structure 与 blocks 接口已经返回所需数据 |
| 跨版本合并、跨文献合并 | 一张导图只属于当前 PDF 版本；换版后重新生成 |
| 编辑、拖拽重排、导出图片 | 本切片先验证「结构到原文」的路径，导出归 MEET-05 后续 |
| 自动在每次渲染/换页时刷新 | 生成是显式动作，避免无意义的请求和画布重建 |
| 图表/公式语义节点 | 现有 structure 只返回章节与表格位置，表格文本不进入导图 |

## 2. 用户场景与行为

### 2.1 生成与数据来源

1. 打开有解析文本的 PDF 版本，右侧「结构导图」面板显示「生成结构导图」按钮和一句话说明；此时不发请求、不渲染画布。
2. 点击按钮后，面板请求当前版本的 structure。成功时与已有文本块一起构建导图；请求失败显示错误和「重试」，不残留旧画布。
3. 若解析结果返回章节标题（Docling 语义章节，或 PDFium 按字号推断的标题），第一层按章节标题生成；若 structure 为空或没有章节标题，则第一层改为「第 N 页」。界面明确写出本次是「按章节结构」还是「按页分组」。
4. 再次点击按钮会用当前版本的解析结果重新生成；更换 PDF 版本后面板随阅读器重建，旧导图不保留。
5. 生成期间按钮禁用并显示「正在生成结构导图…」；文本块尚未加载完成时按钮禁用。

### 2.2 节点与跳转

- 根节点：`paper.title` 去空白后的文本；为空时用 `version.original_filename`；再为空时用「未命名文献」。根节点不带文本块引用。
- 章节节点：标题来自 Docling `section_header` 的 `text`；节点引用该章节块的 `id`、页码和有效框。
- 页码节点（回退）：标签固定为「第 N 页」，只引用页码，不引用文本块。
- 文本块节点：标签来自块 `text`，保留完整原文；节点引用块 `id`、页码和框（可空）。
- 点击章节或文本块节点时调用阅读器现有的定位回调：切到对应版本（导图本身只属于当前版本）、清除选区、跳到 `page_no`；能按 `block_id` 找到文本块时同时选中该块，由 PDF 视图决定是否高亮。找不到块时降级为只跳页。
- 根节点和没有页码的节点不可产生跳转。

### 2.3 层级、上限与截断

导图最多三层：根（第 1 层）→ 顶层分组（第 2 层）→ 文本块（第 3 层）。

| 上限 | 值 | 行为 |
| --- | --- | --- |
| 根节点 | 1 | 固定一个 |
| 顶层分组 | 8 | 超出时只保留按页、块顺序最靠前的 8 个，标「已截断」 |
| 节点总数 | 40 | 含根节点；剩余名额在保留的顶层分组之间轮转分配，标「已截断」 |
| 深度 | 3 | 不会生成更深节点 |
| 节点标签长度 | 60 个字符 | 超出以「…」结尾；`fullText` 保留完整标题/块文本，`title` 提示可看全文 |

- 节点按页码、再按块序号（`seq`）稳定排序；同一输入无论块数组顺序如何，输出节点序列、标签和引用都相同。
- 章节节点始终保留（只要在 8 个之内），即使它下面没有文本块；文本块名额在章节之间轮转，避免某个长章节独占全部名额。
- 任何因上限而未展示的分组或文本块都让 `truncated` 为真，面板显示「已截断」以及省略的顶层分组/文本块数量。
- 空结果：既没有章节标题也没有非空文本块时，不生成只有根的图，面板显示空状态「这个版本没有可用于生成结构导图的章节或文本块」。

### 2.4 内容边界与权限

- 章节和文本块必须来自当前版本的 `current_parse_job_id`；structure 的版本或解析任务与当前版本不一致时，不采用其章节，退回按页分组。
- 只有非空文本块进入导图；`page_header`、`page_footer`、`section_header` 和表格块不作为第二层文本节点。表格条目仍可在「解析章节与表格」面板查看。
- 导图是只读视图，viewer、member、admin、owner 都可使用；归档项目仍可生成和跳转。生成只读取现有接口，不写数据库、不记录事件、不发送遥测。

## 3. 数据与接口

无数据库迁移、无新后端端点、无外部服务。

### 3.1 读取

- `GET /projects/{project_id}/papers/{paper_id}/versions/{version_id}/structure`：取 `version_id`、`parse_job_id`、`parser`、`items[].kind/title/page_no/bbox/seq`。只使用 `kind === "section_header"` 且有非空标题的条目。
- `GET .../versions/{version_id}/blocks?limit=2000`：阅读器已经加载的当前版本全部文本块。生成时直接使用内存中的数组，不重复请求。

### 3.2 纯逻辑模块 `web/src/lib/mindmap.ts`

| 导出 | 说明 |
| --- | --- |
| `MINDMAP_LIMITS` | `maxTopLevel: 8`、`maxNodes: 40`、`maxDepth: 3`、`labelChars: 60` |
| `buildMindmap(input)` | 接收 `title`、`filename`、`headings`、`blocks`，返回 `{ nodes, rootId, source, truncated, truncatedSections, truncatedChildren }`；纯函数、无 I/O |
| `MindmapNode` | `id`、`kind`（`root`/`section`/`page`/`block`）、`depth`、`parentId`、`label`、`fullText`、`ref`、`truncatedLabel` |
| `MindmapRef` | `blockId`、`pageNo`、`bbox`；跳转与测试都依赖它 |

节点 `id` 固定为 `root`、`section:{heading_id}`、`page:{page_no}`、`block:{block_id}`，便于稳定测试。

### 3.3 React 组件 `web/src/components/MindmapPanel.tsx`

- 接收 `base`、`version`、`paperTitle`、`filename`、`blocks`、`blocksLoading`、`onJump`。
- 内部只在点击「生成结构导图」时请求 structure；用 React Flow 的 `defaultNodes`/`defaultEdges` 渲染，`nodesDraggable={false}`。
- 节点标签按钮带 `data-testid="mindmap-node"`、`data-kind`、`data-block-id`、`data-page`，点击调用 `onJump(ref)`。
- 面板带 `data-testid="mindmap-panel"`；加载、错误、空结果、截断分别有独立 test id。

## 4. 验收标准

- S1 Given 当前 PDF 版本有 Docling 章节，When 点击「生成结构导图」，Then 根节点是标题/文件名，第一层是章节标题，第二层是章节范围内的非空文本块；层级不超过 3。
- S2 Given 当前版本没有章节标题（空 structure，或 PDFium 未从字号识别到标题），When 生成，Then 第一层是按页码升序的「第 N 页」，第二层是该页的非空文本块，且界面说明「按页分组」。
- S3 Given 任意导图，When 点击文本块节点，Then 阅读器跳到该节点页码并选中对应块；点击只有页码的节点时只跳页；点击章节节点时跳到章节页，能找到章节块则同时选中。
- S4 Given 输入包含超出 8 个顶层分组或超过 40 个节点，When 生成，Then 只渲染上限内的节点，显示「已截断」并给出省略数量；节点总数不超过 40，深度不超过 3。
- S5 Given 章节或文本块为空、或块文本只有空白，When 生成，Then 不生成只有根节点的图，面板显示空状态。
- S6 Given structure 请求失败，When 点击生成，Then 显示错误与重试入口，不显示旧画布；重试成功后正常生成。
- S7 Given 同一版本、同一解析任务，When 以不同顺序传入相同的块数组并重复生成，Then 节点 id、顺序、标签和引用完全一致。
- S8 Given 生成动作，Then 只在点击时请求 structure；普通渲染、翻页、选中文本都不会触发新请求；生成不写后端、不发遥测。

## 5. 技术决策与风险

| 决策/风险 | 处理 |
| --- | --- |
| 章节与文本块的归属 | 以章节块 `seq` 为界，`(当前章节 seq, 下一章节 seq)` 之间的非空文本块归属该章节；不使用模型的语义切分 |
| 长论文节点爆炸 | 固定 1/8/40/3 上限；文本块名额在章节之间轮转，保证每个章节有机会出现，并在界面标「已截断」 |
| 标签过长破坏画布 | 显示截断到 60 个字符，完整文本留在 `fullText` 和节点 `title` 中；引用仍用真实块 id |
| 章节结构缺失 | 自动按页分组；structure 失败时仍报错而不是静默返回空图，避免用户误以为论文没有结构 |
| 旧解析结果 | 只有 structure 的 `version_id` 与 `parse_job_id` 都匹配当前版本时才采用章节，否则按页回退 |
| React Flow 状态残留 | 面板随 `parseKey` 重建，画布以生成批次为 key 重建；节点不可拖动，避免布局漂移 |
| 表格文本泄露/过长 | 表格不进入导图文本节点；表格定位仍由既有结构面板提供 |
| 键盘可达性 | 节点标签是原生按钮，可用 Tab/Enter 触发跳转；画布本身保留 React Flow 的缩放控件 |

## 6. 实施计划与完成定义

1. 写本规格并登记 README、更新 READ-16 映射（本文件）。
2. 实现 `mindmap.ts` 与 `mindmap.test.mjs`：嵌套、回退、上限、排序、标签截断、空结构。
3. 实现 `MindmapPanel`、样式和阅读器接线。
4. 添加 `web/e2e/reading-mindmap.spec.ts`：按需生成、回退标签、节点点击跳转、截断（mock structure）、空与错误状态。
5. 本地运行类型检查、纯逻辑测试与 `compileall`；远端 Playwright/API 验收由协调者执行。

**完成定义**：S1–S8 有可复现证据；本地类型检查与纯逻辑测试通过；远端 Chromium 验收通过后才可把 READ-16 标为完成。

## 7. 验收证据

记录日期 2026-12-03。开发机为 Windows；按要求不启动 PostgreSQL、不运行 pytest、不运行 Playwright，浏览器验收由协调者在远端 Linux 主机执行。

| 命令 | 结果 |
| --- | --- |
| `cd web; npm run typecheck` | 通过，无 TypeScript 错误（含新增组件与 e2e） |
| `cd web; node --test src/lib/mindmap.test.mjs` | 8 个用例通过：章节嵌套、按页回退、8/40/3 上限与省略计数、排序稳定、标签截断、空结构、根节点文件名回退 |
| `python -m compileall -q backend` | 通过（后端未改动） |
| 远端 `scripts/e2e.py reading-mindmap.spec.ts --workers=1` | **待执行**：协调者在远端 Linux 主机运行 Chromium 验收 |

**未验证**：真实 Docling 复杂版面的章节归属、跨页章节和超长论文的截断效果只由纯逻辑用例与 mock 覆盖；真实浏览器中的画布布局、点击跳转和加载/错误状态由远端 e2e 覆盖。e2e 的章节路径使用 Playwright 路由 mock `structure`（与 `reader.spec.ts` 的既有做法一致），按页回退与空/错误状态使用真实上传与解析结果。READ-16 保持「进行中」，直到远端证据补齐。
