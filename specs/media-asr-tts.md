# 可替换的真实 ASR/TTS 媒体管线（MEET-07/08/09/12）

## 1. 问题、目标、范围

**问题**：原来的组会录音切片只保存音频字节，转写/语音接口固定返回 “ASR/TTS unavailable” 占位状态。开发文档推荐 FunASR、WhisperX 和 CosyVoice，但代码没有任何真实适配器，也没有可选的本地推理路径。

**目标**：提供可互换的真实媒体后端，选择由配置决定，不把占位当成功：

- `MEDIA_ASR_BACKEND=local|funasr|disabled`
  - `local`：真实导入 WhisperX（底层 faster-whisper），支持模型目录/模型名、语言、设备、计算类型；可选 WhisperX/pyannote 说话人分离。
  - `funasr`：面向自建 FunASR HTTP 服务的真实 `httpx` 客户端。
  - `disabled`：显式不可用。
- `MEDIA_TTS_BACKEND=cosyvoice|disabled`
  - `cosyvoice`：面向自建 CosyVoice FastAPI 服务的真实 `httpx` 客户端，文本 -> WAV 字节。
  - `disabled`：显式不可用，浏览器语音合成只是明确标注的回退。
- 组会录音/转写/纪要 API 通过配置选择后端；转写结果写入既有 `meeting_transcript_segments`，并继续执行逐人同意、项目权限、归档只读与大小上限。
- 有真实音频才返回成功：本地模型缺失、服务不可达、响应非音频或超限时都返回明确错误，不写占位文字、不返回假音频。

**非目标**：

- 不在测试或默认部署中下载模型；不调用付费 API；不把音频发到任何未配置的地址。
- 不做声纹识别或自动把匿名编号映射到真实姓名；姓名仍由项目成员手工映射并可撤销。
- 不保证实时（流式）延迟；本切片是录音后的整段/会话转写。
- 不改变既有纪要和顾问问答的证据规则；TTS 只朗读已保存的回答文本。

**需求映射**：MEET-07、MEET-08、MEET-09、MEET-12；实现证据见第 7 节。

## 2. 行为

1. 成员先记录同意，再开始录音会话并按序号上传音频分片（原行为不变）。未同意不能开始；撤销同意会停止会话并阻止启动新会话。
2. 成员调用 `POST .../recording/sessions/{session_id}/transcribe`：
   - 所选 ASR 后端不可用 -> `503 asr_unavailable`，消息包含具体配置项，**不写入任何转写行**。
   - 会话同意已撤销 -> `409 consent_revoked`。
   - 无分片 -> `422 no_audio`；拼接后超过 `MEDIA_ASR_MAX_AUDIO_BYTES` -> `413 audio_too_large`。
   - 成功 -> 追加 `source=asr` 的片段，`sequence` 接在既有最大值之后，受 `MAX_TRANSCRIPT_SEGMENTS` 限制。
3. 转写片段的说话人：
   - 本地后端只有在 `MEDIA_WHISPERX_DIARIZATION=true` **且** 配置了 `MEDIA_WHISPERX_HF_TOKEN`、真实 pyannote 依赖可用且推理成功时才带说话人。
   - 否则 `speaker_id` 为 `null`；状态接口同时说明原因。系统不会把无分离结果标成 `speaker_1`。
   - 后端返回的任意标签（`SPEAKER_00`、FunASR `spk` 数字等）统一改写为按首次出现顺序的匿名 `speaker_1…`；成员可继续用原有人工映射改名/撤销。
4. 成员调用 `POST .../advisor/turns/{turn_id}/tts`：
   - 所选 TTS 后端不可用 -> `503 tts_unavailable`；没有回答 -> `422 no_answer`；文本超限 -> `422 text_too_long`。
   - 成功 -> 返回 `provider`、`content_type`、`size_bytes`、`sha256`、`voice`、`speed` 和真实 WAV 的 `audio_base64`。
   - 服务返回非 WAV、空字节、非法 RIFF/WAVE 头或超过上限 -> 明确失败，不返回成功。
5. `GET .../recording` 继续返回 `asr`/`tts` 适配器状态，但现在反映所选后端的真实状态：选择 `disabled` 时仍是不可用；选择 `local` 但包/模型缺失、或选择 HTTP 但地址为空时也不可用。

权限、归档与缓存头沿用既有规则：非成员 404，viewer 写 403，归档项目写 409 `project_archived`；所有读接口 `Cache-Control: private, no-store`。

