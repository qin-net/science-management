# 项目代码工作区、AI 代码助手与 Git 补丁（LAB-06、LAB-07、LAB-10）

- 状态：进行中
- 需求映射：`LAB-06` 在线代码编辑、文件树；`LAB-07` AI 代码生成/解释/Debug/优化；`LAB-10` Git 版本管理。
- 复用来源：开发文档第 7 节要求 LAB-06 使用 Monaco（`@monaco-editor/react` + `monaco-editor`），复杂 IDE 才接 code-server；LAB-10 接入 Git 或已有托管、不自研 Git 服务。本切片只自研文件授权、不可变快照、证据校验和外部 Git 接缝。
- 依赖：[007](./007-p0-cited-qa.md) 的模型网关与证据原则；`experiment_runs` 等外部实验登记只记录外部结果，本切片同样不执行用户代码。

## 1. 问题、目标、范围

**问题**：项目目前只能登记外部实验，成员没有一个受权限约束的地方保存实验代码、查看历史版本、比较两次改动，或把一次改动交给外部 Git。直接引入完整 IDE 会重复实现文件授权、运行隔离和版本审计；模型若不绑定到具体文件版本，还会编造行号、代码和“已测试”结论。

**目标**：在项目内提供最小代码工作区：文件树、Monaco 编辑器、不可变文件快照、版本历史、统一 diff、恢复、标准 `diff --git` 补丁导出，以及一个只读取当前文件版本的 AI 助手。服务端不执行代码、不启动容器、不调用 Git 二进制；所有 AI 引文必须能在所选版本中逐字定位。

**范围内**

- 项目级、路径唯一的代码文件；保存和恢复只追加版本，旧版本不可修改。
- 文件树按路径分层显示；保存时检测语言（Python、TypeScript、Markdown 等）。
- 每次保存构成一个变更集，可列出提交摘要、导出该变更集的标准 Git 补丁。
- AI 动作：生成、解释、调试分析、优化建议；严格 JSON 输出；引文逐字校验后返回行号。
- 中文界面与错误提示；读取 `viewer`，写入 `member` 及以上；归档项目只读。
- 所有读取与模型响应使用 `Cache-Control: private, no-store`，时间统一为 UTC。

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 执行代码、容器沙箱、Jupyter | LAB-08/09 与 Runner 契约；本切片没有运行隔离能力，不展示运行成功 |
| 运行 `git` 命令或自研 Git 服务 | 开发文档明确接入已有 Git；本切片只导出标准补丁，由外部托管或用户应用 |
| code-server 完整 IDE | 仅当需要终端、调试器、扩展时再评估；当前 Monaco 足够 |
| 文件重命名、删除、二进制文件 | 路径即身份；删除会使历史引用歧义，暂不提供 |
| 自动把 AI 代码写入数据库 | 输出是未执行草案，必须人工审阅后显式保存 |
| 代码正确性、安全性、性能判定 | 没有执行证据；界面与响应都明确不作为正确性保证 |

## 2. 数据模型

新增表 `code_file_versions`（迁移 `0050`，`down_revision="0049"`），一行是一个不可变快照：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | 主键 |
| `project_id` | UUID | 所属项目，外键 |
| `path` | varchar(300) | 项目内相对 POSIX 路径；同一项目内路径唯一 |
| `language` | varchar(32) | 服务端按扩展名检测的 Monaco 语言 id |
| `version` | integer | 从 1 开始；同一路径递增，唯一约束 `(project_id, path, version)` |
| `content` | text | UTF-8 文本，最多 200,000 个字符 |
| `sha256` | char(64) | 内容 SHA-256 |
| `size_bytes` | integer | UTF-8 字节数，0–800,000 |
| `change_set_id` | UUID | 一次保存/恢复产生的变更集；用于提交列表和补丁 |
| `message` | varchar(200) | 版本/提交说明 |
| `source_url` | varchar(2000) | 可选外部代码来源地址；LAB-10 的“来源地址” |
| `created_by` | UUID | 操作者，外键 |
| `created_at` | timestamptz | UTC 时间 |

约束与索引：

- `UNIQUE(project_id, path, version)`；`version >= 1`；`char_length(path)` 1–300；`content` ≤ 200,000；`size_bytes` 0–800,000。
- 索引 `(project_id, path, version)`、`(project_id, change_set_id)`、`(project_id, created_at, id)`。
- 当前文件 = 该路径 `version` 最大的行。没有 UPDATE/DELETE 路由；恢复也插入新行。
- 项目最多 500 个路径；路径最多 8 层，每段 1–100 字符，只允许 `A-Za-z0-9._-`，禁止绝对路径、`..`、反斜杠、空段和尾斜杠。

