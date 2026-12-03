# WRITE-14：投稿目标、投稿检查与审稿回复

- 状态：进行中（本地静态检查通过，远端验收待补，见第 7 节）
- 需求映射：`WRITE-14`（投稿与审稿回复 — 任务 + 文稿 diff，组装）
- 依赖：[024](./024-p1-writing-workspace.md)（不可变稿件版本、引用与版本比较）、[004](./004-p0-tasks.md)（项目任务）、[032](./032-p2-experiment-runs.md)（实验运行）、[submission-deadline](./submission-deadline.md)（人工维护的投稿截止时刻）

## 1. 问题、目标、范围 / 非目标

**问题**：投稿要求（字数、页数、必需章节、参考文献数量、图表数量、匿名化）通常只存在于会议网页或邮件里，作者靠手工核对；审稿意见与真正改过的段落、证据之间没有可回查的映射，写回复信时容易遗漏或夸大修改。系统不能替作者猜测未知的投稿要求，也不能伪造“已录用”。

**目标**：

1. 每份稿件可由人工维护多个投稿目标：会议/期刊名称、绝对截止时刻、人工录入的要求清单和状态。
2. 每次“投稿检查”绑定一个已保存稿件版本，按确定性规则计算每条要求是满足、缺失还是无法检查，并把要求快照与结果冻结在检查记录里。
3. 每条审稿意见逐字保存；人工或模型可把意见映射到稿件版本中的段落/字符区间和逐字引文（或实验记录引文）。模型建议只作候选：逐字证据无法核对时丢弃并计数，界面明确标注“AI 建议”。
4. 回复信只从“已处理”意见的映射和“已驳回”意见的原因组装，包含逐字引文和版本差异引用，可导出 Markdown；不存在“已录用”状态。
5. 复用现有任务、稿件版本/差异和实验运行数据；不引入新的文档模型。

**范围内**

- 新增表 `manuscript_submission_targets`、`submission_attempts`、`review_comments`（迁移 0056）。
- 投稿目标：项目 viewer 可读，member 及以上可写；归档项目只读。
- 要求类型：`word_limit`、`page_limit`、`required_section`、`min_references`、`min_figures`、`anonymization`；每个目标最多 100 条。
- 投稿检查：绑定 `manuscript_version_no`；保存要求快照、逐条结果和计数；每个目标最多 100 次检查。
- 审稿意见：逐字正文 1–4000 字符、严重程度、状态 `open` / `addressed` / `rejected`；每个目标最多 200 条；驳回必须写原因，已处理必须有映射。
- 映射证据：`manuscript`（稿件版本、大纲/草稿字段、唯一逐字引文、起始/结束字符区间、段落区间、章节路径）或 `experiment`（本项目的实验运行与逐字引文）。
- 模型只生成“意见 → 稿件引文”候选；候选逐字校验失败、重复或超量即丢弃并返回 `dropped` 计数。
- 回复信预览与 Markdown 下载；只包含已处理和已驳回意见，未处理意见只计数。
- 写作工作区新增“投稿与审稿回复”面板，含空/加载/错误状态和中文提示。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 抓取会议网站或自动识别投稿要求 | 要求由人工维护；抓取另有合规和时效风险 |
| 猜测未知字数/页数/匿名化要求 | 未录入的要求不产生检查项；页数无法从保存的文本判断时明确标 `not_checkable` |
| 真正的投稿提交、状态同步、录用状态 | 本切片只登记目标和检查结果，不伪造外部状态 |
| 自动修改稿件或自动把意见标为已处理 | 修改仍由作者保存新版本；状态由人确认 |
| 新的文档/版本模型 | 复用 `manuscripts` / `manuscript_versions`、`tasks`、`experiment_runs` |
| 修改 `model_calls.kind` 约束 | 映射建议沿用 `kind=translate` 的文本分析台账，与 WRITE-07 相同，避免额外迁移约束 |
| 多轮审稿对话、反驳或委员会聚合 | WRITE-14 只做单条意见到修改的映射；委员会聚合见 [047](./047-p2-mock-review-committee.md) |

## 2. 用户场景与行为

### 2.1 角色权限

| 角色 / 状态 | 读取目标、检查、意见、回复信 | 新建/修改/删除 |
| --- | --- | --- |
| owner / admin / member | 可以 | 可以 |
| viewer | 可以 | 403 `forbidden` |
| 非工作区成员 | 404 `not_found` | 404 `not_found` |
| 项目已归档 | 可以 | 409 `project_archived` |
| 稿件/目标/意见属于其他项目 | 404 | 404 |

