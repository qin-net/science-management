# 组会演示文稿导入与模拟提问（MEET-11）

对应 `ResearchOS开发文档.md` 第 8 节 MEET-11：“文稿/PPT 解析 + 检索，组装；按页生成问题，并引用该页结论和相关证据”。需求状态见 [`REQUIREMENTS.md`](./REQUIREMENTS.md)。

## 1. 问题、目标与范围

### 1.1 问题

组会前已有现成 PPT，但现有系统只能从周报生成新的 PPTX，不能把用户自己的演示文稿读进来。用户需要按页看到真实文字，预演听众可能提出的问题，并在被追问时只依据该演示文稿和本项目资料回答，避免模型编造页数、引文和项目证据。

### 1.2 目标

- 在项目组会下导入真实 PPTX；可行时也接受 PDF 大纲和 UTF-8 纯文本/标记文本。
- 按幻灯片顺序保存标题、正文和讲稿备注，页数、单页文字、总文字和文件大小有上限。
- 以每页真实文字为唯一来源生成听众问题，每个问题带页码、逐字引文和可选项目证据；服务端逐字核对，无法核对的引文/证据被丢弃并计数。
- 允许对任一生成问题追问；回答只使用已导入页面文字和本项目文献块/笔记，返回同样经过校验的引文。
- 前端明确标注“AI 模拟提问”，提供幻灯片条、逐页问题、引用链接、加载/空/失败状态和中文提示。
- 权限：Viewer 只读；Member 及以上可上传、生成、追问；归档项目只读；所有响应 `Cache-Control: private, no-store`；时间统一 UTC。

### 1.3 非目标

- 不部署 Presenton，不调用其服务，不生成新 PPTX。
- 不渲染幻灯片，不解析图片、图表、SmartArt、嵌入对象、动画或宏；不做 OCR。
- 不承诺还原复杂版式的视觉顺序；只按 OOXML 文本与讲稿关系读取。
- 不把模拟问题包装成真实导师或真实听众评价。
- 不长期保存上传的原始文件；只保存提取后的文字、校验后的引文和模型调用审计行。

### 1.4 需求映射

| 文档要求 | 本规格落点 |
| --- | --- |
| 文稿/PPT 解析 | PPTX zip/XML、PDF 大纲、纯文本分页；有界解析与明确错误 |
| 检索 | 项目当前解析的文献块与笔记按词/二元字匹配，最多 12 条候选 |
| 按页生成问题 | 每页最多 2 个；问题页码必须存在 |
| 引用该页结论 | 逐字引文必须是该页标题/正文/讲稿的子串 |
| 相关证据 | 有证据编号时必须指向本次提供的项目证据，越界编号计数丢弃 |
| 模拟提问标注 | 前后端固定 `AI 模拟提问` / `ai_generated` |

## 2. 用户场景与行为

### 2.1 流程

1. 用户先在“组会”登记一场组会。
2. 在“PPT 导入与模拟提问”面板选择组会，上传 `.pptx`（推荐）、`.pdf`、`.txt` 或 `.md`。
3. 服务端解析并返回演示文稿、幻灯片和已有问题；前端显示文件名、页数、问题数和幻灯片条。
4. Member 点击“按页生成模拟问题”。服务端把全部页面文字和候选项目证据发给模型，校验后保存并返回。
5. 用户逐页查看标题、正文、讲稿、问题、页码引文和项目证据链接；每个问题有“AI 模拟提问”标签。
6. 用户可在任一问题下输入追问；回答、引文、丢弃计数写入轮次列表，Viewer 可读。
7. 再次生成会替换该演示文稿的问题集及其追问，避免新旧版本混排。

### 2.2 页面与状态

| 状态 | 行为 |
| --- | --- |
| 加载中 | 显示“加载演示文稿…”等中文文案 |
| 无组会 | “请先在‘组会’中登记一个组会，再导入演示文稿。” |
| 无演示文稿 | “还没有导入演示文稿。” |
| 无问题 | “还没有生成问题。”/“这一页还没有问题。” |
| 上传/生成中 | 按钮禁用并显示“解析中…/生成中…/回答中…” |
| 失败 | `ErrorNotice` 显示服务端中文提示和 request_id；PPTX 损坏不得显示为成功 |
| 丢弃引用 | 显示“已丢弃 N 条无法核对的引用。” |
| Viewer/归档 | 保留只读内容，不显示上传、生成、追问控件 |

### 2.3 角色

| 角色 | 读取 | 上传/生成/追问 |
| --- | --- | --- |
| 项目 Viewer、工作区只读 | 可以 | 403 |
| 项目 Member/Admin/Owner | 可以 | 可以 |
| 非工作区成员 | 404（不泄露存在性） | 404 |
| 归档项目成员 | 可以 | 409 `project_archived` |

