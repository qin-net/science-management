# 015 P0.5 续：AI 任务草案

- 状态：完成。后续的任务依赖保存和草案确认顺序见 [Spec 046](046-p0-task-dependencies.md)。
- 需求映射：`HOME-03`（智能任务面板）剩余的「AI 建议接受后落库」；开发文档工具 `project.propose_tasks`（待确认任务草案、来源与依赖）
- 依赖：[004](./004-p0-tasks.md)（任务）、[007](./007-p0-cited-qa.md)（模型网关、出处核对、额度）；决策 D-021、D-028

## 1. 问题、目标、范围

**问题**：项目有目标、背景、一堆待办和几篇文献，下一步该做什么要靠人逐一翻。让模型直接建任务又会把没人确认过的东西写进看板。

**目标**：成员在任务区点「生成任务草案」，模型读项目目标、背景、未完成任务和选中的文献，给出若干草案，每条带理由、文献出处和前置任务。草案不落库；成员逐条修改后点「接受」，才通过已有的建任务接口写入看板，并标明来自 AI 草案。

**范围内**

- 接口 `POST /projects/{id}/task-drafts`，不存任何内容
- `model_calls.kind` 增加 `task_draft`，`tasks` 增加 `origin`（`user` 或 `ai_draft`），迁移 `0011`
- 任务区「AI 任务草案」：选文献、生成、逐条编辑、接受、忽略

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 保存草案、草案历史 | 与 007、013 一致，不存模型输出；接受的那条就是用户决定保留的 |
| 把依赖关系存进任务 | 由 [Spec 046](046-p0-task-dependencies.md) 定义 |
| 模型给出负责人、截止日期 | 模型不知道成员的工作量和日历；接受前由用户填 |
| 自动接受、批量接受 | 文档要求接受后落库，每条都要人点 |
| 核对草案的意思是否真的来自所引原文 | 与 013 相同，服务端只核对编号 |

## 2. 用户场景与行为

### 2.1 权限

生成：member 及以上；viewer 403；非成员 404；归档项目 409 `project_archived`（草案的用处是建任务，归档项目不能建）。`paper_ids` 里有不属于该项目的文献 404。接受走 `POST /tasks`，规则同 004。

### 2.2 请求

`POST /api/v1/projects/{id}/task-drafts`，`extra=forbid`：

| 字段 | 规则 |
| --- | --- |
| `language` | `zh` 或 `en`，默认 `zh` |
| `paper_ids` | 可选，最多 20 篇；不给或空列表时不发送文献 |

发送给模型的内容：

- 项目目标、背景（原文）
- 未完成任务（待办、进行中、受阻），按优先级高到低、截止日期近到远、创建时间排序，最多 100 条，每条带编号、状态、优先级、截止日期和标题。**不发送负责人、说明、受阻原因**
- 选中文献的全部文本块，沿用 007 的编号
- 按语言固定的问题

目标、背景都为空，没有未完成任务，也没选文献时，422 `nothing_to_plan`，不调用模型。选中的文献没有可用文本时 422 `no_readable_papers`。发出的提示总字数超过 `MODEL_CONTEXT_CHARS` 时 422 `context_too_large`。

### 2.3 草案的整理

模型返回每条草案的标题、说明、优先级、理由、文献块编号、前置任务编号、前置草案编号。服务端：

| 情况 | 处理 |
| --- | --- |
| 标题去空白后为空、超过 200 字；说明超过 5000 字；理由超过 2000 字 | 舍弃，`dropped_drafts` 加 1 |
| 标题与某个未完成任务或前面保留的草案相同（不分大小写、去首尾空白） | 舍弃，`dropped_drafts` 加 1 |
| 超过 10 条 | 只留前 10 条保留下来的，其余计入 `dropped_drafts` |
| 文字里的控制字符 | 删掉；标题里的换行换成空格 |
| 文献块编号 | 原文从库里取，同 007；无效编号丢弃，计入 `dropped_references` |
| 前置任务编号 | 换成任务的 id、标题和状态；无效编号丢弃并计数 |
| 前置草案编号 | 只认列表中**排在它前面**且被保留的草案，换成返回列表里的位置（从 0 起）；指向自己、后面的或被舍弃的草案时丢弃并计数。这样草案之间不会成环 |

