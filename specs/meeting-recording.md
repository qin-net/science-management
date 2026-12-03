# 同意后录音、发言人区分、实时纪要与虚拟导师追问（MEET-07/08/09/12）

## 1. 问题与目标

组会需要留下可回查的录音、转写和纪要，但真实录音涉及参与者同意、隐私和外部服务边界。本规格交付四个功能的可运行最小切片：

- **MEET-07 同意后录音与实时识别**：保存“谁、何时、对哪场组会”的同意证据；同意可撤销，撤销后禁止新建录音会话。录音会话可开始/停止，音频分片按序号与幂等键上传，支持断线重连后续传。ASR 适配器在本版本明确为“不可用”，服务器不调用 FunASR、不把音频发送到外部；音频只在限额内以字节形式存本项目数据库。
- **MEET-08 发言人区分**：转写片段先使用匿名说话人编号（`speaker_1`…），项目成员可手动把编号对应到姓名，映射可撤销，恢复匿名。系统不做生物特征识别，也不会自动推断姓名。
- **MEET-09 实时纪要/关键问题/重点标记**：临时纪要与最终纪要显式分开；临时稿可增量保存，最终修订不可变，编辑最终稿会新建临时修订。关键问题与重点标记带时间点，必须能定位回某条转写片段。
- **MEET-12 虚拟导师语音追问**：保存问答轮次；问题可来自文字或浏览器语音识别（回退）。回答只用本场组会转写作为证据，引用必须能逐字回查；服务器 TTS 明确不可用，浏览器语音合成只作为清楚标注的回退。界面固定显示“虚拟导师，非真实导师”。

### 非目标

- 不接入真实 FunASR、CosyVoice、WhisperX 或任何外部 ASR/TTS 服务；不发送音频或转写到网络。
- 不做声纹识别、真实身份自动匹配、情绪或健康推断。
- 不自动从转写创建任务/决策（MEET-10 另立规格），不生成 PPT（MEET-11）。
- 不保证实时转写延迟指标；本版本服务器 ASR 不可用是显式状态，不使用离线结果冒充实时能力。

## 2. 用户场景与权限

1. 项目成员打开组会条目，点击“同意录音”，填写可选说明；服务端记录同意人、时间、组会。
2. 成员“开始录音”；浏览器若支持 MediaRecorder 则每约 5 秒上传一个音频分片，否则提示可改用音频文件上传。每个分片带递增序号和幂等键。
3. 网络中断后，客户端读取会话状态得到 `next_sequence`，从该序号继续上传；重复发送同一幂等键不会重复计费/计数。
4. 成员停止录音。服务器 ASR 不可用的原因始终可见；转写片段可由浏览器语音识别（回退）或人工录入追加，来源字段显式记录。
5. 匿名说话人编号出现在每条转写上；成员手动指定姓名后显示姓名并保留编号，撤销后恢复匿名。
6. 成员保存临时纪要、关键问题和重点标记；把临时稿“定为最终版”后生成只读修订。再次编辑最终稿会新建临时修订，不修改旧最终稿。
7. 成员用文字或浏览器语音识别提问；虚拟导师只依据本场转写回答，引用逐字回查，界面和接口都标出“虚拟导师，非真实导师”。
8. 只读成员只能读取同意状态、会话状态、转写、纪要和历史问答；不能同意、录音、上传、改名、编辑或提问。项目归档后以上写操作全部返回只读错误；读取仍可用。跨项目访问一律 404。

## 3. 数据与接口

### 3.1 新增表（迁移 0046）

