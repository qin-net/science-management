# EXTRA-05 Idea Galaxy（灵感星系）

- 状态：进行中（远端验收待补）
- 需求映射：`EXTRA-05`。只读、项目内、确定性组装；不新增迁移、不落库、不调用模型或网络。
- 上游建议的 `react-force-graph` 未安装。前端复用已安装的 `@xyflow/react`（React Flow），布局按类型分列且可复现；同时提供表格回退，见 2.5。

## 1. 问题、目标与范围

**问题**：研究问题、可证伪假设、研究方案里的方法、文献矩阵中记录的方法、已登记的实验环境都散落在各自页面。项目页缺少一个只读视图，把“问题—假设—方法—技术”之间的关系和每条关系的来源放在同一处，也无法按节点展开邻居。

**目标**：

- `GET /api/v1/projects/{project_id}/idea-galaxy` 返回项目内有上限的节点和边，节点类型固定为 `problem`、`hypothesis`、`method`、`technology`。
- 每个节点必须能回溯到真实对象：研究问题、假设、研究方案版本、文献矩阵方法单元、论文、文本块、实验输入版本或论文记录的外部链接。不能回溯的对象直接丢弃并计数。
- 文献矩阵方法单元若带文本块来源，返回逐字原文引文；来源已失效时丢弃引文并计数，不把过期文本当成证据。
- `GET /api/v1/projects/{project_id}/idea-galaxy/expand?node_id=...&depth=...` 按节点 id 返回有界邻域，深度上限 2，BFS 去重，循环安全，顺序确定。
- 前端在项目页展示图谱、节点详情、邻居展开和证据链接；键盘可操作，并提供表格回退；包含加载、错误、空项目状态。

**范围内**

- 只读的项目级图；workspace viewer/member/admin/owner 都可读，非成员 404。
- 归档项目照常可读；图谱没有任何写操作。
- 排序、去重、上限和丢弃计数全部在服务端确定。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 模型生成新问题、假设或技术 | 需求明确禁止推测；只组装已记录对象 |
| 从摘要/正文自由文本提取“技术” | 会产生不可核对的节点；技术节点只来自结构化记录 |
| 持久化图、图数据库、后台重建 | 本切片按需读取，不加迁移 |
| 3D 星图与 `react-force-graph` | 依赖未安装；使用 React Flow 2D + 表格 |
| 跨项目或 workspace 级共享图 | TEAM-03 另立规格；本切片严格项目隔离 |
| 编辑节点/边或改变对象 | 图谱只读；“展开”只改变视图 |

## 2. 行为

### 2.1 节点来源与类型

| 类型 | 来源（真实对象） | 节点 id | 是否带原文引文 |
| --- | --- | --- | --- |
| `problem` | `research_questions.question`（项目内，按 `created_at, id` 取前 40 条） | `problem:{question_id}` | 否；人工撰写的问题陈述 |
| `hypothesis` | `research_hypotheses`（所属问题在图谱内，取前 80 条） | `hypothesis:{hypothesis_id}` | 否；人工撰写的假设与可证伪条件 |
| `method` | 最新 `research_plan_versions.method`（前 40 个方案）与 `literature_matrix_cells.dimension='method'`（前 60 条） | `method:plan:{version_id}`、`method:cell:{paper_id}` | 方案方法为人工记录；矩阵单元在来源有效时带文本块逐字引文 |
| `technology` | `experiment_input_versions.kind='environment'`（前 30 条）与论文 `source_links` 中指向代码/模型/归档主机的记录链接（前 20 个主机） | `technology:env:{input_id}`、`technology:link:{host}` | 否；只展示已登记的环境版本或论文已记录的链接 |

- 技术节点只来自“已记录的环境描述（记录型 artefact）”和“论文元数据里已记录的链接”。没有自由文本推断，也没有凭空白生成的节点。
- 论文链接主机白名单：`github.com`、`gitlab.com`、`huggingface.co`、`zenodo.org`、`bitbucket.org`、`pypi.org`。同一主机合并为一个节点，`provenance` 保留每篇论文的 id、标题、链接和路由。
- 每个节点的 `provenance` 至少一项；构造完成后仍为空或对象 id 非法的节点丢弃并计入 `dropped.nodes`。
- 节点 `created_at` 统一为 UTC：问题/假设/方案/实验输入使用各自 `created_at`；矩阵方法单元沿用所属论文的 `created_at`（单元本身没有时间列）。

### 2.2 边

| 边类型 | 方向 | 记录依据 |
| --- | --- | --- |
| `hypothesis_of` | hypothesis → problem | `research_hypotheses.question_id` |
| `method_for` | method → problem | 方案版本所属问题；或矩阵单元所属论文在 `research_questions.paper_ids` 中 |