所有读取响应带 `Cache-Control: private, no-store`；时间到 API 一律为 UTC。目标、检查、意见和回复信互不泄露对象存在性。

### 2.2 流程

1. 用户在写作工作区保存至少一个稿件版本，面板显示当前稿件。
2. 用户新建投稿目标：名称、截止时刻（带时区输入，按 UTC 保存）、人工要求清单。要求逐条填写类型与参数；可关联一个项目任务用于进度跟踪。
3. 用户选“生成投稿检查”，选择要投出的稿件版本。服务端把当时的要求清单快照和确定性检查结果写入新的检查记录；之后修改要求不会改变旧检查。
4. 用户登记审稿意见（逐字正文、严重程度）。可手工选择版本、大纲/草稿字段和逐字引文保存映射；也可点“AI 建议”获得候选，逐条核对后采用。采用后映射标记来源为 `ai`，界面显示“AI 建议”。
5. 用户把有映射的意见标为“已处理”，或填写原因后驳回。未处理意见保持 `open`。
6. 用户生成回复信预览并下载 Markdown；回复信重新计算，不落库。

### 2.3 状态与失败

| 情况 | 行为 |
| --- | --- |
| 还没有投稿目标 | 面板显示“还没有投稿目标”，提供新建表单 |
| 目标没有要求 | 检查结果为空，计 0 满足、0 缺失、`ready=true` |
| 页数上限 | `not_checkable`，原因说明保存的文本没有分页信息；绝不猜测页数 |
| 字数/图表/参考文献/章节/匿名化 | 确定性比较，详见 3.3 |
| 引文在所选版本中不存在 | 422 `submission_evidence_mismatch` |
| 引文在所选字段出现多次 | 422 `submission_evidence_ambiguous`，要求多选上下文 |
| 模型建议引文无效 | 丢弃，计入 `dropped`；请求本身成功 |
| 模型未配置 / 超时 / 坏输出 | 503 `model_not_configured` / 504 `model_timeout` / 502 `model_bad_output` |
| 无映射就标已处理 | 409 `submission_mapping_required` |
| 驳回未写原因 | 422 `submission_reject_reason_required` |
| 非驳回意见写原因 | 422 `submission_reject_reason_not_allowed` |
| 第 201 条意见 | 409 `submission_comment_limit` |
| 第 101 次检查 | 409 `submission_attempt_limit` |
| 第 101 条要求 | 422 `validation_error`（`requirements` 超过 100） |
| 检查状态非法流转 | 409 `submission_status_transition` |
| 目标版本冲突 | 409 `version_conflict` |
| 稿件版本不存在或不属于该稿件 | 404 `not_found` |

## 3. 数据与接口

### 3.1 数据

迁移 `0056`（`down_revision="0055"`）创建三张表，模型追加在 `models.py` 末尾。

**manuscript_submission_targets**

| 列 | 说明 |
| --- | --- |
| `id`, `workspace_id`, `project_id`, `manuscript_id` | 归属；稿件删除时级联 |
| `task_id` | 可选，必须属于同一项目 |
| `venue` | 1–200 字符 |
| `deadline_at` | 绝对时刻（数据库 `timestamptz`，API 输出 UTC） |
| `timezone` | IANA 时区，用于显示截止时刻 |
| `requirements` | JSONB 数组，≤100 条，结构见 3.2 |
| `status` | `preparing` / `submitted` / `closed`，人工维护 |
| `version`, `created_by`, `created_at`, `updated_at` | 乐观并发 |

**submission_attempts**

| 列 | 说明 |
| --- | --- |
| `id`, `project_id`, `target_id`, `manuscript_id` | 归属；目标删除时级联 |
| `manuscript_version_no` | 冻结的稿件版本号，只增不改 |
| `requirements_snapshot` | 生成检查时的要求 JSONB 快照 |
| `checklist` | 逐条结果 JSONB |
| `satisfied`, `missing`, `not_checkable`, `ready` | 汇总计数；`ready` 仅表示没有缺失项 |
| `status` | `prepared` → `submitted` / `withdrawn` |
| `created_by`, `created_at`, `updated_at` | |

**review_comments**

