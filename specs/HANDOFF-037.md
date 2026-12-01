# ResearchOS 交接：Spec 037 之后

从 [Spec 037](037-p1-literature-agent-two-tools.md) 和 [需求映射](REQUIREMENTS.md) 开始。工作区可能有跨规格的未提交改动，先看 `git status --short` 和局部 diff，不要清空、全量格式化或批量提交。不要把 `.env`、真实项目 PDF 或测试数据库目录发给外部模型。

## 可优先交给 DeepSeek 的任务

1. 项目页分析历史和状态文案：按现有只读 API 增加分页、优化空/错误界面，延续无障碍标签；补前端测试。不要在列表增加关键词、问题或 PDF 摘录。
2. 补验现有写作、周报、交付归档、实验图表等规格，补缺失的验收证据和操作文档；每次只推进一个可复现纵向切片。先读对应规格，不假定整个项目已验收。
3. 小型 CRUD 或报表迭代复用现有 `require_project` / `require_writable_project`，测试非成员、只读成员和归档项目。不接 Runner，不扩模型权限或自动外发。

## 不能当成普通 UI 改动的部分

- `literature_analysis.py` / `analysis_worker.py` 的执行行锁、预留先提交、回写前权限/版本复核、取消、超时不重发；这些修改应单独审查和走隔离库并发测试。
- `public_keywords` 是唯一业务查询来源，不来自研究问题、历史本地查询、PDF 摘录或模型。仅 PDF 页块有证据编号，`external_leads` 不是 `Evidence`。不要直接把 Crossref 返回内容接到模型上下文或报告。
- Runner 的执行边界、网络和产物权限、真实模型的工具选择质量评估属于后续独立设计/验收。

先改规格再编码，最后只记录实测。后端可从 `cd backend && .venv/bin/pytest -q tests/test_literature_analysis.py` 起跑（本机假上游 + 隔离 PostgreSQL，确认未设置外部 `TEST_DATABASE_URL`）；浏览器从仓库根运行 `backend/.venv/bin/python scripts/e2e.py analysis.spec.ts`，只使用隔离数据和假服务。不要迁移开发库、调用真实付费模型或擅自提交/推送。
