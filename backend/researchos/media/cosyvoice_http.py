"""CosyVoice HTTP TTS backend for a self-hosted service (specs/media-asr-tts.md).

Exact contract expected by this client
--------------------------------------
The stock CosyVoice FastAPI server (``runtime/python/fastapi/server.py`` in
https://github.com/FunAudioLLM/CosyVoice) exposes ``POST /inference_sft`` with
``multipart/form-data``:

* ``tts_text``: the text to synthesize.
* ``spk_id``: the built-in voice id (mapped from ``voice`` / ``MEDIA_COSYVOICE_VOICE``).
* ``speed``: optional speaking-rate multiplier. Servers that do not implement it ignore the
  extra field.

A successful response is raw WAV bytes (``Content-Type: audio/wav``, ``audio/x-wav`` or
``audio/wave``). The client enforces the content type, a byte-size ceiling and a RIFF/WAVE
header check. It never reports success for an empty or non-audio body. A deployment using a
different JSON gateway can point ``MEDIA_COSYVOICE_PATH`` at it only if it follows this same
raw-audio contract.
"""

from __future__ import annotations

from typing import Any

import httpx

from researchos.media.base import (
    WAV_CONTENT_TYPES,
    AudioResult,
    MediaUnavailable,
    ProviderStatus,
)


class CosyVoiceHttpBackend:
    provider = "cosyvoice"

    def __init__(
        self,
        *,
        base_url: str = "",
        path: str = "/inference_sft",
        voice: str = "",
        speed: float = 1.0,
        timeout: float = 120.0,
        max_response_bytes: int = 8 * 1024 * 1024,
        client_factory: Any | None = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.path = (path or "/inference_sft").strip()
        self.voice = (voice or "").strip()
        self.speed = speed
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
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
                    "CosyVoice 服务未配置：设置 MEDIA_COSYVOICE_BASE_URL（例如 "
                    "http://127.0.0.1:50000）与 MEDIA_COSYVOICE_PATH，"
                    "或保持 MEDIA_TTS_BACKEND=disabled 使用浏览器语音合成回退。"
                ),
                fallback=None if self.base_url else "browser",
            )
        return ProviderStatus(available=True, provider=self.provider)

    def synthesize(
        self, text: str, *, voice: str | None = None, speed: float | None = None
    ) -> AudioResult:
        if not self.base_url:
            raise MediaUnavailable(
                "tts_unavailable",
                "CosyVoice 服务未配置：设置 MEDIA_COSYVOICE_BASE_URL。",
                provider="cosyvoice",
            )
        spoken = (voice or self.voice or "").strip()
        rate = float(speed if speed is not None else self.speed)
        data: dict[str, str] = {"tts_text": text}
        if spoken:
            data["spk_id"] = spoken
        data["speed"] = f"{rate:g}"
        headers = {"Accept": "audio/wav"}
        try:
            with self._client_factory(timeout=self.timeout, follow_redirects=False) as client:
                response = client.post(self.url, data=data, headers=headers)
        except (httpx.HTTPError, OSError) as exc:
            raise MediaUnavailable(
                "cosyvoice_unreachable",
                f"无法连接 CosyVoice 服务 {self.url}：{exc}",
                provider="cosyvoice",
            ) from exc

        if response.status_code != 200:
            raise MediaUnavailable(
                "cosyvoice_http_error",
                f"CosyVoice 服务返回 HTTP {response.status_code}",
                provider="cosyvoice",
                details={"status": response.status_code},
            )
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in WAV_CONTENT_TYPES:
            raise MediaUnavailable(
                "cosyvoice_bad_content_type",
                f"CosyVoice 返回的内容类型不是 WAV（{content_type or 'unknown'}）",
                provider="cosyvoice",
            )
        body = response.content
        if not body:
            raise MediaUnavailable(
                "cosyvoice_empty_audio", "CosyVoice 返回了空音频", provider="cosyvoice"
            )
        if len(body) > self.max_response_bytes:
            raise MediaUnavailable(
                "cosyvoice_response_too_large",
                f"CosyVoice 音频超过 {self.max_response_bytes} 字节上限",
                provider="cosyvoice",
            )
        if not (body[:4] == b"RIFF" and len(body) >= 12 and body[8:12] == b"WAVE"):
            raise MediaUnavailable(
                "cosyvoice_invalid_audio",
                "CosyVoice 返回的字节不是有效的 RIFF/WAVE 音频",
                provider="cosyvoice",
            )
        return AudioResult(
            provider=self.provider,
            content_type=content_type,
            data=body,
            voice=spoken or None,
            speed=rate,
        )
