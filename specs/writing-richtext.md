# WRITE-01：Word 风格富文本、表格、图片与公式（结构化块编辑）

关联 [024](024-p1-writing-workspace.md)、[006](006-p0-citation-export.md)、[018](018-p0-paper-figures.md)、[034](034-p2-experiment-artifacts.md)、[manuscript-format-check](manuscript-format-check.md)。本切片在既有稿件版本内增加一个带版本号的**结构化块文档**，以 Tiptap 作为编辑引擎，用自定义节点编辑标题、段落、表格、图片、公式、引用与证据块，并序列化为既有的 `rich_doc` JSON；不承诺复刻 Word 的精确排版。

## 1. 问题、目标、范围 / 非目标、需求映射

**问题**：现有稿件只有 `outline`、`draft` 两段纯文本，无法表达表格、图片、公式和带出处证据的结构；用户也无法在一个可预览的页面里组织这些元素，同时保证引用、证据与图片仍然指向本项目真实数据。

**目标**：

- 在 `ManuscriptVersion.content` JSONB 内保存一个有版本号、有序、带稳定块 ID 的富文本文档，不新增迁移。
- 以 Tiptap 为编辑引擎，为每个块类型提供显式、可访问的自定义节点编辑视图；支持添加、删除、上下移动、表格行列增删。
- 服务端在写入时确定性校验块结构、大小上限，以及引用键、证据原文、图片引用是否属于本项目真实数据。
- 读取历史版本和缺少富文本的旧版本时保持兼容；导出路径不改变。
- 提供预览模式；公式只存储 LaTeX 文本并显示为文本预览，不编译、不渲染数学公式。

**范围**：

- 块类型：`heading`、`paragraph`、`table`、`image`、`formula`、`citation`、`evidence`。
- 新增两个版本级接口：读取与写入一个稿件版本的富文本文档；写入按既有不可变版本模式创建新版本。
- 引用键来自项目文献的导出元数据（`papers.citation_key`）；证据来自项目内已解析的原文块且引文必须是该块文本的逐字子串；图片来自项目内文献图表（`paper_versions.figures`）或实验附件（`experiment_artifacts`）。
- 权限与既有稿件一致：viewer 只读，member 及以上可写；归档项目只读；非成员返回 404。

**非目标**：

- 不实现 Word 精确排版、分页、页眉页脚、字体度量或 DOCX 往返保真；富文本暂不进入 DOCX/PDF/TEX 导出（仍导出 `outline`、`draft` 与引用来源）。
- 不做自由格式的 ProseMirror 文档、Markdown 往返或其它服务端可接受的块类型；Tiptap 文档只包含本规格的七个自定义块节点。
- 不编译 LaTeX、不生成公式图片、不做公式语义检查。
- 不执行单元格公式；表格单元格只是纯文本。
- 不做协同编辑、评论、批注或实时冲突合并；版本冲突仍以 409 拒绝。
- 不调用模型或网络。

**需求映射**：WRITE-01。

## 2. 用户场景与行为

### 2.1 页面流程

写作工作区在存在稿件版本时显示“富文本稿件”面板：

1. 面板通过 `GET .../manuscript/versions/{number}/rich-doc` 读取该版本；`rich_doc` 为 `null` 时显示空态“还没有富文本内容”。
2. 有写权限时，用户选择块类型并点击“添加块”，前端通过 Tiptap 命令在文末插入对应自定义节点。每个节点以 `data-testid="rich-block"` 卡片展示，可按块类型填写字段。
3. 标题块选择 1–6 级；段落块为多行文本；表格卡片可增加/删除行列并编辑单元格；公式块输入 LaTeX 文本，预览中仅以代码文本显示；引用块从项目文献的真实引用键中选择；证据块选择文献、页码、原文片段并编辑逐字引文；图片块选择文献图表或实验附件并填写图注。
4. 每块提供“上移”“下移”“移除”；新块追加在末尾，顺序即保存顺序。
5. 用户点击“保存富文本新版本”，前端 `PUT .../versions/{number}/rich-doc`。服务端校验后创建新的不可变 `ManuscriptVersion`，返回新版本号与完整稿件。
6. “预览模式”按保存顺序展示标题、段落、表格、图片图注、公式文本、引用键与证据引文；预览为空时给出空态。

### 2.2 权限和状态