- 边 id 为 `{source}|{type}|{target}`；同一 `(source, target, type)` 合并来源，不重复。
- 不为“技术”伪造边：环境版本没有记录到问题或方法的外键；论文链接只作为节点来源。技术节点可以为孤立节点。
- 端点不在最终节点集合中的边丢弃并计入 `dropped.edges`。

### 2.3 有界与去重

- 每类来源分别限量（见 2.1）。最终节点最多 150 个、边最多 300 条，按确定性顺序截断；被截断的数量计入 `dropped.nodes` / `dropped.edges`，并置 `truncated=true`。
- 节点按 `(类型顺序 problem<hypothesis<method<technology, created_at, id)` 升序；边按 `(source, target, type)` 升序。
- 同一 `(source, target, type)` 合并；同一链接主机合并；实验结果的环境版本在数据库中本就唯一。
- 响应 `counts` 是最终节点按类型计数；`dropped` 为 `{nodes, edges, evidence}`。

### 2.4 展开

- `node_id` 必须在当前项目的图谱中，否则 404 `idea_node_not_found`。
- `depth` 取 1–2，默认 1；超出返回 422（深度有上限）。
- 无向 BFS（入边和出边都算邻居），`visited` 集合防止环路；每层邻居按节点 id 排序，最后仍按 2.3 的规则排序。
- 展开结果只包含邻域内节点与两端都在邻域内的边；`center` 返回请求的节点 id。未知节点、空项目、权限规则与完整图一致。
- 展开视图沿用同一组来源上限，不另行扩量。

### 2.5 前端

- 项目页新增“灵感星系”面板：节点类型计数、截断/丢弃提示、图谱视图与表格视图切换。
- 图谱用 React Flow 按类型分列（问题居中，假设在左，方法在右，技术在远端），位置由节点排序后的序号决定，刷新后一致。节点是真实 `<button>`，可 Tab 聚焦，点击选中。
- 选中节点显示详情：类型、陈述、可证伪条件或环境来源、`provenance` 对象链接（研究问题跳项目问题区，文献跳文献页，实验输入跳项目实验区）、逐字引文。
- “展开邻居”按钮以 `depth=1` 或 `depth=2` 调用展开接口，展示邻居和边以及证据；再次点击收起。
- 表格回退列出全部节点（类型、标签、来源数量、引文）和边（类型、起点、终点），键盘和读屏可用。
- 空项目显示明确文案：“这个项目还没有可追溯的问题、假设、方法或技术记录；图谱不会凭空生成节点。”
- 加载中、请求失败（带重试）和空状态都有独立可测标记。所有请求带 `private, no-store` 语义。

## 3. 数据与接口

### 3.1 API

`GET /api/v1/projects/{project_id}/idea-galaxy`

```json
{
  "project_id": "uuid",
  "center": null,
  "nodes": [
    {
      "id": "problem:...",
      "type": "problem",
      "label": "研究问题摘要",
      "claim": "完整问题陈述",
      "detail": "范围",
      "created_at": "2026-01-01T00:00:00Z",
      "provenance": [
        {"object_type": "research_question", "object_id": "uuid", "label": "研究问题",
         "route": "/projects/uuid#project-questions", "url": null, "detail": null}
      ],
      "evidence": []
    }
  ],
  "edges": [
    {"id": "a|hypothesis_of|b", "source": "a", "target": "b", "type": "hypothesis_of",
     "label": "属于研究问题", "provenance": []}
  ],
  "counts": {"problem": 1, "hypothesis": 0, "method": 0, "technology": 0, "total": 1},
  "dropped": {"nodes": 0, "edges": 0, "evidence": 0},
  "truncated": false,
  "limits": {"nodes": 150, "edges": 300, "questions": 40, "hypotheses": 80,
             "plans": 40, "method_cells": 60, "environments": 30, "depth": 2}
}
```

- 响应头 `Cache-Control: private, no-store`。
- 不存在或不可见的项目 404；viewer 可读；归档项目可读。
- 所有 `created_at` 为带时区的 UTC 时刻。

`GET /api/v1/projects/{project_id}/idea-galaxy/expand?node_id=...&depth=1|2`

- 返回与完整图相同的结构，`center` 为请求节点 id。
- 未知节点 404 `idea_node_not_found`；`depth` 越界 422。

### 3.2 证据引文

- 矩阵方法单元的 `source` 快照含 `block_id`、`version_id`、`parse_job_id`、`page_no`、`content_hash`。
- 按 `block_id` 读取项目内文本块，并核对 `content_hash` 与“块→版本→论文”归属。
- 状态：块缺失/哈希不符/论文不符为 `missing`；快照版本不是论文当前版本为 `superseded_version`；解析任务不是当前解析为 `superseded_parse`；否则 `current`。
- 只有 `current` 返回 `quote`（文本块前 500 个字符，`quote_truncated` 标记是否截断）。其他状态返回 `quote=null` 并计入 `dropped.evidence`，但保留人工矩阵节点本身。

