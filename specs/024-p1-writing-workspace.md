# 024：可追溯的写作工作区（P1.4 第一切片）

## 1. 目标

从项目的研究方案进入手工写作，保存大纲和草稿，保留版本、差异和引用检查。由本地服务组装，不依赖 PaperAgent；固定候选的许可证限制见 D-010，本切片不下载运行或复制该代码。不接 AI 生成、富文本/公式、LaTeX 编译、多人实时协作。

## 2. 行为和权限

活跃项目 member 可创建和修订，项目 viewer 和归档项目可读。每次保存生成新版本并校验上一版本号，409 不覆盖。一个研究问题下先支持一份稿件。UI 显示当前或历史大纲/草稿、可比较两版本。文字和 Markdown 按文本展示，不渲染用户 HTML。

## 3. 数据与接口方向

迁移 `0021` 新增 `manuscripts` 与 `manuscript_versions`，每个研究问题一个稿件族。标题最多 200 字、大纲 8000 字、草稿 16000 字；大纲和草稿至少填一项。可选 `plan_version`（同问题的确切版本号）。原文引用格式 `[[cite:key]]`，key 是 1–32 位字母、数字、`_` 或 `-`；最多十个不同 key。写请求 `citations` 显式提供每个 key 对应的块 UUID，必须来自同项目论文的当前成功解析；未知、重复、未使用或格式错误的键拒绝保存。存 PDF 版本、解析 ID、块 ID/页码及哈希，不复制 PDF 原文。读历史时计算 `current`、`superseded_version`、`superseded_parse`、`missing`，不重绑；当前项打开确切 PDF 页。

以 `/projects/{project_id}/research-questions/{question_id}/manuscript` 为前缀：GET 返回当前稿件及分页版本号（10 条默认、最大 30）；PUT 带 `expected_version` 追加（首次 0）；GET `/versions/{number}` 读指定版本。GET `/compare?before=1&after=2` 返回大纲和草稿逐行差异；需两个不同版本，过长差异只显示前 500 行并明确提示。写入以问题行锁串行化，读请求禁止共享缓存。界面从研究问题进入写作，用户可从 PDF 页选块并指定引用键，也可查看版本及对比。

章节结构不落库：每次读取用 `section_structure` 从该版本已保存的大纲和草稿确定性解析 ATX 标题（忽略围栏代码块），逐项返回 `source/level/title/line/offset`，不合并、不推断缺失章节。写作页在“草稿”之后展示“章节结构”，按层级缩进并标明来源与行号；没有标题时显式提示。

## 4. 验收方向

从含真实 PDF 来源的方案新建稿件、保存两版、比较且读回历史；无效或跨项目引用拒绝，不把 DOI/书目信息存在当作原文支持；修改或删除原 PDF 后原稿件和引用快照不变，只显式更新可用状态；viewer 不可写。

## 5. 取舍

先建立人工流程及可验证引用，不把段落自动生成和 PaperAgent 验证混入本切片。只有真实验收的子项才标完成。

## 6. 下一步

补齐输入方案和引用契约 → 写前完善规格 → 迁移和接口 → 页面 → 隔离验收。

## 7. 验收证据

后端及人工写作切片的浏览器验收已通过，见下方日期记录。

2026-11-29：稿件、研究方案和底座定向测试 17 通过（含 `alembic check`）；覆盖两版、并发冲突、引用键范围、权限、来源换版/重解析/删除和差异截断。Ruff、mypy、前端类型检查通过。首轮浏览器验收到保存原文引用和打开修订表单；第二次填写非空草稿时，测试定位器超时。已按无障碍 textbox 角色修正用例；重跑审批因上下文容量不足未执行。不能把端到端标为通过。

无网络监听的契约测试补验：同一引用键可在正文中重复出现，但必须恰好绑定一次；缺失、重复绑定及未使用的键均拒绝。该结果不代替浏览器验收。

2026-11-30：隔离 Chromium 写作用例通过，验证绑定原 PDF、修订第二版、逐行比较和刷新读回旧版；与周报合跑 2/2 通过。仍不包含自动写作和语义真实性校验。

上述 2026-11-29 记录的浏览器重跑审批缺口已由本条关闭。

2026-11-30 当前工作树复核：`env -u TEST_DATABASE_URL .venv/bin/pytest -q tests/test_weekly_reports.py tests/test_delivery_archives.py tests/test_radar.py tests/test_foundation.py::test_models_and_migrations_do_not_drift` 6 通过；`backend/.venv/bin/python scripts/e2e.py e2e/manuscripts.spec.ts e2e/weekly-report.spec.ts e2e/radar.spec.ts` Chromium 3/3 通过，其中写作用例再次验证绑定原 PDF、两版比较和刷新读回。