| 角色 / 状态 | 行为 |
| --- | --- |
| 项目 viewer | 可 GET、可预览；PUT 返回 403 |
| 项目 member、admin、owner | 可 GET、可 PUT |
| 非工作区成员 | 404，不泄露稿件是否存在 |
| 项目已归档 | GET 200；PUT 返回 409 `project_archived` |
| 稿件不存在或版本不存在 | 404 |
| 版本存在但 `content.rich_doc` 缺失或不可识别 | 200，`rich_doc: null` |
| `expected_version` 不等于当前最新版本 | 409 `version_conflict` |

### 2.3 块 ID 与确定性

- 每个块有 `id`，匹配 `^[a-zA-Z0-9_-]{1,40}$`，在文档内唯一。
- 块顺序即数组顺序；服务端不排序、不改写文本（除证据块补写服务端派生快照字段）。
- 同一请求体在同一版本上只产生一次成功写入；并发或重复提交因 `expected_version` 过期返回 409。
- 富文本文档不含时间戳；版本时间由既有 `ManuscriptVersion.created_at` 以 UTC 记录。

## 3. 数据与接口

### 3.1 存储结构（`ManuscriptVersion.content["rich_doc"]`）

```json
{
  "schema_version": 1,
  "blocks": [
    {"id": "b1", "type": "heading", "level": 2, "text": "方法"},
    {"id": "b2", "type": "paragraph", "text": "正文段落。"},
    {
      "id": "b3",
      "type": "table",
      "caption": "结果",
      "rows": [["方法", "准确率"], ["基线", "71%"]]
    },
    {
      "id": "b4",
      "type": "image",
      "source": "figure",
      "reference_id": "uuid",
      "paper_id": "uuid",
      "version_id": "uuid",
      "caption": "系统结构"
    },
    {"id": "b5", "type": "formula", "latex": "E=mc^2", "caption": "能量公式"},
    {"id": "b6", "type": "citation", "key": "smith2024method"},
    {
      "id": "b7",
      "type": "evidence",
      "paper_id": "uuid",
      "block_id": "uuid",
      "quote": "逐字原文片段",
      "version_id": "uuid",
      "page_no": 2,
      "content_hash": "sha256:..."
    }
  ]
}
```

- `schema_version` 必须为 `1`。
- `heading.level` 为 1–6，`text` 非空且单行。
- `paragraph.text` 非空，最多 4000 字符。
- `table.rows` 为 1–20 行、每行 1–10 列，单元格纯文本最多 300 字符；`caption` 最多 500 字符。
- `formula.latex` 非空，最多 2000 字符；`caption` 最多 500 字符。只作为文本保存。
- `citation.key` 匹配 `^[a-zA-Z0-9_-]{1,96}$`，且必须是本项目某篇文献当前的 `citation_key`。
- `evidence.quote` 非空，最多 1000 字符，必须是 `block_id` 对应原文块 `text` 的逐字连续子串。`version_id`、`page_no`、`content_hash` 由服务端在写入时覆盖为真实值，客户端提供的同名字段不被信任。
- `image.source` 为 `figure` 或 `artifact`。`figure` 必须同时提供项目内的 `paper_id`、`version_id`，且该版本的 `figures` 中存在 `reference_id` 并带图片；`artifact` 必须提供项目内的 `run_id`，且该运行下存在 `reference_id` 附件。
- 文档最多 100 个块，字符串总量最多 60000 字符。
- 所有文本禁止 NUL 与控制字符（段落允许换行、制表符）。

#### 3.1.1 Tiptap 自定义节点与序列化

编辑器引擎是 `@tiptap/react`、`@tiptap/pm` 与 `@tiptap/starter-kit`。Tiptap 文档的顶层只允许七个自定义原子节点，与 `rich_doc` 块类型一一对应：`richHeading`、`richParagraph`、`richTable`、`richImage`、`richFormula`、`richCitation`、`richEvidence`。节点属性就是对应块的字段（`type` 由节点类型隐含），因此 `editor.getJSON()` 与 `rich_doc` 之间的序列化不改变字段名、顺序、上限或服务端语义。

- `heading` / `paragraph`：节点视图分别编辑标题级别与文字、段落文本。
- `table`：节点视图保留增加/删除行列与纯文本单元格编辑，不执行公式。
- `formula`：自定义节点保存 LaTeX 文本，节点视图显示文本预览，不编译、不渲染。
- `citation`：自定义节点视图提供项目引用键选择器。
- `evidence`：自定义节点视图提供“文献 + 页码 + 原文片段 + 逐字引文”选择器，并即时提示非逐字子串。
- `image`：自定义节点视图保留文献图表与实验附件两个选择器。

