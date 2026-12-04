# 矩阵自定义维度（MATRIX-02）

- 状态：进行中（本地实现完成，远端验收待补，见第 7 节）
- 需求映射：`MATRIX-02`（自定义维度）
- 依赖：[021-p1-literature-matrix.md](./021-p1-literature-matrix.md)（五个固定维度、单元格证据、乐观并发与权限）、[001-p0-workspace-paper-import.md](./001-p0-workspace-paper-import.md)（成员、角色、项目归档）
- 迁移：`0043_matrix_custom_dimensions`（`down_revision = 0042`）

## 1. 问题、目标、范围

**问题**：五个固定维度覆盖不了不同课题真正关心的比较点（例如「可复现性」「标注成本」「适用场景」）。成员只能把额外内容塞进「方法」或「局限」，既污染固定维度，也无法单独排序或删除。

**目标**：项目成员可以定义 1–40 字、项目内不区分大小写唯一的自定义比较维度，调整顺序、重命名、删除；矩阵在五个固定维度之后渲染这些额外列，单元格沿用现有的文本、原文块证据和修订冲突语义。viewer、归档项目保持只读。

**范围内**

- 新表 `matrix_dimensions`：项目作用域、名称、规范化名称、连续位置、创建者与时间戳。
- 现有 `literature_matrix_cells` 增加可空 `dimension_id` 外键；自定义维度的单元格写在同一张表、沿用同一套 `text` / `version` / `source` 语义。
- 管理接口：列表（viewer）、新建/重命名/重排/删除（member，且项目活跃）。
- 自定义维度单元格读写：新建路径按维度 ID 写入，与固定维度共用保存逻辑。
- 矩阵面板：新增维度管理区，固定五列之后追加自定义列；保留分页、原文链接与只读表现。
- 迁移 0043、模型、Pydantic 校验、后端与浏览器测试。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 自定义维度类型、枚举、数值或公式 | 本切片统一为 2000 字文本；结构化列需要独立的类型系统 |
| 每组维度「单列重跑」或自动推断内容 | 开发文档的 AI 增强项；本切片只做人工维护，另立切片 |
| 调整五个固定维度的顺序或删除它们 | 固定维度是 `021` 的契约，始终最先渲染 |
| 跨项目共享/模板维度 | 维度按项目隔离；复用需求另行建模 |
| 给维度本身做逐条版本历史 | 只保留乐观版本号与时间戳，不存历史快照 |
| 在矩阵查询内做搜索/过滤 | 现有分页契约不变 |

## 2. 用户场景与行为

### 2.1 角色与项目状态

与 `021` 一致：

| 操作 | 非成员 | viewer | member | 归档项目 |
| --- | --- | --- | --- | --- |
| 读取维度与单元格 | 404 | ✓ | ✓ | ✓（只读） |
| 新建/重命名/重排/删除维度 | 404 | 403 | ✓ | 409 `project_archived` |
| 写自定义维度单元格 | 404 | 403 | ✓ | 409 `project_archived` |

- 读写都先经过 `require_project`；存在性不向非成员泄露。
- 写操作走 `require_writable_project`：要求至少 member，归档项目统一 409 `project_archived`。
- 前端 `canWrite` 已包含角色与 `project.status === "active"` 判断；viewer 与归档项目不渲染管理按钮和编辑按钮。

### 2.2 名称与唯一性

- 保存前去掉首尾空白；去掉后长度 1–40 个字符，不得含 NUL；UTF-8 编码必须合法。
- 项目内不区分大小写唯一：数据库存 `normalized_name = name.lower()`，并以 `(project_id, normalized_name)` 唯一约束兜底。
- 重复名称返回 409 `matrix_dimension_exists`；并发插入触发唯一约束时同样返回 409，而不是 500。
- 重命名到自身（去空白后相同）不升版本、不改时间戳。

### 2.3 顺序

- `position` 为 0 起连续整数；列表按 `position, id` 排序，保证结果稳定。
- 新建追加到末尾（当前维度数量即新位置）。
- 重排使用**单一完整 payload**：`PUT /order` 提交全部维度 ID 的一个排列，服务端校验每个当前维度恰好出现一次后，按数组下标重写 `position = 0..n-1`。
- payload 缺项、多项、重复项或包含其他项目的 ID 时返回 409 `version_conflict`，提示刷新后重试；客户端不做逐行 `expected_version`。
- 删除后在同一事务内把剩余维度重新编号为连续位置。
- 重排不改变各维度的 `version`（版本号只用于重命名）；更改顺序后 `updated_at` 更新。

### 2.4 删除与已有值

删除维度采用**事务内级联清理**，不要求单独的确认参数：

- 服务端在同一事务里显式删除 `dimension = 'custom:<id>'` 的全部单元格，再删除维度并紧排剩余位置。
- 数据库外键 `ON DELETE CASCADE` 作为第二道保护；两条路径都不会留下孤儿单元格。
- 前端在删除前用 `window.confirm` 明确提示「该维度下所有文献的对照内容会一起删除，不可恢复」。
- 不存在「保留值但隐藏列」的中间状态。

### 2.5 单元格语义（复用 `021`）