| 列 | 说明 |
| --- | --- |
| `id`, `project_id`, `target_id` | 归属；目标删除时级联 |
| `body` | 逐字意见，1–4000 字符 |
| `severity` | `minor` / `major` / `critical` |
| `status` | `open` / `addressed` / `rejected` |
| `reject_reason` | 仅 `rejected` 时存在，1–500 字符 |
| `mapping` | 可空 JSONB，见 3.2 |
| `mapping_origin` | `manual` / `ai` |
| `version`, `created_by`, `created_at`, `updated_at` | |

约束在数据库与 API 双层执行：文本长度、状态枚举、要求数组上限、`addressed` 必须有 `mapping`、`rejected` 必须有原因。

### 3.2 要求与映射 JSON

要求（人工录入，API 校验后原样保存）：

```json
{"key": "word-limit", "kind": "word_limit", "label": "正文不超过 6000 词", "limit": 6000}
```

| `kind` | 必填参数 | 其他参数禁止 |
| --- | --- | --- |
| `word_limit` | `limit`（1–1,000,000） | — |
| `page_limit` | `limit`（1–1,000,000） | — |
| `required_section` | `heading`（1–200） | — |
| `min_references` | `minimum`（0–10,000） | — |
| `min_figures` | `minimum`（0–10,000） | — |
| `anonymization` | `terms`（1–20 个 1–120 字符词，去重，不区分大小写） | — |

`key` 为 1–64 字符的小写 slug，同一目标内唯一；`label` 为 1–120 字符中文说明。

映射：

```json
{
  "evidence_kind": "manuscript",
  "version_no": 3,
  "field": "draft",
  "start": 120,
  "end": 158,
  "start_paragraph": 4,
  "end_paragraph": 4,
  "quote": "We add an ablation on the full dataset.",
  "section": "4 Experiments / 4.3 Ablation",
  "experiment_run_id": null,
  "experiment_title": null
}
```

- 手工输入只需 `evidence_kind`、`version_no`、`field`、`quote` 和可选 `section`；服务端要求引文在所选字段**恰好出现一次**，再推导 `start`/`end`、段落区间和章节路径。
- `experiment` 输入 `experiment_run_id` + `quote`；引文必须在实验运行记录规范 JSON 文本或任一字符串值中逐字出现。
- 输出附 `stale`：映射版本小于稿件当前版本时为 `true`，提醒作者核对是否已过时；不自动改写。

### 3.3 确定性检查规则

所有规则只读冻结的 `ManuscriptVersion.content`（`title`、`outline`、`draft`、`citations`），不调用模型、不读取编辑器未保存内容、不依赖当前时间。

| 规则 | 计算 |
| --- | --- |
| 字数 | 拼接 `title`、`outline`、`draft`；按拉丁字母/数字词和逐字 CJK 字符计数；`observed <= limit` 为满足 |
| 页数 | 保存的文本没有分页信息，恒为 `not_checkable`，`note` 明确说明，不猜测 |
| 必需章节 | 在大纲、草稿中识别行首 1–6 个 `#` 加空白的 Markdown ATX 标题；大小写与首尾空白不敏感；找到为满足 |
| 参考文献数 | 已保存 `citations` 中不同 `key` 的数量；`observed >= minimum` 为满足 |
| 图表数 | 大纲、草稿中 Markdown 图片 `![alt](url)` 的数量；`observed >= minimum` 为满足 |
| 匿名化 | 人工录入的敏感词（作者、机构等）在标题、大纲、草稿中不区分大小写地不出现；`observed` 为命中词数，0 为满足 |

每个结果固定包含 `key`、`kind`、`label`、`status`（`satisfied` / `missing` / `not_checkable`）、`observed`、`expected`、`note`。相同要求 + 相同版本必须产生逐字节相同的 JSON。`ready = missing == 0`；`not_checkable` 不冒充满足。

### 3.4 API

