# 实验记忆（BRAIN-09）

- 状态：进行中（本地静态检查通过，远端验收待补，见第 7 节）
- 需求映射：`BRAIN-09`（实验记忆）
- 依赖：[032-p2-experiment-runs.md](./032-p2-experiment-runs.md)（实验运行身份）、[033-p2-experiment-input-versions.md](./033-p2-experiment-input-versions.md)（数据/环境版本）、[brain-project-memory-decisions.md](./brain-project-memory-decisions.md)（项目记忆存储、权限、归档只读与事件风格）

## 1. 问题、目标、范围

**问题**：一次外部实验之后，研究者知道试过什么、用了哪些参数与环境、得到什么结果、踩了什么坑、下一步决定什么。这些信息散落在聊天、笔记和个人记忆里；几周后回看时，很难确认它对应哪一次真实实验运行，也没有人提醒“这条经验是否仍然适用”。

**目标**：在项目内显式记录“实验记忆”，每条记录必须关联本项目已登记的真实实验运行，可选关联数据/环境版本与既有对象链接；支持编辑、删除、长期复查提醒和可追溯的来源链接。空项目、无运行、无记忆时显示明确中文空状态，不伪造实验数据。

**范围内**

- 复用迁移 `0044` 已创建的 `project_memories` 表与 `source_refs` JSONB；**不新增表、列或迁移**
- 实验记忆分类：`tried`（尝试与配置）、`outcome`（结果）、`lesson`（经验教训）、`decision`（决定与结论）
- 关联且校验同项目的 `experiment_run`；可选关联同项目的 `dataset`、`environment` 输入版本
- 列表、详情、新建、PATCH（乐观并发）、删除、显式“确认仍适用”、长期复查提醒查询
- 项目页“实验记忆”面板，含运行/版本证据链接、加载/失败/空状态
- 事件复用 `memory.create|update|delete`，载荷只有字段名
- 后端 pytest（真实 PostgreSQL，M1–M10）与 Playwright 端到端（E1–E4）

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 新建实验记忆表或在校验中放宽 0044 的 CHECK | 本切片明确复用现有存储；改动 schema 需要迁移，违背约束 |
| 平台执行实验、复现实验或自动写入记忆 | 只登记外部已经发生的事实；与 032 的非目标一致 |
| 从模型输出、对话或运行结果自动推断“经验教训” | 所有写入都是用户显式操作；不推测、不补全缺失字段 |
| 后台定时任务、邮件/站内通知 | 提醒只在查询时计算；“提醒”不等于“已通知” |
| 实验运行之间的因果/冲突图 | BRAIN-12 的范围；本切片只存文字与来源链接 |
| 验证 `links` 指向的对象仍存在 | 与 BRAIN-07 一致：`source_refs` 是出处提示，不是外键；已删除来源保留历史 |
| 全文检索、向量化或语义排序 | 条目数量有限；列表按创建时间倒序、提醒按复查时钟排序 |

## 2. 数据映射（不新增表/列）

迁移文件名为 `0044_memory_entries.py`，实际创建 `project_memories` 与 `decisions` 两张表。本切片**只写 `project_memories`**，把实验记忆映射到现有列：

| 实验记忆字段 | 存储位置 | 规则 |
| --- | --- | --- |
| `category` | `kind`（双向映射） | `tried↔context`、`outcome↔fact`、`lesson↔preference`、`decision↔constraint` |
| `title` | `title` | 连续空白压成一个空格后 1–200 字符，不含控制字符 |
| `body` | `body` | 去首尾空白后 1–5000 字符，允许换行/制表符，不含其他控制字符 |
| `run_id` + 运行标题 | `source_refs` 中唯一的 `{"object_type":"experiment_run","object_id":…,"label":运行标题}` | 必填；必须属于同一项目 |
| `dataset_input_id` | 可选的 `{"object_type":"experiment_dataset_input",…}` | 必须是同项目、`kind='dataset'` 的版本 |
| `environment_input_id` | 可选的 `{"object_type":"experiment_environment_input",…}` | 必须是同项目、`kind='environment'` 的版本 |
| `links[]` | 其余 `source_refs` 项 | `paper|note|task|meeting|submission|milestone|decision`；最多 15 项 |
| `version` / 创建者 / 更新者 / 时间 | 同名现有列 | 服务端维护；PATCH 必须带 `expected_version` |

