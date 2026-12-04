# TEAM-01：实验室视图

## 接口

`GET /api/v1/workspaces/{workspace_id}/lab-view?recent_limit=20`

- 权限：工作区 `viewer` 及以上；外部协作者过期返回 403，非成员返回 404。
- 只读、确定性、无模型、无网络；`Cache-Control: private, no-store`。
- 返回工作区名称；成员（`research_role`、规范化的 `capabilities`、外部有效期/过期、账号启用状态）；项目状态计数；共享资源计数（文献、数据集、环境、结果附件、稿件、组会）；最近活动（有界，默认 20，最大 50）；每成员未完成任务与运行中实验。
- 归档项目仍出现在计数与列表中，但标记 `read_only=true`，并且不参与“未完成负载”。共享资源仍按项目统计。
- 负载定义：任务为 `todo/doing/blocked` 且 `assignee_id` 为该成员；实验为状态 `queued/running` 的 `ExperimentFlowRun` 且 `created_by` 为该成员。`ExperimentRun` 是终态记录，没有运行中状态，因此不冒充“开放实验”。
- 排序：成员按显示名（大小写折叠）再按用户 id；项目按创建时间倒序再按 id；活动按创建时间倒序再按事件 id。成员上限 500、项目扫描上限 500、项目列表 50、活动 50。

## 前端

`LabView.tsx` 作为 `TeamHub` 的第一个面板挂载，展示成员/角色/能力、项目状态、共享资源、最近活动和成员负载。所有类型只在该组件内定义，未修改 `web/src/lib/types.ts`。只有 `GET /auth/admin/config` 返回 `enabled=true` 时才显示账号停用/启用按钮。

## 测试

`tests/test_lab_view.py` 覆盖角色可见性、外部 404、空工作区、归档项目的只读标记与负载排除、共享资源计数、最近活动、逐成员负载与确定性排序。
