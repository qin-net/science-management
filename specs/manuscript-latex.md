# LaTeX 编辑、确定性检查与补全（WRITE-03、WRITE-04）

状态：进行中。远端 PostgreSQL 与 Chromium 验收待补。

## 1. 问题、目标、范围

现有写作工作区只保存大纲和草稿（`specs/024`），不能编辑 LaTeX 源文件，也没有引用键、公式片段或模板补全。WRITE-03 要求按版本保存 LaTeX 源码、给出可定位的检查结果并如实报告编译能力；WRITE-04 要求补全来源是项目真实数据，模板目录有限且参数映射明确。

目标：

- 每份稿件（研究问题下的 manuscript）有一族不可变 LaTeX 版本；保存追加版本，绝不覆盖。
- 离线 lint 返回带行号和列号的确定性诊断，包括花括号、环境、未知命令、缺少 `\begin{document}`、未定义引用和项目内不存在的引用键。
- 编译是适配器接缝。本切片没有可执行的隔离编译器，因此返回显式 `compiler_unavailable`，输出离线 lint 结果，绝不伪造 PDF。
- BibTeX 补全只读项目已保存的 `papers.citation_key`；引用键仍由现有文献接口编辑并使用项目内唯一约束。
- 公式片段和模板是小而固定的已测目录；模板切换使用显式参数映射并预览前导。

需求映射：WRITE-03（LaTeX 编辑与 PDF 预览）、WRITE-04（BibTeX/公式补全/模板切换）。相关：WRITE-15 的 TEX/PDF 导出保持独立，不共享本切片的编辑器状态。

非目标：

- 不安装 TeX Live，不调用本地 `xelatex`/`pdflatex`，不联网，不执行用户源码。
- 不做实时协作、Overleaf 嵌入或完整 PDF 排版预览；Monaco 只作为本地编辑与诊断标记层，不执行 TeX。
- 不新增模型调用，不生成参考文献键，不收录未在项目里存在的文献。
- 不支持任意模板上传或任意参数。

## 2. 用户场景与行为

### 2.1 版本与权限

- 项目 viewer 可读取 LaTeX 版本、运行 lint 和请求编译状态；member 及以上可保存新版本。
- 非项目成员读取任一相关接口返回 404。归档项目可读，但保存返回 `409 project_archived`。
- 保存必须带 `expected_version`；首次为 0。当前最新版不匹配时返回 `409 version_conflict`，不覆盖。
- 每次保存新建 `ManuscriptLatexVersion`，旧版本内容、模板和参数保持不变。`created_at` 为 UTC 时刻。
- LaTeX 版本归属于已存在的稿件草稿；研究问题尚未保存草稿时读取为空，保存返回 `422 manuscript_not_saved`。
- 保存写入 `research_events`：`event_type=manuscript.latex_saved`、对象为 manuscript，payload 只含版本号、模板和源码长度，不复制源码。

### 2.2 页面（写作工作区内的 LaTeX 面板）

- 源文件编辑：Monaco 编辑器（`@monaco-editor/react` + `monaco-editor`，本地打包 worker，不使用 CDN），语言 id 为 `latex`，UTF-8，最多 200,000 字符，显示当前字符数。Monaco 0.58 未内置 LaTeX 语法，因此注册自定义 Monarch 分词器提供命令、注释、数学与括号高亮，仅用于着色。
- 保存：显示“保存 LaTeX 新版本”，成功后刷新版本列表并提示旧版本不变；只读成员和归档项目禁用保存。
- 历史：选择已保存版本查看其源码、模板和保存时间；返回当前编辑后不改变最新版本。
- 检查：按钮运行离线 lint，问题列表显示严重级别、行号、列号和消息。空结果明确显示“未发现问题”。同一批诊断同时映射为 Monaco marker（1 起始行列、`error`/`warning` 严重级别），点击列表中的问题可定位到源码对应行/列。marker 的字段契约与 `POST /lint` 的诊断完全一致，不新增后端字段。
- 编译：按钮请求编译状态，显示“编译器不可用”和原因；同时显示同一份源码的 lint 问题。任何情况下都不显示 PDF。
- BibTeX 补全：按钮来自项目已保存文献的引用键，点击把 `\cite{key}` 插入光标处；没有带键文献时显示空状态。
- 公式补全：固定目录中的按钮，点击插入片段。
- 模板：显示当前模板及参数；可预览前导，也可选择目标模板预览切换、参数映射说明与前导，再应用参数（源文不改）。
- 加载、错误和空状态分别有提示；应用建议/保存等状态使用 `role="status"`，错误使用 `role="alert"`。

### 2.3 接口前缀