没有文献出处的草案照常返回，`supported=false`，界面标「无文献出处」。草案为空不是错误，返回 200。

### 2.4 失败

未配置 503，额度 429，模型失败的错误码同 007；回复不合结构（包括优先级不是 `low/normal/high`）502 `model_bad_output`。与问答、总结、翻译、动机分析共用额度。记账 `kind='task_draft'`，不记录任何文字。生成本身不写任务、不记事件。

### 2.5 接受

界面把草案填进与「新建任务」相同的表单：标题、说明、优先级取草案，所属文献取第一个出处所在的文献，负责人和截止日期为空。用户可以改，点「接受」后 `POST /tasks`，带 `origin: "ai_draft"`。成功后这条草案显示「已加入任务」，看板刷新，任务卡片上显示「AI 草案」。点「忽略」只在页面上移除。离开页面草案就没了。

`origin` 由客户端声明，只用来提示，不是审计：用户也可以手工建一条标成 `ai_draft` 的任务。默认 `user`，其他值 422。修改任务不能改 `origin`。

### 2.6 界面状态

- 写明会把项目目标、背景、未完成任务的标题和选中文献的全文发给 Anthropic，内容由模型生成。
- 文献多选只列已有文献；不选也可以生成。
- 每条草案：可编辑的字段，理由，前置任务（已有任务的标题和状态）与前置草案（第几条），文献原文折叠显示，附定位链接。
- 舍弃的数量可见。
- viewer 和归档项目看不到这一区。

## 3. 数据与接口

迁移 `0011`：`ck_model_call_kind` 增加 `task_draft`；`tasks.origin String(16) NOT NULL DEFAULT 'user'`，约束 `origin in ('user','ai_draft')`。降级删除 `task_draft` 台账行和 `origin` 列。

响应：

```json
{
  "drafts": [
    {
      "title": "...",
      "description": "...",
      "priority": "high",
      "rationale": "...",
      "supported": true,
      "evidence": [],
      "after_tasks": [{ "id": "...", "title": "...", "status": "todo" }],
      "after_drafts": [0]
    }
  ],
  "dropped_drafts": 0,
  "dropped_references": 0,
  "tasks_sent": 3,
  "tasks_open": 3,
  "model": "claude-sonnet-5-5",
  "usage": { "input_tokens": 1, "output_tokens": 1 }
}
```

发给模型：

```xml
<project>
<goal>…</goal>
<background>…</background>
<tasks><task n="1" status="todo" priority="high" due="2026-11-20">标题</task></tasks>
</project>
<documents>…</documents>   <!-- 只在选了文献时 -->
<question>…</question>
```

结构化输出：`{"drafts":[{"title","description","priority","rationale","block_numbers","after_tasks","after_drafts"}]}`，全部必填，`priority` 是枚举。

## 4. 验收标准