## 3. 数据与接口

### 3.1 迁移与表

单个迁移 `backend/migrations/versions/0055_imported_presentations.py`，`revision = "0055"`，`down_revision = "0054"`。模型追加在 `models.py` 末尾。

| 表 | 关键字段 | 约束 |
| --- | --- | --- |
| `imported_presentations` | workspace/project/meeting、filename、format、size_bytes、sha256、slide_count、created_by、created_at | format ∈ pptx/pdf/text；1–8 MiB；1–60 页；meeting 级联删除 |
| `imported_slides` | presentation、slide_number、title、body、notes | 每演示文稿页号唯一；title ≤ 300、body ≤ 8000、notes ≤ 4000 |
| `imported_slide_questions` | presentation、slide、页号、question、rationale、quote、evidence JSONB、dropped_citations、model | 问题 1–500、引文 1–500、rationale ≤ 2000；级联删除 |
| `imported_question_turns` | presentation、question、role、body、citations JSONB、dropped_citations、model | role ∈ user/assistant；body ≤ 8000；级联删除 |

不新增 `model_calls.kind`：生成本身是结构化摘要，沿用既有 `summary` 值，因此本次只有一个迁移。

### 3.2 PPTX 解析

- 前端用已安装的 **JSZip 3.10.2** 读取上传包中的 `ppt/slides/slide*.xml` 做上传前校验，损坏或无页面时立即给出中文错误。
- 服务端复用同一 OOXML zip/XML 约定：标准库 `zipfile` 解包，`defusedxml` 解析，不新增第三方 PPT 解析器。
- 页面顺序读取 `ppt/presentation.xml` 的 `p:sldIdLst` 与 `ppt/_rels/presentation.xml.rels`；缺失时按 `slideN.xml` 数字排序兜底。
- 标题取 `p:ph type="title"/"ctrTitle"`，正文取其余 `a:t`，讲稿取 `notesSlide` 关系指向的 XML。
- 上限：文件 8 MiB、60 页、单页正文 8000 字符、标题 300、讲稿 4000、总文字 60000、zip 条目 800、解压总量 32 MiB。超限返回 `413/422`，不落库。
- 解析失败统一 `422 pptx_parse_failed`；无文字 `422 presentation_empty`；不伪造页面。

### 3.3 API 契约

所有路径前缀 `/api/v1/projects/{project_id}/meetings/{meeting_id}/presentations`。

| 方法与路径 | 权限 | 说明 |
| --- | --- | --- |
| `GET ""` | Viewer | 列出该组会导入的演示文稿及问题数 |
| `GET /{presentation_id}` | Viewer | 返回 `presentation`、`slides`、`questions` |
| `POST ""?filename=...` | Member，项目 active | 原始字节上传；按扩展名识别格式；201 返回同上 |
| `POST /{presentation_id}/questions` | Member，项目 active | 生成并替换问题集；返回问题、丢弃总数、模型与用量 |
| `GET /{presentation_id}/questions/{question_id}/turns` | Viewer | 读取追问轮次 |
| `POST .../turns` | Member，项目 active | 请求 `{"question": "..."}`；写入 user + assistant 两轮，201 返回 |

所有成功响应 `Cache-Control: private, no-store`，时间序列化为 UTC（`+00:00`）。错误沿用统一 `{"error": {...}}`。

### 3.4 模型输入、输出与校验

生成问题 JSON：

```json
{"questions": [{"slide_number": 1, "question": "…", "rationale": "…",
  "quote": "该页逐字子串", "evidence_numbers": [1]}]}
```

追问 JSON：

```json
{"answerable": true, "answer": "…",
 "citations": [{"slide_number": 1, "quote": "该页逐字子串", "evidence_numbers": [1]}]}
```

服务端校验：

1. `slide_number` 必须属于本次发送的页面；否则丢弃该条。
2. `quote` 去空白规范化后必须是该页 `title + body + notes` 的子串；否则丢弃该条。
3. 每页最多保留 2 个问题，多余丢弃。
4. `evidence_numbers` 只能指向本次发送的项目证据；越界编号逐条计入 `dropped_citations`，不展示。
5. 一个可用问题都没有时返回 `502 model_bad_output`，不保存半成品。
6. 追问 `answerable=false` 时不保留引用；回答为空或不可用同样返回 `502`。

项目证据候选：该项目 `current_version_id` 对应的当前解析文献块和项目笔记，按 ASCII 词与中日韩二元字重合度排序，最多 12 条；引文截断自存储原文，不做改写。

## 4. 验收标准

### P1 权限与隔离

- Given Viewer、非成员；When 上传/生成/追问；Then 分别为 403、404，且没有模型调用。
- Given 另一个项目的会议或演示文稿 id；When 访问；Then 404。
- Given 归档项目；When GET；Then 200；When 上传/生成/追问；Then 409 `project_archived`。

