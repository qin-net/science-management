# READ-19：方法动画、模型结构与算法执行（标准模板）

- 状态：已实现，本地静态检查通过；远端 PostgreSQL/Chromium 验收待补（见第 7 节）
- 需求映射：`READ-19`。开发文档要求「React Flow + SVG/Canvas 模板，试验；先支持少量标准算法；模型只填写配置，模板校验维度和边」
- 依赖：[007](./007-p0-cited-qa.md)（模型网关、取块、额度）、[008](./008-p0-paper-summary.md)（版本绑定缓存）、[047](./047-p1-reproducibility-guide.md)（逐字引用校验与字段舍弃计数）
- 决策：D-017、D-021、D-028（模型只填配置，模板拥有几何）

## 1. 问题、目标、范围

**问题**：论文里的方法常常是一段文字加一张示意图。让模型直接生成动画或任意代码既不可验证，也可能画出原文并不存在的结构；读者看不出哪条边、哪个维度是作者写的，哪一部分是模型补的。

**目标**：对**一个指定且已解析的 PDF 版本**，让模型只输出一个受约束的标准模板配置（例如 Transformer 块数、CNN 层数、训练循环步骤、排序算法参数），每个配置字段都带一条逐字引用。服务端：

1. 在固定模板目录中选择模板；只接受模板声明的字段名、类型和取值。
2. 校验维度、层链和边的结构；配置非法时拒绝渲染，而不是画一张看似合理的图。
3. 由模板（手写代码）生成节点、边和步骤；模型从不输出坐标、几何、HTML、代码或可执行逻辑。
4. 返回可交互的 React Flow / SVG 动画：播放、暂停、上一步、下一步；配置面板中的证据可跳到原文块和页码。
5. 对不支持的论文明确返回 `unsupported` 并给出最接近的模板提示；对证据不足的配置返回 `empty`。两种情况都不渲染图。

**范围内**

- `POST /projects/{id}/papers/{paper_id}/versions/{version_id}/method-animation`（成员及以上生成）
- `GET` 同一路径（viewer 及以上读取已生成的成功结果）
- 固定模板目录：`transformer_stack`、`cnn_chain`、`training_loop`、`sorting_algorithm`
- 服务端字段证据校验、字段舍弃计数、模板类型/维度/边校验
- 成功结果使用 `paper_summary_cache` 持久化（`key` 前缀区分本功能），不新增表或迁移
- 阅读页「方法动画」区、模板提示、步骤播放、配置与证据、空/加载/失败/不支持状态、减少动态效果
- 浏览器用例的假模型模式

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 通用动画引擎、任意论文自动动画化 | 只支持模板目录；目录外返回 `unsupported`，符合 READ-19「先支持少量标准算法」 |
| 执行模型生成的代码、表达式或脚本 | 安全边界；模板只消费校验后的 JSON 配置 |
| 模型输出节点、边、坐标、布局或 SVG/Canvas 代码 | 几何由模板手写函数产生；模型输出只允许模板字段 |
| 张量维度推导、公式推导 | READ-20；本规格只校验模板内声明的维度约束 |
| 多篇论文对比、任意算法运行结果 | READ-18；排序模板只演示算法阶段，不声称复现论文实验数值 |
| 新增表、迁移或独立缓存表 | 复用 `paper_summary_cache`；不支持/空结果不写缓存，便于再次尝试 |

## 2. 用户场景与行为

### 2.1 权限与范围

- member/admin/owner 可生成；viewer 可读取已生成的成功结果；非成员 404。
- 归档项目只读：`POST` 返回 409 `project_archived`；`GET` 仍可读取已生成结果。
- `version_id` 必须属于该 `paper_id` 与项目，否则 404；不能用另一篇论文的版本冒充。
- 只发送该版本当前解析任务产出的块，不混入其他版本或其他论文。
- 结果与版本绑定；前端切换 PDF 版本后不渲染旧结果，显示「属于另一个 PDF 版本，已隐藏」。

### 2.2 状态