**实验记忆的判定**：`project_memories` 中 `source_refs @> '[{"object_type":"experiment_run"}]'` 的行就是实验记忆。通用项目记忆接口仍可看到同一行（它是项目内记忆），不会重复存储。

**存储上限**：运行 1 项 + 数据版本 1 项 + 环境版本 1 项 + 链接 15 项 = 18 项，低于通用项目记忆的 20 项上限。服务端仍会再次检查总长度。

**为什么不存 `review_at`**：`project_memories` 没有复查时间列，而本切片禁止迁移。长期复查使用行内已有的 `updated_at` 作为“最近一次确认仍适用”的时钟（见 2.3）。

### 2.1 运行与版本校验

- `run_id`：必须是 UUID；查询时同时匹配 `experiment_run.id` 与 `project_id`。不存在或属于其他项目一律 404 `not_found`，不泄露存在性。
- `dataset_input_id` / `environment_input_id`：可省略或显式 `null`；提供时查询同时匹配 `id`、`project_id` 与 `kind`。类型不匹配（把 dataset id 传给 environment）同样 404。
- 输入版本可能在记忆创建后被删除（记忆不持有外键，不阻止删除）。读取时版本查不到就返回 `available: false`，保留写入时记录的标签，不编造新版本。
- 实验运行目前没有删除/归档接口（不可变记录）。若运行行因运维原因消失，记忆仍可读：`run.available=false`，标题沿用写入时的标签，提醒仍然显示，绝不伪造运行内容。
- 项目归档后所有读取照常，写入（新建/PATCH/复查/删除）返回 409 `project_archived`。

### 2.2 权限

- 非成员（含其他工作区）读写一律 404。
- viewer 可读列表、详情、提醒；新建、编辑、复查、删除 403。
- member 及以上可写项目内任何实验记忆，不限于创建者。
- 归档项目可读；写操作 409；响应中 `editable`/`deletable` 均为 `false`。
- 所有成功响应带 `Cache-Control: private, no-store`；时间统一 UTC 输出。

### 2.3 长期复查提醒

没有后台任务，也没有通知；提醒由查询即时计算：

- 条件：实验记忆行的 `updated_at <= now - stale_after_days`（边界包含）。
- `stale_after_days` 查询参数：1–3650，默认 180；`limit` 1–100，默认 20。
- 排序：`updated_at` 升序（最久未确认在前），再按 `id`。
- 响应返回 `now` 与 `stale_after_days`；每条附 `next_review_at = updated_at + stale_after_days` 与 `due`。
- 显式“确认仍适用”`POST /review` 将 `version+1`、`updated_by` 设为当前用户、`updated_at` 设为当前 UTC 时刻；内容不变，条目立即退出提醒。
- 编辑内容也会推进 `updated_at`（同样是“最近确认”），但未变化的 PATCH 不升版本、不推进复查时钟。

## 3. 接口

前缀 `/api/v1/projects/{project_id}/experiment-memories`。

- `GET ""?limit=50&offset=0`（viewer）→ `{items,total,offset,limit}`；按 `created_at` 倒序、`id` 稳定排序；`limit` 1–100。
- `GET "/reminders?stale_after_days=180&limit=20"`（viewer）→ `{items,total,now,stale_after_days}`。
- `POST ""`（member，201）：
  ```json
  {"category":"tried","title":"…","body":"…","run_id":"…",
   "dataset_input_id":null,"environment_input_id":null,
   "links":[{"object_type":"note","object_id":"…","label":"…"}]}
  ```
- `GET "/{memory_id}"`（viewer）。
- `PATCH "/{memory_id}"`（member）：`expected_version` 必填；`category|title|body|run_id|links` 置 `null` 为 422；`dataset_input_id/environment_input_id` 显式 `null` 表示解除关联；`links: []` 清空；未知字段 422；没有变化不升版本。
- `POST "/{memory_id}/review"`（member）→ 当前条目；见 2.3。
- `DELETE "/{memory_id}"`（member，204）。

条目 JSON：

