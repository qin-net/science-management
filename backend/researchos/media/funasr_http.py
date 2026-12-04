"""FunASR HTTP backend for a self-hosted service (specs/media-asr-tts.md).

Exact contract expected by this client
--------------------------------------
``POST {MEDIA_FUNASR_BASE_URL}{MEDIA_FUNASR_PATH}`` (default path ``/api/v1/asr``) as
``multipart/form-data`` with:

* ``file``: the audio bytes, e.g. ``session.wav``.
* ``model``: optional, from ``MEDIA_FUNASR_MODEL``.
* ``language``: optional language code.

Optional ``Authorization: Bearer <MEDIA_FUNASR_TOKEN>``.

A successful response is ``application/json``::

    {
      "text": "完整文本，可选",
      "language": "zh",
      "segments": [
        {"start": 0.0, "end": 2.4, "text": "第一句", "speaker": "speaker_1"}
      ]
    }

``start``/``end`` are seconds by default; set ``MEDIA_FUNASR_SEGMENT_TIME_UNIT=milliseconds``
for milliseconds. ``speaker`` is optional and may be any label; the caller rewrites it to an
anonymous ``speaker_N``. The client also accepts FunASR's ``sentence_info`` list (fields
``start``/``end``/``text``/``spk``) and, as a last resort, a bare ``text`` (one segment from 0
to ``duration`` when supplied, otherwise ``timestamp``-derived, otherwise 0). It never invents
text.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from researchos.media.base import (
    MediaUnavailable,
    ProviderStatus,
    TranscriptResult,
    TranscriptSegment,
    normalize_speaker_labels,
)

MAX_SEGMENTS = 10_000


class FunASRHttpBackend:
    provider = "funasr"

    def __init__(
        self,
        *,
        base_url: str = "",
        path: str = "/api/v1/asr",
        model: str = "",
        token: str = "",
        timeout: float = 120.0,
        max_response_bytes: int = 8 * 1024 * 1024,
        segment_time_unit: str = "seconds",
        client_factory: Any | None = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.path = (path or "/api/v1/asr").strip()
        self.model = (model or "").strip()
        self.token = token or ""
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self.segment_time_unit = segment_time_unit
        self._client_factory = client_factory or httpx.Client

    @property
    def url(self) -> str:
        if not self.base_url:
            return ""
        return self.base_url + ("" if self.path.startswith("/") else "/") + self.path

    def status(self) -> ProviderStatus:
        if not self.base_url:
            return ProviderStatus(
                available=False,
                provider="unavailable",
                reason=(
                    "FunASR 服务未配置：设置 MEDIA_FUNASR_BASE_URL（例如 "
                    "http://127.0.0.1:8001）与 MEDIA_FUNASR_PATH，或改用 "
                    "MEDIA_ASR_BACKEND=local。"
                ),
            )
        return ProviderStatus(available=True, provider=self.provider)

    def transcribe(
        self, audio_path: Path, *, language: str | None = None
    ) -> TranscriptResult:
        if not self.base_url:
            raise MediaUnavailable(
                "asr_unavailable",
                "FunASR 服务未配置：设置 MEDIA_FUNASR_BASE_URL。",
                provider="funasr",
            )
        data: dict[str, str] = {}
        if self.model:
            data["model"] = self.model
        if language:
            data["language"] = language
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            with self._client_factory(timeout=self.timeout, follow_redirects=False) as client:
                with audio_path.open("rb") as handle:
                    response = client.post(
                        self.url,
                        files={"file": (audio_path.name, handle, "application/octet-stream")},
                        data=data,
                        headers=headers,
                    )
        except (httpx.HTTPError, OSError) as exc:
            raise MediaUnavailable(
                "funasr_unreachable",
                f"无法连接 FunASR 服务 {self.url}：{exc}",
                provider="funasr",
            ) from exc

        if response.status_code != 200:
            raise MediaUnavailable(
                "funasr_http_error",
                f"FunASR 服务返回 HTTP {response.status_code}",
                provider="funasr",
                details={"status": response.status_code},
            )
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise MediaUnavailable(
                "funasr_bad_response",
                f"FunASR 服务返回了非 JSON 内容（{content_type or 'unknown'}）",
                provider="funasr",
            )
        body = response.content
        if len(body) > self.max_response_bytes:
            raise MediaUnavailable(
                "funasr_response_too_large",
                f"FunASR 响应超过 {self.max_response_bytes} 字节上限",
                provider="funasr",
            )
        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MediaUnavailable(
                "funasr_bad_response", "FunASR 返回的 JSON 无法解析", provider="funasr"
            ) from exc
        if not isinstance(payload, dict):
            raise MediaUnavailable(
                "funasr_bad_response", "FunASR 返回的 JSON 不是对象", provider="funasr"
            )
        segments = _parse_segments(payload, self.segment_time_unit)
        if not segments:
            raise MediaUnavailable(
                "funasr_empty_result",
                "FunASR 没有返回任何转写片段；请确认音频包含可识别语音。",
                provider="funasr",
            )
        if len(segments) > MAX_SEGMENTS:
            raise MediaUnavailable(
                "funasr_result_too_large",
                f"FunASR 返回的片段超过 {MAX_SEGMENTS} 条",
                provider="funasr",
            )
        segments, diarized = normalize_speaker_labels(segments)
        language_out = payload.get("language")
        return TranscriptResult(
            provider=self.provider,
            segments=segments,
            language=str(language_out) if language_out else language,
            diarized=diarized,
            model=self.model or None,
        )


def _to_ms(value: Any, unit: str) -> int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if unit == "milliseconds":
        return max(0, int(round(number)))
    return max(0, int(round(number * 1000)))


def _parse_segments(payload: dict, unit: str) -> list[TranscriptSegment]:
    items = payload.get("segments")
    if not isinstance(items, list):
        items = payload.get("sentence_info")
    result: list[TranscriptSegment] = []
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or item.get("sentence") or "").strip()
            if not text:
                continue
            start = _to_ms(item.get("start", item.get("start_ms", 0)), unit)
            end = _to_ms(item.get("end", item.get("end_ms", item.get("start", 0))), unit)
            start = 0 if start is None else start
            end = start if end is None else end
            if end < start:
                start, end = end, start
            speaker = item.get("speaker") or item.get("spk")
            result.append(
                TranscriptSegment(
                    start_ms=start,
                    end_ms=end,
                    text=text,
                    speaker=str(speaker) if speaker not in (None, "", -1) else None,
                )
            )
        if result:
            return result

    text = str(payload.get("text") or "").strip()
    if not text:
        return []
    duration = payload.get("duration")
    if duration is None:
        timestamps = payload.get("timestamp") or payload.get("timestamps")
        if isinstance(timestamps, list) and timestamps:
            last = timestamps[-1]
            if isinstance(last, (list, tuple)) and len(last) >= 2:
                duration = last[1]
    end_ms = _to_ms(duration if duration is not None else 0, unit) or 0
    return [TranscriptSegment(start_ms=0, end_ms=max(0, end_ms), text=text, speaker=None)]