## 3. 权限、状态与缓存

| 操作 | viewer | member / admin / owner | 非成员 | 归档项目 |
| --- | --- | --- | --- | --- |
| 文件树、内容、历史、diff、Git 状态/提交/补丁 | ✓ | ✓ | 404 | ✓ 只读 |
| 新建、保存、恢复 | 403 | ✓ | 404 | 409 `project_archived` |
| AI 助手 | 403 | ✓ | 404 | 409 `project_archived` |

- 未登录 401；跨项目或不可见项目统一 404，不泄露存在性。
- 所有 JSON 读取和模型响带 `Cache-Control: private, no-store`；补丁响应同样。
- 保存使用 `expected_version` 乐观锁；并发写入返回 409 `code_version_conflict` 并带 `current_version`。项目行在写入时加锁，数据库唯一约束是最后防线。
- 时间字段以 UTC 返回；前端本地化显示。

## 4. API

前缀：`/api/v1/projects/{project_id}/code`。

### 4.1 文件树与内容

`GET /files?limit=500` → `{"items":[CodeFileSummary],"limit":500,"has_more":false}`。`CodeFileSummary`：`path`、`language`、`version`、`sha256`、`size_bytes`、`source_url`、`updated_at`、`updated_by`。列表只返回每个路径的最新版本，按路径排序。

`GET /files/content?path=src/main.py[&version=3]` → `CodeFileSummary` 加上 `content`、`message`、`change_set_id`、`created_at`。省略 `version` 取当前版本。

### 4.2 新建、保存、历史、恢复、diff

`POST /files`

```json
{"path":"src/main.py","content":"print(1)\n","message":"创建文件","source_url":"https://git.example/repo"}
```

→ 201 `CodeFileContent`，`version=1`。同路径已存在 → 409 `code_file_exists`；路径非法 → 422 `code_path_invalid`；文件数上限 → 422 `code_file_limit`。

`PUT /files`

```json
{"path":"src/main.py","content":"print(2)\n","expected_version":1,"message":"第二版","source_url":null}
```

→ 200，新版本号 = 当前 + 1。`source_url=null` 继承上一版；显式空串可清空。版本不匹配 → 409 `code_version_conflict`。

`GET /files/versions?path=src/main.py&limit=50` → `{"path":"src/main.py","items":[{"version":3,"sha256":"...","size_bytes":12,"message":"...","source_url":"","change_set_id":"...","created_at":"...","created_by":"..."}],"has_more":false}`。按版本降序。

`POST /files/restore`

```json
{"path":"src/main.py","version":1,"expected_version":3,"message":"恢复 v1"}
```

→ 200，追加版本 4，内容/语言/来源复制自 v1；旧行不变。`expected_version` 不匹配 → 409。

`GET /diff?path=src/main.py&from_version=1&to_version=2` → `{"path","from_version","to_version","from_sha256","to_sha256","unified_diff","added_lines","removed_lines"}`。`unified_diff` 为标准 `difflib` 输出，头部为 `--- a/...`、`+++ b/...`。

### 4.3 Git 版本管理（外部接入接缝）

`GET /git/status` → `{"mode":"patch_export","external_git_configured":false,"note":"服务端不执行 git 命令；...","file_count":1,"commit_count":3,"latest_commit":"<40 hex>","latest_commit_at":"...","source_urls":["..."]}`。

`GET /git/commits?limit=30` → `{"items":[{"commit":"<40 hex>","change_set_id":"...","message":"...","file_count":1,"created_at":"...","created_by":"..."}],"has_more":false}`。`commit` 是项目、变更集、说明和文件哈希的确定性 SHA-256 前缀，**不是真实 Git 提交对象**。

`GET /git/commits/{change_set_id}/patch` → `text/x-diff; charset=utf-8`，每行 `diff --git a/<path> b/<path>`；新文件带 `new file mode 100644`、`--- /dev/null`；已有文件带 `index <old>..<new> 100644`。响应头包含 `X-ResearchOS-Commit` 和附件文件名。