```json
{
  "id":"…","project_id":"…","category":"tried","title":"…","body":"…",
  "run":{"id":"…","title":"…","outcome":"completed","available":true},
  "dataset_input":{"id":"…","label":"corpus · v3","available":true},
  "environment_input":null,
  "links":[{"object_type":"note","object_id":"…","label":"实验笔记"}],
  "created_by":"…","updated_by":"…","version":1,
  "editable":true,"deletable":true,
  "created_at":"…Z","updated_at":"…Z","last_confirmed_at":"…Z"
}
```

提醒条目在上面的基础上增加 `next_review_at` 与 `due`。

事件：新建/修改/复查/删除分别写 `memory.create|update|update|delete`，`object_type="memory"`。载荷只有 `{"changed":[字段名]}`；复查为 `{"changed":["reviewed"]}`，删除为 `{}`。不记录标题、正文、运行标题或版本标签。

## 4. 界面

项目页在“项目记忆”面板旁新增“实验记忆”面板：

- 顶部“长期复查提醒”：到期条目的分类标签、标题、复查时间、运行标题、`已到期` 标签和“确认仍适用”按钮；空状态“没有到期的实验复查提醒。”。
- 新建表单：类别（尝试与配置/结果/经验教训/决定与结论）、关联实验运行（必选）、标题、记录正文、可选数据版本、可选环境版本；没有运行时不显示表单，提示先登记实验运行。
- 列表：分类中文标签、标题、正文、运行链接（指向本页 `#project-experiments`）、数据/环境版本标签、更新时间；有写权限时显示编辑、确认仍适用、删除。
- 不可用的运行/版本显示“（运行记录不可用）/（版本记录不可用）”，不伪造标题或版本。
- 空状态：“还没有实验记忆。”；只读查看时同样明确。归档项目隐藏所有写控件。
- 所有加载、失败、空状态为中文；文本以 React 文本节点渲染，不拼 HTML；所有按钮和输入有可访问名称与稳定 `data-testid`。

## 5. 验收标准

后端用例使用真实 PostgreSQL，不 mock、不调用模型。用例文件 `backend/tests/test_brain_experiment_memory.py`。

- **M1 权限/隔离/归档**：`test_m1_roles_isolation_and_archive`。非成员 404；viewer 读 200、写 403；member 可改他人条目；跨项目 run/记忆 404；归档读 200、写 409 且 `editable/deletable=false`。
- **M2 校验与运行身份**：`test_m2_invalid_bodies_are_refused`、`test_m2_missing_or_foreign_run_and_wrong_input_kind_are_404`、`test_m2_bounds_and_hostile_text_are_kept_verbatim`。非法分类/标题/正文/未知字段/非法链接 422；缺失 run 422；不存在/跨项目 run 404；版本 kind 不匹配 404；边界长度可用；敌意文本原样存取。
- **M3 UTC 与缓存头**：`test_m3_utc_instants_and_cache_headers`。所有成功响应的 `Cache-Control` 为 `private, no-store`；时间带 UTC 偏移；数据库存储带时区。
- **M4 并发/部分更新/复查时钟**：`test_m4_edits_are_versioned_partial_and_idempotent`。旧版本 409 且带 `current_version`；部分 PATCH 只改发送字段；无变化不升版本；必填字段置 `null` 422；复查升版本并推进 `last_confirmed_at`。
- **M5 删除/非实验行/空状态**：`test_m5_delete_and_empty_states`。删除后列表/详情 404；通用项目记忆不会被当成实验记忆；空项目 `items=[]`、total 0。
- **M6 复查提醒**：`test_m6_reminders_are_bounded_sorted_and_inclusive`、`test_m6_missing_run_is_reported_not_fabricated`。边界包含；排序稳定；跨项目排除；`stale_after_days`/`limit` 越界 422；复查后退出提醒；运行行消失时 `available=false` 且提醒仍可见。
- **M7 归档项目提醒只读**：`test_m7_archived_project_reads_reminders_but_refuses_writes`。提醒可读、写 409。
- **M8 事件**：`test_m8_events_hold_field_names_only`。创建/修改/复查/删除事件类型正确，载荷只有字段名，不含标题/正文。
- **M9 有界列表**：`test_m9_lists_are_bounded_and_stable`。limit/offset 生效，越界 422，排序稳定。
- **M10 证据链接**：`test_m10_evidence_refs_are_resolved_from_the_same_project`。运行/数据/环境/链接正确解析；跨项目或类型不匹配 404；PATCH 可更换运行并清空版本/链接。

