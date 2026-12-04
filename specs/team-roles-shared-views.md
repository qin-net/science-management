# TEAM-02/TEAM-03 科研角色、细粒度授权与共享文献视图

## 1. 问题与范围

TEAM-02 要求区分学生、导师、管理员、负责人和外部协作者，并把查看、编辑、运行、分享、管理拆成可分别授予的能力；外部协作者必须有有效期，到期后由服务端拒绝。TEAM-03 要求方向、共享文献和共享图谱共享的是“已授权对象”，不是复制数据；原文、向量与检索结果都必须按调用者权限过滤。

本规格覆盖：

- `workspace_members` 增加科研角色、显式能力集和 UTC 到期时刻；旧行按原角色回填，原 owner/admin/member/viewer 行为不变。
- 成员管理接口支持分配科研角色、能力和有效期；负责人/管理员管理成员，导师按文末规则管理学生。
- 共享文献视图：工作区级列表只保存对现有 `papers` 的引用；读取、搜索、增删都按工作区与能力过滤。
- 现有项目、原文块、检索、图谱/相关研究和模型运行接口统一执行过期检查与能力检查。

非目标：Keycloak/OIDC、邀请邮件、跨工作区协作、复制文献或向量、独立图谱存储、审批流。

需求映射：TEAM-02、TEAM-03；不改变 TEAM-01 的 Workspace 边界。

## 2. 角色、能力与用户场景

### 2.1 兼容矩阵

| 旧角色 | 回填科研角色 | 回填能力 | 旧语义 |
| --- | --- | --- | --- |
| owner | owner | view/edit/run/share/manage | 全部管理，可授予 owner |
| admin | admin | view/edit/run/share/manage | 管理非 owner 成员 |
| member | student | view/edit/run | 可读写项目、可发起运行 |
| viewer | student | view | 只读 |

能力含义：

| 能力 | 允许 |
| --- | --- |
| view | 读取工作区、项目、原文块、共享文献视图 |
| edit | 新建/修改/删除研究内容（项目、笔记、任务等） |
| run | 解析、检索、模型问答/分析、实验与外部查询等运行型操作 |
| share | 创建、修改、删除共享文献视图及其中条目 |
| manage | 管理工作区成员；仅旧角色 admin/owner 可进入成员管理 |

科研角色默认能力：student=`view/edit/run`；advisor/admin/owner=全部；external=`view`。显式能力必须是该角色允许的子集且必须包含 `view`；owner 始终保留全部能力。external 不得获得 `share`/`manage`，student 默认也不得获得；owner 可显式调整 student/advisor/admin 的能力。

### 2.2 管理规则

- 负责人（旧角色 owner）可管理所有成员并授予 owner；管理员（旧角色 admin）可管理除 owner 外的成员，不能授予 owner；两者都必须仍有 `manage` 能力。
- 导师（research_role=advisor，旧角色 member）只有在持有 `manage` 时才能管理学生：可添加学生、修改学生能力（只能 view/edit/run）和移除学生；不能管理管理员、负责人、其他导师或自己，不能设置有效期。
- 学生与外部协作者不能管理成员或共享视图。
- 降级立即生效：能力写库后下一次请求按新能力拒绝，无客户端缓存。

### 2.3 外部协作者有效期

- 必填，服务端以 UTC 保存。非 external 成员也可选配到期时刻。
- 边界为左闭右开：`now < expires_at` 有效，`now >= expires_at` 已过期；恰好等于到期时刻即拒绝。实现比较 `expires_at <= now`。
- 过期后所有工作区/项目/共享视图请求返回 403 `membership_expired`；`GET /workspaces` 不再列出该工作区。非成员仍返回 404，避免泄露工作区是否存在。
- API 接受已过去的时间用于立即撤销；响应中的时间为带时区 ISO 8601。

### 2.4 页面状态

项目页新增“团队角色与共享文献”面板：

- 成员列表显示科研角色、能力标签和有效期；有管理权的用户可改角色、勾选能力、填写到期时间并保存/移除。
- 添加成员表单选择科研角色、能力和外部到期时间；不合法组合由服务端返回中文错误。
- 共享视图列表显示名称与条目数；可展开查看、在视图内搜索、把当前项目文献加入视图。
- 加载、空列表、失败和 403 拒绝均可见；外部过期用户打开项目页看到“拒绝访问”和过期说明。

## 3. 数据与接口

### 3.1 迁移 0049

`0049_team_roles.py`，`down_revision = "0048"`。

- `workspace_members.research_role`：非空，取值 student/advisor/admin/owner/external。
- `workspace_members.capabilities`：非空 JSONB 数组，只能包含 view/edit/run/share/manage。
- `workspace_members.expires_at`：可空 timestamptz；external 必须非空。
- 回填后删除服务端默认值；新增检查约束 `ck_member_research_role`、`ck_member_capabilities`、`ck_member_external_expiry`。
- 新表 `shared_literature_lists`（workspace_id、name、description、version、created_by、时间戳；工作区内名称唯一）与 `shared_literature_items`（list_id、paper_id、added_by、created_at；联合主键，删除列表级联）。条目只引用 `papers.id`，不复制标题、原文或向量。

### 3.2 成员接口

- `GET /workspaces/{workspace_id}/members`：需要 `view`；返回 `role`、`research_role`、`capabilities`、`expires_at`。
- `POST /workspaces/{workspace_id}/members`：需要管理权。请求允许旧字段 `role` 或新字段 `research_role`、`capabilities`、`expires_at`。只传旧 `role` 时使用 2.1 的兼容默认值。
- `PATCH /workspaces/{workspace_id}/members/{user_id}`：可只改角色、能力或到期时间；改角色时未显式给能力则重置为该角色默认值；external 离开时若未显式给到期时间则清空。
- `DELETE` 不变，新增过期检查与导师/负责人规则。
- 错误：`expiry_required`、`invalid_capabilities`、`invalid_role_combination` 为 422；`forbidden` 403；`last_owner` 409；`already_member` 409；非成员 404。
- 成员变更写入追加事件 `member.*`，payload 含前后角色、能力和到期时间，不含会话或密钥。