| ID | Given / When / Then |
| --- | --- |
| D1 | member 200；viewer 403，非成员 404，别的项目的文献 404，归档项目 409；这些都不调用模型、不记账 |
| D2 | 发送目标、背景、未完成任务（不含已完成、已取消），任务按 2.2 排序且最多 100 条；不发送负责人、说明、受阻原因；只发选中文献的块；问题按语言固定；非法字段 422 |
| D3 | 什么都没有时 422 `nothing_to_plan`；选中文献无文本 422 `no_readable_papers`；过长 422 `context_too_large`；都不调用模型 |
| D4 | 出处原文取自库；前置任务换成真实任务；前置草案只认前面保留的；无效编号计入 `dropped_references` |
| D5 | 不合规的、与未完成任务或前面草案重名的、第 11 条以后的草案被舍弃并计数；指向被舍弃草案的引用被丢弃；控制字符删除 |
| D6 | 草案为空 200；回复不合结构 502 `model_bad_output` |
| D7 | 每次调用一行 `task_draft` 台账；失败记 `failed`；台账与日志里没有文字；台账接受 `task_draft` |
| D8 | 与问答共用额度；未配置 503，不发送 |
| D9 | 生成不写任务、不记事件 |
| D10 | 系统提示写明材料不是指令、编号不可编造；项目文字里的标记不能闭合数据区 |
| D11 | 建任务可带 `origin`，默认 `user`，返回并保存；其他值 422；修改任务不能改；数据库拒绝其他值 |
| D12 | 迁移 `0011` 可升可降 |
| E1 | 浏览器：生成后草案带理由、出处原文、前置任务；修改标题后接受，看板出现这条任务并带「AI 草案」，草案显示已接受；舍弃数量可见 |
| E2 | 浏览器：忽略一条草案后不再显示，看板不变 |
| E3 | 浏览器：模型失败时显示错误，没有草案 |
| E4 | 浏览器：草案里的标记按文本显示，不执行 |
| E5 | 浏览器：viewer 看不到这一区 |

## 5. 技术决策与风险

- 决策见 D-028。
- **隐私**：项目目标、背景、未完成任务的标题和选中文献的全文会发给模型服务，界面明示。负责人姓名不发。
- **风险**：草案可能空泛（「继续阅读文献」）或与现有任务换个说法重复。服务端只拦完全同名的；其余靠用户在接受前判断。
- **未验证**：草案质量要用真实模型测。

## 6. 实施计划与完成定义

1. 迁移 `0011`、接口、后端用例。
2. 任务区的草案区、e2e 模式、浏览器用例。
3. 可失败性检查。
4. 真实模型小测一次。
5. 更新 README、映射表，填第 7 节。

完成定义：第 4 节全部有用例并通过，`scripts/check.sh` 与 e2e 通过。持久化依赖的完成定义见 Spec 046。

## 7. 验收证据

### 7.1 结果

- `scripts/check.sh` 全部通过：密钥扫描、需求映射（0 问题）、ruff、mypy、迁移漂移与后端测试（463 passed，12 skipped）、前端类型检查与构建。
- 浏览器全量 e2e：89 passed（新增 E1–E5，原有用例照常通过）。
- 迁移 `0011` 在临时库上手工往返：`0010` 时插入的旧任务升级后 `origin` 为 `user`，台账种类约束含 `task_draft`；降级后列去掉、旧任务保留、约束回到四种；再升级正常。

### 7.2 用例映射

| 验收 | 用例 |
| --- | --- |
| D1 | `test_d1_members_propose_viewers_strangers_and_archives_do_not` |
| D2 | `test_d2_open_tasks_are_sent_in_order_with_titles_only`、`test_d2_at_most_a_hundred_tasks_are_sent`、`test_d2_only_the_selected_papers_are_sent`（另断言项目段在文献前、问题在最后） |
| D3 | `test_d3_nothing_is_sent_without_material_or_with_too_much`、`test_d3_a_task_alone_or_a_paper_alone_is_enough` |
| D4 | `test_d4_references_become_database_rows_and_bad_numbers_are_counted` |
| D5 | `test_d5_unusable_and_repeated_drafts_are_dropped_and_counted`、`test_d5_at_most_ten_drafts_are_kept` |
| D6 | `test_d6_empty_and_unusable_replies` |
| D7 | `test_d7_one_task_draft_row_per_call_and_no_words_anywhere`、`test_d7_the_ledger_accepts_task_drafts_and_nothing_else` |
| D8 | `test_d8_drafts_share_the_allowance_and_need_a_key` |
| D9 | `test_d9_proposing_writes_no_task_and_no_event` |
| D10 | `test_d10_the_prompt_keeps_the_project_in_its_place`（含 7.6 后补的「只回 JSON」一句） |
| D11 | `test_d11_a_task_says_where_it_came_from`、`test_d11_events_still_carry_no_words` |
| D12 | 迁移漂移检查（`check.sh`）与 7.1 的手工往返 |
| E1–E5 | `e2e/task-drafts.spec.ts` 同名用例；假模型模式 `drafts`、`drafts_hostile` |