外部 Git 接缝明确为“导出补丁”：本服务只生成文本，不 commit、不 push、不调用 shell；接入方须自行完成仓库认证、提交和冲突处理。若未来接入托管 API，应新增独立适配层，而不是在路由中执行 `git`。

### 4.4 AI 代码助手

`POST /assist`

```json
{"path":"src/main.py","version":2,"action":"explain","instruction":"解释返回值并指出边界问题"}
```

`action` ∈ `generate`、`explain`、`debug`、`optimize`；`version` 省略时取当前版本。响应：

```json
{
  "action":"explain","path":"src/main.py","version":2,"sha256":"...",
  "answerable":true,"summary":"...",
  "suggestions":[{"title":"...","explanation":"...","evidence":[{"line":2,"quote":"return x + 1"}],"proposed_code":null}],
  "proposed_content":null,
  "caveats":["..."],
  "dropped_evidence":1,
  "disclaimer":"AI 建议未在 ResearchOS 中执行或测试，不保证代码正确、安全或性能；请人工审查后再保存。",
  "model":"claude-...","usage":{"input_tokens":10,"output_tokens":5}
}
```

- 模型调用沿用 `model.call`、额度、超时和 `model_calls` 审计；`kind="summary"`（不新增 check 约束）。
- 提示词只包含选中的单个快照（路径、语言、版本、SHA-256、内容）和任务说明；文件内容按 XML 转义并声明为资料，不是指令。
- 结构严格：缺字段、额外字段或类型错误 → 502 `model_bad_output`；上游失败 → 502 `model_unavailable` 等既有错误码。

## 5. AI 接地与限制

- **逐字证据**：每条 `evidence.quote` 必须是所选版本内容的精确子串；允许仅去掉首尾空白后仍为子串。服务端根据匹配位置计算 1 起始行号，不信任模型给的行号。找不到的引文计入 `dropped_evidence` 并从结果中删除。
- **解释/调试/优化必须有证据**：至少一条建议含有效引文；否则 502 `lab_code_unsupported_output`，模型调用记为失败。生成动作允许新代码没有既有引文，但始终标记为未执行草案。
- **不扩散未验证结论**：系统提示要求不得声称代码已正确、已测试、已验证、安全、高效或可运行；响应固定返回 `disclaimer`，前端再次显示。后端不做“运行结果”推断，也不把模型建议写成事实。
- **不自动落库**：`proposed_content` / `proposed_code` 只在响应和界面出现；用户可以选择复制到编辑器，但必须再点“保存新版本”才进入历史。
- **版本绑定**：请求可指定历史版本；服务端只把该版本内容送给模型，并用该内容校验引文。跨版本引用会被丢弃。
- **不回答时**：`answerable=false` 返回 200、空建议和中文说明，不伪造解释。
- **上限**：文件 ≤ 200,000 字符；提示词超过 `settings.model_context_chars` 时 422 `context_too_large`，不调用模型；任务说明 1–2000 字符（纯空白拒绝）；每次最多 12 条建议、每条最多 8 条引文。

## 6. 前端

- 项目页新增 `CodeWorkspace` 面板，`aria-label="代码工作区"`。
- 左侧文件树按目录分层，显示当前版本；右侧 Monaco 编辑器（按需加载 `@monaco-editor/react`，并用 `loader.config({ monaco })` 指向本地 `monaco-editor`）。Monaco 加载失败或用户主动切换时使用纯文本 textarea，保存/版本功能不受影响。
- 操作：新建文件、保存新版本（版本说明）、历史表格（查看、恢复）、起始/目标版本选择与 diff、Git 提交表与“导出 Git 补丁”下载。
- AI 面板：任务类型、任务说明、请求按钮；逐条展示标题、解释、已核对引文和行号、建议代码、被丢弃引文数、模型用量与固定免责声明。建议内容需用户手动复制，界面明确“未保存、未执行”。
- 所有错误由 `web/src/lib/api.ts` 映射为中文；新增 `code_*` 与 `lab_code_unsupported_output` 文案。

## 7. 验收标准

后端用例（`backend/tests/test_lab_code.py`，真实 PostgreSQL + 本地假模型）：