`/api/v1/projects/{project_id}/research-questions/{question_id}/manuscript/latex`

## 3. 数据与接口

### 3.1 迁移与实体

迁移 `0047_manuscript_latex.py`（`down_revision="0046"`）新增：

- `manuscript_latex`：`id`、`manuscript_id`（唯一，指向 `manuscripts`，级联删除）、`latest_version`。
- `manuscript_latex_versions`：`id`、`manuscript_id`、`version_no`、`created_by`、`created_at`、`template_id`、`parameters`（JSONB）、`source`（Text）。
- 约束：`(manuscript_id, version_no)` 唯一；`version_no >= 1`；`char_length(source) between 1 and 200000`；模板 ID 长度 1–40。

模型追加在 `models.py` 末尾，未修改既有表。

### 3.2 API 契约

| 方法与路径 | 权限 | 行为 |
| --- | --- | --- |
| `GET ""` | viewer | 返回 `manuscript_id`、最新完整版本、分页版本摘要（默认 10，最多 30）和 `has_more` |
| `GET "/versions/{number}"` | viewer | 返回指定版本的源码、模板、参数和 UTC 时间 |
| `PUT ""` | member+ | 保存新版本；字段 `expected_version`、`source`、`template_id`、`parameters` |
| `POST "/lint"` | viewer | 对未保存 `source` 或保存版本 `version_no` 运行离线 lint |
| `POST "/compile"` | viewer | 返回 `status="compiler_unavailable"`、`available=false`、原因和 lint 诊断；无 PDF 字段 |
| `GET "/completions"` | viewer | 项目真实引用键、固定公式目录、固定模板目录 |
| `POST "/templates/preview"` | viewer | 校验模板与参数，返回有效参数和固定前导 |
| `POST "/templates/switch"` | viewer | 从 `from_template` 到 `template_id` 显式映射参数并预览前导 |

所有读取响应使用 `Cache-Control: private, no-store`。未保存源码和版本源码均受 200,000 字符上限约束。

### 3.3 离线 lint（确定性）

固定规则按 `(line, column, rule, message)` 排序，最多返回 300 条并标记 `truncated`：

1. `unbalanced_braces`：未配对的 `{`/`}`；转义 `\{`/`\}` 和注释不参与。
2. `unbalanced_environments`：`\begin{...}`/`\end{...}` 不配对。
3. `unknown_command`：命令不在固定白名单中，也不是本文档用 `\newcommand`/`\def` 等定义的命令。
4. `missing_document`：没有 `\begin{document}`。
5. `undefined_reference`：`\ref`/`\eqref`/`\autoref` 等目标没有对应 `\label`。
6. `undefined_citation`：`\cite` 等键不在项目已保存的 `papers.citation_key` 集合中。

行号和列号从 1 开始。注释内容不产生诊断。同一输入在相同项目引用键下始终得到相同结果。前端把同一诊断数组映射为 Monaco marker；接口契约与 marker 的行列、严重级别一一对应，后端语义不因编辑器更换而改变。

### 3.4 编译接缝

`MANUSCRIPT_LATEX_SANDBOX_COMPILER` 为空表示没有隔离编译器。本切片即使设置名称也不执行本地进程：响应仍为 `compiler_unavailable`，`configured` 只表示服务器是否记录了一个名称。接口没有 `pdf`/`pdf_base64` 字段，测试断言响应不是 `%PDF`。真实沙箱编译留待独立适配器，不允许回退到普通本机 TeX。

### 3.5 固定目录

- 模板：`article-en`、`article-zh`（ctexart）、`ieee-conference`（IEEEtran）。每个模板声明固定参数和第一项默认值。`fontsize`、`paper`、`mode` 是全部可用参数。
- 切换映射是显式表，例如 `article-en → ieee-conference` 保留 `paper`，`fontsize` 无对应项时使用目标默认值并在 `notes` 说明；目标模板缺少的参数用其默认值。未知模板、未知参数名或非法参数值返回 `422 unsupported_template` / `422 unsupported_template_parameter`。
- 公式：固定 12 个片段，每个片段不超过 300 字符，最多 24 项；`id` 唯一。

### 3.6 BibTeX 补全

`GET /completions` 只读取 `papers.citation_key IS NOT NULL` 且标题非空的当前项目文献，按创建时间稳定排序，最多 200 条。响应包含 `key`、`title`、`authors`、`year`、`paper_id` 与 `insert_text="\cite{key}"`。这里不生成新键；引用键仍通过既有 `PATCH /papers/{id}` 编辑，冲突继续返回 `409 duplicate_citation_key`，项目内唯一索引保证不重复。

## 4. 验收标准

