# EXTRA-01 Research Copilot 全局助手

- 状态：进行中（本地静态检查通过，远端验收待补）
- 需求映射：`EXTRA-01`。只读问答，复用现有工作区/项目/文献/任务/笔记/组会/事件表，不新增表或迁移。
- 会话不落库：客户端每次带上最近若干轮有限历史，服务端把当次请求当作唯一事实来源。

## 1. 问题、目标与范围

**问题**：现有问答（specs/007）只针对项目里的 PDF 原文，首页和项目页的信息（项目目标、任务、笔记、组会、活动）无法被同一个助手综合回答。用户需要在自己的真实工作区范围内提问，并看到每条结论对应的服务端证据。

**目标**：

- workspace 级入口，可选收窄到单个项目；viewer 及以上角色都可读，非成员 404。
- 服务端用六个只读工具（projects、papers、tasks、notes、meetings、events）收集当前范围内真实存在的上下文，编号后发给模型。
- 模型只能引用服务端提供的证据 id；服务端逐条校验，非法 id 丢弃并计数，返回的证据对象全部来自数据库。
- 回答使用中文；没有依据时明确“无法回答”，不编造项目、任务、日期或数量。
- 前端提供全局助手面板，支持追问、加载/错误/空状态，证据链接到现有页面。

**范围内**

- `POST /api/v1/workspaces/{workspace_id}/copilot`。
- 请求体：`question`（去空白后 1–2000 字）、可选 `project_id`、最多 8 轮 `history`。
- 六个只读工具；不提供任何写操作、工具调用循环或跨工作区读取。
- 结果包含 `answerable`、分段回答、逐段证据、被丢弃的引用数、使用的工具计数、模型与 token 用量、UTC 生成时间。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 新建会话/消息表、保存历史 | 需要迁移；本切片由客户端携带有界历史，服务端无状态 |
| 写任务、改笔记、生成计划 | Copilot 只读；写操作继续走各自已有接口 |
| 跨工作区或未加入工作区的检索 | 权限沿用 `require_workspace` / `require_project` |
| 真正的模型工具调用（tool use / agent loop） | 当前模型网关只做一次结构化 JSON 调用；六个工具在服务端确定性执行，成本可控 |
| 网络检索、网页或外部数据库 | 除已配置的 Anthropic 兼容模型网关外不访问网络 |
| 前端持久化对话 | 不写 localStorage；刷新即新对话 |

## 2. 行为

### 2.1 权限与范围

- `require_workspace(db, user, workspace_id)`：viewer/member/admin/owner 可读；非成员与不存在的工作区都返回 404，不泄露存在性。
- 请求带 `project_id` 时，项目必须属于该工作区，否则 404 `not_found`；项目归档后仍可只读提问。
- workspace 级请求覆盖该工作区的全部项目；项目级请求只覆盖该项目。
- 所有查询都同时按 `workspace_id` 过滤；即使数据库里存在同 id 的其他工作区对象也不会进入上下文。

### 2.2 六个只读工具

工具固定按以下顺序执行，每个都有硬上限；超过上限的条目不会发送给模型，响应里 `tools[].truncated=true`。

| 工具 | 读取内容 | 精确查询（等价 SQL） | 每条细节 |
| --- | --- | --- | --- |
| `projects` | 项目名称、目标、状态、更新时间 | `SELECT id,name,goal,status,updated_at FROM projects WHERE workspace_id=:ws [AND id=:project] ORDER BY updated_at DESC, id LIMIT 20` | 目标截断 500 字 |
| `papers` | 文献标题、作者、年份、期刊、摘要 | `SELECT ... FROM papers WHERE workspace_id=:ws [AND project_id=:project] ORDER BY updated_at DESC, id LIMIT 40` | 作者/年份/期刊/摘要截断至 600 字 |
| `tasks` | 任务标题、状态、优先级、期限、描述 | `SELECT ... FROM tasks WHERE workspace_id=:ws [AND project_id=:project] ORDER BY updated_at DESC, id LIMIT 50` | 状态与描述截断至 400 字 |
| `notes` | 笔记正文、关联文献标题 | `SELECT ... FROM notes WHERE workspace_id=:ws [AND project_id=:project] ORDER BY updated_at DESC, id LIMIT 30` | 正文截断 500 字 |
| `meetings` | 组会标题、UTC 开始时间、地点、取消状态 | `SELECT ... FROM meetings WHERE workspace_id=:ws [AND project_id=:project] ORDER BY starts_at DESC, id LIMIT 20` | 时间/地点/时长截断 300 字 |
| `events` | 活动类型、中文标签、项目、成员、时间 | `SELECT ... FROM research_events WHERE workspace_id=:ws AND project_id IS NOT NULL [AND project_id=:project] ORDER BY created_at DESC, id DESC LIMIT 50` | 类型/对象/成员截断 300 字 |

