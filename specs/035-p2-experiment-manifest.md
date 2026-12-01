# 035：外部实验记录清单（P2.1 / EXTRA-08 基础）

## 目标与边界

从同一实验导出已登记的输入、参数、状态、结果，以及当前附件的名称、UUID、字节数和 SHA-256。不打包附件字节，不执行实验，不评价可复现性。附件可以后续追加，因此清单是导出时的快照，不是永久固定的版本。

## 契约与权限

`GET /api/v1/projects/{project_id}/experiment-runs/{run_id}/manifest` 返回 UTF-8 JSON 附件；字段 `schema_version=1`、`project_id`、`exported_at`、`run`（已有 `RunOut`）、`artifacts`（已有附件元数据）、`reproduction_status=not_verified`。沿用实验读取授权，viewer 可下载，非成员及错项目返回 404，归档可读。禁止共享缓存。不需要迁移。项目页实验详情提供入口。

## 验收

隔离库验证同项目 viewer 可以下载、错项目拒绝、手填和关联输入兼容、附件元数据正确且不包含文件正文。浏览器下载并读回所登记实验的清单。

2026-11-30：实验数据库用例 3/3 通过，含手填兼容与固定输入；viewer 下载并匹配附件元数据，跨项目及非成员 404。隔离浏览器 1/1 通过，下载清单并验证数据版本、附件哈希及未复跑标记。Ruff、mypy、TypeScript 通过。
