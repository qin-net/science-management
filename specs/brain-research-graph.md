# 统一科研对象与关系图谱（BRAIN-01、BRAIN-03、BRAIN-04）

- 状态：进行中（本地实现、后端用例、类型检查与 Playwright 用例已补齐；远端 PostgreSQL/Chromium 验收待补）
- 需求映射：`BRAIN-01`（统一科研对象图谱）、`BRAIN-03`（受限关系类型）、`BRAIN-04`（2D 图谱与列表）
- 依赖：[001](./001-p0-workspace-paper-import.md)（工作区、项目、角色、归档）、[022](./022-p1-research-questions.md)（研究问题与假设）、[023](./023-p1-research-plans.md)（方案来源快照）、[032](./032-p2-experiment-runs.md)（实验运行与数据集版本）、[003](./003-p0-notes-annotations.md)（笔记与批注）、[010](./010-p0-meetings.md)、[brain-project-memory-decisions.md](./brain-project-memory-decisions.md)（决策）、[021](./021-p1-literature-matrix.md)（人工矩阵方法列）

## 1. 问题、目标、范围

**问题**：研究问题、论文、实验、数据集、笔记、决策、会议等对象已分别存储，但项目页没有一个统一视图说明“哪些是真实对象、它们之间有哪些已存储的关系、每条关系的出处是什么”。如果直接把模型推断、文本相似度或未持久化的外部引文边画进图里，用户会把猜测当作事实。

**目标**：

1. `GET /projects/{project_id}/brain-graph` 每次请求从现有对象即时组装只读图谱，不新增表、不持久化、不调模型、不访问网络。
2. 节点只来自本项目真实存储行；边只来自真实存储引用：问题关联文献 `paper_ids`、方案来源快照 `papers/hypotheses`、假设所属问题外键、笔记指向文献 `paper_id`、实验数据集版本外键、人工矩阵 `method` 单元格。每条节点和边都带出处（对象类型、对象 ID、字段，适用时附原文引文）。
3. BRAIN-03 关系词表固定为九类：支持、反驳、改进、派生、验证、复用、对比、冲突、依赖。没有存储证据的关系不生成；缺失目标、跨项目/已删除目标和不可表示的节点类型计入 dropped，而不是猜边。
4. BRAIN-04：项目页提供 2D 图谱与可访问表格两种视图；节点详情显示出处链接与引文；可按节点展开有界深度邻居，循环安全、顺序确定；未知或跨项目节点 404；空项目明确说明。

**范围内**

- 只读接口与确定性组装逻辑；节点/边上限与 dropped 统计
- 项目页“科研图谱”面板：React Flow 2D 图、表格回退、节点详情、展开与返回全图
- 后端 pytest（真实 PostgreSQL）与 Playwright 端到端用例

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 新增图谱表、迁移或持久化边 | 当前关系都能从已有列/JSON 引用推导；持久化留待需要人工审核/置信度时再评估 |
| 模型抽取、实体消歧、文本相似度或 LightRAG 接入 | BRAIN-01/03 要求“存储证据优先”；推断关系不得冒充事实 |
| 外部引文提供方边（OpenAlex 等） | 这些边未持久化，且本切片禁止网络；项目内已存储的引用才画 |
| 3D 知识星图 | BRAIN-05，另行实施 |
| 作者/方向的一等表与实体消歧 | 作者、方向节点按存储文本确定性派生并注明出处；不新增表、不做作者消歧或外部作者 ID 解析。需要人工审核/置信度时再立表 |
| 环境版本节点 | 节点词表没有环境类型；实验到环境版本的链接计入 dropped，不画 |
| 跨项目、跨工作区图谱 | 每个请求只读一个项目；非成员一律 404 |

## 2. 用户场景与行为

### 2.1 权限与生命周期

- 项目 viewer（含只读成员）可读取图谱；非成员（含其他工作区成员）返回 404，不泄露项目是否存在。
- 归档项目可读；接口没有写路径，不产生事件。
- 响应头 `Cache-Control: private, no-store`；不记录查询内容，不调用模型或外部服务。
- 所有时间以 UTC 输出；无时区的时间在组装时补为 UTC。`generated_at` 是本次请求时刻。

### 2.2 节点

节点类型固定为：论文、方法、实验、数据集、笔记、决策、会议、问题、假设、技术、草稿、作者、方向。当前有真实来源的类型：