界面（真实浏览器，`web/e2e/brain-experiment-memory.spec.ts`）：

- **E1** `E1: a project without runs shows honest experiment memory empty states`：无运行项目显示空记忆、空提醒和“先登记实验”提示，无占位文本。
- **E2** `E2: a memory is tied to a real run and shows its evidence`：登记运行后新建记忆，分类标签、正文、运行链接可见；刷新后仍存在；无 `NaN/undefined/null`。
- **E3** `E3: edit, confirm and delete keep the record explicit`：编辑标题、确认仍适用、删除后恢复空状态。
- **E4** `E4: an archived project keeps the memory readable but hides writes`：归档后条目可读，表单/编辑/复查/删除控件消失。

## 6. 技术决策与风险

| 风险 | 处理 |
| --- | --- |
| 伪造实验数据 | 每条记忆必须有同项目真实运行；平台不执行、不补全；运行/版本缺失时显式标记 unavailable |
| 运行被删除或归档 | 运行接口没有删除/归档（不可变）；若行因运维消失，读取不崩溃、不编造，`available=false`，提醒仍显示；归档项目只读 |
| 输入版本被删除 | 记忆不阻止删除；读取时标 `available=false` 并保留写入时标签 |
| 通用项目记忆接口改写实验行 | 实验分类由 `kind` 双向映射，通用 UI 改类别会同步改变分类；通用 PATCH 不改 `source_refs`，运行链接保留；通用删除会一并删除实验记忆，符合“同一行”的事实 |
| 无法新增 `review_at` 列 | 明确以 `updated_at` 作为复查时钟，提供显式复查动作；规格与界面都写清“180 天未确认”，不假装是用户设定的日期 |
| 提醒造成“已通知”误解 | 只在查询时计算；没有后台任务、邮件或通知 |
| 跨项目/工作区泄露 | 所有查询先经 `require_project`，再按 `project_id` 过滤；按记忆 ID 与运行 ID 访问都带项目条件，越界 404 |
| 列表无上限增长 | 列表分页且 limit≤100；提醒 limit≤100；批量解析运行/版本时只查本次返回的 id |
| 文本注入 | 服务端只校验长度与控制字符，原样存储；前端用文本节点渲染；事件不记录文字 |
| 0044 文件命名与内容不一致 | 迁移文件名为 `memory_entries`，实际表为 `project_memories`；本规格以实际表为准，不改迁移 |

**未验证的假设**：真实 PostgreSQL 上的 JSONB 包含查询、UTC 行为、索引与归档规则按现有测试套路验证；本工作树不运行本地 pytest/Playwright，远端验收待补。

## 7. 实施计划与验收证据

1. 在本工作树确认 0044 两张表与现有项目记忆模式（不改迁移）。
2. 追加实验记忆请求/响应模型（`schemas.py` 末尾），`category↔kind` 映射与来源链接校验。
3. 新增 `backend/researchos/api/experiment_memory.py`，注册到 `main.py`；列表/详情/创建/PATCH/复查/删除/提醒。
4. 后端 pytest M1–M10。
5. 前端类型（`types.ts` 末尾）、`ExperimentMemory.tsx` 面板、项目页挂载、错误码中文文案。
6. Playwright E1–E4。
7. 更新 `specs/README.md` 与 `REQUIREMENTS.md` 的 BRAIN-09 行。

**本地静态检查（本工作树，2026-12-03）**

- `python -m compileall -q backend`：通过
- `python -m pyflakes` 本切片改动的 Python 文件：通过
- `python scripts/check_requirements.py`：通过
- `cd web && npx tsc --noEmit`：通过
- `git diff --check`：通过

**远端验收待补**：真实 PostgreSQL pytest（M1–M10）与 Playwright（E1–E4）尚未在本工作树运行。完成定义：静态检查通过且远端两类验收通过后，才可把 BRAIN-09 从“进行中”改为“完成”。