| 状态 | 行为 |
| --- | --- |
| 版本尚未解析 | 前端提示；`POST` 409 `version_not_parsed`，不调用模型、不记账 |
| 已解析但无文本块 | 422 `no_readable_papers`，不调用模型 |
| 文本超过上下文预算 | 422 `context_too_large`，不调用模型 |
| 模型说方法不在模板范围 | 200，`status=unsupported`，`hints` 给最接近的模板；不渲染 |
| 模板可选但必需字段证据不足 | 200，`status=empty`，`missing_fields` 列出缺少的字段；不渲染 |
| 字段类型或模板维度/边校验失败 | 422 `template_config_invalid`，`details.errors` 给出字段与原因；不渲染 |
| 模型调用期间版本被重新解析 | 409 `version_changed`，不缓存、不返回旧解析的结果 |
| 已有成员正在生成 | 409 `summary_in_progress`（复用现有租约错误） |
| 模型失败 | 502/503/504 等既有错误契约；记录失败调用；不写缓存 |
| `GET` 尚无成功结果 | 404 `method_not_generated`；前端显示「尚无成员生成」 |

### 2.3 请求与响应

`POST /api/v1/projects/{id}/papers/{paper_id}/versions/{version_id}/method-animation`

```json
{ "language": "zh", "template": "transformer_stack" }
```

`language` 为 `zh` 或 `en`，默认 `zh`，`extra=forbid`。`template` 可选，只能是目录内四个 ID 之一；它只是给模型的提示，模型仍可返回 `unsupported`。不传表示自动选择。

`GET` 同一路径，查询参数 `language=zh|en`（默认 `zh`）与可选 `template=<id>`。

成功（`status=ok`）响应示例：

```json
{
  "status": "ok",
  "version_id": "…",
  "generated_at": "2026-12-03T12:00:00Z",
  "language": "zh",
  "template": {"id": "transformer_stack", "title": "Transformer 块堆叠", "description": "…"},
  "config": {"blocks": 12, "d_model": 768, "heads": 12, "ffn_ratio": 4.0, "dropout": 0.1},
  "fields": [
    {"key": "blocks", "label": "Transformer 块数", "value": "12", "evidence": [{"block_id": "…", "paper_id": "…", "paper_title": "…", "version_id": "…", "seq": 3, "page_no": 2, "text": "twelve layers", "range": [120, 133], "range_bbox": [0, 0, 0, 0]}]}
  ],
  "diagram": {
    "kind": "flow",
    "nodes": [{"id": "input", "kind": "input", "label": "输入", "detail": "token 序列", "x": 0, "y": 120, "width": 180, "height": 64}],
    "edges": [{"id": "input-embed", "source": "input", "target": "embed", "label": null}],
    "bars": null
  },
  "steps": [{"index": 0, "title": "输入嵌入", "detail": "…", "active_nodes": ["input", "embed"], "active_edges": ["input-embed"], "highlight": []}],
  "reason": null,
  "hints": [],
  "missing_fields": [],
  "dropped_fields": 0,
  "dropped_citations": 0,
  "dropped_quotes": 0,
  "model": "claude-sonnet-5-5",
  "usage": {"input_tokens": 1200, "output_tokens": 180},
  "cached": false
}
```

`unsupported` 响应：`status=unsupported`、`template=null`、`config=null`、`diagram=null`、`steps=[]`，`reason` 为模型说明，`hints` 为服务端过滤后的模板（最多 3 个）。`empty` 响应：`status=empty`、`template` 为选中的模板，`fields` 仅含证据有效的字段，`missing_fields` 非空，`diagram=null`、`steps=[]`。

所有 `200` 响应头：`Cache-Control: private, no-store`、`X-Method-Animation-Version`、`X-Method-Animation-Cache: hit|miss`、`X-Method-Animation-Generated-At`（UTC ISO 8601）。`generated_at` 为 UTC。

### 2.4 模板目录与配置 schema

模型输出结构固定为 `{template, reason, closest_templates, fields[]}`；每个 `field` 为 `{field, value, quote, block_number}`，`value` 一律是字符串，由服务端按模板字段类型解析。