| 表 | 关键字段 | 约束 |
| --- | --- | --- |
| `meeting_consents` | workspace/project/meeting、`user_id`、`granted_at`、`revoked_at`、`note` | 同一用户同一组会最多一条未撤销同意；外键级联组会 |
| `meeting_recording_sessions` | meeting、`started_by`、`started_at`、`ended_at`、`status`、`last_seq`、`chunk_count`、`total_bytes`、`consent_id` | status ∈ recording/stopped；计数非负且受上限约束 |
| `meeting_recording_chunks` | session、`sequence`、`idempotency_key`、`content_type`、`size_bytes`、`sha256`、`content` | (session, sequence)、(session, idempotency_key) 唯一；字节只存数据库且受单分片/会话上限 |
| `meeting_transcript_segments` | meeting/session、`sequence`、`start_ms`、`end_ms`、`text`、`speaker_id`、`source` | 匿名编号格式固定；source ∈ browser_speech/manual；end ≥ start |
| `meeting_speaker_labels` | meeting、`speaker_id`、`display_name`、`updated_by` | (meeting, speaker_id) 唯一；删除即恢复匿名 |
| `meeting_minutes_revisions` | meeting、`revision_no`、`status`、`minutes`、`key_questions`、`highlights`、`finalized_at` | (meeting, revision_no) 唯一；status ∈ provisional/final |
| `meeting_advisor_turns` | meeting/session、`question`、`answer`、`answerable`、`citations`、`input_kind`、`tts_available`、`tts_fallback`、`dropped_citations` | 问题/回答/轮次有上限；citations 只含已校验片段 |

模型追加在 `models.py` 末尾；迁移 `0046_meeting_recording.py` 的 `down_revision = "0045"`，只新建本功能表，不改动既有表。