### 3.3 不新增存储

- 无迁移、无新表、无写操作；全部查询只读。
- 上限常量为模块级，测试可 monkeypatch 验证截断。

## 4. 验收标准

1. **组装与来源**：给定一个问题、一个假设、一个研究方案、一篇带方法矩阵单元并引用文本块的论文、一个环境版本，完整图返回四种类型节点；假设→问题、方法→问题边存在；矩阵方法节点带逐字引文，且 `quote` 是文本块原文子串；所有 provenance 对象 id 非空。
2. **去重**：两篇论文的 `source_links` 指向同一主机时，只返回一个技术节点，provenance 包含两篇论文。
3. **上限与丢弃**：把 `MAX_GRAPH_NODES` 调小后，节点被截断，`truncated=true`，`dropped.nodes>0`，且没有指向缺失节点的边。
4. **展开深度与循环**：`depth=1` 只返回直接邻居；`depth=2` 返回二层；`depth=3` 返回 422；BFS 在有环邻接表上不重复访问。
5. **未知节点**：`expand` 传入不存在的节点返回 404 `idea_node_not_found`。
6. **权限与隔离**：非成员 404；viewer 200 且响应头 `private, no-store`；另一个项目的对象不出现在本图。
7. **空项目**：节点和边为空，计数为零，`truncated=false`，页面显示明确的空状态。
8. **归档可读**：归档后 viewer/成员仍可读取完整图。
9. **确定性顺序**：连续两次请求的节点 id 顺序和边顺序完全一致。
10. **不造假**：所有节点都能回溯到真实对象；过期证据不会以引文形式出现，只增加 `dropped.evidence`。
11. **前端**：种子项目显示带类型的节点与边；点击节点显示证据和来源链接；展开显示邻居；空项目与失败状态可见；表格视图可用。

## 5. 技术决策与风险

| 决策 | 原因 |
| --- | --- |
| 复用 `@xyflow/react` 而非新增 `react-force-graph` | 依赖已安装；不扩大供应链；2D 更易键盘操作 |
| 服务端完整图 + 子图展开 | 组装逻辑单一，展开与完整图口径一致；图有上限 |
| 技术只取环境版本和论文链接主机 | 均可回溯、无模型推断；宁可少节点也不造假 |
| 矩阵方法单元的引文来自文本块 | 与既有矩阵/趋势证据口径一致 |
| 矩阵单元时间沿用论文 `created_at` | 表中没有单元时间列；不新增迁移 |

风险与限制：

- 技术节点偏少：论文链接只有白名单主机、环境版本需要人工登记；没有记录时技术为空，这是预期行为。
- 方案方法与矩阵方法可能语义重复；本切片按对象保留，不做文本聚类，避免误合并。
- 图规模受上限约束；超出部分计入 `dropped`，展开不突破该池。
- 仅 2D 视图，不实现原型的 3D 星图动效。

## 6. 实施计划与完成定义

1. 新增 `backend/researchos/idea_galaxy.py`：组装、去重、上限、证据核对、邻域 BFS。
2. 新增 `backend/researchos/api/idea_galaxy.py` 并注册路由。
3. 新增 `backend/tests/test_idea_galaxy.py`：组装/来源、去重/上限、展开/循环、未知节点、权限/隔离、空项目、归档、确定性、不造假、过期证据。
4. 新增 `web/src/components/IdeaGalaxy.tsx` 与 CSS module，并在项目页最小导入。
5. 新增 `web/e2e/idea-galaxy.spec.ts`：种子项目节点/边、展开与证据、空项目、错误状态。
6. 更新 `specs/README.md` 与 `specs/REQUIREMENTS.md` 的 `EXTRA-05` 行。

完成定义：静态检查（compileall、check_requirements、`npx tsc --noEmit`）通过；测试与 e2e 已写入但按任务要求不在本地运行；远端验收待补。

## 7. 验收证据

### 7.1 已执行

- `python -m compileall -q backend/researchos backend/tests/test_idea_galaxy.py`：通过。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`。
- `cd web && npx tsc --noEmit`：通过（退出码 0）。
- 未运行 pytest/Playwright（按任务要求）；本地无 ruff 环境，未运行 ruff/mypy。

### 7.2 新增但未本地运行

- `backend/tests/test_idea_galaxy.py`
- `web/e2e/idea-galaxy.spec.ts`

### 7.3 未完成与已知限制

- 远端 PostgreSQL/Chromium 验收待补。
- 无 3D 星图；无模型生成或推测性节点。