| 模板 | 字段（类型/范围） | 必填 | 校验 |
| --- | --- | --- | --- |
| `transformer_stack` | `blocks` int 1..96；`d_model` int 8..16384；`heads` int 1..128；`ffn_ratio` float 0.5..16；`dropout` float 0..0.9 | 前四项 | `d_model % heads == 0`；`ffn_ratio * d_model >= 1` |
| `cnn_chain` | `input_channels` int 1..64；`conv_blocks` int 1..16；`base_channels` int 1..2048；`kernel_size` int 1..15；`pool_every` int 1..8；`dense_units` int 1..1,000,000 | 全部 | `kernel_size` 为奇数；`pool_every <= conv_blocks`；指数增长后的通道数 ≤ 262,144 |
| `training_loop` | `optimizer` enum `sgd/momentum/adam/adamw/rmsprop`；`learning_rate` float 1e-8..10；`epochs` int 1..1,000,000；`batch_size` int 1..65,536；`steps` enum list（`forward/loss/backward/optimizer_step/evaluate`）；`loss` enum `cross_entropy/mse/mae/custom`；`weight_decay` float 0..1 | 前五项 | `steps` 去重后必须含 `forward`、`backward`、`optimizer_step`，且按此顺序；`evaluate` 若存在必须在最后 |
| `sorting_algorithm` | `algorithm` enum `bubble_sort/insertion_sort/selection_sort/merge_sort/quick_sort`；`size` int 2..64；`order` enum `ascending/descending`；`pivot` enum `first/last/middle/median_of_three` | 前三项 | `pivot` 只允许与 `quick_sort` 同时出现；`quick_sort` 必须给出 `pivot` |

**证据规则**

- 每个字段必须给出 `quote` 与 `block_number`；`quote` 去首尾空白后必须是指定文本块原文的精确子串（区分大小写，不跨块，最长 1000 字符）。
- 引文有效但值类型/范围/跨字段校验失败：422 `template_config_invalid`，不得静默改成默认值。
- 引文为空、块号不存在或不是原文子串：该字段舍弃，计入 `dropped_fields`（块号不存在另计 `dropped_citations`，引文不匹配另计 `dropped_quotes`）。
- 未知字段名、重复字段名：舍弃并计入 `dropped_fields`；未知字段不影响其他字段。
- 必填字段被舍弃后返回 `empty`，不渲染部分配置，避免用默认值伪造方法。
- 服务端最多读取 16 个字段、每字段 1 条证据、最多 32 个步骤；超出的截断，响应有界。

**几何与边**

- 节点 `id`、坐标、宽高、边 `source/target` 全部由模板目录的手写函数产生，模型无法提供。
- 服务端对每个 `flow` 图检查：节点 id 唯一、边 id 唯一、每条边两端都存在、无空 id；失败视为模板缺陷（500），不会把非法图返回给前端。
- 边只来自模板：Transformer/CNN 为线性链加溢出节点；训练循环含一条「下一批」回边；排序模板使用 SVG 条形，不含节点和边。

### 2.5 前端行为

- 阅读页「方法动画」区始终显示标题和说明「AI 提取配置，模板渲染」。
- 模板选择器给出「自动选择」与四个标准模板；选择只作为模型提示，并在读取时用于匹配对应缓存。
- 首次加载读取 `GET`：加载中、未生成、错误、不支持、空、成功六种状态。
- 成员可生成；viewer 只读。归档项目隐藏生成按钮。
- 成功：模板标题 + React Flow 图（或排序 SVG 条）；步骤控件「上一步 / 播放 / 暂停 / 下一步 / 重置」；当前步骤标题与说明通过 `aria-live="polite"` 播报；当前 step 高亮相关节点与边。
- 配置面板逐字段显示标签、值、证据引用；证据链接跳到对应块和页码。
- 不支持的模板显示原因和最多 3 个「可尝试的标准模板」；空配置显示缺少字段列表；均不显示图。
- 系统开启 `prefers-reduced-motion: reduce` 时：不自动播放、边不做动画、CSS 过渡关闭，仍可手动上一步/下一步。
- 文案中文；控件有可读的 `aria-label`；排序 SVG 有 `<title>` 和说明「示意数组，仅用于演示算法步骤」。