旧版本没有 `rich_doc` 时，读取保持 `rich_doc: null`；既有 `outline`、`draft`、`citations`、`chapters`、导出和版本对比行为不变。

### 3.2 接口

#### GET `/api/v1/projects/{project_id}/research-questions/{question_id}/manuscript/versions/{number}/rich-doc`

- 权限：`require_project(..., minimum="viewer")`。
- 响应头：`Cache-Control: private, no-store`。
- 成功响应：

```json
{"manuscript_id": "uuid", "version_no": 2, "rich_doc": {"schema_version": 1, "blocks": []}}
```

缺失时 `rich_doc` 为 `null`。

#### PUT 同一路径

请求体：

```json
{"expected_version": 2, "rich_doc": {"schema_version": 1, "blocks": []}}
```

- 权限：`require_writable_project`，因此需要 member 及以上且项目为 active。
- 路径 `number` 必须等于 `expected_version` 且等于 `manuscript.latest_version`，否则 409。
- 成功：创建 `ManuscriptVersion(version_no = latest + 1)`，复制基础版本的 `title`、`outline`、`draft`、`plan_version`、`citations`、`chapters`，并写入校验后的 `rich_doc`。返回 `ManuscriptOut`（含新版本号和 `rich_doc`）。
- 响应头：`Cache-Control: private, no-store`。

校验失败统一返回 422 `rich_doc_invalid`，消息为中文并带块位置：

```json
{
  "error": {
    "code": "rich_doc_invalid",
    "message": "第 2 个富文本块：引用键不属于本项目导出的文献",
    "details": {"block_index": 1, "field": "blocks.1.key"},
    "request_id": "uuid"
  }
}
```

`block_index` 从 0 开始；文档级错误为 `null`。

### 3.3 引用真实性与跨项目拒绝

- 引用块：按 `Paper.project_id == project_id AND Paper.citation_key == key` 查找；找不到即拒绝。其他项目即使存在同名键也不接受。
- 证据块：按 `PaperBlock.id`、`PaperVersion.id`、`Paper.id` 且三者 `project_id` 全部等于请求项目查找；可选 `paper_id` 必须匹配；`quote` 必须是块文本的逐字子串。跨项目块一律拒绝。
- 图片块：文献图表按 `PaperVersion.id + Paper.id + project_id` 定位并检查 `figures`；实验附件按 `ExperimentRun.id + ExperimentArtifact.id + project_id` 定位。跨项目引用一律拒绝。
- 服务端不调用模型、不访问网络，不根据标题猜测引用键或图注。

### 3.4 既有写路径的兼容

- 既有 `PUT /manuscript` 不要求 `rich_doc`；保存后若上一版本有可识别的 `rich_doc`，则复制到新版本，避免普通文本修订静默丢失富文本。
- 既有 `GET /manuscript`、`GET /manuscript/versions/{number}` 的响应增加 `rich_doc` 字段（旧版本为 `null`）。
- `compare` 仍只比较 `outline` 与 `draft`。
- `export` 不读取 `rich_doc`，仍导出既有 `outline`、`draft` 和引用来源；本切片不承诺富文本或 Word 精确排版出现在导出文件中。

## 4. 验收标准

### Given / When / Then

1. 给定含七种块且引用、证据、图片都指向本项目真实数据的文档，PUT 返回 200，新版本号加一，GET 新版本按原顺序返回同样的块。
2. 给定标题级别越界、空段落、表格超过 20 行/10 列、单元格或正文超长、块数超过 100、块 ID 重复、未知块类型，返回 422 中文消息并带正确 `block_index`。
3. 给定不存在的引用键、其他项目的引用键、其他项目的原文块、不是逐字子串的引文、其他项目的图表或附件，返回 422 且不创建版本。
4. 给定 viewer PUT、成员保存、归档项目 PUT、非成员 GET，分别返回 403、200、409、404。
5. 给定旧版本没有 `rich_doc`，GET 稿件与 GET rich-doc 都返回 `null`，既有大纲/草稿/导出不变。
6. 给定同一文档连续提交两次相同 `expected_version`，第二次返回 409；历史版本内容保持不变。
7. 给定 PUT 生成的证据块，服务端派生字段 `version_id`、`page_no`、`content_hash` 与真实原文块一致，客户端提供的伪造值被覆盖。
8. 给定普通 `PUT /manuscript` 修订文本，上一版本的 `rich_doc` 被保留到新版本。
9. 预览模式按保存顺序显示全部块；公式只显示 LaTeX 文本，不执行、不渲染。

