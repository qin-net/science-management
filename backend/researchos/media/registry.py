"""Select an ASR/TTS backend from Settings (specs/media-asr-tts.md).

The default is ``disabled`` for both directions. Selecting a backend is a deployment
decision; the API reports the real availability of the selected backend instead of assuming
that a package, model or service exists.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from researchos.config import Settings, get_settings
from researchos.media.base import (
    AsrBackend,
    MediaUnavailable,
    ProviderStatus,
    TtsBackend,
)
from researchos.media.cosyvoice_http import CosyVoiceHttpBackend
from researchos.media.funasr_http import FunASRHttpBackend
from researchos.media.local_whisperx import LocalWhisperXBackend

ASR_DISABLED_REASON = (
    "服务器未配置 ASR（FunASR/WhisperX）；音频只保存在本项目数据库，不会发送到外部。"
    "设置 MEDIA_ASR_BACKEND=local（需 MEDIA_WHISPERX_MODEL_DIR）或 funasr"
    "（需 MEDIA_FUNASR_BASE_URL）后才会真正转写。"
)
TTS_DISABLED_REASON = (
    "服务器未配置 TTS（CosyVoice）服务；可在浏览器中使用语音合成，界面会明确标注为回退。"
    "设置 MEDIA_TTS_BACKEND=cosyvoice 且配置 MEDIA_COSYVOICE_BASE_URL 后才会返回服务器音频。"
)


def _secret(value: Any) -> str:
    return value.get_secret_value() if hasattr(value, "get_secret_value") else str(value or "")


class DisabledAsrBackend:
    provider = "unavailable"

    def __init__(self, reason: str = ASR_DISABLED_REASON) -> None:
        self.reason = reason

    def status(self) -> ProviderStatus:
        return ProviderStatus(available=False, provider="unavailable", reason=self.reason)

    def transcribe(self, audio_path: Path, *, language: str | None = None):
        raise MediaUnavailable("asr_unavailable", self.reason, provider="unavailable")


class DisabledTtsBackend:
    provider = "unavailable"

    def __init__(self, reason: str = TTS_DISABLED_REASON) -> None:
        self.reason = reason

    def status(self) -> ProviderStatus:
        return ProviderStatus(
            available=False,
            provider="unavailable",
            reason=self.reason,
            fallback="browser",
        )

    def synthesize(self, text: str, *, voice: str | None = None, speed: float | None = None):
        raise MediaUnavailable("tts_unavailable", self.reason, provider="unavailable")


def build_asr_backend(settings: Settings) -> AsrBackend:
    if settings.media_asr_backend == "local":
        return LocalWhisperXBackend(
            model_dir=settings.media_whisperx_model_dir,
            model_name=settings.media_whisperx_model_name,
            language=settings.media_whisperx_language,
            device=settings.media_whisperx_device,
            compute_type=settings.media_whisperx_compute_type,
            batch_size=settings.media_whisperx_batch_size,
            allow_download=settings.media_whisperx_allow_download,
            diarization=settings.media_whisperx_diarization,
            hf_token=_secret(settings.media_whisperx_hf_token),
        )
    if settings.media_asr_backend == "funasr":
        return FunASRHttpBackend(
            base_url=settings.media_funasr_base_url,
            path=settings.media_funasr_path,
            model=settings.media_funasr_model,
            token=_secret(settings.media_funasr_token),
            timeout=settings.media_funasr_timeout_seconds,
            max_response_bytes=settings.media_funasr_max_response_bytes,
            segment_time_unit=settings.media_funasr_segment_time_unit,
        )
    return DisabledAsrBackend()


def build_tts_backend(settings: Settings) -> TtsBackend:
    if settings.media_tts_backend == "cosyvoice":
        return CosyVoiceHttpBackend(
            base_url=settings.media_cosyvoice_base_url,
            path=settings.media_cosyvoice_path,
            voice=settings.media_cosyvoice_voice,
            speed=settings.media_cosyvoice_speed,
            timeout=settings.media_cosyvoice_timeout_seconds,
            max_response_bytes=settings.media_cosyvoice_max_response_bytes,
        )
    return DisabledTtsBackend()


def asr_status(settings: Settings | None = None) -> ProviderStatus:
    return build_asr_backend(settings or get_settings()).status()


def tts_status(settings: Settings | None = None) -> ProviderStatus:
    return build_tts_backend(settings or get_settings()).status()