| 类型 | 来源对象 | 标题字段 | 出处 |
| --- | --- | --- | --- |
| 论文 | `papers` | `title`（空则“（未命名文献）”） | `paper.title` |
| 方法 | `literature_matrix_cells` 中人工填写的 `method` 单元格（按首个非空行去重） | 首个非空行 | `literature_matrix_cell.method` + 原文引文 |
| 实验 | `experiment_runs` | `record.title` | `experiment_run.record.title` |
| 数据集 | `experiment_input_versions` 且 `kind=dataset` | `name · version` | `experiment_input_version.name` |
| 笔记 | `notes` | 正文或批注引文 | `note.body` 或 `note.anchor.quote` + 引文 |
| 决策 | `decisions` | `title` | `decision.title` |
| 会议 | `meetings` | `title` | `meeting.title` |
| 问题 | `research_questions` | `question` | `research_question.question` |
| 假设 | `research_hypotheses` | `statement` | `research_hypothesis.statement` |
| 技术 | 本切片没有一等存储对象 | — | 仅保留词表，不生成节点 |
| 作者 | `papers.authors`（逐篇姓名列表） | 首见的姓名写法 | `paper.authors` + 姓名引文 |
| 方向 | 论文 `title`/`abstract` 与项目 `goal`/`background` 的确定性词项（复用 `collaboration.terms`） | 规范化词项 | `paper.title`/`paper.abstract` 或 `project.goal`/`project.background` |

节点 ID 为 `类型:对象 ID`；方法、作者、方向节点的对象 ID 分别是规范化方法文本、规范化作者姓名、规范化方向词项的 SHA-256 前 24 位，出处对象 ID 仍是原论文或项目 ID。作者姓名按 NFKC、casefold 与空白折叠合并：同一规范化姓名跨论文只产生一个节点并合并出处；空字符串、纯空白与非字符串条目不生成节点。作者上限 200、方向上限 60，按跨来源出现次数降序、词项升序确定性截断。标题与详情分别截断到 160/500 字符，引文截断到 500 字符，避免大字段拖垮页面。

### 2.3 关系与 dropped

| 关系 | 边方向 | 真实存储证据 |
| --- | --- | --- |
| 依赖 | 问题 → 论文 | `research_questions.paper_ids` |
| 依赖 | 问题 → 论文 | `research_plan_versions.content.papers`（当前版本） |
| 派生 | 问题 → 假设 | `research_hypotheses.question_id`；`research_plan_versions.content.hypotheses` 追加出处 |
| 依赖 | 笔记 → 论文 | `notes.paper_id` |
| 复用 | 实验 → 数据集 | `experiment_runs.dataset_input_id` |
| 依赖 | 论文 → 方法 | 人工矩阵 `method` 单元格 |

其余六类关系（支持、反驳、改进、验证、对比、冲突）没有存储证据时不生成。内部再用也不生成“相似”“提出”“引用”等未列入词表的关系。

同一 `(source, target, relation)` 只保留一条边，多个真实出处合并到 `provenance` 列表。以下情况计入 `coverage.dropped_by_reason`，不画边：

- `missing_target`：引用指向本项目已不存在的对象（例如项目记忆中的悬空 UUID）。
- `unsupported_entity_type`：引用本身存在但节点词表无法表示（实验环境版本、任务类项目记忆引用、项目记忆本身）。
- `invalid_reference`：JSON 引用不是合法 UUID。

`coverage` 同时返回 `source_objects` 计数、`candidate_edges`、`accepted_edges`、`dropped_edges`、`truncated`、节点/边上限与说明文本。候选边 = 已接受边 + dropped（按来源与目标去重）。

### 2.4 上限、顺序与展开

- 全图：节点上限 300、边上限 600；先按类型顺序（论文、方法、实验、数据集、笔记、决策、会议、问题、假设、技术、草稿、作者、方向），再按标题（casefold）、ID 排序截断。边按关系词表顺序、源、目标排序。作者/方向派生节点在进入全图前另有 200/60 上限，按跨来源出现次数降序、词项升序截断。
- 展开：同一接口带 `node_id`，或 `GET /brain-graph/nodes/{node_id}?depth=N`；`depth` 1–3，默认 1；节点上限 200，边上限 600。以起点为种子按无向邻接做逐层 BFS，已访问集合保证循环/菱形不重复；邻居按 ID 排序，结果顺序确定。超过上限时 `expansion.truncated=true`。
- 未知节点、格式正确但不属于本项目的节点（包括其他项目的真实 ID）返回 404 `not_found`；`depth` 越界返回 422。
- 空项目返回 200：`empty=true`，`nodes/edges/table=[]`，计数为 0；不是 404。