## 3. 数据与接口

### 3.1 实体与存储

不新增表/迁移。成功结果复用 `paper_summary_cache`：

- `key = sha256({feature:"method_animation", revision, catalog_revision, project, paper, version, parse_job, language, preferred_template, prompt, schema})`
- `answer` 保存呈现后的 `MethodAnimationOut` JSON；`model`、`input_tokens`、`output_tokens`、`generated_at` 照常记录。
- 带模板提示生成成功时，同一条结果再写到「无提示」键；viewer 默认读取可命中，选择同一模板也命中。带提示的键只用于区分提示，不改变图片内容。
- 只有 `status=ok` 的结果写入缓存；`unsupported`/`empty` 不写，下一次生成会重新询问模型。
- 生成使用 `paper_summary_leases` 的现有短租约（`summary_cache.reserve/release`）避免并发重复调用。
- `model_calls.kind` 复用 `"summary"`（CHECK 列表没有新值，本切片不迁移），与既有整篇分析共用额度与审计。

### 3.2 模型调用

- 复用 `researchos.model`：`require_configured → charge(kind="summary") → call(system, prompt, schema) → finish`。
- 模型只收到该版本被选中的块；`collect_sources` 负责上下文预算。
- 系统提示要求：只能选目录模板或 `unsupported`；只能填模板字段；每字段逐字引用；不得输出代码、坐标、HTML、SVG、节点或边；原文没说的字段留空，不得猜默认值。
- 模型返回 JSON 再经本地 Pydantic 严格模型校验；结构不合法返回 502 `model_bad_output`。

### 3.3 错误码

| 错误码 | HTTP | 含义 |
| --- | --- | --- |
| `version_not_parsed` | 409 | 指定的 PDF 版本尚未解析 |
| `no_readable_papers` | 422 | 解析结果没有文本块 |
| `context_too_large` | 422 | 超过模型上下文预算 |
| `template_config_invalid` | 422 | 字段类型/范围/维度/边结构未通过模板校验 |
| `version_changed` | 409 | 模型调用期间该版本被重新解析 |
| `summary_in_progress` | 409 | 另一个成员正在生成同一结果 |
| `project_archived` | 409 | 归档项目不能生成 |
| `method_not_generated` | 404 | `GET` 尚无该版本/语言的成功结果 |
| `model_not_configured` | 503 | 服务端没有模型密钥 |
| 既有模型错误 | 502/503/504 | 沿用 `researchos.model` 契约 |

## 4. 验收标准

### 后端（真实 PostgreSQL + 真实解析 PDF + 本地假模型）

- **R1 权限**：viewer `POST` 403、`GET` 可读；member 可生成；非成员 404；别的项目/版本 404；归档项目 `POST` 409、`GET` 可读。
- **R2 版本绑定**：只发送指定版本的块；返回的每条证据 `version_id` 等于该版本；调用期间重新解析返回 409 `version_changed`，且不缓存。
- **R3 证据与舍弃计数**：非逐字引文、无效块号、重复/未知字段被舍弃并计数；必填字段缺失返回 `empty`，不返回图；`empty` 不写缓存。
- **R4 模板校验**：`d_model % heads != 0`、偶数卷积核、超范围学习率、错误训练步骤顺序、`pivot` 搭配非快排、通道数过大等返回 422 `template_config_invalid`；服务端边校验函数拒绝重复节点、缺失端点、重复边 id。
- **R5 不支持与空**：模型返回未知模板或 `unsupported` 时 200 `unsupported` 且提示最多 3 个已知模板；模型返回空字段时 200 `empty` 并列出缺失字段。
- **R6 模型失败**：拒绝/500/非 JSON 返回 502，记录失败调用，释放租约，不写缓存；没有模型密钥 503 且不记录。
- **R7 UTC 与私有头**：`generated_at` 带时区且为 UTC；`Cache-Control: private, no-store`；版本/缓存/生成时间响应头齐全；第二次 `POST` 命中缓存且不再调用模型。
- **R8 有界与只读**：上下文超限 422 且不调用模型；字段、证据、步骤、引文长度有上限；viewer `GET` 返回同版本同语言缓存且不调用模型；不同语言/版本/解析任务不串缓存。R7 另验：模板选择写入系统提示，带提示的结果可由默认 `GET` 读取，非法模板 ID 422。
- **R9 提示与结构化输出**：系统提示包含「不得输出代码/坐标/节点/边」「逐字引用」；请求带目录模板和外层 `<documents>`；模型输出结构严格校验。