- 自定义维度的值仍存于 `literature_matrix_cells`，使用相同字段：
  - `text`：0–2000 字；空串表示清除内容，但保留并递增 `version`。
  - `version`：创建前为 0；PUT 必须携带 `expected_version`，不一致 409 `version_conflict`。
  - `source`：可为空；非空时必须指向同项目、同论文、当前版本、当前成功解析的文本块；快照记录块、版本、解析 ID、页码与哈希。
- 证据状态沿用 `current` / `superseded_version` / `superseded_parse` / `missing`；换版、重解析、块删除后状态变化与固定维度完全一致。
- 单元格按论文删除时随 `papers` 外键级联删除，与固定维度一致。
- 给自定义维度保存空文字且不带块，与固定维度一样清除证据。

### 2.6 页面行为

矩阵面板新增两块：

1. **维度管理区**（仅可写时显示）：名称输入 +「添加自定义维度」；已建维度列表，每行可上移、下移、重命名、删除。重命名使用行内输入，保存时带当前 `version`。
2. **矩阵表**：表头顺序固定为「文献」→ 五个固定维度 → 自定义维度（按 `position`）。每个自定义列与固定列一样显示：
   - 有文字无证据：「未附证据」；
   - 证据有效：「原文第 N 页」链接，可跳阅读器并定位块；
   - 证据过期：对应「PDF 已换版 / 已重新解析 / 来源已不可用」提示；
   - 未填写：「未记录」。
   - 可写时显示「编辑<维度名>」按钮，打开与固定维度相同的编辑器（内容、页码、原文片段选择）。

- 分页按钮、`has_more`、刷新按钮行为不变。
- 维度管理失败（重复名、冲突、归档）显示中文错误；成功后就地刷新矩阵（含维度列表与新列）。
- 只读用户看到自定义列与证据，但无管理区、无编辑按钮。

## 3. 数据与接口

### 3.1 表 `matrix_dimensions`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | UUID | 主键 |
| `workspace_id` | UUID | FK `workspaces.id`，索引 |
| `project_id` | UUID | FK `projects.id`，索引 |
| `name` | varchar(40) | 去空白后 1–40 |
| `normalized_name` | varchar(120) | `name.lower()`；唯一约束 `(project_id, normalized_name)` |
| `position` | integer | `>= 0` |
| `version` | integer | `>= 1`，重命名时递增 |
| `created_by` | UUID | FK `users.id` |
| `created_at` | timestamptz | 创建时间 |
| `updated_at` | timestamptz | 更新时自动刷新 |

索引：`workspace_id`、`project_id`、`(project_id, position)`。

### 3.2 单元格键设计（决策）

**自定义维度的单元格通过外键引用维度定义。**

- `literature_matrix_cells.dimension_id`（UUID，可空）→ `matrix_dimensions.id`，`ON DELETE CASCADE`。
- `dimension` 列从 `varchar(16)` 扩为 `varchar(48)`：
  - 固定维度：取值为 `question` / `method` / `dataset` / `innovation` / `limitations`，`dimension_id IS NULL`；五个固定维度完全不动，主键 `(paper_id, dimension)` 保持。
  - 自定义维度：`dimension` 存键 `custom:<dimension_id>`，`dimension_id` 同时存该 ID。主键仍保证每篇论文每维度一行；多个自定义维度因 ID 不同而不冲突。
- CHECK 约束改为：
  `(dimension_id IS NULL AND dimension IN (五个固定值)) OR (dimension_id IS NOT NULL AND dimension LIKE 'custom:%')`。
- 这样既复用现有表、证据和并发逻辑，又由外键保证定义存在；删除定义时数据库层也不会留下孤儿。
- API 输出的 `dimension` 固定维度仍是原值；自定义维度输出 `custom:<id>`，因此 `CellOut` 形状不变，旧客户端读固定列不受影响。

### 3.3 迁移 0043

- 创建 `matrix_dimensions`。
- 删除旧 CHECK `ck_matrix_cell_dimension`，扩宽 `dimension`，增加 `dimension_id` 与外键/索引，创建新 CHECK。
- 降级：删除自定义单元格（`dimension_id IS NOT NULL`），恢复 `varchar(16)` 与旧 CHECK，删除外键、索引、列和表；固定维度数据不受影响。

### 3.4 接口

维度管理（`/api/v1/projects/{project_id}/matrix-dimensions`）：

- `GET ""`（viewer）→ `{items, total}`，按 `position, id`。
- `POST ""`（member，201）→ 单个维度；body `{name}`。
- `PATCH "/{dimension_id}"`（member）→ body `{name, expected_version}`；版本不符 409 `version_conflict`（含 `current_version`）。
- `PUT "/order"`（member）→ body `{ordered_ids: UUID[]}`；集合不符 409 `version_conflict`。
- `DELETE "/{dimension_id}"`（member，204）→ 事务内删除其单元格、维度和重排位置。

矩阵（沿用 `/api/v1/projects/{project_id}/literature-matrix`）：