### 3.2 接口（前缀 `/api/v1/projects/{project_id}/meetings/{meeting_id}`）

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/recording` | viewer | 当前用户同意状态、ASR/TTS 适配器状态、活动会话与最近会话 |
| POST | `/recording/consent` | member | `{granted, note?}` 记录或撤销同意；撤销同时停止活动会话 |
| POST | `/recording/sessions` | member | 开始录音；无有效同意返回 `consent_required`，已有活动会话返回 `session_already_active` |
| GET | `/recording/sessions/{session_id}` | viewer | 会话状态、`next_sequence`（重连续传） |
| POST | `/recording/sessions/{session_id}/stop` | member | 停止录音，幂等 |
| POST | `/recording/sessions/{session_id}/chunks?sequence=&idempotency_key=` | member | 原始音频字节；同一幂等键 + 相同序号/摘要返回 `duplicate: true` |
| POST | `/recording/sessions/{session_id}/segments` | member | 追加 1–100 条转写片段，来源只允许 `browser_speech`/`manual` |
| GET | `/transcript` | viewer | 有界片段列表、匿名说话人及可选人工姓名 |
| PUT | `/speakers/{speaker_id}` | member | `{display_name}` 手动映射姓名 |
| DELETE | `/speakers/{speaker_id}` | member | 撤销映射，恢复匿名 |
| GET | `/minutes` | viewer | 临时稿、最新最终稿、历史修订 |
| PUT | `/minutes/draft` | member | 增量保存临时稿；可选 `expected_revision` 做并发校验 |
| POST | `/minutes/finalize` | member | 将临时稿变成下一编号的不可变最终修订 |
| PATCH | `/minutes/revisions/{revision_no}` | member | 编辑临时稿；若目标是最终稿则新建临时修订 |
| GET | `/advisor/turns` | viewer | 有界历史轮次 |
| POST | `/advisor/ask` | member | `{question, input_kind}`；模型网关 + 测试假实现，无真实付费模型 |

所有读接口返回 `Cache-Control: private, no-store`。时间戳输出 UTC ISO 8601。上传上限：单分片 2 MiB、单会话 200 片/64 MiB；转写每场 5000 条；纪要多 100 个修订、每类标记最多 50 条；问答每场 200 轮。超限返回 409/413 并带明确错误码。

### 3.3 ASR/TTS 适配器缝

`researchos/meeting_recording.py` 定义只读的适配器状态：`asr_status()` 固定返回 `available=false, provider="unavailable"` 并给出“未配置 FunASR；音频不发送外部”的原因；`tts_status()` 固定返回 `available=false, provider="unavailable", fallback="browser"`。未来真实适配器只替换该模块，不改变 API 契约。服务器没有任何网络调用；音频分片字节只写数据库。

### 3.4 虚拟导师证据

证据为本场组会的全部转写片段（按 `sequence` 排序，受 `model_context_chars` 上限约束）。模型输出 `{answerable, answer, citations:[{segment_id, quote}]}`；`segment_id` 是提示中发给模型的片段序号，`quote` 必须是该片段文本的逐字子串。无法回查的引用被丢弃并计数；回答本身来自模型，未校验引用不会伪造。没有转写时直接 422 `no_transcript`，不调用模型。模型密钥缺失返回 503 `model_not_configured`；上游失败按既有网关错误映射，且不保存轮次。

## 4. 验收标准

- **Given** 成员未同意，**When** 开始录音，**Then** 409 `consent_required`，无会话。
- **Given** 同意记录，**When** 查询，**Then** 返回同意人、组会、UTC 时间；撤销后新建会话 409，活动会话被停止。
- **Given** 会话，**When** 上传 `sequence=1` 后重复同幂等键，**Then** 第二次 `duplicate=true` 且计数不变；跳号、旧序号、不同类型同键均被拒绝；超大/空/不允许类型被拒绝。
- **Given** 断线，**When** 读取会话，**Then** `next_sequence` 等于 `last_seq+1`，继续上传成功。
- **Given** 匿名片段，**When** 手动命名再撤销，**Then** 姓名持久化、再删除恢复匿名；输入非法说话人或携带姓名字段 422；接口从不自动命名。
- **Given** 临时稿，**When** 连续保存，**Then** 同一修订号更新；finalize 后生成下一编号最终稿且旧内容不变；PATCH 最终稿生成新临时稿；finalize 版本不符 409。
- **Given** 片段 `[0, 3000]ms`，**When** 标记 `at_ms=1000`，**Then** 保存并回填 `segment_id`；`at_ms=5000` 无片段覆盖则 422。只给 `segment_id` 时回填 `at_ms=start_ms`。
- **Given** 有转写，**When** 提问且模型返回合法引用，**Then** 保存轮次，返回引用片段、`label="虚拟导师，非真实导师"`、`tts_available=false`、`tts_fallback="browser"`；伪造引用被丢弃计数；无密钥/上游失败不保存。
- **Given** viewer/归档/跨项目，**When** 调用写接口，**Then** 403/409/404；读接口保持可用且带 `private, no-store`。
- **Given** 空转写，**When** 提问，**Then** 422 `no_transcript` 且模型未被调用。
- 浏览器 e2e：同意→开始→上传文件分片→停止；人工追加匿名转写→改名；保存临时纪要→finalize v2；提问得到带引用和“虚拟导师，非真实导师”的回答；空/错误状态、viewer、归档只读。

## 5. 决策与风险

- 本机与服务器均不接入真实 ASR/TTS；用显式 unavailable 状态和浏览器回退，避免“假装已实现”。
- 音频以数据库字节保存是当前最小闭环；真实部署需评估数据库容量、备份与保留策略，并补充删除/导出流程。规格将其列为后续风险。
- 分片严格按序号顺序接收，不做乱序缓存；重连通过 `next_sequence` 续传。这样计数和幂等边界简单可验证。
- 说话人编号由客户端/回退转写提供，服务器只校验格式；不读取音频做声纹，避免生物识别风险。
- 虚拟导师只检索本场转写，不跨项目；引用逐字校验，回答仍标注非真实导师。
- 远端真实 ASR/TTS、许可证与模型权重未验证，状态保持“进行中”，需远端验收。

## 6. 实施计划

1. 迁移 0046 与模型追加。
2. `meeting_recording` 适配器/证据模块、schemas、API 路由注册。
3. 后端 pytest 覆盖同意、分片、权限、说话人、修订、问答失败路径。
4. 前端 `MeetingRecordingPanel`，仅新增组件并在 Meetings 行内挂载。
5. Playwright e2e 与 e2e 假模型模式；静态检查。
6. 更新 `specs/README.md` 与 `specs/REQUIREMENTS.md` 四条状态为“进行中”，注明远端验收待补。