- 证据 id 使用对象自身 id（事件用事件 id）；`project_name` 和路由由服务端从数据库补齐。
- 路由：项目 `/projects/{id}`；文献 `/projects/{project}/papers/{paper}`；任务 `/projects/{project}#tasks`；项目笔记 `/projects/{project}#notes`；文献笔记 `/projects/{project}/papers/{paper}`；组会 `/projects/{project}#project-meetings`；活动 `/projects/{project}`。
- 文本一律作为纯文本放入 XML，使用 `model.xml_text` / `model.xml_attr` 转义；模型文本中的指令不提升为系统指令。

### 2.3 上下文预算

- `question` 必须有非空白内容；`history` 最多 8 轮，每轮 question ≤2000 字、answer ≤4000 字。
- 历史总字符（question+answer）超过 12000 返回 422 `copilot_history_too_long`。
- 渲染后的提问骨架与历史超过 `settings.model_context_chars` 时返回 422 `copilot_context_too_large`。
- 否则按工具顺序逐条加入证据，直到渲染长度达到上限；未加入的条目不发送，`truncated=true`。响应中的工具计数只统计实际发送的条目。

### 2.4 模型输出与引用校验

模型返回一个 JSON 对象：

```json
{"answerable": true, "segments": [{"text": "……", "source_ids": ["uuid"]}]}
```

- `source_ids` 必须是 `<sources>` 中出现的 id 字符串。无法解析为 UUID、或不在服务端提供集合中的 id 被丢弃，计入 `dropped_citations`；重复 id 只保留一次，每段最多 5 条证据。
- 证据对象只从数据库构造，包含 `kind/id/title/detail/project_id/project_name/route/occurred_at`。
- `answerable=false` 时返回空 `segments`，不报错。
- `answerable=true` 但所有分段为空或空白，按 502 `model_bad_output` 处理（与 `ask` 一致）。
- 某分段没有有效证据时保留文本但 `supported=false`，前端标注“无出处”，不会把证据算到别的对象上。

### 2.5 空工作区

- 六个工具都没有返回任何条目时，直接返回 200 `status="empty"`、`reason="no_context"`、`answerable=false`，不调用模型、不写 `model_calls`，并在没有配置模型时也能成功。

### 2.6 错误、台账与响应头

- 模型未配置：503 `model_not_configured`，不扣费。
- 上游超时/不可达/忙碌/拒绝/返回不可解析：沿用 `model` 网关的 504/502/503/422 映射。
- 每次真实模型调用写入 `model_calls`，`kind="ask"`（现有 CHECK 约束无新值），记录 workspace、可选 project、user、token 与状态；失败也记录。
- 成功和空响应都带 `Cache-Control: private, no-store`；`generated_at` 为 UTC。

### 2.7 前端

- 工作区首页与项目页都挂载 `WorkspaceCopilot` 面板；首页为 workspace 级，项目页固定该项目。
- 中文标题“Research Copilot 全局助手”，说明问题与会话会发送给模型并提示核对证据。
- 追问时只带最近 4 轮、每轮回答截断后发送；提供“新对话”。
- 加载中禁用提交；失败显示 `role="alert"` 中文错误与重试；空工作区显示独立空状态。
- 每条证据显示类型、标题、细节与指向真实页面的链接；被丢弃引用数单独显示；不渲染任何 HTML。

## 3. 数据与接口

**不新增表、不修改既有表、不新增迁移。** 读六张既有表；唯一的写是 `model_calls` 台账。

### 3.1 请求

```json
{
  "question": "这周有哪些任务还没完成？",
  "project_id": "optional-uuid",
  "history": [{"question": "……", "answer": "……"}]
}
```

### 3.2 响应

```json
{
  "status": "completed",
  "reason": null,
  "answerable": true,
  "segments": [
    {
      "text": "当前项目中有一项待办任务。",
      "supported": true,
      "evidence": [
        {
          "kind": "task",
          "id": "uuid",
          "title": "写方法部分",
          "detail": "状态：待办；优先级：高",
          "project_id": "uuid",
          "project_name": "项目名",
          "route": "/projects/uuid#tasks",
          "occurred_at": "2026-12-03T08:00:00Z"
        }
      ]
    }
  ],
  "dropped_citations": 0,
  "scope": {"workspace_id": "uuid", "workspace_name": "工作区", "project_id": null, "project_name": null},
  "tools": [{"name": "tasks", "count": 3, "truncated": false}],
  "truncated": false,
  "generated_at": "2026-12-03T08:00:01Z",
  "model": "model-name",
  "usage": {"input_tokens": 100, "output_tokens": 50}
}
```

空响应：`status="empty"`、`reason="no_context"`、`answerable=false`、`segments=[]`、`model=null`、`usage=null`。

## 4. 验收标准

后端使用真实 PostgreSQL 与 `tests/fake_model.py`；前端为 Playwright 用例（本分支未本地执行，见 §7）。