- `GET ""` 增加响应字段 `dimensions: DimensionOut[]`（自定义维度，按位置）。`rows` / `has_more` 不变。
- `PUT "/{paper_id}/{dimension}"` 仅接受五个固定维度（`Literal`）。
- `PUT "/{paper_id}/custom/{dimension_id}"`（member）→ 与固定维度相同的 `CellInput`（`text`、`block_id`、`expected_version`）；维度必须属于该项目，否则 404。
- 两个写入接口共用同一保存函数：锁论文行、校验版本、校验证据块、写版本与来源快照。

维度输出：`{id, name, position, version, created_by, created_at, updated_at}`。

## 4. 验收标准

1. **创建与校验**：Given 一个活跃项目，When member 提交首尾带空白的合法名称，Then 201 且名称为去空白后的值、`position=0`、`version=1`；When 再提交仅大小写不同的同名，Then 409 `matrix_dimension_exists`；When 提交空串、纯空白、超过 40 字或含 NUL，Then 422。
2. **权限**：Given 非成员、viewer、member，When 分别调用管理接口，Then 非成员 404、viewer 403、member 成功；列表与矩阵读取对 viewer 可用。
3. **归档只读**：Given 已归档项目，When 新建/重命名/重排/删除维度或写自定义单元格，Then 均为 409 `project_archived`；When 读取矩阵，Then 200 且能看到已有自定义列与值。
4. **重排**：Given 三个维度，When member 以完整 ID 排列重排，Then 列表按新 `position` 返回；When 提交缺项/重复/过期集合，Then 409 `version_conflict`，原顺序不变。
5. **删除有值的维度**：Given 自定义维度下已有单元格和证据，When member 删除该维度，Then 204；读取矩阵不再返回该键的单元格；数据库不存在孤儿；其余维度 `position` 连续。
6. **单元格与证据**：Given 已解析论文的当前块，When 通过自定义维度写入文本和块，Then 返回 `dimension = custom:<id>`、来源 `current`；When 用过期 `expected_version` 覆盖，Then 409；When 换版/重解析，Then 来源状态变为 `superseded_*`；When 提交空文本，Then 清除内容与证据并递增版本。
7. **浏览器**：member 新建两个自定义维度、填写单元格、刷新后仍在、上移改变列顺序、确认删除后列与值消失；viewer/归档项目无管理入口。
8. **回归**：五个固定维度的接口、输出形状、证据与现有 `test_literature_matrix.py` 不变。

## 5. 技术决策与风险

- **决策：单元格用外键指向定义，而不是把定义内容复制进单元格。** 外键 + `ON DELETE CASCADE` 让删除不会留下孤儿；`custom:<id>` 键保留在现有复合主键中，避免重建主键和回填已有数据。`dimension_id` 与 `dimension` 的一致性由 CHECK 约束划分固定/自定义两类来保证。
- **决策：删除维度时直接事务性删除单元格。** 不增加确认参数：确认属于 UI 责任，服务端只接受明确的 DELETE；这样接口幂等语义一致，也不会出现隐藏数据的暗态。
- **决策：重排用完整有序 ID 数组。** 相比逐行 `expected_version`，单次请求能原子校验集合是否仍匹配，天然覆盖并发新增/删除；冲突用既有 `version_conflict` 约定。
- **决策：位置连续、按 `position, id` 排序。** 新建追加末尾、删除后重排，查询无需处理空洞或重复位置。
- **风险：** 名称不区分大小写的规则按 `str.lower()`，对 Unicode 不做完整 casefold；中文名不受影响，极端 ß/İ 等字符行为在可接受范围内。矩阵响应新增 `dimensions` 字段属于向后兼容的增量；固定维度输出保持不变。

## 6. 实施计划与完成定义

1. 写本规格并登记 `specs/README.md`，把 `MATRIX-02` 标为进行中。
2. 迁移 0043 + `MatrixDimension` 模型 + 单元格 `dimension_id` 模型约束。
3. 维度管理接口、自定义单元格写入接口、矩阵响应增加 `dimensions`。
4. 矩阵面板维度管理与附加列、中文错误文案。
5. 后端测试 `test_literature_matrix_custom.py`、Playwright `matrix-custom.spec.ts`。
6. 本地运行类型检查、Python 编译与需求检查；远端运行 PostgreSQL pytest 与 Playwright 后补第 7 节。

完成定义：上述验收项在本地静态检查和远端测试中均有证据；矩阵旧测试不回归。

## 7. 验收证据

远端验收待补：按协调约定，本工作副本不启动 PostgreSQL、不运行 pytest、不运行 Playwright。协调者需在远端执行：

- `cd backend && python -m pytest tests/test_literature_matrix_custom.py tests/test_literature_matrix.py`
- `cd web && npx playwright test e2e/matrix-custom.spec.ts e2e/matrix.spec.ts`

2026-12-03 本地静态验证（工作副本 `local/matrix-custom-dims`，未启动数据库）：

- `cd web && npm run typecheck`：退出码 0。
- `python -m compileall -q backend`：退出码 0。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`，退出码 0。
- 注意：本机默认 Python 未安装 FastAPI，无法在此副本导入应用；路由、模型与迁移由远端 pytest 的 `alembic upgrade head` 验证。