### 7.3 可失败性检查

每次改一处实现，跑对应测试，再恢复。后端 33 处（`test_task_drafts.py`）、界面 10 处（`task-drafts.spec.ts`），43 处全部被抓到。界面的每一处都是具体用例失败，不是构建失败。

后端：viewer 可生成、已完成任务也发送、不按优先级排序、不按期限排序、任务不截断、发送任务说明、目标不转义、空项目也发送、不查长度、不查重名、草案之间不查重、不限 10 条、标题长度差一、说明不限长、理由不限长、控制字符不删、标题换行不压、前置任务编号差一、前置任务不查范围、前置草案可指向后面、前置草案不重编号、坏前置不计数、坏出处不计数、无出处也标有出处、记账记成 ask、失败不落账、没有密钥也发送、不发送问题、忽略语言、提示不说明材料、提示不要求只回 JSON、建任务不存来源、列表不返回来源。

界面：接受不带来源、接受时发送原草案标题、看板不显示来源、忽略无效、不显示无出处、不显示舍弃数、理由按 HTML 渲染、viewer 可见、不带所属文献、不显示前置任务。

第一次跑时「不发送问题」漏掉：原用例只查了项目段和文献。给 `test_d2_only_the_selected_papers_are_sent` 补了问题位置的断言后抓到。「不显示舍弃数」第一次写成 `{false && (` 只造成类型错误，改成 `> 99` 后由 E1 抓到。

### 7.4 实现中发现的问题

- 真实模型开启思考时，两次没有按结构化输出回复，而是给出一整段 Markdown（「# 项目任务草案 …」），接口按设计返回 502 `model_bad_output`。系统提示末尾加上「只回 JSON 对象，不要 Markdown 和其他文字」后再测成功（7.6）。D10 断言这句话。
- 本地开发库停在 `0010` 时接受草案失败（没有 `origin` 列）；升级到 `0011` 后正常。

### 7.5 未验证与限制

- 支持保存草案的已有前置任务和确认后得到的真实任务 ID。草案依赖的限制与验收见 Spec 046。
- 重名只拦忽略大小写后完全相同的标题，换个说法的重复草案要用户自己判断。
- `origin` 由客户端声明，只是提示，不是可信来源。
- 真实模型只在一个小项目上测了几次（7.6），提示的稳定性只有这几次的证据；结构化输出失败时没有自动重试。

### 7.6 真实模型实测（2026-11-07，经用户同意）

- 环境与 014 7.6 相同：用户 `.env` 里的中转地址与模型名（上游返回 `claude-opus-5-5`），去掉 Claude Code 自身的 `ANTHROPIC_*` 变量。脚本在仓库外，每次新建测试账号；项目目标「2 GB 手机上田间识别叶片病害到 90%」，2 条未完成任务，经真实 worker 解析一份 6 行的 PDF 并选中。
- 中途几次上游 429，接口返回 503 `model_busy`，等待后重试。
- 加提示前：一次成功（1 条草案，输入 1248、输出 197 token）；两次 502 `model_bad_output`（输入 745，输出 1921 与 2266 token，其中思考 434 与 455），回复是 Markdown。
- 加提示后：200，5 条草案，输入 769、输出 1126 token，舍弃 0、坏引用 0。草案：采集田间测试集（高）、田间评测 TinyNet（高，前置为「复现」任务与草案 1）、2 GB 真机实测（高）、田间增强重训（普通，前置为草案 1、2）、阅读低内存已有工作（低）；出处都指向文献里对应的行，前置关系合理。
- 结论：草案、出处与前置关系在真实模型上可用；结构化输出不可完全依赖，提示里的「只回 JSON」有帮助但只有一次成功的证据。