前缀：`/api/v1/projects/{project_id}/manuscripts/{manuscript_id}/submission-targets`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `` | 目标列表（含任务标题/状态和检查次数） |
| POST | `` | 新建目标（`venue`、`deadline_at`、`timezone`、`requirements`、可选 `task_id`） |
| PATCH | `/{target_id}` | 修改名称/截止/时区/要求/状态；需 `expected_version` |
| DELETE | `/{target_id}` | 删除目标及其检查、意见 |
| GET | `/{target_id}/attempts` | 检查记录，最新在前 |
| POST | `/{target_id}/attempts` | 生成检查，正文 `{"manuscript_version_no": 3}` |
| PATCH | `/{target_id}/attempts/{attempt_id}` | `prepared` → `submitted` / `withdrawn` |
| GET | `/{target_id}/review-comments` | 意见列表，最新在前 |
| POST | `/{target_id}/review-comments` | 新建意见，正文 `body`、`severity`、可选 `mapping` |
| PATCH | `/{target_id}/review-comments/{comment_id}` | 状态、驳回原因、映射；需 `expected_version` |
| DELETE | `/{target_id}/review-comments/{comment_id}` | 删除意见 |
| POST | `/{target_id}/review-comments/{comment_id}/suggestion` | 模型建议候选（只读），正文 `{"version_no": 3}` |
| GET | `/{target_id}/response-letter` | JSON 预览，含 `markdown`；`?format=markdown` 返回附件 |

成功响应示例（检查）：

```json
{
  "id": "uuid",
  "target_id": "uuid",
  "manuscript_id": "uuid",
  "manuscript_version_no": 3,
  "status": "prepared",
  "requirements_snapshot": [{"key": "word-limit", "kind": "word_limit", "label": "正文不超过 6000 词", "limit": 6000}],
  "checklist": [{
    "key": "word-limit", "kind": "word_limit", "label": "正文不超过 6000 词",
    "status": "satisfied", "observed": 4210, "expected": 6000, "note": null
  }],
  "satisfied": 1, "missing": 0, "not_checkable": 0, "ready": true,
  "created_by": "uuid", "created_at": "2030-01-01T09:00:00Z", "updated_at": "2030-01-01T09:00:00Z"
}
```

模型建议响应：

```json
{
  "label": "AI 建议",
  "version_no": 3,
  "suggestions": [{"evidence_kind": "manuscript", "version_no": 3, "field": "draft", "start": 120, "end": 158, "start_paragraph": 4, "end_paragraph": 4, "quote": "We add an ablation on the full dataset.", "section": "4 Experiments", "experiment_run_id": null, "experiment_title": null, "stale": false}],
  "dropped": 2,
  "model": "claude-sonnet-5-5",
  "usage": {"input_tokens": 100, "output_tokens": 20}
}
```

建议不写数据库；用户在 PATCH 时带上 `mapping` 与 `mapping_origin: "ai"` 才成为正式映射。

### 3.5 回复信组装

- 只纳入 `addressed` 和 `rejected` 意见；`open` 只返回 `pending` 计数，不写入正文。
- 排序：严重程度 `critical` → `major` → `minor`，同级按 `created_at`、`id` 稳定排序。
- 已处理意见必须引用映射的逐字 `quote`、章节路径和版本差异引用 `v{前一版}→v{映射版}`；实验证据写明实验运行标题/ID 与引文。
- 已驳回意见只写逐字意见和驳回原因，不声称修改。
- Markdown 末尾固定说明：“本回复由本系统按人工登记的意见与修改映射生成，不包含任何录用状态。”全文不出现 `accepted`、`已录用` 等伪状态。

## 4. 验收标准