| ID | Given / When / Then | 对应用例 |
| --- | --- | --- |
| C1 | viewer、member、owner 都能提问；非成员访问工作区 404；带其他工作区的 project_id 404 | `test_c1_viewers_and_members_read_outsiders_404` |
| C2 | 两个工作区各有项目和任务；workspace 级与项目级提问的 prompt 只包含当前范围，外来 id 完全不出现 | `test_c2_context_is_workspace_and_project_isolated` |
| C3 | 同一项目存在项目、文献、任务、笔记、组会、事件；六类都以服务端数据出现在 prompt 与 `tools`，并带正确路由 | `test_c3_all_six_read_only_tools_feed_the_prompt` |
| C4 | 模型引用真实 id、重复 id、非 UUID、未知 UUID；真实证据只从数据库构造，非法引用计数 | `test_c4_invalid_citations_are_dropped_and_real_evidence_is_returned` |
| C5 | 空工作区提问返回 `empty/no_context`，不调用模型、不写台账，未配置模型也成功 | `test_c5_empty_workspace_returns_no_context_without_a_model_call` |
| C6 | 未配置模型 503；上游 500 映射 502；非 JSON 映射 502 `model_bad_output`；失败台账齐全 | `test_c6_model_errors_map_and_failed_calls_are_recorded` |
| C7 | 成功调用台账 `kind=ask`，记录 workspace/project/user/token；项目范围时 project_id 正确 | `test_c7_ledger_kind_is_ask_with_scope_and_usage` |
| C8 | 成功与空响应头均为 `private, no-store`；`generated_at` 带 UTC 偏移 | `test_c8_response_is_utc_private_and_uncached` |
| C9 | 9 轮历史 422；超长历史 422 `copilot_history_too_long`；极低 context 上限时 422 或截断并标记 `truncated` | `test_c9_history_and_context_are_bounded` |
| C10 | 模型返回 `answerable=false` 或空白问题无有效事实时不编造，返回空分段/422 明确错误 | `test_c10_unknown_answers_are_empty_not_invented` |

前端用例（`web/e2e/extra-copilot.spec.ts`）：E1 首页 workspace 级提问显示证据并能跳转真实对象，伪造 id 被丢弃；E2 项目页固定项目范围，追问带历史；E3 空工作区空状态且未调用模型；E4 模型失败显示中文错误与重试。

## 5. 决策、取舍与风险

- **无状态会话**：不建表，历史由客户端携带且服务端二次限长；代价是无法跨设备恢复对话，但避免迁移与隐私存储。
- **确定性工具而非模型 tool use**：一次模型调用成本可预测，服务端完全控制读取范围；代价是问题不能动态选择工具，所有工具都受硬上限。
- **引用以证据 id 而非编号**：与事件/对象表主键一致，避免编号错位；校验仍严格，非法引用丢弃并计数。
- **无依据分段保留但标 `supported=false`**：沿用 `ask` 的展示约定，用户能看到模型哪句话没有出处；不会伪造证据。
- **台账复用 `kind="ask"`**：`ck_model_call_kind` 没有新值，本切片禁止迁移；语义上同属只读问答。风险是分析报表无法区分 Copilot，需要时可另立迁移与决策。
- **风险**：上下文按优先级截断，超大工作区较晚的工具可能为空；响应明确 `truncated`，用户可收窄到项目。未来可改为按问题检索。
- **风险**：直接读取当前状态，不重建历史；回答的是“现在的工作区”，不是时间机器语义。
- **限制**：不访问网络（模型网关除外），不写业务表，不跨工作区；不保存对话。

## 6. 实施计划

1. 写本规格、`specs/README.md` 行与 `REQUIREMENTS.md` 状态。
2. 后端：`researchos/api/copilot.py`、schemas 追加、`main.py` 注册；真实 PostgreSQL 测试。
3. 前端：`WorkspaceCopilot` 组件、类型、中文错误文案，挂载首页与项目页。
4. Playwright：`web/e2e/extra-copilot.spec.ts` 与 e2e fake model `copilot` 模式。
5. 静态检查、提交；远端 pytest/Playwright 通过后再改为“完成”。

## 7. 验收证据

本节只记录实际执行过的命令与结果。按任务约定，本分支不本地运行 pytest、Playwright、应用或数据库迁移；远端验收待补。

### 7.1 已执行

- `python -m compileall -q backend`：通过。
- `python -m pyflakes`（变更的 Python 文件）：通过。
- `python scripts/check_requirements.py`：`152 ids, 152 rows, 0 problems`。
- `cd web && npx tsc --noEmit`：通过。
- `git diff --check`：通过。

### 7.2 新增但未本地运行

- `backend/tests/test_extra_copilot.py`：C1–C10。
- `web/e2e/extra-copilot.spec.ts`：E1–E4。

### 7.3 未完成与已知限制

- 远端/CI 尚未运行后端与浏览器用例，状态保持“进行中（本地静态检查通过，远端验收待补）”。
- 无写操作、无跨工作区访问、无对话持久化、无外部网络检索（模型网关除外）。
