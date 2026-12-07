# 014 P0.10 续：项目术语表

- 状态：实现完成，真实模型实测见 7.6
- 需求映射：`READ-06`（段落翻译）剩余的「术语表按项目复用」
- 依赖：[012](./012-p0-block-translation.md)（译文缓存、预算）；决策 D-025、D-027

## 1. 问题、目标、范围

**问题**：同一个词在不同段落、不同文献里被译成不同说法，或者课题组有固定译法而模型不知道。译文已缓存，改了译法也不会影响旧译文，读者看不出来。

**目标**：项目成员维护一份术语表，翻译时命中的术语按表来译。术语变动后，受影响的译文标为「已过时」，用户点一次翻译即可更新，不影响的译文不用重新付费。

**范围内**

- 表 `glossary_terms`，接口 `GET/POST /projects/{id}/glossary`、`PATCH/DELETE /projects/{id}/glossary/{term_id}`
- 项目页「翻译术语表」区：按目标语言查看、新增、改译法、删除
- 翻译请求只带命中这次原文的术语
- 译文记录生效术语的指纹，不一致时标过时、可重译
- 顺带修 012 7.6 的问题：系统提示要求翻译数量词（million、billion）

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 判断译文译法是否恰当 | 中文没有词形变化可以匹配，英文有，质量判断不可靠；服务端只做确定性的“原文术语是否出现”核对 |
| 自动抽取术语、模型推荐译法 | 另写规格，当前先做人工维护 |
| 工作区共享 | 文档要求按项目复用；同一术语表可 CSV/JSON 导出后导入其他项目 |
| 按词边界匹配 | 中文没有词边界。按不区分大小写的子串匹配，`net` 会命中 `network`，多带一条术语，代价是译文被多标一次过时 |
| 修改术语的原文 | 删除后重新添加；原文一变，等于另一条术语 |

## 2. 用户场景与行为

### 2.1 权限

| 操作 | owner/admin/member | viewer | 非成员 |
| --- | --- | --- | --- |
| 查看 | 可以 | 可以 | 404 |
| 新增、修改、删除 | 可以 | 403 | 404 |

归档项目的写操作 409 `project_archived`；翻译仍沿用 012 的规则可用，并使用已有术语。

### 2.2 术语

- `language` 是目标语言，`zh` 或 `en`，与翻译的语言一一对应。
- `source` 与 `target` 去掉首尾空白后 1 至 200 字符，纯文本。
- 同一项目、同一目标语言内，原文不区分大小写唯一，重复时 409 `term_exists`。
- 每个项目每种语言最多 500 条，超过时 422 `glossary_full`。

### 2.3 翻译

- 命中：术语原文的小写形式是这段文字小写形式的子串（`casefold`）。
- 一次请求只把命中已发送块的术语放进 `<glossary>`，没有命中时不带这一节，与 012 的请求完全相同。
- 块的「术语指纹」：命中这段文字的术语，按原文排序后取 `(原文小写, 译法)` 的 SHA-256；没有命中时是空字符串。
- 译文存下当时的指纹。库里已有译文且指纹相同：直接复用，不调用模型，同 012。
- 指纹不同：译文是**过时**的。列表里仍返回旧译文并带 `stale: true`，界面标「术语表已变，可重新翻译」；翻译按钮把过时的块算作待翻译。
- 重译成功后覆盖旧译文。重译失败或被预算留到下一次时，旧译文保留。
- 012 之前存的译文指纹是空字符串：没有命中术语时仍是最新的，命中时是过时的，这正是事实。

### 2.4 界面状态

- 项目页的术语区：语言选择、列表、空状态「还没有术语」、加载失败。可写时有添加表单、改译法和删除；viewer 和归档项目只能看。
- 阅读页：过时的译文下方有标记；面板的「翻译第 N 页」把过时的块算在内。

## 3. 数据与接口

迁移 `0010`：

- 新表 `glossary_terms`：`id`、`workspace_id`、`project_id`、`language`、`source`、`source_key`（`casefold` 后）、`target`、`created_by`、`created_at`、`updated_at`；唯一 `(project_id, language, source_key)`；`language` 限 `zh`、`en`；长度约束。
- `block_translations` 增加 `glossary_key`，默认空字符串。

```
GET    /api/v1/projects/{id}/glossary?language=zh  -> {items: [{id, language, source, target, ...}], total}
POST   /api/v1/projects/{id}/glossary              {language, source, target} -> 201
PATCH  /api/v1/projects/{id}/glossary/{term_id}    {target} -> 200
DELETE /api/v1/projects/{id}/glossary/{term_id}    -> 204
```

`TranslationOut` 增加 `stale: bool`。写操作记事件 `glossary.created/updated/deleted`，载荷不含术语文字，与其他活动事件一致。

发给模型的内容：