- **S1 权限与隔离**：Given viewer/member/非成员/另一项目，When 读写目标、检查、意见和回复信，Then viewer 只读、member 可写、非成员 404、跨项目 404；归档项目读取 200、所有写操作 409 `project_archived`。
- **S2 目标与要求校验**：Given 新建目标，When `venue` 为空/超长、`deadline_at` 无时区、时区非法、要求类型缺参数、要求 key 重复或超过 100 条，Then 422 且不落库；合法目标返回 UTC 截止时刻。
- **S3 检查确定性**：Given 同一稿件版本和同一要求清单，When 重复生成检查，Then 两次 `checklist` 与汇总完全一致；字数、必需章节、参考文献、图表、匿名化按规则判定；页数恒为 `not_checkable`；`ready` 仅由缺失项决定。
- **S4 版本绑定与状态**：Given 检查绑定第 N 版，When 保存第 N+1 版并再次检查，Then 旧检查内容不变、版本号仍为 N；检查状态只能 `prepared`→`submitted`/`withdrawn`，非法流转 409。
- **S5 逐字映射**：Given 意见和稿件第 N 版，When 提交不存在或重复出现的引文，Then 422；提交唯一引文后返回精确 `start`/`end`、段落区间和章节路径；跨稿件的版本号 404。
- **S6 模型建议**：Given 模型返回有效与无效引文混合，When 请求建议，Then 有效候选逐字可核对、`label="AI 建议"`、无效候选计入 `dropped`，意见表和 `model_calls` 之外的业务表不写入。
- **S7 回复信组装**：Given 一条有映射的已处理意见、一条有原因的驳回意见、一条未处理意见，When 生成回复信，Then Markdown 含逐字意见、逐字修改引文、`v{prev}→v{n}` 差异引用和驳回原因；未处理意见只计数；不出现“已录用/accepted”；`?format=markdown` 返回 `text/markdown` 附件和 `private, no-store`。
- **S8 边界与时间**：Given 已有 200 条意见，When 新建第 201 条，Then 409 `submission_comment_limit`；第 101 次检查 409；所有读取带 `private, no-store`，所有输出时间为零 UTC 偏移；目标/意见版本冲突 409。
- **S9 浏览器**：Given 用户在写作工作区，When 新建目标、生成检查、登记意见、手工映射并标为已处理、生成回复信预览，Then 面板显示要求、检查状态、映射表、中文错误/空状态和 Markdown 预览；Playwright `web/e2e/write-submission.spec.ts` 覆盖。

## 5. 技术决策与风险

| 决策 | 理由 |
| --- | --- |
| 要求存目标 JSONB，检查另存快照 | 要求由人工维护且数量有界；快照保证旧检查可回查，不新建要求版本表 |
| 检查只针对已保存稿件版本 | 编辑器未保存文字没有稳定身份，不能作为投稿事实 |
| 页数不做启发式估算 | 避免把“未知”伪装成“满足/缺失” |
| 引文必须恰好出现一次 | 字符区间可确定；重复引文要求更长上下文 |
| 模型建议只返回候选、不落库 | 与 WRITE-07 一致；所有证据由服务端逐字复核 |
| 回复信实时组装，不落库 | 映射和状态变化后回复信自然更新；避免陈旧“已发送”快照 |
| 沿用 `model_calls.kind=translate` | 单迁移不改既有约束；映射建议属于文本分析，与 WRITE-07 共用台账 |
| 意见 200 / 要求 100 / 检查 100 | 覆盖真实投稿规模并防止无界响应 |

**风险与限制**

- 当前工作目录的迁移链只到 `0044`；本切片按协调要求写 `revision=0056`、`down_revision=0055`，依赖并行工作把这些迁移合并后再执行 `alembic upgrade head`。本地不运行 alembic。
- 字数按拉丁词与逐字 CJK 字符计数，与会议使用的 Word/LaTeX 统计可能略有差异，界面注明“确定性参考值”。
- 图表数只识别 Markdown 图片语法，LaTeX `\includegraphics` 或纯文字“图 1”不计入；要求保持确定性，作者需按需人工复核。
- 匿名化只检查人工录入的敏感词，不自动识别作者身份。
- 模型建议的质量不受保证，但每条候选的逐字证据均由服务端校验；界面始终标注“AI 建议”。

## 6. 实施计划与完成定义

1. 迁移 `0056` 与 `models.py` 末尾三张表。
2. `schemas.py` 末尾要求、目标、检查、意见、建议、回复信模型。
3. `submission_checklist.py`：确定性计数、标题/段落定位、检查汇总。
4. `api/write_submission.py`：CRUD、检查、映射、建议、回复信；`main.py` 注册。
5. `backend/tests/test_write_submission.py`：S1–S8，真实 PostgreSQL + fake model。
6. `web/src/lib/types.ts` 末尾类型、`api.ts` 中文错误、`SubmissionWorkflow.tsx` 与 `Manuscript.tsx` 挂载、`write-submission.spec.ts`。
7. 静态检查：compileall、pyflakes、check_requirements、tsc、`git diff --check`。

**完成定义**：S1–S8 的 pytest 用例已写入（远端执行待补），S9 Playwright 已写入（远端执行待补），静态检查通过，规格、README 与 REQUIREMENTS 状态更新。

## 7. 验收证据

- 本地（2026-12-03）：`python -m compileall -q backend`、pyflakes（改动文件）、`python scripts/check_requirements.py`、`cd web && npx tsc --noEmit`、`git diff --check` 通过。
- 远端 pytest / Playwright 待补。