Given 一个含已保存稿件草稿的项目：

1. When member 保存 LaTeX 第 1 版，Then 返回 200，版本号 1、模板与参数原样、`created_at` 为 UTC；再次使用 `expected_version=0` 保存返回 409 且旧版不变。
2. When 以 `expected_version=1` 修改源码，Then 生成第 2 版，`GET /versions/1` 仍返回第 1 版源码。
3. When viewer 保存，Then 403；When 非成员读取，Then 404；When 归档项目保存，Then 409 `project_archived`，读取仍成功。
4. When `source` 超过 200,000 字符或含 NUL，Then 422。
5. When lint 输入第 3 行缺右花括号、第 5 行引用不存在键、第 6 行引用不存在 label、第 7 行未知命令，Then 分别返回带 `line=3/5/6/7` 的诊断；项目内存在键不误报；同一输入两次结果完全相同；同一诊断映射为 Monaco marker，点击问题可定位到对应行列。
6. When 请求编译，Then 200、`status=compiler_unavailable`、`available=false`、无 PDF 字段、响应体不是 PDF。
7. When 读取补全，Then 引用键恰好来自项目已保存文献；编辑引用键后补全随之变化；重复键编辑返回 409。
8. When 预览 `article-zh`，Then 前导含 `\documentclass[12pt,a4paper]{ctexart}`；未知模板/参数/值返回 422。
9. When 切换 `article-en → ieee-conference` 且参数含 `fontsize`，Then 目标参数只保留 `paper` 和默认 `mode`，`notes` 说明被丢弃的参数，前导含 IEEEtran。
10. When 查看写作工作区，Then viewer 与归档项目的保存按钮禁用并显示只读说明；历史版本可读。

## 5. 技术决策与风险

- **Monaco 编辑引擎**：按开发文档 §写作复用表，源码编辑使用 `@monaco-editor/react` + `monaco-editor`。编辑器通过 `ssr: false` 动态导入，Monaco 与 worker 都不进入服务端 bundle；`@monaco-editor/loader` 配置为本地安装的 Monaco，worker 由应用打包提供，避免 CDN 与外部资源路径。Monaco 0.58 不内置 LaTeX 语法，注册 `latex` 语言 id 与自定义 Monarch 分词器；lint 诊断映射为 marker，接口与版本语义保持不变。
- **不执行 TeX**：避免任意代码执行和本机依赖。代价是当前不能产出真实 PDF；接口如实报告不可用，WRITE-15 的固定导出路径不受影响。
- **独立 LaTeX 版本表**：不把源码塞进现有草稿 `content`，避免改动既有稿件版本语义；LaTeX 版本必须先有草稿，便于“稿件”归属一致。
- **固定白名单**：可能把用户自定义宏误报为警告；文档中声明自定义命令可消除。命令诊断是 warning，不阻止保存。
- **模板目录极小**：只覆盖三个已测模板；不支持上传或任意参数。未映射参数使用目标默认值并在响应中说明，不静默猜测。
- **引用键不生成**：补全只读持久化键，防止出现项目里不存在的“参考文献”。旧文献缺少键时补全为空，需先编辑键。
- **性能**：lint 为线性扫描，源码上限 200,000 字符；诊断最多 300 条。补全最多 200 条。

## 6. 实施计划与完成定义

1. 规格与需求映射 → 迁移 0047 与模型 → 纯 logic 模块 → API。
2. 写作工作区 LaTeX 面板与最小页面导入。
3. 后端 pytest 与 Playwright 用例。
4. 本地静态检查：`python -m compileall`、`scripts/check_requirements.py`、`npm --prefix web run typecheck`。
5. 具备隔离 PostgreSQL 与 Chromium 的远端窗口后再跑后端与浏览器验收；在通过前状态保持“进行中”。

完成定义：上述验收 1–10 均有真实命令或远端记录证据，且没有假 PDF、任意代码执行或权限绕过。

## 7. 验收证据

- 迁移 `0047_manuscript_latex.py`、模型、`latex_manuscript.py`、`api/manuscript_latex.py`、`ManuscriptLatex.tsx`、`LatexSourceEditor.tsx`（Monaco 编辑器，客户端动态导入）、`lib/monaco.worker.ts`（本地 worker 入口）、`tests/test_manuscript_latex.py`、`e2e/manuscript-latex.spec.ts` 已加入。
- 本地静态检查（本切片执行）：`compileall`、`check_requirements.py`、`tsc --noEmit` 结果见提交说明与最终交接。
- 未运行：后端 pytest 与 Playwright（按任务约束交给远端/验收窗口）。远端 PostgreSQL 与 Chromium 验收待补，因此需求状态为“进行中”。