### 3.3 共享文献接口

前缀 `/workspaces/{workspace_id}/shared-literature`：

- `GET ""`：`view`；最多 100 个视图，附条目数。
- `POST ""`：`share`；名称 1–200，描述≤5000，同名 409 `shared_list_exists`。
- `PATCH/DELETE "/{list_id}"`：`share`；PATCH 使用 `expected_version` 乐观并发。
- `GET "/{list_id}"`：`view`；分页最多 200，只返回同工作区且仍存在的论文元数据。
- `GET "/{list_id}/search?q="`：`view`；只在当前视图的条目中按标题/摘要搜索，最多 100，`%`/`_` 转义。
- `POST "/{list_id}/items"`：`share` 且 `edit`；论文必须属于同一工作区，否则 404；重复 409 `already_shared`。
- `DELETE "/{list_id}/items/{paper_id}"`：`share`。
- 所有响应 `Cache-Control: private, no-store`。列表本身也按 workspace_id 过滤，跨工作区 id 返回 404。

### 3.4 现有接口的能力接入

- `require_workspace/require_project` 先检查成员是否存在、是否过期，再按 minimum 映射：viewer→`view`、member→`edit`、admin→`manage`（且旧角色 admin/owner）。owner 检查旧角色 owner 且 `manage`。
- 新增 `require_run_project`（`run` + 活跃项目）和 `require_capability_project`（`run`，保留归档项目原有只读运行语义）。
- 接入：解析重解析、取消解析、文献搜索/引文网络、问答/总结、综述/动机/局限/实验设计、翻译、方向报告、文献分析的启动/推进/取消、Agent 记录写入。原有 viewer 可用的只读检索与明确允许的模拟审稿保持不变。

## 4. 验收标准

- Given 旧 owner/admin/member/viewer 行，When 执行 0049 迁移，Then 三列回填为 2.1 矩阵，旧写入/读取行为不变。
- Given 学生，When 创建共享视图，Then 403；Given 导师，When 创建共享视图，Then 201。
- Given 管理员，When 授予 owner 或修改 owner，Then 403；Given 负责人，When 授予 owner，Then 201；最后一位 owner 降级/移除仍为 409 `last_owner`。
- Given 导师，When 修改学生能力，Then 200；When 修改管理员，Then 403。
- Given 外部协作者缺少到期时间，When 添加，Then 422 `expiry_required`；给定未来时刻，Then 可访问；当 UTC 时刻达到或超过到期时间，Then 项目、成员、共享视图和原文/图谱接口均 403 `membership_expired`，`GET /workspaces` 不列出该工作区。
- Given 成员有 edit 无 run，When 发起外部检索/解析，Then 403；授予 run 后 Then 成功。
- Given 成员从 edit 降为 view，When 立即写笔记，Then 403；读取仍 200；恢复 edit 后写入成功。
- Given 两个项目两篇文献，共享视图只加入其中一篇，When 外部协作者读取和搜索，Then 只返回该篇；搜索非共享标题为空；非成员和其他工作区为 404；跨工作区加入条目为 404。
- Given 项目归档，When 读取共享视图，Then 200；When 发起需 run 的搜索，Then 409 `project_archived`。
- Given 到期时间，When 读取成员与工作区响应，Then ISO 时间带 UTC 时区。
- Given 共享视图和成员响应，Then `Cache-Control: private, no-store`。

## 5. 技术决策与风险

- 保留旧 `role` 列作为 owner/admin 管理门槛，能力集作为对象访问判定；回填保证兼容，避免一次性重写全部调用点。
- 新角色与显式能力不做客户端缓存；每次请求服务端查库，降级/过期即时生效。
- 共享视图只存引用，避免文献副本、向量副本与跨工作区泄漏；搜索始终带 `list_id + workspace_id` 双重条件。
- 外部过期返回 403 而非 404：调用者已知该工作区；非成员继续 404，避免存在性泄露。
- 风险：新增的能力检查接入了多个运行入口，仍需远端 PostgreSQL + Chromium 全量回归；旧客户端只传 `role` 时依赖兼容默认值；若未来允许学生持有 share，需同步扩展导师可管理的能力子集。
- 导师管理规则是一期产品约束：只管理学生，不能设置 expiry；管理员/负责人可管理外部协作者。

## 6. 实施与完成定义

先迁移与模型，再实现安全检查和成员接口，随后共享文献接口与前端面板，最后补后端测试、Playwright 用例、需求映射。完成定义：静态检查通过；本地不运行 pytest/Playwright，远端 PostgreSQL、Chromium 与 `scripts/check.sh` 验收后回填证据并考虑改为“完成”。

## 7. 验收证据

2026-12-03 在本地 worktree `local/team-roles`（基于 c4174c0）实现。

- `python -m compileall -q backend`：通过。
- `python scripts/check_requirements.py`：通过。
- `cd web && npx tsc --noEmit`：通过（含新组件、页面引用和 `e2e/team-roles.spec.ts`）。
- 后端新增 `tests/test_team_roles.py`（角色/能力矩阵、过期边界、即时降级、旧语义、共享视图过滤、跨工作区 404、归档、UTC、run 能力）。
- 前端新增 `e2e/team-roles.spec.ts`（设置面板分配角色/能力/expiry、外部成员只看到共享文献、过期后拒绝访问）。
- 按要求未在本机运行 pytest/Playwright；远端 PostgreSQL/Chromium 验收待补。
