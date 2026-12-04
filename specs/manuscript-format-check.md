# WRITE-11：稿件图表与格式规范检查（确定性 lint）

关联 [024](024-p1-writing-workspace.md)、[claim-evidence-contract](claim-evidence-contract.md)、WRITE-08。本切片只做机械、可重复的文本检查，不调用模型，不判断论证质量、创新性或数据一致性。

## 1. 问题、目标、范围 / 非目标、需求映射

**问题**：人工稿件保存后，占位标记、跳级标题、重复或缺失的图表编号、空章节和失效引用键只能靠作者逐段自查；远端审阅者也没有一个只读、可重复的检查入口。

**目标**：为当前稿件版本提供一个只读格式检查接口和写作用页面板。相同输入总产生相同结果；每条问题给出规则、严重程度、章节/段落路径、段落序号、短摘要和中文说明；结果有上限并报告规则覆盖情况。

**范围**：

- 当前版本（`Manuscript.latest_version`）的大纲、草稿和已保存章节标题。
- 五条确定性规则：`heading_hierarchy`、`placeholders`、`figure_table_numbering`、`empty_sections`、`unresolved_citation_keys`。
- 项目 viewer 可读；归档项目只读可读；其他项目或不可见项目返回 404。

**非目标**：

- 不调用 LLM，不做语义、逻辑、创新性或实验数据一致性判断。
- 不校验 DOI、书目信息或论断是否真的被原文支持（仍属 WRITE-08 的人工/证据范围）。
- 不持久化检查结果，不新建迁移，不修改稿件版本。
- 不做 LaTeX 编译、富文本渲染或 PDF 版面识别。

**需求映射**：WRITE-11。

## 2. 用户场景与行为

### 2.1 页面流程

写作工作区在存在当前版本时显示“格式检查”面板：

1. 用户点击 `data-testid="format-check-run"` 的“运行格式检查”。
2. 前端请求 `GET /api/v1/projects/{project_id}/manuscripts/{manuscript_id}/format-check`。
3. 面板按规则分组列出 `data-testid="format-finding"`；每条显示严重程度、章节/段落路径、段落序号、中文说明和摘要。
4. 同时显示覆盖清单：每条规则“已检查”或“无法检查”，无法检查时给出原因。
5. 没有问题时显示“未发现格式问题”；结果被截断时显示总数和前 200 条提示。

面板只读，viewer 和成员看到相同结果；编辑中的未保存文字不参与检查。历史版本仍由既有版本查看器只读展示，但检查只针对当前版本。

### 2.2 权限和状态

| 角色 / 状态 | 行为 |
| --- | --- |
| 项目 viewer、member、admin、owner | 可运行检查 |
| 非工作区成员 | 404，不泄露稿件是否存在 |
| 稿件属于其他项目 | 404 |
| 项目已归档 | 可读，可运行检查；不产生写入 |
| 稿件存在但没有当前版本 | 200，`available=false`、`reason` 明确说明，问题为空，全部规则标记为无法检查 |

### 2.3 数据结构的确定性约定

当前存储模型把稿件保存为 `title`、`outline`、`draft`、`citations` 和可选的 `chapters`（仅标题与确认状态）。为实现标题层级和空章节检查，本切片确定性地把大纲和草稿中的 Markdown ATX 标题（行首 `#` 至 `######`）解释为章节/小节：

- 每条大纲、草稿分别解析；路径第一项是“大纲”或“草稿”。
- 标题行进入层级栈；`#` 表示一级，依此类推。
- 非标题行归属最近的标题路径；没有标题时路径只有来源名。
- `chapters` 只有标题、没有独立正文，因此不能把正文映射到具体章节；它只用于检查空标题和重复标题（Old snapshot 可能不合法），不用于空章节判断。
- 段落序号是同一来源内按行计算的非空文本行序号（0 开始），界面显示为“第 N 段”。

这是启发式解析，写入规格以避免把 Markdown 当富文本；报告在摘要中保留原始文本片段，便于人工核对。

## 3. 数据与接口

### 3.1 接口

`GET /api/v1/projects/{project_id}/manuscripts/{manuscript_id}/format-check`

- 认证：现有 cookie 会话。
- 权限：`require_project(..., minimum="viewer")`。
- 响应头：`Cache-Control: private, no-store`。
- 只读：不写数据库、不生成检查记录。

成功响应：

```json
{
  "manuscript_id": "uuid",
  "question_id": "uuid",
  "version_no": 3,
  "available": true,
  "reason": null,
  "findings": [
    {
      "rule": "placeholders",
      "severity": "warning",
      "path": ["草稿", "方法"],
      "paragraph_index": 2,
      "excerpt": "TODO: 补充实验设置",
      "message": "发现占位标记「TODO」"
    }
  ],
  "total_findings": 1,
  "truncated": false,
  "coverage": [
    {
      "rule": "figure_table_numbering",
      "label": "图表编号",
      "status": "not_checkable",
      "findings": 0,
      "note": "未检测到图注或表注，编号规则无法检查"
    }
  ]
}
```

没有当前版本时：

```json
{
  "manuscript_id": "uuid",
  "question_id": "uuid",
  "version_no": null,
  "available": false,
  "reason": "当前稿件版本不存在",
  "findings": [],
  "total_findings": 0,
  "truncated": false,
  "coverage": [
    {"rule": "heading_hierarchy", "label": "标题层级", "status": "not_checkable", "findings": 0, "note": "当前稿件版本不存在"}
  ]
}
```

### 3.2 规则契约

