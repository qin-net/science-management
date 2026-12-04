"""Local WhisperX / faster-whisper transcription backend (specs/media-asr-tts.md).

WhisperX is imported lazily. When the package or the configured model directory is absent
the backend reports itself unavailable with the exact setting to fix; it never returns
invented text. Optional diarization uses WhisperX/pyannote only when a Hugging Face token is
configured and the pipeline succeeds. Otherwise every segment keeps ``speaker=None``.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from researchos.media.base import (
    MediaUnavailable,
    ProviderStatus,
    TranscriptResult,
    TranscriptSegment,
    normalize_speaker_labels,
)

log = logging.getLogger("researchos.media.whisperx")

MAX_SEGMENTS = 10_000


def _whisperx_installed() -> bool:
    return importlib.util.find_spec("whisperx") is not None


class LocalWhisperXBackend:
    """Transcribe a local audio file with WhisperX (faster-whisper under the hood)."""

    provider = "whisperx"

    def __init__(
        self,
        *,
        model_dir: str = "",
        model_name: str = "small",
        language: str = "",
        device: str = "cpu",
        compute_type: str = "int8",
        batch_size: int = 8,
        allow_download: bool = False,
        diarization: bool = False,
        hf_token: str = "",
        model: Any | None = None,
        audio_loader: Callable[[str], Any] | None = None,
        installed: Callable[[], bool] | None = None,
    ) -> None:
        self.model_dir = (model_dir or "").strip()
        self.model_name = (model_name or "").strip()
        self.language = (language or "").strip()
        self.device = (device or "cpu").strip() or "cpu"
        self.compute_type = (compute_type or "int8").strip() or "int8"
        self.batch_size = batch_size
        self.allow_download = allow_download
        self.diarization = diarization
        self.hf_token = (hf_token or "").strip()
        self._model = model
        self._audio_loader = audio_loader
        self._installed = installed or _whisperx_installed
        self._lock = threading.Lock()

    # -- availability ---------------------------------------------------------------------
    def status(self) -> ProviderStatus:
        if self._model is not None:
            return ProviderStatus(
                available=True, provider=self.provider, reason=self._diarization_reason()
            )

        if not self._installed():
            return ProviderStatus(
                available=False,
                provider="unavailable",
                reason=(
                    "WhisperX 未安装：在 backend 目录执行 "
                    "`uv sync --extra whisperx`（或 `pip install 'whisperx>=3.3'`），"
                    "或把 MEDIA_ASR_BACKEND 设为 funasr 使用自建 FunASR 服务。"
                ),
            )
        if not self.model_dir and not self.model_name:
            return ProviderStatus(
                available=False,
                provider="unavailable",
                reason=(
                    "未配置本地模型：设置 MEDIA_WHISPERX_MODEL_DIR 为已下载的模型目录，"
                    "或设置 MEDIA_WHISPERX_MODEL_NAME。"
                ),
            )
        if self.model_dir and not Path(self.model_dir).is_dir():
            return ProviderStatus(
                available=False,
                provider="unavailable",
                reason=(
                    f"MEDIA_WHISPERX_MODEL_DIR={self.model_dir!r} 不存在或不是目录；"
                    "请先下载并校验模型，或改用 MEDIA_ASR_BACKEND=funasr。"
                ),
            )
        if not self.model_dir and not self.allow_download:
            return ProviderStatus(
                available=False,
                provider="unavailable",
                reason=(
                    "仅配置了 MEDIA_WHISPERX_MODEL_NAME 且未允许下载：设置 "
                    "MEDIA_WHISPERX_MODEL_DIR 指向本地权重，或显式设置 "
                    "MEDIA_WHISPERX_ALLOW_DOWNLOAD=true。"
                ),
            )
        return ProviderStatus(
            available=True, provider=self.provider, reason=self._diarization_reason()
        )

    def _diarization_reason(self) -> str | None:
        if self.diarization and not self.hf_token:
            return (
                "WhisperX 可用，但未配置 MEDIA_WHISPERX_HF_TOKEN，说话人分离关闭；"
                "转写片段的 speaker 为 null，不生成虚构的说话人标签。"
            )
        return None

    # -- model loading --------------------------------------------------------------------
    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                import whisperx
            except ImportError as exc:  # pragma: no cover - guarded by status()
                raise MediaUnavailable(
                    "whisperx_not_installed",
                    "WhisperX 未安装，请执行 uv sync --extra whisperx。",
                    provider="whisperx",
                ) from exc
            target = self.model_dir or self.model_name
            try:
                self._model = whisperx.load_model(
                    target,
                    self.device,
                    compute_type=self.compute_type,
                    language=self.language or None,
                )
            except Exception as exc:  # noqa: BLE001 - upstream surface is not stable
                raise MediaUnavailable(
                    "whisperx_model_load_failed",
                    f"WhisperX 无法加载模型 {target!r}：{exc}。请检查 "
                    "MEDIA_WHISPERX_MODEL_DIR / MEDIA_WHISPERX_DEVICE / "
                    "MEDIA_WHISPERX_COMPUTE_TYPE。",
                    provider="whisperx",
                ) from exc
            return self._model

    def _load_audio(self, path: str) -> Any:
        if self._audio_loader is not None:
            return self._audio_loader(path)
        try:
            import whisperx
        except ImportError as exc:  # pragma: no cover - guarded by status()
            raise MediaUnavailable(
                "whisperx_not_installed",
                "WhisperX 未安装，请执行 uv sync --extra whisperx。",
                provider="whisperx",
            ) from exc
        try:
            return whisperx.load_audio(path)
        except Exception as exc:  # noqa: BLE001 - upstream surface is not stable
            raise MediaUnavailable(
                "whisperx_audio_read_failed",
                f"WhisperX 无法读取音频：{exc}。请确认上传的分片是有效的音频文件。",
                provider="whisperx",
            ) from exc

    # -- transcription --------------------------------------------------------------------
    def transcribe(
        self, audio_path: Path, *, language: str | None = None
    ) -> TranscriptResult:
        status = self.status()
        if not status.available:
            raise MediaUnavailable(
                "asr_unavailable",
                status.reason or "WhisperX 不可用",
                provider=status.provider,
            )
        audio = self._load_audio(str(audio_path))
        model = self._load_model()
        lang = (language or self.language or "").strip() or None
        try:
            raw = model.transcribe(audio, batch_size=self.batch_size, **(
                {"language": lang} if lang else {}
            ))
        except TypeError:
            # Some faster-whisper versions do not accept batch_size on the model object.
            raw = model.transcribe(audio, **({"language": lang} if lang else {}))
        except Exception as exc:  # noqa: BLE001 - upstream surface is not stable
            raise MediaUnavailable(
                "whisperx_transcribe_failed",
                f"WhisperX 转写失败：{exc}",
                provider="whisperx",
            ) from exc

        if not isinstance(raw, dict):
            raise MediaUnavailable(
                "whisperx_bad_output", "WhisperX 返回了无法识别的结果", provider="whisperx"
            )

        segments = _segments_from_raw(raw)
        if len(segments) > MAX_SEGMENTS:
            raise MediaUnavailable(
                "whisperx_result_too_large",
                f"WhisperX 返回的片段超过 {MAX_SEGMENTS} 条",
                provider="whisperx",
            )

        diarized = any(segment.speaker for segment in segments)
        if self.diarization and self.hf_token and not diarized:
            try:
                raw, segments, diarized = self._diarize(audio, raw, lang)
            except Exception as exc:  # noqa: BLE001 - diarization is best effort
                log.warning("whisperx diarization skipped: %s", exc)
                diarized = False

        if not segments:
            raise MediaUnavailable(
                "whisperx_empty_result",
                "WhisperX 没有返回任何转写片段；请确认音频包含可识别语音。",
                provider="whisperx",
            )

        segments, diarized = normalize_speaker_labels(segments)
        return TranscriptResult(
            provider=self.provider,
            segments=segments,
            language=(raw.get("language") or lang) if isinstance(raw, dict) else lang,
            diarized=diarized,
            model=self.model_dir or self.model_name,
        )

    def _diarize(
        self, audio: Any, raw: dict, language: str | None
    ) -> tuple[dict, list[TranscriptSegment], bool]:
        """Run alignment + pyannote diarization. Any failure leaves speakers null."""

        import whisperx

        device = self.device
        aligned = raw
        try:
            align_model, metadata = whisperx.load_align_model(
                language_code=raw.get("language") or language or "en", device=device
            )
            aligned = whisperx.align(
                raw.get("segments", []), align_model, metadata, audio, device
            )
        except Exception as exc:  # noqa: BLE001 - alignment is optional
            log.info("whisperx alignment skipped: %s", exc)

        pipeline = whisperx.DiarizationPipeline(use_auth_token=self.hf_token, device=device)
        diarize_segments = pipeline(audio)
        merged = whisperx.assign_word_speakers(diarize_segments, aligned)
        segments = _segments_from_raw(merged)
        return merged, segments, any(segment.speaker for segment in segments)


def _seconds_to_ms(value: Any) -> int:
    try:
        return max(0, int(round(float(value) * 1000)))
    except (TypeError, ValueError):
        return 0


def _segments_from_raw(raw: dict) -> list[TranscriptSegment]:
    result: list[TranscriptSegment] = []
    for item in raw.get("segments") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        start_ms = _seconds_to_ms(item.get("start", 0))
        end_ms = _seconds_to_ms(item.get("end", item.get("start", 0)))
        if end_ms < start_ms:
            start_ms, end_ms = end_ms, start_ms
        speaker = item.get("speaker")
        result.append(
            TranscriptSegment(
                start_ms=start_ms,
                end_ms=end_ms,
                text=text,
                speaker=str(speaker) if speaker else None,
            )
        )
    return result
