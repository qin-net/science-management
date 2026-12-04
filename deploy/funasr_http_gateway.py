"""Reference FunASR HTTP gateway for ResearchOS (specs/media-asr-tts.md).

FunASR's stock runtime speaks WebSocket. ResearchOS deliberately uses a small HTTP contract
instead so the API process stays simple and testable. This gateway wraps the official
``funasr.AutoModel`` and exposes:

``POST /api/v1/asr`` multipart/form-data
    - ``file``: audio bytes (wav/webm/...; FFmpeg must be able to read it)
    - ``model``: optional model override
    - ``language``: optional language code (FunASR auto-detects in practice)

Response ``application/json``::

    {"text": "...", "language": "zh",
     "segments": [{"start": 0.0, "end": 1.9, "text": "...", "speaker": null}]}

``start``/``end`` are seconds. Run with ``uvicorn funasr_http_gateway:app --port 8001``.
Set ``FUNASR_GATEWAY_TOKEN`` to require ``Authorization: Bearer <token>``.
"""

from __future__ import annotations

import hmac
import os
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile

MODEL_NAME = os.environ.get("FUNASR_MODEL", "paraformer-zh")
VAD_MODEL = os.environ.get("FUNASR_VAD_MODEL", "fsmn-vad")
PUNC_MODEL = os.environ.get("FUNASR_PUNC_MODEL", "ct-punc")
TOKEN = os.environ.get("FUNASR_GATEWAY_TOKEN", "")
MAX_UPLOAD_BYTES = int(os.environ.get("FUNASR_MAX_UPLOAD_BYTES", str(64 * 1024 * 1024)))

app = FastAPI(title="ResearchOS FunASR gateway")
_models: dict[str, object] = {}


def _model(name: str):
    if name not in _models:
        from funasr import AutoModel

        _models[name] = AutoModel(
            model=name,
            vad_model=VAD_MODEL or None,
            punc_model=PUNC_MODEL or None,
            disable_update=True,
        )
    return _models[name]


def _authorized(authorization: str | None) -> bool:
    if not TOKEN:
        return True
    expected = f"Bearer {TOKEN}"
    return bool(authorization) and hmac.compare_digest(authorization, expected)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "model": MODEL_NAME}


@app.post("/api/v1/asr")
async def transcribe(
    file: UploadFile = File(...),
    model: str = Form(""),
    language: str = Form(""),
    authorization: str | None = Header(default=None),
) -> dict:
    if not _authorized(authorization):
        raise HTTPException(status_code=401, detail="unauthorized")
    suffix = Path(file.filename or "audio.wav").suffix or ".wav"
    payload = await file.read()
    if not payload:
        raise HTTPException(status_code=422, detail="empty audio")
    if len(payload) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="audio too large")
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
        handle.write(payload)
        path = handle.name
    try:
        result = _model(model or MODEL_NAME).generate(input=path, batch_size_s=300)
    finally:
        Path(path).unlink(missing_ok=True)

    first = result[0] if isinstance(result, list) and result else {}
    sentences = first.get("sentence_info") or []
    segments = []
    for sentence in sentences:
        text = str(sentence.get("text") or "").strip()
        if not text:
            continue
        start_ms = float(sentence.get("start", 0) or 0)
        end_ms = float(sentence.get("end", sentence.get("start", 0)) or 0)
        speaker = sentence.get("spk")
        segments.append(
            {
                "start": round(start_ms / 1000, 3),
                "end": round(max(start_ms, end_ms) / 1000, 3),
                "text": text,
                "speaker": None if speaker in (None, "", -1) else f"speaker_{int(speaker) + 1}",
            }
        )
    if not segments:
        text = str(first.get("text") or "").strip()
        if not text:
            raise HTTPException(status_code=502, detail="FunASR returned no text")
        timestamps = first.get("timestamp") or []
        end_ms = float(timestamps[-1][1]) if timestamps else 0
        segments = [
            {"start": 0.0, "end": round(end_ms / 1000, 3), "text": text, "speaker": None}
        ]
    return {
        "text": str(first.get("text") or "").strip(),
        "language": language or None,
        "segments": segments,
    }
