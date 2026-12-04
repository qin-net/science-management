"""Interchangeable meeting media backends (specs/media-asr-tts.md).

``MEDIA_ASR_BACKEND=local|funasr|disabled`` and ``MEDIA_TTS_BACKEND=cosyvoice|disabled``
select one of these real adapters. Nothing in this package runs at import time and no
backend sends audio anywhere unless the deployment explicitly selects it.
"""

from researchos.media.base import (
    ALLOWED_AUDIO_CONTENT_TYPES,
    WAV_CONTENT_TYPES,
    AsrBackend,
    AudioResult,
    MediaUnavailable,
    ProviderStatus,
    TranscriptResult,
    TranscriptSegment,
    TtsBackend,
    audio_suffix,
    normalize_speaker_labels,
)
from researchos.media.cosyvoice_http import CosyVoiceHttpBackend
from researchos.media.funasr_http import FunASRHttpBackend
from researchos.media.local_whisperx import LocalWhisperXBackend
from researchos.media.registry import (
    ASR_DISABLED_REASON,
    TTS_DISABLED_REASON,
    DisabledAsrBackend,
    DisabledTtsBackend,
    asr_status,
    build_asr_backend,
    build_tts_backend,
    tts_status,
)

__all__ = [
    "ALLOWED_AUDIO_CONTENT_TYPES",
    "ASR_DISABLED_REASON",
    "TTS_DISABLED_REASON",
    "WAV_CONTENT_TYPES",
    "AsrBackend",
    "AudioResult",
    "CosyVoiceHttpBackend",
    "DisabledAsrBackend",
    "DisabledTtsBackend",
    "FunASRHttpBackend",
    "LocalWhisperXBackend",
    "MediaUnavailable",
    "ProviderStatus",
    "TranscriptResult",
    "TranscriptSegment",
    "TtsBackend",
    "asr_status",
    "audio_suffix",
    "build_asr_backend",
    "build_tts_backend",
    "normalize_speaker_labels",
    "tts_status",
]