### 浏览器（真实 UI + Chromium，假模型模式）

- **E1 成功与交互**：生成后显示「AI 提取配置，模板渲染」、模板名、React Flow 图、配置字段与证据链接；点击「下一步」改变步骤说明并高亮节点；证据链接可定位。
- **E2 不支持**：`unsupported` 时显示原因和模板提示，不出现图或步骤控件。
- **E3 空配置**：`empty` 时显示缺少字段，不出现图。
- **E4 失败与重试**：模型不可用显示错误；切换可用模式后重试成功。
- **E5 viewer 只读**：成员生成后，viewer 打开阅读页能读取结果和控制播放，但没有生成按钮。
- **E6 归档只读**：归档后重新打开，已生成结果仍可读，生成按钮消失。

## 5. 技术决策与风险

| 决策/风险 | 说明与缓解 |
| --- | --- |
| 只支持四个模板 | 这是 READ-19 的试验边界；目录外必须 `unsupported`。新增模板需同时改目录、校验、前端渲染与验收 |
| 模型返回字符串值 | 避免动态 JSON schema 的联合类型；服务端按模板字段类型严格解析，非法值 422，不玩类型猜测 |
| 证据不足即 `empty` | 不把默认值或部分配置画成完整结构；字段舍弃计数让用户知道模型被丢弃了多少 |
| 排序只演示阶段 | 不执行模型算法、不声称论文的真实数组；SVG 条是手写模板示意，文案明确标注 |
| 缓存成功结果 | 复用现有表/租约，不迁移；`unsupported`/`empty` 不缓存，避免临时失败永久粘住 |
| 步骤高亮由模板决定 | 模型不能指定哪个节点在第几步亮起；步骤数量有上限，避免长动画 |
| 几何由手写模板产生 | 满足「模型只填写配置」；服务端仍校验节点/边完整性，防止模板改动引入坏图 |
| 现有 `model_calls.kind` 无专用值 | 复用 `summary`，与其他整篇分析共享额度；审计仍能按 `feature` 缓存键区分 |
| 浏览器验收依赖假模型模式 | `scripts/e2e.py` 增加 `method_animation*` 模式；真实模型质量不在本轮验收范围 |

## 6. 实施计划与完成定义

1. 模板目录与纯函数：字段定义、类型解析、维度/边校验、节点/边/步骤生成（`researchos/method_templates.py`）。
2. API：模型提示与 schema、证据校验与舍弃计数、缓存读取/写入、权限与版本检查（`researchos/api/method_animation.py`）。
3. 注册路由；前端类型、中文错误文案、阅读页面板与渲染器；e2e 假模型模式与浏览器用例。
4. 静态检查：`compileall`、`pyflakes`、`check_requirements.py`、`tsc`、`git diff --check`。
5. 完成定义：上述检查通过；规格、README、需求映射状态更新；工作树干净并提交。

## 7. 验收证据

- 本地静态检查（提交前执行）：
  - `python -m compileall backend/researchos backend/tests`
  - `python -m pyflakes backend/researchos backend/tests`
  - `python scripts/check_requirements.py`
  - `npm --prefix web run typecheck`（或 `tsc --noEmit`）
  - `git diff --check`
- 远端待补：`backend/.venv/bin/python -m pytest backend/tests/test_read_method_animation.py`（真实 PostgreSQL + 假模型）与 `scripts/e2e.py e2e/read-method-animation.spec.ts`（Chromium）。
