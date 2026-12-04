# 组会记录提炼与回答诊断（MEET-10、MEET-13）

状态：进行中（本地代码、类型检查与需求映射通过；远端 PostgreSQL/Chromium 验收待补）

## 1. 问题、目标、范围与非目标

组会记录里散落着导师建议、待做实验、已做决定和悬而未决的问题；人工整理容易漏掉负责人和期限，也容易把模型编造的内容当成事实。回答训练也需要一份可核对的 rubric 自查，但绝不能包装成真实导师评价。

目标：

- MEET-10：从一场组会的有限文本中抽取导师建议、实验任务、研究决策和待解决问题。每条都带逐字原文引文，服务端校验；实验任务的负责人和期限只在记录明确写出时保留。
- MEET-13：对问答文本按固定 rubric 给出回答完整性、论证薄弱点、缺失对照/证据、建议补充实验和表达清晰度五类发现，每条带逐字证据；建议补充实验尽量引用本项目真实实验和数据集 id。
- 两个功能都只产生一次性结果，不持久化转写文本，不自动写任务或决策。应用提议必须在界面上显式确认，并只走既有的任务/决策创建接口。

需求映射：MEET-10（P2）、MEET-13（P3），见 `ResearchOS开发文档.md` 第 8 节与 `REQUIREMENTS.md`。

非目标：

- 不做录音、ASR、说话人区分或实时转写（MEET-07/08/09）。
- 不保存组会转写、提议或诊断；服务端保持无状态。
- 不新增任务、决策、会议或转写表，不新增迁移，不改现有写入权限。
- 不给出虚构的导师评分、百分比或排名；诊断明确标注为 AI 模拟。
- 不调用真实付费模型；测试与浏览器验收使用本地 fake model。

## 2. 用户场景与行为

### 2.1 组会提议（MEET-10）

1. 项目成员打开项目页的“组会智能提炼与回答诊断”面板。
2. 选择一场已登记的组会，粘贴不超过 40000 字的组会记录。
3. 点击“提炼提议”。服务端校验组会属于当前项目后，把文本作为数据发给模型。
4. 每条结果按类型展示：导师建议、实验任务、研究决策、待解决问题，并显示原文引文。
5. 实验任务显示记录里的负责人和期限；未写明的显示“需确认”，字段为 null。
6. 成员对实验任务填写/确认负责人与期限，点击“确认创建任务”；对研究决策确认标题后点击“确认创建决策”。写入走 `POST /projects/{id}/tasks` 与 `POST /projects/{id}/decisions`。
7. 已应用的提议按稳定 `proposal_id` 在客户端标记，避免重复点击；服务端不记录应用状态。

### 2.2 回答诊断（MEET-13）

1. 同一面板选择组会，粘贴问答文本（UI 使用纯文本；API 也接受结构化问答对）。
2. 点击“生成回答诊断”。结果按五个固定维度分组，每条包含严重程度、理由、逐字引文和可选建议。
3. “建议补充实验”可以引用本项目真实的实验运行 id 和数据集版本 id；界面上显示这些 id。无匹配时为空数组。
4. 面板顶部固定显示 AI 模拟免责声明：诊断不代表任何真实导师或评审人的评价，且没有任何伪造分数。

### 2.3 页面状态与权限

- 加载：会议列表与成员列表分别显示“加载中…”。
- 空：没有组会时提示先登记组会；提议或诊断为 0 条时给出可重试的空状态。
- 失败：模型未配置、上游不可用、输出无法使用和请求越界都显示中文错误提示，原输入保留。
- 权限：成员可运行分析和应用提议；只读角色看到只读说明，不能触发模型或创建任务/决策；项目外用户得到 404。
- 归档：分析仍可运行（沿用只读分析的既有规则），应用提议由现有任务/决策接口返回 409 `project_archived`。

## 3. 数据与接口

### 3.1 无状态数据

不新增表、列或迁移。唯一数据库写入是既有 `model_calls` 账本（用于限额与审计，不保存文本）。转写文本不落库、不写活动日志、不出现在错误详情中。

### 3.2 API

`POST /api/v1/projects/{project_id}/meetings/{meeting_id}/extract`

请求：

```json
{"transcript": "不超过 40000 字的组会记录"}
```