## 5. 技术决策与风险

- **存入现有 JSONB，不新增迁移。** `ManuscriptVersion.content` 已是不可变快照；复用它的版本语义和权限路径，避免迁移与并发风险。schema 版本字段为未来的不兼容变更留出空间。
- **Tiptap 只做编辑引擎。** 按 `ResearchOS开发文档.md` 的写作复用表使用 `@tiptap/react`、`@tiptap/pm` 与 `@tiptap/starter-kit`，以七个自定义节点和 React 节点视图实现交互；文档仍序列化为既有 `rich_doc`，服务端校验、版本语义和导出路径不变。编辑器通过 `ssr: false` 动态导入，避免在 Next.js App Router 服务端触碰 DOM。
- **图片引用需要定位字段。** 图表 ID 存在 `paper_versions.figures` JSONB 内，缺少独立外键，因此图块额外保存 `paper_id`、`version_id`，附件块保存 `run_id`；这三者是定位与跨项目校验所必需。
- **证据逐字子串。** 只接受原文块文本的连续子串，避免大小写折叠或空白规范化掩盖差异；客户端可在选择片段时用原文预填。
- **不承诺 Word 排版。** 结构化块和预览是语义编辑，不是 DOCX 渲染；导出仍是既有 WRITE-15 的纯文本路径，风险在规格和非目标中明确。
- **普通文本写路径复制 rich_doc。** 否则修订大纲/草稿会丢失富文本；复制前重新用 schema 校验，无法识别的旧值不扩散。
- **大小上限。** 100 块、60000 字符总量和逐字段上限防止单个版本膨胀；上限被测试覆盖。

## 6. 实施计划与完成定义

1. 写本规格并登记到 `specs/README.md`，更新 `REQUIREMENTS.md` 的 WRITE-01 行（进行中，远端验收待补）。
2. 实现 `backend/researchos/manuscript_rich_doc.py`：块联合类型、上下限、中文校验消息、旧值安全读取。
3. 在 `backend/researchos/api/manuscripts.py` 增加 GET/PUT 版本级路由、引用校验、`_show` 兼容字段与普通写路径继承。
4. 新增 `web/src/components/ManuscriptRichDoc.tsx`（`ssr: false` 动态加载包装）与 `web/src/components/ManuscriptRichDocEditor.tsx`（Tiptap 自定义节点编辑器），并在 `Manuscript.tsx` 保留原有的一处导入和面板渲染入口。
5. 新增 `backend/tests/test_manuscript_rich_doc.py` 与 `web/e2e/writing-richtext.spec.ts`。
6. 本地运行 `python -m compileall -q backend`、`python scripts/check_requirements.py`、`cd web && npx tsc --noEmit`；不运行 pytest 或 Playwright。

完成定义：规格、实现与测试一致；本地静态检查通过；未执行的远端数据库/浏览器验收在本节明确标注。

## 7. 验收证据

2026-12-03：按规格新增结构化块 schema、版本级 GET/PUT、真实引用校验、写作面板、后端 pytest 与 Playwright 用例。本地实际命令与结果：

- `python -m compileall -q backend`：退出 0。
- `cd web && npx tsc --noEmit`：退出 0，无 TypeScript 错误。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`。

2026-12-03（后续）：按 §写作复用表把编辑器 UI 从手写表单替换为 Tiptap 自定义节点编辑器；`rich_doc` schema、后端 API、服务端校验、保存与版本行为保持不变。重新执行静态检查：

- `python -m compileall -q backend`：退出 0。
- `cd web && npx tsc --noEmit`：退出 0，无 TypeScript 错误。
- `python scripts/check_requirements.py`：`requirements: 152 ids, 152 rows, 0 problems`。

**远端 `pytest backend/tests/test_manuscript_rich_doc.py` 与 Playwright `web/e2e/writing-richtext.spec.ts` 尚待协调者在 PostgreSQL/Chromium 环境执行；在获得通过记录前 WRITE-01 标“进行中”。**
