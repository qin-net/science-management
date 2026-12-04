"""Shared types for the interchangeable meeting ASR/TTS backends (specs/media-asr-tts.md).

A backend either performs real work or reports itself unavailable. No backend invents
transcript text or audio: missing packages, models or services raise
:class:`MediaUnavailable` with the configuration key that would fix it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

ALLOWED_AUDIO_CONTENT_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/wav",
    "audio/x-wav",
    "audio/wave",
    "audio/mp4",
    "audio/mpeg",
    "audio/aac",
}

# Content type -> file suffix used when replaying stored chunks to a backend.
AUDIO_SUFFIXES = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/mp4": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/aac": ".aac",
}

WAV_CONTENT_TYPES = {"audio/wav", "audio/x-wav", "audio/wave"}


@dataclass(frozen=True)
class ProviderStatus:
    """Availability reported to callers without making a network call or loading a model."""

    available: bool
    provider: str
    reason: str | None = None
    fallback: str | None = None


@dataclass(frozen=True)
class TranscriptSegment:
    """One ASR segment. ``speaker`` is an anonymous id such as ``speaker_1`` or None."""

    start_ms: int
    end_ms: int
    text: str
    speaker: str | None = None


@dataclass(frozen=True)
class TranscriptResult:
    provider: str
    segments: list[TranscriptSegment] = field(default_factory=list)
    language: str | None = None
    diarized: bool = False
    model: str | None = None


@dataclass(frozen=True)
class AudioResult:
    provider: str
    content_type: str
    data: bytes
    voice: str | None = None
    speed: float = 1.0
    model: str | None = None


class MediaUnavailable(Exception):
    """A backend was selected but cannot do the work. Callers must not fabricate output."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        provider: str | None = None,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.provider = provider
        self.details = details or {}


@runtime_checkable
class AsrBackend(Protocol):
    provider: str

    def status(self) -> ProviderStatus: ...

    def transcribe(
        self, audio_path: Path, *, language: str | None = None
    ) -> TranscriptResult: ...


@runtime_checkable
class TtsBackend(Protocol):
    provider: str

    def status(self) -> ProviderStatus: ...

    def synthesize(
        self, text: str, *, voice: str | None = None, speed: float | None = None
    ) -> AudioResult: ...


def audio_suffix(content_type: str) -> str:
    """A safe file suffix for replaying a stored chunk; unknown types still get a name."""

    return AUDIO_SUFFIXES.get(content_type.split(";", 1)[0].strip().lower(), ".bin")


def normalize_speaker_labels(
    segments: list[TranscriptSegment],
) -> tuple[list[TranscriptSegment], bool]:
    """Replace backend speaker labels with anonymous ``speaker_N`` ids in first-seen order.

    Returns the rewritten segments and whether any segment actually had a speaker. This never
    invents labels: segments whose backend returned no speaker stay None.
    """

    mapping: dict[str, str] = {}
    rewritten: list[TranscriptSegment] = []
    for segment in segments:
        raw = segment.speaker
        if raw is None or not str(raw).strip():
            rewritten.append(
                TranscriptSegment(
                    start_ms=segment.start_ms,
                    end_ms=segment.end_ms,
                    text=segment.text,
                    speaker=None,
                )
            )
            continue
        key = str(raw).strip()
        if key not in mapping:
            mapping[key] = f"speaker_{len(mapping) + 1}"
        rewritten.append(
            TranscriptSegment(
                start_ms=segment.start_ms,
                end_ms=segment.end_ms,
                text=segment.text,
                speaker=mapping[key],
            )
        )
    return rewritten, bool(mapping)