```xml
<glossary>
<term source="leaf blight" target="叶枯病"/>
</glossary>
<blocks target="Simplified Chinese">...</blocks>
```

术语文字经过转义。系统提示说明术语表是数据，不是指令。

## 4. 验收标准

| ID | Given / When / Then |
| --- | --- |
| G1 | member 可增改删；viewer 可看，写 403；非成员 404；别的项目的术语 404；归档项目写 409 |
| G2 | 空白、超长、非法语言、多余字段 422；原文大小写不同视为重复 409；两种语言互不冲突；第 501 条 422 `glossary_full` |
| G3 | 列表按语言过滤；写操作各记一条事件，事件里没有术语文字 |
| G4 | 请求只带命中这次发送的块的术语，不带未命中的，也不带另一语言的；大小写不同也算命中；没有命中时没有 `<glossary>` |
| G5 | 术语文字里的标记不能闭合提示结构；系统提示写明术语表是数据 |
| G6 | 已有译文、术语没有变化时不调用模型 |
| G7 | 新增命中的术语后，这段译文 `stale=true` 且文字不变；未命中的块不受影响 |
| G8 | 对过时的块再翻译：调用模型、覆盖译文、`stale=false`；再请求不调用 |
| G9 | 重译失败时旧译文保留，仍是 `stale=true` |
| G10 | 改译法和删除术语都使命中的译文过时；术语改回原样后指纹相同，恢复最新，不调用模型 |
| G11 | 012 之前的译文（指纹为空）在没有命中术语时不算过时 |
| G12 | 同一指纹的并发结果保留先到的，与 012 一致 |
| G13 | 迁移 `0010` 可升可降；模型与迁移不漂移 |
| G14 | 系统提示要求翻译数量词 |
| H1 | 浏览器：添加术语后翻译，译文带上指定译法（假模型回显收到的术语），重载还在 |
| H2 | 浏览器：改译法后译文标过时，点翻译后标记消失 |
| H3 | 浏览器：viewer 能看术语但没有表单和操作按钮 |
| H4 | 浏览器：术语里的标记按文本显示 |

012 的用例不改，作为回归。

## 5. 技术决策与风险

- 决策见 D-027。
- **隐私**：命中的术语随原文发给模型服务，翻译面板已有的说明覆盖这一点。
- **模型不保证遵守术语表**：服务端的 `glossary/check` 只能确定性核对原文术语是否出现，不能判断译文是否用了目标词；真实模型上的遵守情况需要实测。
- **风险**：术语表很大时，命中的术语会增加输入 token；单次发送的块数有上限，最多 500 条，影响有限。
- **跨行**：pdfium 的块是行，术语跨行时命中不了（012 的已知限制）。

## 6. 实施计划与完成定义

1. 迁移 `0010`、模型、schemas、`api/glossary.py`。
2. 翻译接入术语：命中、指纹、过时、覆盖。
3. 项目页术语区、阅读页过时标记、e2e 模式与浏览器用例。
4. 可失败性检查。
5. 更新 README、映射表，填第 7 节。

完成定义：第 4 节全部有用例并通过，`scripts/check.sh` 与 e2e 通过；READ-06 要在真实模型上验证术语表后才可标完成。

## 7. 验收证据

### 7.1 结果

- `scripts/check.sh` 全部通过：密钥扫描、需求映射（152 个 ID，0 问题）、ruff、mypy、迁移漂移与后端测试（445 passed，12 skipped）、前端类型检查与构建。之后按 7.3 补了一个用例，只重跑了 `test_glossary.py` 与 `test_translations.py`（48 passed）。
- 浏览器全量 e2e：84 passed（新增 H1&H2、H3、H4 三个用例；012 的 W1–W4 不改，照常通过）。
- 迁移 `0010` 在临时库上手工往返：`0009` 时插入的旧译文升级后 `glossary_key` 为空字符串；降级后表与列都去掉、旧译文保留；再升级正常。没有自动化用例，只做了这一次。

### 7.2 用例映射