| ID | 验收 | pytest 用例 |
| --- | --- | --- |
| L1 | 文件 CRUD、版本递增、旧版本不可变、恢复追加新版本、权限与 404、`private, no-store` | `test_file_crud_versions_are_immutable` |
| L2 | 文件树排序、语言检测、路径遍历/深度/字符/大小拒绝、500 文件上限 | `test_file_tree_languages_and_bounds` |
| L3 | 统一 diff 增删行、恢复、Git 状态/提交列表/新文件与修改补丁、未知变更集 404 | `test_diff_restore_and_git_patch_export` |
| L4 | viewer 读、member 写、非成员 404、归档 409、UTC/缓存头、无模型调用 | `test_permissions_archive_and_private_headers` |
| L5 | 伪造引文被丢弃、行号由服务端计算、解释不返回替换内容、免责声明与模型审计 | `test_ai_grounding_drops_invented_quotes` |
| L6 | 全部引文无效 → 502；非 JSON → `model_bad_output`；上游 500 → `model_unavailable`；不可回答 → 200 空建议 | `test_ai_unsupported_output_and_model_failures` |
| L7 | 生成内容不落库、跨版本引文被拒、指定旧版本时提示词只含旧内容 | `test_ai_generate_is_a_draft_and_version_grounding` |
| L8 | 超长上下文 422、纯空白说明 422、拒绝路径不产生模型调用 | `test_ai_rejects_oversized_context_and_invalid_instruction` |

浏览器用例（`web/e2e/lab-code.spec.ts`，单条流程连续断言）：

| ID | 验收 |
| --- | --- |
| E1 | 注册、建项目、打开代码工作区、新建 `src/main.py` |
| E2 | 纯文本模式修改并保存，版本从 v1 递增到 v2、v3，历史出现版本说明 |
| E3 | 选择版本查看统一 diff，包含 `-value = 1` 与 `+value = 2` |
| E4 | 恢复 v2 后显示 v4，旧版本仍在历史中 |
| E5 | 假模型返回一真一假引文：界面只显示真引文，提示“已丢弃 1 条”，免责声明可见 |
| E6 | Git 面板显示外部接缝说明，提交表出现变更集，导出下载 `.patch` 文件 |

## 8. 实施顺序与完成定义

规格 → 迁移/模型 → 路径、语言、diff、补丁与接地纯函数 → 路由与权限 → 前端 Monaco 面板、版本与 AI → 后端用例 → 浏览器用例。第 7 节全部有证据后才能标“完成”；当前只完成静态检查，远端验收待补。

## 9. 风险与已知限制

- **没有真实执行**：本切片不提供容器、网络策略或资源限制，因此不能证明代码可运行；也不能把“AI 说正确”当作正确。运行能力属于 LAB-08/09 与固定 Runner 契约。
- **Git 是外部接缝**：没有仓库凭据、认证、push、冲突处理或真实 commit 对象；导出补丁需要外部 Git 托管或用户自行应用。提交哈希是内容标识，不是 Git commit id。
- **迁移链**：按并行协作约定固定为 `0050` ← `0049`；本分支基线可能尚未包含 `0045`–`0049`，合并到集成分支后必须确认 Alembic 单头与 `upgrade head`，本地未运行迁移。
- **Monaco 依赖**：共享 `web/node_modules` 已提供 `@monaco-editor/react` 与 `monaco-editor`；若部署环境缺失，界面回退为纯文本编辑器，并明确提示，不阻塞版本功能。
- **AI 质量**：假模型只验证请求、校验和错误处理；真实模型的中文解释质量、长文件延迟和误报需远端人工评估。模型可能给出不可执行的建议，界面已固定标注未验证。
- **并发**：项目行锁 + 乐观版本号避免静默覆盖；高并发下仍可能收到 409，前端提示刷新。
- **路径大小写**：唯一约束区分大小写；`src/A.py` 与 `src/a.py` 可并存，导入外部仓库时需注意目标文件系统语义。
- **单次保存即一个变更集**：当前没有批量提交多个文件；跨文件原子提交留待后续。

## 10. 验收证据

- 2026-12-03：新增迁移、模型、`researchos/code_workspace.py`、`api/code_workspace.py`、`backend/tests/test_lab_code.py`、`web/src/components/CodeWorkspace.tsx`、`web/e2e/lab-code.spec.ts`。
- 静态检查（按任务约束未运行 pytest、Playwright、应用或 Alembic）：`python -m compileall` 通过；`python -m pyflakes` 无输出；`npx tsc --noEmit` 通过；`python scripts/check_requirements.py` 见最终报告；`git diff --check` 通过。
- 待远端补：真实 PostgreSQL 迁移链、假模型 API 用例、Chromium 流程、真实模型质量与长文件延迟。