响应要点：

```json
{
  "meeting_id": "uuid",
  "project_id": "uuid",
  "generated_at": "UTC 时间",
  "prompt_version": 1,
  "model": "...",
  "items": [
    {"proposal_id": "16 位稳定摘要", "kind": "experiment_task",
     "text": "...", "quote": "逐字原文", "owner": "小王或 null",
     "due": "下周五或 null", "needs_confirmation": false}
  ],
  "dropped_unsupported": 0, "dropped_owner": 0, "dropped_due": 0,
  "dropped_overflow": 0, "warnings": ["..."],
  "usage": {"input_tokens": 0, "output_tokens": 0}
}
```

`POST /api/v1/projects/{project_id}/meetings/{meeting_id}/diagnose`

请求（二选一）：

```json
{"transcript": "问答文本"}
```

```json
{"qa_pairs": [{"question": "...", "answer": "..."}]}
```

结构化问答对合并长度同样不超过 40000 字。响应要点：

```json
{
  "meeting_id": "uuid", "project_id": "uuid", "generated_at": "UTC 时间",
  "prompt_version": 1, "rubric_version": "meet-rubric-v1", "model": "...",
  "ai_simulated": true,
  "disclaimer": "本诊断由 AI 模拟生成……不代表任何真实导师或评审人的评价。",
  "findings": [
    {"dimension": "missing_comparison", "dimension_label": "缺失对照/证据",
     "severity": "high", "rationale": "...", "quote": "逐字原文",
     "suggestion": "...", "experiment_ids": ["uuid"], "dataset_ids": ["uuid"]}
  ],
  "findings_by_dimension": {"completeness": 0, "...": 0},
  "dropped_unsupported": 0, "dropped_references": 0, "dropped_overflow": 0,
  "warnings": ["..."], "usage": {"input_tokens": 0, "output_tokens": 0}
}
```

两个响应都带 `Cache-Control: private, no-store`；时间为 UTC。

### 3.3 校验与模型网关

- 组会必须属于路径中的项目；否则 404（不泄露是否存在）。
- 请求文本必填、去首尾空白、拒绝控制字符、上限 40000 字；越界或空文本返回 422。
- 模型输出使用严格 JSON schema 与 `extra="forbid"` 解析；格式错误返回 502 `model_bad_output`。
- 每条 `quote` 必须是对应输入文本的连续逐字子串；否则丢弃并计入 `dropped_unsupported`。结构化问答对的证据必须出现在某一条问题或回答中。
- 实验任务的 `owner`/`due` 只有在输入文本中逐字出现才保留；否则置 null 并分别计入 `dropped_owner`/`dropped_due`，`needs_confirmation` 为 true。
- 诊断中的实验/数据集 id 必须属于本项目；无效或不存在的 id 丢弃并计入 `dropped_references`。
- 模型密钥缺失返回 503 `model_not_configured`；上游失败沿用 `model.py` 的 502/503/504 映射；每用户限额沿用既有 `model.charge`/`model.finish`。
- 模型账本复用既有 kind：抽取用 `task_draft`，诊断用 `memory`；原因是不新增迁移，二者分别属于任务提案与项目材料分析家族。

## 4. 验收标准

### MEET-10

- Given 项目成员和本项目的一场组会，When 提交带引文的合法模型输出，Then 返回的每条提议都带逐字引文，且没有创建任何任务或决策。
- Given 某条提议的引文不在记录中，When 运行抽取，Then 该条被丢弃，`dropped_unsupported` 增加，响应中不出现。
- Given 实验任务的负责人/期限未在记录中出现，When 运行抽取，Then 字段为 null，`needs_confirmation` 为 true，响应标注“需确认”，数据库无新任务。
- Given 同一记录重复抽取，When 模型返回相同文本，Then `proposal_id` 稳定一致，服务端不保存应用状态。
- Given 项目成员确认负责人和期限，When 调用既有任务接口，Then 创建成功且 `origin` 可为 `ai_draft`；研究决策同样通过既有接口创建。
- Given 只读角色或项目外用户，When 运行抽取或应用提议，Then 分别得到 403 或 404，且不产生模型调用。
- Given 归档项目，When 运行抽取，Then 允许；When 应用任务/决策，Then 既有接口返回 409 `project_archived`。
- Given 空文本、超过 40000 字或不属于本项目的组会，Then 分别返回 422/422/404。
- Given 模型未配置、上游失败或输出损坏，Then 分别返回 503/502/502，错误码与既有模型错误一致。

