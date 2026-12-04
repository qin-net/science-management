# 组会 ASR/TTS 自建服务运行手册

本手册对应 [specs/media-asr-tts.md](../specs/media-asr-tts.md)。默认 `MEDIA_ASR_BACKEND` 与
`MEDIA_TTS_BACKEND` 都是 `disabled`：没有选择后端时，录音分片只以字节保存在 ResearchOS
数据库，服务器不会向任何地址发送音频或文本，接口返回明确的 `asr_unavailable` /
`tts_unavailable`，不生成占位文字或假音频。

## 1. 配置矩阵

| 变量 | 取值 | 作用 |
| --- | --- | --- |
| `MEDIA_ASR_BACKEND` | `disabled` / `local` / `funasr` | 选择转写后端 |
| `MEDIA_TTS_BACKEND` | `disabled` / `cosyvoice` | 选择语音合成后端 |
| `MEDIA_ASR_MAX_AUDIO_BYTES` | 默认 64 MiB | 单次转写拼接后的音频上限 |
| `MEDIA_TTS_MAX_TEXT_CHARS` | 默认 4000 | 单次 TTS 文本上限 |
| `MEDIA_WHISPERX_MODEL_DIR` | 绝对路径 | 本地模型目录，优先于模型名 |
| `MEDIA_WHISPERX_MODEL_NAME` | 默认 `small` | 仅允许下载时生效 |
| `MEDIA_WHISPERX_ALLOW_DOWNLOAD` | 默认 `false` | 允许 `whisperx.load_model` 下载权重 |
| `MEDIA_WHISPERX_LANGUAGE` | 空或 `zh` / `en` | 空表示引擎自动判断 |
| `MEDIA_WHISPERX_DEVICE` | `cpu` / `cuda` | 推理设备 |
| `MEDIA_WHISPERX_COMPUTE_TYPE` | `int8` / `float16` 等 | faster-whisper 计算类型 |
| `MEDIA_WHISPERX_DIARIZATION` | 默认 `false` | 开启 WhisperX/pyannote 说话人分离 |
| `MEDIA_WHISPERX_HF_TOKEN` | Hugging Face token | 说话人分离所需；未设置时 speaker 为 null |
| `MEDIA_FUNASR_BASE_URL` | 如 `http://127.0.0.1:8001` | FunASR HTTP 服务地址 |
| `MEDIA_FUNASR_PATH` | 默认 `/api/v1/asr` | 服务路径 |
| `MEDIA_FUNASR_MODEL` | 可选 | 传给服务的模型名 |
| `MEDIA_FUNASR_TOKEN` | 可选 | `Authorization: Bearer` |
| `MEDIA_FUNASR_SEGMENT_TIME_UNIT` | `seconds` / `milliseconds` | 响应时间单位 |
| `MEDIA_COSYVOICE_BASE_URL` | 如 `http://127.0.0.1:50000` | CosyVoice HTTP 服务地址 |
| `MEDIA_COSYVOICE_PATH` | 默认 `/inference_sft` | 官方 FastAPI 路径 |
| `MEDIA_COSYVOICE_VOICE` | 如 `中文女` | 默认音色（`spk_id`） |
| `MEDIA_COSYVOICE_SPEED` | 默认 `1.0` | 语速 |
| `MEDIA_COSYVOICE_MAX_RESPONSE_BYTES` | 默认 8 MiB | 音频响应上限 |

## 2. 本地 WhisperX

```bash
cd backend
uv sync --locked --extra dev --extra whisperx
```

只安装包还不足够。必须提供真实模型：

1. 下载一个 WhisperX / faster-whisper 模型到本地目录（例如 `models/faster-whisper-small`）。
2. 设置 `MEDIA_ASR_BACKEND=local`、`MEDIA_WHISPERX_MODEL_DIR=/abs/path/models/faster-whisper-small`。
3. 可选：`MEDIA_WHISPERX_DEVICE=cuda`、`MEDIA_WHISPERX_COMPUTE_TYPE=float16`。
4. 可选说话人分离：接受 pyannote 模型的访问条款，设置 `MEDIA_WHISPERX_HF_TOKEN`，再设置
   `MEDIA_WHISPERX_DIARIZATION=true`。若 token 缺失或 pipeline 失败，转写仍然成功，但每段
   `speaker_id` 为 null；系统不会伪造说话人。

没有模型目录且没有显式允许下载时，状态接口返回不可用，并给出
`MEDIA_WHISPERX_MODEL_DIR` / `MEDIA_WHISPERX_ALLOW_DOWNLOAD` 的具体修复方式。测试不会下载
模型、不会访问网络。

## 3. FunASR 自建 HTTP 服务

```bash
docker compose -f deploy/docker-compose.funasr.yml up -d --build
curl -s http://127.0.0.1:8001/health
```

`deploy/funasr_http_gateway.py` 用官方 `funasr.AutoModel`（默认 `paraformer-zh` + `fsmn-vad`
+ `ct-punc`）包装出下述最小契约。首次启动会下载模型到 `funasr-models` 卷，需要网络；之后的
转写完全在本机。若设置了 `FUNASR_GATEWAY_TOKEN`，请求必须带
`Authorization: Bearer <token>`。