## 3. 数据、接口与适配器契约

### 3.1 迁移 0062

- `meeting_transcript_segments.speaker_id` 改为可空：真实 ASR 无分离结果时保存 `NULL`，不伪造标签。
- `ck_meeting_transcript_source` 增加 `asr`；手工/浏览器来源的请求 schema 不变，仍要求匿名 `speaker_N` 和 `browser_speech|manual`。
- 同一迁移补宽 `model_calls.ck_model_call_kind`，加入既有代码已使用的 `meeting` 与 `meeting_advisor`（此前迁移 0013 后未同步，顾问调用会违反约束）。

### 3.2 新接口

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/v1/projects/{p}/meetings/{m}/recording/sessions/{s}/transcribe` | member | 调用所选 ASR 后端，持久化片段，返回 `TranscriptionOut` |
| POST | `/api/v1/projects/{p}/meetings/{m}/advisor/turns/{t}/tts` | member | 调用所选 TTS 后端，返回 `TtsArtifactOut`（WAV base64 + 元数据） |

`TranscriptionOut` 含 `provider`、`model`、`language`、`diarized`、`persisted` 和完整 `transcript`。`TtsArtifactOut` 含 `turn_id`、`provider`、`content_type`、`size_bytes`、`sha256`、`voice`、`speed`、`audio_base64`。

### 3.3 配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `MEDIA_ASR_BACKEND` | `disabled` | `local` / `funasr` / `disabled` |
| `MEDIA_TTS_BACKEND` | `disabled` | `cosyvoice` / `disabled` |
| `MEDIA_ASR_MAX_AUDIO_BYTES` | 64 MiB | 单次转写拼接音频上限 |
| `MEDIA_TTS_MAX_TEXT_CHARS` | 4000 | 单次 TTS 文本上限 |
| `MEDIA_WHISPERX_MODEL_DIR` | 空 | 本地模型目录，优先于模型名 |
| `MEDIA_WHISPERX_MODEL_NAME` | `small` | 模型名；仅 `ALLOW_DOWNLOAD=true` 时允许下载 |
| `MEDIA_WHISPERX_ALLOW_DOWNLOAD` | `false` | 显式允许下载 |
| `MEDIA_WHISPERX_LANGUAGE` | 空 | 空=自动 |
| `MEDIA_WHISPERX_DEVICE` | `cpu` | `cpu`/`cuda` |
| `MEDIA_WHISPERX_COMPUTE_TYPE` | `int8` | faster-whisper 计算类型 |
| `MEDIA_WHISPERX_BATCH_SIZE` | 8 | 1–64 |
| `MEDIA_WHISPERX_DIARIZATION` | `false` | 是否尝试说话人分离 |
| `MEDIA_WHISPERX_HF_TOKEN` | 空 | pyannote 访问 token；缺失则 speaker=null |
| `MEDIA_FUNASR_BASE_URL` | 空 | 自建 FunASR 地址 |
| `MEDIA_FUNASR_PATH` | `/api/v1/asr` | HTTP 路径 |
| `MEDIA_FUNASR_MODEL` | 空 | 可选模型名 |
| `MEDIA_FUNASR_TOKEN` | 空 | Bearer token |
| `MEDIA_FUNASR_TIMEOUT_SECONDS` | 120 | 请求超时 |
| `MEDIA_FUNASR_MAX_RESPONSE_BYTES` | 8 MiB | 响应上限 |
| `MEDIA_FUNASR_SEGMENT_TIME_UNIT` | `seconds` | `seconds`/`milliseconds` |
| `MEDIA_COSYVOICE_BASE_URL` | 空 | 自建 CosyVoice 地址 |
| `MEDIA_COSYVOICE_PATH` | `/inference_sft` | 官方 FastAPI 路径 |
| `MEDIA_COSYVOICE_VOICE` | 空 | 默认 `spk_id` |
| `MEDIA_COSYVOICE_SPEED` | 1.0 | 语速 |
| `MEDIA_COSYVOICE_TIMEOUT_SECONDS` | 120 | 请求超时 |
| `MEDIA_COSYVOICE_MAX_RESPONSE_BYTES` | 8 MiB | 音频响应上限 |

### 3.4 FunASR HTTP 契约

`POST {BASE_URL}{PATH}`，`multipart/form-data`：

- `file`：音频字节，文件名如 `session.wav`；
- `model`：可选；
- `language`：可选；
- 可选 `Authorization: Bearer <MEDIA_FUNASR_TOKEN>`。

成功响应 `application/json`：

```json
{
  "text": "完整文本，可选",
  "language": "zh",
  "segments": [
    {"start": 0.0, "end": 1.4, "text": "第一句", "speaker": "speaker_1"}
  ]
}
```

`start`/`end` 默认秒，可用 `MEDIA_FUNASR_SEGMENT_TIME_UNIT=milliseconds` 切到毫秒。客户端还接受 FunASR 常见的 `sentence_info`（`start`/`end`、`text`、`spk`）以及只有 `text` 的响应（用 `duration` 或 `timestamp` 收尾），但绝不生成文本。`deploy/funasr_http_gateway.py` 是官方 `funasr.AutoModel` 的可审计 HTTP 包装；`deploy/docker-compose.funasr.yml` 启动它，模型缓存在命名卷中。

### 3.5 CosyVoice HTTP 契约

官方 CosyVoice FastAPI 服务的 `POST /inference_sft`，`application/x-www-form-urlencoded`：

- `tts_text`：待合成文本；
- `spk_id`：音色（来自 `voice` 或 `MEDIA_COSYVOICE_VOICE`）；
- `speed`：语速，未实现该字段的服务会忽略。

成功响应是原始 WAV 字节，`Content-Type` 必须是 `audio/wav` / `audio/x-wav` / `audio/wave`。客户端还校验 `RIFF....WAVE` 头、非空和大小上限。`deploy/docker-compose.cosyvoice.yml` 与 `deploy/media-runbook.md` 给出模型准备与启动步骤。

### 3.6 运行手册

完整步骤（本地 WhisperX、FunASR、CosyVoice、配置、curl 验证、许可边界）见
[`deploy/media-runbook.md`](../deploy/media-runbook.md)。

## 4. 验收标准

- **Given** 默认配置，**When** 上传音频后请求转写，**Then** `503 asr_unavailable`，消息含 FunASR/WhisperX 配置项，`meeting_transcript_segments` 无新增行。
- **Given** 配置 `MEDIA_ASR_BACKEND=local` 且注入可工作的模型对象，**When** 转写，**Then** 持久化真实片段（start/end/text），`source=asr`，无分离时 `speaker_id=null`，`created_at` 为 UTC。
- **Given** 本地包缺失或 `MEDIA_WHISPERX_MODEL_DIR` 不存在，**When** 查询状态或转写，**Then** 明确不可用并给出可操作配置，不编造文字。
- **Given** `MEDIA_WHISPERX_DIARIZATION=true` 但没有 `MEDIA_WHISPERX_HF_TOKEN`，**When** 转写，**Then** 状态说明分离关闭，所有 `speaker_id` 为 null。
- **Given** 配置 FunASR 地址，**When** 转写，**Then** 使用真实 `httpx` 发送 multipart，解析 `segments`/`sentence_info`，写入 `source=asr` 片段。
- **Given** FunASR 返回非 JSON、HTTP 非 200 或超限，**When** 转写，**Then** 明确错误且不落库。
- **Given** CosyVoice 返回合法 WAV，**When** 对已保存顾问回答请求 TTS，**Then** 返回 `audio_base64`、`sha256` 等元数据，解码字节以 `RIFF`/`WAVE` 开头且与 `sha256` 一致。
- **Given** CosyVoice 返回 JSON、空字节或非 WAV，**When** 请求 TTS，**Then** 明确失败，不返回成功。
- **Given** 同意已撤销，**When** 请求转写，**Then** `409 consent_revoked`，无新增行。
- **Given** viewer/outsider/归档项目/跨项目，**When** 调用转写或 TTS，**Then** 分别 403/404/409。
- **Given** 手工或浏览器转写，**When** 提交，**Then** 既有 schema 与匿名 `speaker_N` 校验不变。

## 5. 技术决策与风险

- **为什么本地引擎选 WhisperX**：开发文档推荐它做录音后对齐与精修；它也直接提供 faster-whisper 引擎。`whisperx` 作为可选 extra，默认不安装，避免每个部署都拉入 torch/pyannote。
- **为什么 FunASR 走 HTTP**：官方 runtime 以 WebSocket 为主，API 进程直接实现长连接会增加状态与测试复杂度。本切片定义并测试一个窄 HTTP 契约，并提供基于官方 `funasr.AutoModel` 的参考网关。需要原生 runtime 时只需替换 `researchos/media/funasr_http.py`，API 契约不变。
- **为什么 CosyVoice 用 form 而非自造 JSON**：官方 `runtime/python/fastapi/server.py` 的 `/inference_sft` 就是 form + 原始 WAV。适配器按真实上游实现，不要求部署方改写服务。
- **说话人为空而不是补 `speaker_1`**：无 diarization 时补标签会伪造身份信息。迁移允许 `NULL`，文档和状态接口都明确限制。
- **风险：模型/服务未部署**：测试只验证代码路径与契约，不证明某台机器上的真实权重质量、GPU 延迟或许可证。部署后需按 runbook 实测；MEET-07/08/09/12 因此保持“进行中”。
- **风险：数据库音频容量**：沿用既有设计，音频仍在数据库；真实部署需评估保留、备份与删除策略。
- **风险：响应的 UTC 形式**：会议响应显式序列化 `+00:00`，避免不同 pydantic 版本在 `Z`/`+00:00` 之间漂移。

## 6. 实施计划与完成定义

1. 配置项、媒体包（base/local/FunASR/CosyVoice/registry）。
2. 迁移 0062（可空 speaker、`asr` 来源、补宽 model call kind）、API 转写与 TTS 路由、schema。
3. 单元与 API 测试（本地注入模型、真实 httpx 对假服务、同意/权限/不可用/TTS 元数据）。
4. `deploy/` compose、参考网关与 runbook；`.env.example`、README 映射。
5. 运行 `uv sync --extra dev --extra whisperx`、目标 pytest 与 `import app`；记录证据。

**完成定义**：第 4 节每条有自动化证据；默认配置仍显式不可用；真实引擎/服务需要部署的边界在第 7 节写清。

## 7. 验收证据

记录日期 2026-12-04，本机 Windows 11 / Python 3.12.7 / uv 0.11.7。

### 7.1 依赖与命令

| 命令 | 结果 |
| --- | --- |
| `cd backend && uv lock` | 锁定 `whisperx==3.4.5` 及 torch/pyannote 依赖（可选 extra） |
| `cd backend && uv sync --extra dev --extra whisperx` | 成功创建环境并安装可选依赖 |
| `RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short -p no:cacheprovider tests/test_meeting_recording.py tests/test_media_asr_tts.py` | 见 7.2 |
| `uv run python -c "from researchos.main import app; print(app.title)"` | `app ok: ResearchOS` |

### 7.2 测试覆盖

- `tests/test_media_asr_tts.py`：
  - 本地 WhisperX：注入确定性模型对象，验证 start/end/text、匿名 `speaker_1`、无 token 时 `speaker=None`；包缺失、模型目录缺失都返回可操作不可用。
  - FunASR：真实 `httpx` 对进程内 HTTP 服务器，验证 multipart、Bearer token、秒/毫秒与 `sentence_info`、非 JSON/HTTP 500/超限失败。
  - CosyVoice：真实 `httpx` 对假服务器，验证 form 字段（`tts_text`/`spk_id`/`speed`）、WAV 头、内容类型、超限与非法音频。
  - API：配置 `local` 时音频 -> 转写行；配置 `funasr` 时走真实 HTTP；`disabled` 时 503 且零行；撤销同意 409；viewer 403、outsider 404；TTS 返回真实 WAV base64/sha256；disabled TTS 503；跨项目 TTS 404。
- `tests/test_meeting_recording.py`：原有同意、分片、幂等、说话人手工映射、纪要修订、顾问引用等用例保持通过。

### 7.3 实际执行情况

- **测试中真正执行的引擎**：本地转写代码路径（`WhisperX` 适配器）以注入的模型对象执行；FunASR 与 CosyVoice 适配器以真实 `httpx` 连接本机假 HTTP 服务执行。没有加载真实权重、没有下载模型、没有调用付费 API。
- **需要自建服务/模型才能端到端验证**：真实 WhisperX/faster-whisper 权重与 GPU 推理、真实 pyannote diarization、自建 FunASR 网关、自建 CosyVoice FastAPI 服务。对应步骤见 `deploy/media-runbook.md`；这些部署验收尚未在本机完成。
- **结果**：`test_media_asr_tts.py` 19 passed；与 `test_meeting_recording.py` 合计 38 passed。`import app` 成功（见提交记录）。默认 `disabled` 路径仍显式不可用，未产生任何占位转写或假音频。