### 2.5 界面

项目页新增“科研图谱”面板（`#project-brain-graph`）：

- 加载：中文“正在加载科研图谱…”。失败：`ErrorNotice`（含 request_id）与重试。空项目：显式“这个项目还没有可组成图谱的科研对象。”。
- 图谱视图：React Flow（`@xyflow/react` 13，已有依赖）按类型分列、确定性布局；节点显示类型徽标和标题，边显示中文关系；选择节点显示详情。
- 节点详情：类型、标题、详情；出处列表显示对象类型、字段、可点击的项目内链接，存在引文时以引文块展示；“展开邻居（深度 1）”调用展开接口，显示“已展开”并允许“返回全图”。
- 表格视图：可访问 `<table>`，列为类型、标题、关系、来源；与图谱使用同一份响应，不另行拼造数据。关系为空时显示“—”。表格与图谱可切换，切换按钮有 `aria-pressed`。
- 顶部显示节点/关系数量、被丢弃证据数量和截断提示；图例列出十三类节点与九类关系（不含未出现的类型也不伪造节点）。作者与方向节点在 2D 图谱和 3D 星图中使用独立配色，图例与表格同步显示。
- 只读页面不显示写操作；归档项目正常阅读。所有文字按 React 文本节点渲染，不拼 HTML。

## 3. 数据与接口

### 3.1 接口

`GET /api/v1/projects/{project_id}/brain-graph?node_id={typed_id}&depth=1`（viewer）

- `node_id` 可选，3–200 字符；`depth` 1–3 默认 1。
- 返回：

```json
{
  "project_id": "uuid",
  "generated_at": "2026-12-03T00:00:00Z",
  "empty": false,
  "nodes": [{"id": "paper:…", "type": "paper", "type_label": "论文", "title": "…",
             "detail": "…", "created_at": "…Z", "updated_at": "…Z",
             "link": "/projects/…/papers/…",
             "provenance": [{"object_type": "paper", "object_id": "…",
                             "field": "title", "quote": null}]}],
  "edges": [{"id": "question:…|依赖|paper:…", "source": "question:…",
             "target": "paper:…", "relation": "依赖", "relation_label": "依赖",
             "provenance": [{"object_type": "research_question", "object_id": "…",
                             "field": "paper_ids", "quote": null}]}],
  "table": [{"node_id": "…", "type": "paper", "type_label": "论文", "title": "…",
             "relation": "依赖", "relation_label": "依赖", "target_id": "…",
             "target_title": "…", "source": {"object_type": "…", "object_id": "…", "field": "…", "quote": null}}],
  "node_types": [{"type": "paper", "label": "论文"}],
  "relation_types": [{"relation": "依赖", "label": "依赖"}],
  "counts": {"nodes": 0, "edges": 0, "table_rows": 0},
  "coverage": {"source_objects": {}, "candidate_edges": 0, "accepted_edges": 0,
               "dropped_edges": 0, "dropped_by_reason": {}, "truncated": false,
               "node_cap": 300, "edge_cap": 600, "notes": "…"},
  "expansion": null
}
```

`GET /api/v1/projects/{project_id}/brain-graph/nodes/{node_id}?depth=1`（viewer）等价于带 `node_id` 的调用；未知/跨项目节点 404。

### 3.2 数据选择

- 只读取 `papers`、`research_questions`、`research_hypotheses`、`research_plans/research_plan_versions`（仅每方案最新版）、`notes`、`meetings`、`decisions`、`experiment_input_versions`、`experiment_runs`、`literature_matrix_cells`、`project_memories`。
- 所有查询以 `project_id`（问题的假设再以问题 ID 集合）限定；不跨工作区。
- 方案内容列是 deferred，读取最新版时显式 undefer。
- 无任何写入、迁移、后台任务、缓存或事件。

### 3.3 合规