### MEET-13

- Given 问答文本，When 运行诊断，Then 每条发现都有五个固定维度之一、严重程度、理由和逐字证据；不出现任何分数或百分比。
- Given 引文不在问答文本中，Then 该发现被丢弃并计入 `dropped_unsupported`。
- Given 建议补充实验引用本项目实验/数据集 id，Then 合法 id 保留；外部或伪造 id 被丢弃并计入 `dropped_references`。
- Given 任何诊断结果，Then `ai_simulated` 为 true，`disclaimer` 明确说明是 AI 模拟且不代表真实导师评价；响应结构没有分数字段。
- Given 结构化问答对或纯文本，Then 两种输入都可用；同时缺失或同时提供返回 422。
- Given 只读角色、项目外用户或归档项目，Then 权限与归档行为与 MEET-10 一致。
- Given 模型未配置、上游繁忙或输出损坏，Then 分别返回 503 `model_not_configured`、503 `model_busy`（含 retry_after）或 502 `model_bad_output`。
- Given 任意分析请求完成，Then `tasks`、`decisions` 表行数不变（仅 `model_calls` 账本增加）。

### 界面

- Given 没有组会，Then 面板显示空提示，不能运行分析。
- Given 粘贴记录并抽取成功，Then 按类型显示提议、原文引文和实验任务的“需确认”字段；无效引文不显示。
- Given 成员确认任务/决策，Then 面板显示已创建状态，刷新后任务和决策出现在各自面板，字段为确认后的值。
- Given 诊断成功，Then 维度分组、证据、建议和 AI 模拟免责声明都可见。
- Given 模型失败，Then 显示中文错误提示且不显示结果。
- Given 只读角色，Then 看到只读说明且没有可用的分析/应用按钮。

## 5. 技术决策与风险

- **无状态**：不缓存抽取或诊断结果，避免保存敏感转写；代价是重复请求会再次计费。
- **逐字证据**：服务端做子串校验，模型无法用“改写过的引文”蒙混；过短或空引文直接丢弃。
- **不发明负责人/期限**：模型只能抄录原文短语；服务端再次校验。日期短语不自动解析为日期，应用时由成员确认具体期限。
- **诊断标注**：响应固定 `ai_simulated: true` 与免责声明；schema 没有 score 字段，避免伪造评分。
- **id 接地**：只把本项目最近的实验运行和数据集版本发给模型，并在服务端校验 id。
- **账本 kind 复用**：`model_calls.kind` 的 CHECK 不含新值，且本切片不允许迁移，因此分别复用 `task_draft` 和 `memory`；语义在规格中记录。
- **风险**：模型可能过度抽取；逐字引文和数量上限只能降低风险，不能替代人工确认。长文本会截断可见范围（上限 40000 字），超出部分不参与分析。

## 6. 实施计划与完成定义

1. 新增 `researchos/meeting_intelligence.py`（提示、schema、校验、无状态编排）和 `api/meeting_intelligence.py`（两个 POST 路由），注册到 `main.py`。
2. 新增 `web/src/components/MeetingIntelligence.tsx`，项目页只加一个导入和一处渲染。
3. 新增后端 pytest `tests/test_meeting_intelligence.py` 与浏览器 spec `web/e2e/meeting-intelligence.spec.ts`；`scripts/e2e.py` 增加 fake model 模式。
4. 完成后运行静态检查：`compileall`、`scripts/check_requirements.py`、`npx tsc --noEmit`；本地不运行 pytest/Playwright。

完成定义：上述验收标准在本地静态检查通过；远端 PostgreSQL 与 Chromium 验收通过后，才把 REQUIREMENTS 状态改为“完成”。

## 7. 验收证据

- 2026-12-03：新增后端模块、路由、pytest 与浏览器 spec；`python -m compileall` 通过；`scripts/check_requirements.py` 通过；`npx tsc --noEmit` 通过。按要求未在本地运行 pytest 与 Playwright，远端 PostgreSQL/Chromium 验收待补。