### P2 PPTX 解析

- Given 含两页、标题、正文、讲稿的真实 zip fixture；When 上传；Then 201，页序 1、2，标题/正文/讲稿逐字一致，`created_at` 为 UTC。
- Given 非法 zip、损坏 XML、无幻灯片；When 上传；Then 422 `pptx_parse_failed`，数据库中无演示文稿行。
- Given 超过 60 页、超过 8 MiB 或非 UTF-8 文本；Then 有界错误，不落库、不截断冒充成功。

### P3 逐页问题与引用

- Given 两页演示文稿和一条可匹配的已解析文献块；When 模型返回有效、越界页码、错误引文和越界证据；Then 只保存可用问题，页码与逐字引文可回查，`dropped_citations` 等于丢条数与越界证据数之和。
- Given 模型返回的问题全部无法核对；Then 502 `model_bad_output`，不保存问题。
- 每个返回问题带 `ai_generated=true` 与 `ai_label="AI 模拟提问"`。

### P4 追问

- Given 已生成问题；When 提交追问；Then 返回 user/assistant 两轮，assistant 有 AI 标签、逐字页引文与证据，错误引用计数；再次 GET 轮次一致。
- Given `answerable=false`；Then 不保留引用，仍保存模型可读的回答文本与丢弃计数。

### P5 模型失败与配置

- 未配置 `ANTHROPIC_API_KEY` → 503 `model_not_configured`，无请求、无审计行。
- 非 JSON、空问题集、截断输出 → 502 `model_bad_output`，审计行 `failed`。
- 上游 5xx → 502 `model_unavailable`。

### P6 私有与时间

- 所有成功响应 `Cache-Control: private, no-store`；`created_at` 以 UTC 输出。

### P7 空与无讲稿

- 纯文本单页无讲稿可导入并生成问题；空文字返回 `presentation_empty`。

### P8 端到端（Chromium）

- 登记组会，上传真实 PPTX，看到幻灯片条与讲稿；生成后看到每页问题与“AI 模拟提问”；追问后看到回答、第 1 页引用和丢弃计数。用例：`web/e2e/meeting-ppt-import.spec.ts`。

## 5. 技术决策与风险

### 5.1 决策

- 复用既有 Open XML 生态：前端 JSZip 预检、服务端 `zipfile + defusedxml`；不引入新 PPT 解析库，符合开发文档“组装而非重写”的原则。
- 模型统一走 `researchos.model` 网关的 `call/charge/finish`，测试用本地假模型。
- 证据只做有界词法匹配，不新增向量索引迁移；宁可少引用，不用未授权或跨项目资料。
- 原始文件不落盘，减少敏感内容与宏风险；仅保存提取文字。

### 5.2 风险与限制

- **复杂版式**：多栏、文本框顺序、表格可能丢失阅读顺序；不渲染，不做 OCR。
- **图片/图表/宏**：完全忽略；只有图片的页面会得到 `presentation_empty`，这是诚实失败而非推断。
- **PDF 大纲**：仅按页提取文本，无版式；扫描版 PDF 无文字会被拒绝。
- **字体/语言**：文本以 XML 原文为准，不做字符修复。
- **证据检索**：中英文混合使用简单词法匹配，可能漏掉语义相关证据；不会因此编造。
- **模型能力**：真实模型的问题质量未在远端验收；本地用例只证明权限、解析、校验和错误路径。

## 6. 实施计划与完成定义

1. 规格、模型、迁移 0055。
2. 解析/证据模块与 API、路由注册、Schema。
3. 前端面板、类型、中文错误与端到端用例。
4. 后端真实 PostgreSQL + 假模型用例。
5. 静态检查：`compileall`、`pyflakes`、`check_requirements.py`、`tsc --noEmit`、`git diff --check`。

完成定义：上述检查通过；代码中不出现假成功；MEET-11 标“进行中”，远端 PostgreSQL/Chromium 验收待补。

## 7. 验收证据

2026-12-03：本地静态检查通过（`python -m compileall`、`pyflakes`、`scripts/check_requirements.py`、`tsc --noEmit`、`git diff --check`）。本机临时用真实 PostgreSQL 15 与假模型跑通 `backend/tests/test_meeting_ppt_import.py` 的 11 个用例（权限/404、PPTX zip 解析与损坏/超限、页序、逐页问题与丢弃引用、追问、空讲稿、模型失败、UTC/私有头、归档）。未启动 `scripts/e2e.py` 跑 Chromium；远端 PostgreSQL/Chromium 验收待补，MEET-11 保持“进行中”。

注：本 worktree 的基线只到迁移 0044；按任务指定写入 `0055 / down_revision "0054"`，本地测试时为连通迁移链临时改为 0044，测试后已恢复，未提交临时改动。