- 确定性：查询有稳定排序，Python 再按固定键排序；同一项目与同一展开参数在对象不变时输出相同（`generated_at` 除外）。
- 隐私：`private, no-store`；不把图谱写入磁盘或第三方。
- 不发明：没有真实存储行就不生成节点；没有可解析存储引用就不生成边；`coverage.dropped_by_reason` 公开说明哪些证据未画。

## 4. 验收标准

后端（真实 PostgreSQL，不 mock）：

- G1 实体与出处：每种有数据来源的类型生成带 `类型:ID` 的节点；每个节点至少一条出处，字段非空；每个边至少一条出处；关系全部属于九类词表；表格覆盖全部输出节点且带来源。
- G2 真实边：问题—论文、问题—假设、笔记—论文、实验—数据集、论文—方法由真实存储引用产生；同一三元组去重，多个出处合并且不产生重复边。
- G3 dropped：悬空引用计 `missing_target`；环境版本、任务类/记忆本身引用计 `unsupported_entity_type`；非 UUID 引用计 `invalid_reference`；候选边计数自洽，未支持关系不生成。
- G4 上限：节点/边上限生效并置 `truncated=true`；截断后的边两端都必须在输出节点中。
- G5 展开：`node_id` 与 `/nodes/{id}` 均可；深度 1–3；BFS 不重复访问；超过深度上限 422；未知/其他项目节点 404；重复请求顺序确定。
- G6 权限与隔离：非成员 404；viewer 读 200；其他项目对象不入图；归档项目可读；响应 `private, no-store`。
- G7 空与时间：空项目显式 200、空数组、零计数；`generated_at` 与节点时间为 UTC；两次请求除 `generated_at` 外顺序一致。
- G8 无伪造：没有真实对象时节点为空；不存在模型/网络调用路径。

前端（Chromium）：

- V1 空项目显示明确中文空状态。
- V2 预置项目显示图谱与表格；节点/边类型由真实数据产生；表格含类型、标题、关系、来源；出处链接可点。
- V3 选择节点显示详情与引文/出处；展开后显示邻居，返回全图恢复。
- V4 接口失败显示错误与重试，不显示伪造节点。

## 5. 技术决策与风险

| 决策/风险 | 处理 |
| --- | --- |
| 不新增图谱表 | 关系来自已有列/JSON 引用，能回答“出处是什么”；需要置信度/人工审核时再立表 |
| 弱证据省略 | 外部引文、文本相似度、模型抽取不画；`coverage` 明确 dropped 计数 |
| 方法节点来自矩阵文本 | 只取人工填写的 `method` 单元格首个非空行，规范化后去重；出处含原文引文，可回到论文 |
| 作者/方向节点从存储文本派生 | 作者仅按规范化姓名字符串合并，方向复用 overview 的 `collaboration.terms`（论文标题/摘要与项目目标/背景）；空作者跳过，每类有确定性上限，不调模型或网络，也不做实体消歧 |
| 大项目性能 | 每个类型查询有稳定排序；输出有节点/边上限；展开只取邻域。若未来项目对象超万级，再评估分页或持久化索引 |
| 表格与图一致性 | 表格直接从同一响应构造，不单独请求；切换不改变数据 |

## 6. 实施计划与完成定义

1. 规格与需求映射（本文件、README、REQUIREMENTS）。
2. 后端确定性组装、上限、dropped、展开与只读接口。
3. 后端 pytest：G1–G8。
4. 前端面板：2D 图、表格回退、详情/出处/引文、展开、加载/错误/空状态。
5. Playwright：V1–V4。
6. 静态检查：`compileall`、`check_requirements.py`、`npx tsc --noEmit`；不本地跑 pytest/Playwright，远端验收待补。

## 7. 验收证据

本地实现已完成：新增只读接口 `backend/researchos/api/brain_graph.py`、后端用例 `backend/tests/test_brain_graph.py` 与前端 `web/src/components/BrainGraph.tsx`。BRAIN-01 的作者与方向节点已补：作者来自 `papers.authors` 规范化合并，方向复用 `collaboration.terms` 对论文标题/摘要与项目目标/背景的确定性提取，节点均带出处且有上限；不新增表、不调模型或网络。按约定未在本地运行 Playwright；远端 PostgreSQL 与 Chromium 验收待补。静态检查结果与命令记录在本切片交接报告中。