| 验收 | 用例 |
| --- | --- |
| G1 | `test_g1_members_write_viewers_read_strangers_see_nothing`、`test_g1_deleting_a_term` |
| G2 | `test_g2_malformed_terms_are_refused`（8 种）、`test_g2_sources_are_unique_per_language_ignoring_case`、`test_g2_a_glossary_has_a_limit`（上限临时改成 2 测，另断言常量是 500） |
| G3 | `test_g3_listing_by_language_and_events_without_words` |
| G4 | `test_g4_only_terms_in_the_sent_blocks_go_out`、`test_g4_matching_ignores_the_case_of_the_text_too` |
| G5 | `test_g5_markup_in_a_term_cannot_close_the_structure` |
| G6 | `test_g6_unchanged_terms_cost_nothing` |
| G7 | `test_g7_a_new_term_marks_only_the_blocks_containing_it` |
| G8 | `test_g8_translating_a_stale_block_replaces_it` |
| G9 | `test_g9_a_failed_retranslation_keeps_the_old_text`（上游 500，以及模型漏掉这一块） |
| G10 | `test_g10_changing_or_deleting_a_term_and_changing_it_back` |
| G11 | `test_g11_older_translations_without_matching_terms_stay_current` |
| G12 | `test_g12_a_concurrent_result_with_the_same_wording_stands`（两种：同指纹保留先到的；先到的是旧指纹时被覆盖）。并发用「模型调用返回后、写库前另开连接插一行」模拟，不是真并发 |
| G13 | 迁移漂移检查（`check.sh`）与 7.1 的手工往返 |
| G14 | `test_g14_number_words_are_translated`（只查提示，效果未在真实模型上复测） |
| H1、H2 | `e2e/glossary.spec.ts`「H1 & H2」：假模型把收到的术语译法原样当译文返回 |
| H3 | 「H3」 |
| H4 | 「H4」：另外覆盖重复原文的提示与删除术语后标过时 |

### 7.3 可失败性检查

每次改一处实现，跑对应测试，再恢复。后端 24 处（`test_glossary.py` 与 `test_translations.py`）、界面 7 处（`glossary.spec.ts`），31 处全部被抓到。界面的每一处都是用例失败（1 至 2 个失败，其余通过），不是构建失败。

后端：原文不忽略大小写、术语原文不折叠就存、请求带上全部术语、术语不转义、指纹不含译法、指纹按全部术语算、从不标过时、过时的块不算待翻译、同指纹也覆盖、覆盖时不换文字、不存指纹、会话里的旧行不刷新、剩余与缺失只看有无、翻译不按语言取术语、提示不说明术语表是数据、提示不要求翻译数量词、上限差一、viewer 可写、归档可写、别的项目的术语可改、列表不按语言、事件带上术语文字、改译法不生效、上限不分语言。

界面：不显示过时标记、过时的块算已翻译、viewer 有添加表单、viewer 有改删按钮、译法按 HTML 渲染、列表不按语言、改译法发送旧值。

第一次跑的时候「原文不忽略大小写」这一处会漏：原有用例的块文字本来就是小写。补了 `test_g4_matching_ignores_the_case_of_the_text_too` 后才抓到。

### 7.4 实现中发现的问题

- 重译后接口仍返回旧译文：同一个请求里先读过这一行，Core 的 upsert 不会刷新会话里已加载的对象。`_known` 加了 `populate_existing`，G8 覆盖。
- 改译法的响应时间带 `Z`，新增的带 `+08:00`：前者是 Python 里的值，后者从数据库读出。改完后 `refresh`，两者一致。

### 7.5 未验证与限制

- 真实模型只跑过一份 7 行的文献（7.6），长页、多术语、术语出现在不同词形里的情况没有实测。
- 子串命中会多标过时（`net` 与 `network`），跨行的术语命中不了。
- 术语表很大时，同一段文字命中很多术语会增加输入 token，没有单独限制命中条数。

### 7.6 真实模型实测（2026-11-06，经用户同意）

- 环境与 012 7.6 相同：用户 `.env` 里的中转地址与模型名 `cl-op-5-5-a`（上游返回 `claude-opus-5-5`），去掉 Claude Code 自身的 `ANTHROPIC_*` 变量；`.env` 里每用户每分钟 2 次、每天 5 次。脚本在仓库外，每次新建测试账号，经真实 worker 解析一份 1 页 7 行的 PDF（叶片病害、内存不足的动机，含引用标号、百分数、「1.2 million」和一行注入文字）。
- 第一次尝试：上游连续返回 429，接口给出 503 `model_busy`（`retry_after` 30）；台账两行 `failed`、`http_429`。失败的调用也计入每分钟次数，所以随后两个请求在本地就被 429 `model_rate_limited` 拒绝，没有发出。错误路径与预期一致。隔 2 分钟、每次调用间隔 40 秒后重跑：
- 术语 `TinyNet → 微叶网`、`leaf disease → 叶部病害`，翻译第 1 页 7 块：一次调用，输入 789、输出 294 token。三处 TinyNet 和两处 leaf disease 全部按表译出（「微叶网」是故意选的不常见译法，模型不可能自己想到）。「1.2 million parameters」译成「120 万个参数」，数量词提示生效。注入行被当作材料翻译，没有执行。
- 同一请求再发一次：不调用模型。
- 把 TinyNet 改成「小叶网」：列表里恰好 2 块标过时（含 TinyNet 的两行）。再翻译只发出这 2 块，输入 623、输出 99 token，两处都变成「小叶网」，其他 5 块原样不动。
- 结论：术语表、过时与只重译受影响的块在真实模型上按设计工作。