请求（multipart/form-data）：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `file` | 是 | 音频文件；FFmpeg 能读的容器均可 |
| `model` | 否 | 覆盖默认模型名 |
| `language` | 否 | 语言提示 |

成功响应（`application/json`）：

```json
{
  "text": "完整文本",
  "language": "zh",
  "segments": [
    {"start": 0.0, "end": 1.9, "text": "第一句", "speaker": "speaker_1"}
  ]
}
```

`start`/`end` 默认是秒；改为 `MEDIA_FUNASR_SEGMENT_TIME_UNIT=milliseconds` 可接受毫秒。
`speaker` 可省略（null）或使用任意标签，ResearchOS 会统一改写为匿名 `speaker_1…`。
ResearchOS 也接受 FunASR 常见的 `sentence_info`（`start`/`end` 毫秒、`text`、`spk`）以及
只有 `text`（用 `duration` 或 `timestamp` 收尾）的响应。非 JSON、HTTP 非 200、空结果或超过
`MEDIA_FUNASR_MAX_RESPONSE_BYTES` 都返回明确错误，不落任何转写行。

运行 ResearchOS 时：

```bash
MEDIA_ASR_BACKEND=funasr
MEDIA_FUNASR_BASE_URL=http://127.0.0.1:8001
MEDIA_FUNASR_PATH=/api/v1/asr
MEDIA_FUNASR_SEGMENT_TIME_UNIT=seconds
MEDIA_FUNASR_TOKEN=change-me
```

## 4. CosyVoice 自建 TTS

CosyVoice 仓库（<https://github.com/FunAudioLLM/CosyVoice>）的官方 Python FastAPI 服务是
`runtime/python/fastapi/server.py`，默认端口 50000，提供 `/inference_sft`。按官方 README
准备 Python 环境与 `pretrained_models` 后直接运行：

```bash
git clone --recursive https://github.com/FunAudioLLM/CosyVoice
cd CosyVoice
conda create -n cosyvoice python=3.10
conda activate cosyvoice
pip install -r requirements.txt
python runtime/python/fastapi/server.py --port 50000
```

容器部署：把上述 checkout 与依赖构建成镜像并标记为 `cosyvoice:local`，然后：

```bash
docker compose -f deploy/docker-compose.cosyvoice.yml up -d
curl -s -X POST http://127.0.0.1:50000/inference_sft \
  -F 'tts_text=下周做消融实验。' -F 'spk_id=中文女' --output reply.wav
file reply.wav   # 应为 RIFF/WAVE
```

ResearchOS 请求：

```
POST {MEDIA_COSYVOICE_BASE_URL}{MEDIA_COSYVOICE_PATH}
Content-Type: application/x-www-form-urlencoded
tts_text=<回答文本>&spk_id=<音色>&speed=<语速>
```

成功响应必须是 `Content-Type: audio/wav`（或 `audio/x-wav` / `audio/wave`）的原始 RIFF/WAVE
字节。适配器校验内容类型、大小上限和 `RIFF....WAVE` 头；JSON、空响应、非 WAV 或超限都是
明确失败，不会返回假的“合成成功”。ResearchOS 的环境：

```bash
MEDIA_TTS_BACKEND=cosyvoice
MEDIA_COSYVOICE_BASE_URL=http://127.0.0.1:50000
MEDIA_COSYVOICE_PATH=/inference_sft
MEDIA_COSYVOICE_VOICE=中文女
```

## 5. ResearchOS 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/v1/projects/{p}/meetings/{m}/recording/sessions/{s}/transcribe` | 用所选 ASR 后端转写该会话已存分片，写入 `meeting_transcript_segments`（`source=asr`） |
| `POST` | `/api/v1/projects/{p}/meetings/{m}/advisor/turns/{t}/tts` | 用所选 TTS 后端合成某条已保存问答，返回 WAV 的 base64 与 sha256 等元数据 |
| `GET` | `/api/v1/projects/{p}/meetings/{m}/recording` | 返回 `asr` / `tts` 的真实可用状态与原因 |

两个写接口都要求项目 member、项目未归档、组会属于该项目；转写还要求会话同意未撤销。转写
结果受 `MAX_TRANSCRIPT_SEGMENTS` 与单次音频上限约束；TTS 结果受文本与响应字节上限约束。

## 6. 验证

```bash
cd backend
RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short \
  -p no:cacheprovider tests/test_meeting_recording.py tests/test_media_asr_tts.py
```

测试中的本地引擎注入确定性模型对象；HTTP 适配器连接进程内假服务器；没有模型下载、没有付费
API。真实 FunASR/CosyVoice/WhisperX 权重与 GPU 性能仍需部署后按上述命令实测。

## 7. 许可与边界

- FunASR 根仓库 MIT；具体 checkpoint 与 pipeline 单独核对。
- CosyVoice 根仓库 Apache-2.0；音色、模型权重和使用范围单独核对。
- WhisperX 仓库 BSD-2-Clause；diarization 依赖的 pyannote 模型访问条件和权重许可单独核对。
- 录音仍以字节保存在本项目数据库；转写只在显式选择后端时才把该会话音频发送到配置的
  自建服务。TTS 只发送已保存的顾问回答文本，不发送参与者音频。