| 规则 | 严重程度 | 行为 |
| --- | --- | --- |
| `heading_hierarchy` | warning | 行首 Markdown 标题跳级（如 H1→H3）、同一层级重复标题、空标题；原始 `chapters` 中的空标题或重复标题。没有标题且没有章节时标记为 `not_checkable`。 |
| `placeholders` | warning | 匹配 `TODO`、`TBD`、`XXX`、`FIXME`（不区分大小写，词边界）、`待补`、`???`。每条按出现段落报告。 |
| `figure_table_numbering` | warning / info | 识别行首图注/表注 `图 1…`、`Figure 2…`、`表 3…`、`Table 4…`。正文引用缺失为 warning；重复图注为 warning；编号空洞为 info。没有可识别图注时整条规则 `not_checkable`，不报告缺失引用。 |
| `empty_sections` | warning | 有标题时，没有正文且没有更深子标题的章节/小节；没有标题时只检查整篇是否全为空白，并提示无法按章节判断。`chapters` 无独立正文时标记为 `not_checkable`。 |
| `unresolved_citation_keys` | warning | 复用 WRITE-08 的 `[[cite:key]]` 键格式与已保存绑定：键格式非法（含空格、超长、未闭合）或键不在当前版本已保存的项目内绑定集合中。只做键与绑定检查，不做 DOI 或语义验证。 |

每条 finding 的 `excerpt` 去掉多余空白后最多 120 个字符。结果按规则固定顺序输出，规则内按来源（大纲、草稿）和段落顺序输出，因此同一输入总得到同一顺序。

最多返回 200 条；`total_findings` 是截断前总数，`truncated` 表示是否被截断。覆盖清单始终包含全部五条规则，`findings` 是截断前该规则数量。

### 3.3 纯函数边界

`backend/researchos/manuscript_format.py` 不依赖数据库、FastAPI 或项目模型：

- `lint_manuscript(title, outline, draft, chapters, bound_keys, limit=200) -> LintResult`
- 输入是普通字符串、普通章节字典列表和引用键集合。
- 返回不可变 dataclass（`Finding`、`RuleCoverage`、`LintResult`）。
- 端点只负责取当前版本、鉴权和把结果转换为响应模型。

## 4. 验收标准

### Given / When / Then

1. 给定含 `TODO`、跳级标题、重复/缺失图表编号、空章节和未绑定 `[[cite:key]]` 的当前版本，运行检查时每条规则都出现在覆盖清单并给出对应 finding。
2. 给定完全机械合规的稿件，运行检查时 `findings` 为空，界面显示“未发现格式问题”；图表规则在无图注时为 `not_checkable` 而不是报缺失。
3. 给定超过 200 条问题，接口返回 200 条、`truncated=true` 且 `total_findings` 为真实总数。
4. 给定 viewer 访问，返回 200；给定非工作区成员访问，返回 404；给定其他项目的稿件 ID，返回 404。
5. 给定归档项目，GET 返回 200 且不产生任何写入。
6. 给定只有空白文本的当前版本，`empty_sections` 报告空内容。
7. 给定有稿件行但没有当前版本，返回 `available=false`、明确 `reason` 和全为 `not_checkable` 的覆盖清单，不抛 500。
8. 给定历史版本，`GET .../format-check` 仍只检查 `latest_version`；历史版本读取接口不变。

## 5. 技术决策与风险

- **在存储模型上做确定性解析，而不是新增章节正文表。** 当前 `chapters` 只有标题；新增正文关联需要迁移和写路径改造，超出本切片。Markdown 标题是唯一现有的层级信号，规则在覆盖清单中明确它的边界。
- **图注识别是启发式。** 行首“图/表/Figure/Table + 数字 + 分隔符或空白”视为图注；以 `not_checkable` 兜底，避免在没有图注的普通文本上产生大量误报。
- **引用键复用保存时不变量。** 保存时 `citations` 已保证键格式和项目内绑定；检查不重新访问论文、PDF 或 DOI，因此不会声称语义支持。
- **不缓存检查结果。** 结果完全由不可变版本内容决定，端点标记 `private, no-store`，避免旧结果被回放。
- **上限 200。** 与检查“确定性、可审阅”一致，避免恶意长文本拖垮界面；截断标志和总数保证信息不静默丢失。

## 6. 实施计划与完成定义

1. 写本规格并登记到 `specs/README.md`，只更新 `requirements` 映射表的 WRITE-11 行。
2. 实现 `manuscript_format.py` 纯函数、五条规则、覆盖清单与上限。
3. 在 `manuscripts.py` 增加项目级只读路由并注册。
4. 在 `Manuscript.tsx` 增加“格式检查”面板、分组结果、空态、覆盖清单和只读权限。
5. 增加 `backend/tests/test_manuscript_format_check.py` 与 `web/e2e/writing-format.spec.ts`。
6. 本地运行类型检查、Python 编译检查、需求校验和纯函数契约检查；远端 pytest / Chromium 验收由协调者执行。

完成定义：本地检查通过；规格、接口、面板和测试一致；未执行远端数据库或浏览器套件时在 §7 明确标注待验收。

## 7. 验收证据

2026-12-03：按规格先实现确定性 lint 引擎、只读项目级接口、写作面板和测试。本地实际命令与结果：

- `python -m compileall -q backend`：退出 0。
- `cd web; npm run typecheck`：退出 0，`tsc --noEmit` 无错误。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`。
- `cd backend; python -m pytest contract_tests/test_manuscript_format.py -q`：`3 passed`（纯函数，无数据库、无网络监听）。
- `python scripts/spec_graph.py --check`：退出 0（既有图检查提示 `HOME-07`，与本切片无关）。

**远端 `pytest backend/tests/test_manuscript_format_check.py` 与 Playwright `web/e2e/writing-format.spec.ts` 尚待协调者在 PostgreSQL/Chromium 环境执行；在获得通过记录前 WRITE-11 只标“进行中”。**
