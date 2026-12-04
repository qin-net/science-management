"""Real media adapters and their API wiring (specs/media-asr-tts.md).

The local engine is exercised with an injected model object that mimics WhisperX's real
return shape; the HTTP adapters talk to a fake server over a real socket. No model download
and no paid API is involved.
"""

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest
from sqlalchemy import text

from researchos import media
from researchos.db import get_engine
from researchos.media.base import MediaUnavailable
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import message_reply


def base(project_id: str, meeting_id: str) -> str:
    return f"/api/v1/projects/{project_id}/meetings/{meeting_id}"


def make_meeting(account: Account, project_id: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/meetings",
        json={
            "title": "Weekly",
            "starts_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def grant(account: Account, project_id: str, meeting_id: str):
    return account.client.post(
        f"{base(project_id, meeting_id)}/recording/consent", json={"granted": True}
    )


def start(account: Account, project_id: str, meeting_id: str):
    response = account.client.post(f"{base(project_id, meeting_id)}/recording/sessions")
    assert response.status_code == 201, response.text
    return response.json()


def upload(
    account: Account,
    project_id: str,
    meeting_id: str,
    session_id: str,
    sequence: int,
    data: bytes,
    content_type: str = "audio/webm",
):
    response = account.client.post(
        f"{base(project_id, meeting_id)}/recording/sessions/{session_id}/chunks",
        params={"sequence": sequence, "idempotency_key": f"media-key-{sequence}"},
        content=data,
        headers={"Content-Type": content_type},
    )
    assert response.status_code == 200, response.text
    return response.json()


def recording_with_chunks(account: Account, *, chunks: int = 2):
    project_id = account.new_project()["id"]
    meeting = make_meeting(account, project_id)
    assert grant(account, project_id, meeting["id"]).status_code == 200
    session = start(account, project_id, meeting["id"])
    for sequence in range(1, chunks + 1):
        upload(
            account,
            project_id,
            meeting["id"],
            session["id"],
            sequence,
            b"RIFF-fake-audio-" + bytes([sequence]),
        )
    return project_id, meeting, session


def transcript_rows() -> int:
    with get_engine().begin() as conn:
        return conn.execute(
            text("SELECT count(*) FROM meeting_transcript_segments")
        ).scalar_one()


def wav_bytes() -> bytes:
    """A minimal RIFF/WAVE header; the adapter validates the magic, not the PCM payload."""

    return (
        b"RIFF"
        + (36).to_bytes(4, "little")
        + b"WAVEfmt "
        + (16).to_bytes(4, "little")
        + b"\x01\x00\x01\x00"
        + (8000).to_bytes(4, "little")
        + (16000).to_bytes(4, "little")
        + b"\x02\x00\x10\x00"
        + b"data"
        + (0).to_bytes(4, "little")
    )


class FakeMediaServer:
    """A real HTTP server that records requests and returns a responder's tuple."""

    def __init__(self, responder):
        self.responder = responder
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length)
                outer.requests.append(
                    {
                        "path": self.path,
                        "headers": {key.lower(): value for key, value in self.headers.items()},
                        "body": body,
                    }
                )
                status, headers, payload = outer.responder(self.path, self.headers, body)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def start(self) -> "FakeMediaServer":
        import threading

        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def media_server():
    servers: list[FakeMediaServer] = []

    def make(responder) -> FakeMediaServer:
        server = FakeMediaServer(responder).start()
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.stop()


# --- local WhisperX backend ------------------------------------------------------------------


class FakeWhisperXModel:
    """The same shape ``whisperx.load_model(...).transcribe(...)`` returns."""

    def __init__(self, *, with_speaker: bool = True) -> None:
        self.with_speaker = with_speaker
        self.calls: list[dict] = []

    def transcribe(self, audio, language=None, batch_size=8):
        self.calls.append({"audio": audio, "language": language, "batch_size": batch_size})
        second = {"start": 1.5, "end": 2.0, "text": "第二段"}
        if self.with_speaker:
            second["speaker"] = "SPEAKER_00"
        return {
            "language": language or "zh",
            "segments": [{"start": 0.0, "end": 1.25, "text": " 第一段 "}, second],
        }


def test_local_whisperx_engine_returns_real_segments():
    model = FakeWhisperXModel()
    backend = media.LocalWhisperXBackend(
        model=model, audio_loader=lambda path: Path(path), language="zh"
    )
    assert backend.status().available is True

    result = backend.transcribe(Path("meeting.wav"))

    assert result.provider == "whisperx"
    assert result.model == "small"
    assert model.calls[0]["language"] == "zh"
    assert [(item.start_ms, item.end_ms, item.text, item.speaker) for item in result.segments] == [
        (0, 1250, "第一段", None),
        (1500, 2000, "第二段", "speaker_1"),
    ]
    # Speaker labels are anonymized, and the unlabeled segment stays null.
    assert result.diarized is True


def test_local_whisperx_reports_missing_model_with_actionable_config():
    backend = media.LocalWhisperXBackend(
        model_dir=str(Path("definitely-not-here")), installed=lambda: True
    )
    status = backend.status()
    assert status.available is False
    assert status.provider == "unavailable"
    assert "MEDIA_WHISPERX_MODEL_DIR" in status.reason
    with pytest.raises(MediaUnavailable) as excinfo:
        backend.transcribe(Path("meeting.wav"))
    assert excinfo.value.code == "asr_unavailable"


def test_local_whisperx_reports_missing_package():
    backend = media.LocalWhisperXBackend(installed=lambda: False)
    status = backend.status()
    assert status.available is False
    assert "uv sync --extra whisperx" in status.reason


def test_local_diarization_is_not_invented_without_a_token():
    backend = media.LocalWhisperXBackend(
        model=FakeWhisperXModel(with_speaker=False),
        audio_loader=lambda path: Path(path),
        diarization=True,
        hf_token="",
    )
    status = backend.status()
    assert status.available is True
    assert "MEDIA_WHISPERX_HF_TOKEN" in status.reason

    result = backend.transcribe(Path("meeting.wav"))
    assert result.diarized is False
    assert all(item.speaker is None for item in result.segments)


# --- FunASR HTTP backend ---------------------------------------------------------------------


def test_funasr_http_client_contract(media_server, tmp_path):
    payload = {
        "text": "第一句第二句",
        "language": "zh",
        "segments": [
            {"start": 0.0, "end": 1.4, "text": "第一句", "speaker": "speaker_1"},
            {"start": 1.4, "end": 2.8, "text": "第二句", "speaker": None},
        ],
    }
    server = media_server(
        lambda path, headers, body: (
            200,
            {"Content-Type": "application/json"},
            json.dumps(payload).encode(),
        )
    )
    audio = tmp_path / "session.wav"
    audio.write_bytes(b"RIFF-fake")
    backend = media.FunASRHttpBackend(
        base_url=server.url, path="/api/v1/asr", model="paraformer-zh", token="secret-token"
    )
    assert backend.status().available is True

    result = backend.transcribe(audio, language="zh")

    assert result.provider == "funasr"
    assert result.language == "zh"
    assert result.model == "paraformer-zh"
    assert [(item.start_ms, item.end_ms, item.text) for item in result.segments] == [
        (0, 1400, "第一句"),
        (1400, 2800, "第二句"),
    ]
    request = server.requests[0]
    assert request["path"] == "/api/v1/asr"
    assert request["headers"]["authorization"] == "Bearer secret-token"
    assert b'name="file"' in request["body"]
    assert b"paraformer-zh" in request["body"]
    assert b"zh" in request["body"]


def test_funasr_millisecond_contract_and_sentence_info(media_server, tmp_path):
    server = media_server(
        lambda path, headers, body: (
            200,
            {"Content-Type": "application/json"},
            json.dumps(
                {
                    "sentence_info": [
                        {"start": 0, "end": 900, "text": "甲", "spk": 0},
                        {"start": 900, "end": 1800, "text": "乙", "spk": 1},
                    ]
                }
            ).encode(),
        )
    )
    audio = tmp_path / "session.wav"
    audio.write_bytes(b"x")
    backend = media.FunASRHttpBackend(
        base_url=server.url, segment_time_unit="milliseconds"
    )
    result = backend.transcribe(audio)
    assert [(item.start_ms, item.end_ms, item.speaker) for item in result.segments] == [
        (0, 900, "speaker_1"),
        (900, 1800, "speaker_2"),
    ]


def test_funasr_rejects_non_json_http_errors_and_oversize(media_server, tmp_path):
    audio = tmp_path / "session.wav"
    audio.write_bytes(b"x")

    wrong_type = media_server(
        lambda path, headers, body: (200, {"Content-Type": "text/plain"}, b"nope")
    )
    with pytest.raises(MediaUnavailable) as excinfo:
        media.FunASRHttpBackend(base_url=wrong_type.url).transcribe(audio)
    assert excinfo.value.code == "funasr_bad_response"

    failing = media_server(
        lambda path, headers, body: (500, {"Content-Type": "application/json"}, b"{}")
    )
    with pytest.raises(MediaUnavailable) as excinfo:
        media.FunASRHttpBackend(base_url=failing.url).transcribe(audio)
    assert excinfo.value.code == "funasr_http_error"

    large = media_server(
        lambda path, headers, body: (
            200,
            {"Content-Type": "application/json"},
            json.dumps({"text": "x"}).encode(),
        )
    )
    with pytest.raises(MediaUnavailable) as excinfo:
        media.FunASRHttpBackend(base_url=large.url, max_response_bytes=5).transcribe(audio)
    assert excinfo.value.code == "funasr_response_too_large"


def test_funasr_without_base_url_is_explicitly_unavailable():
    backend = media.FunASRHttpBackend(base_url="")
    status = backend.status()
    assert status.available is False
    assert "MEDIA_FUNASR_BASE_URL" in status.reason


# --- CosyVoice HTTP backend ------------------------------------------------------------------


def test_cosyvoice_tts_contract_returns_valid_wav(media_server):
    audio = wav_bytes()
    server = media_server(
        lambda path, headers, body: (200, {"Content-Type": "audio/wav"}, audio)
    )
    backend = media.CosyVoiceHttpBackend(base_url=server.url, voice="中文女", speed=1.0)
    result = backend.synthesize("下周做消融实验。", voice="中文男", speed=0.9)

    assert result.provider == "cosyvoice"
    assert result.content_type == "audio/wav"
    assert result.data == audio
    assert result.voice == "中文男"
    assert result.speed == 0.9
    form = parse_qs(server.requests[0]["body"].decode())
    assert form["tts_text"] == ["下周做消融实验。"]
    assert form["spk_id"] == ["中文男"]
    assert form["speed"] == ["0.9"]
    assert server.requests[0]["path"] == "/inference_sft"


def test_cosyvoice_rejects_non_audio_oversize_and_invalid_wav(media_server):
    wrong_type = media_server(
        lambda path, headers, body: (200, {"Content-Type": "application/json"}, b"{}")
    )
    with pytest.raises(MediaUnavailable) as excinfo:
        media.CosyVoiceHttpBackend(base_url=wrong_type.url).synthesize("x")
    assert excinfo.value.code == "cosyvoice_bad_content_type"

    too_large = media_server(
        lambda path, headers, body: (200, {"Content-Type": "audio/wav"}, wav_bytes())
    )
    with pytest.raises(MediaUnavailable) as excinfo:
        media.CosyVoiceHttpBackend(base_url=too_large.url, max_response_bytes=8).synthesize("x")
    assert excinfo.value.code == "cosyvoice_response_too_large"

    invalid = media_server(
        lambda path, headers, body: (200, {"Content-Type": "audio/wav"}, b"not-a-wav-file")
    )
    with pytest.raises(MediaUnavailable) as excinfo:
        media.CosyVoiceHttpBackend(base_url=invalid.url).synthesize("x")
    assert excinfo.value.code == "cosyvoice_invalid_audio"


def test_cosyvoice_without_base_url_is_explicitly_unavailable():
    status = media.CosyVoiceHttpBackend(base_url="").status()
    assert status.available is False
    assert status.fallback == "browser"
    assert "MEDIA_COSYVOICE_BASE_URL" in status.reason


# --- API wiring ------------------------------------------------------------------------------


def test_api_transcribes_audio_with_configured_local_backend(owner: Account, settings, monkeypatch):
    project_id, meeting, session = recording_with_chunks(owner)
    model = FakeWhisperXModel()
    backend = media.LocalWhisperXBackend(
        model=model, audio_loader=lambda path: Path(path), language="zh"
    )
    settings.set(media_asr_backend="local")
    monkeypatch.setattr(media, "build_asr_backend", lambda _settings: backend)

    response = owner.client.post(
        f"{base(project_id, meeting['id'])}/recording/sessions/{session['id']}/transcribe"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "whisperx"
    assert body["persisted"] == 2
    assert body["diarized"] is True
    assert body["transcript"]["total"] == 2
    first = body["transcript"]["items"][0]
    assert first["text"] == "第一段"
    assert first["source"] == "asr"
    assert first["speaker_id"] is None
    assert first["created_at"].endswith("+00:00")
    assert body["transcript"]["items"][1]["speaker_id"] == "speaker_1"

    saved = owner.client.get(f"{base(project_id, meeting['id'])}/transcript").json()
    assert [(item["text"], item["source"]) for item in saved["items"]] == [
        ("第一段", "asr"),
        ("第二段", "asr"),
    ]
    assert transcript_rows() == 2


def test_api_uses_funasr_http_service_when_configured(owner: Account, settings, media_server):
    project_id, meeting, session = recording_with_chunks(owner, chunks=1)
    server = media_server(
        lambda path, headers, body: (
            200,
            {"Content-Type": "application/json"},
            json.dumps(
                {
                    "language": "zh",
                    "segments": [
                        {"start": 0.0, "end": 2.0, "text": "服务器转写", "speaker": "S1"}
                    ],
                }
            ).encode(),
        )
    )
    settings.set(
        media_asr_backend="funasr",
        media_funasr_base_url=server.url,
        media_funasr_path="/api/v1/asr",
    )

    response = owner.client.post(
        f"{base(project_id, meeting['id'])}/recording/sessions/{session['id']}/transcribe"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "funasr"
    assert body["transcript"]["items"][0]["text"] == "服务器转写"
    assert body["transcript"]["items"][0]["speaker_id"] == "speaker_1"
    assert server.requests[0]["path"] == "/api/v1/asr"


def test_api_disabled_asr_writes_no_fake_transcript(owner: Account, settings):
    project_id, meeting, session = recording_with_chunks(owner, chunks=1)
    settings.set(media_asr_backend="disabled")

    response = owner.client.post(
        f"{base(project_id, meeting['id'])}/recording/sessions/{session['id']}/transcribe"
    )
    assert response.status_code == 503, response.text
    error = response.json()["error"]
    assert error["code"] == "asr_unavailable"
    assert "FunASR" in error["message"]
    transcript = owner.client.get(f"{base(project_id, meeting['id'])}/transcript").json()
    assert transcript["items"] == []
    assert transcript["total"] == 0
    assert transcript_rows() == 0


def test_api_transcribe_requires_active_consent(owner: Account, settings):
    project_id, meeting, session = recording_with_chunks(owner, chunks=1)
    revoked = owner.client.post(
        f"{base(project_id, meeting['id'])}/recording/consent", json={"granted": False}
    )
    assert revoked.status_code == 200
    settings.set(media_asr_backend="disabled")

    response = owner.client.post(
        f"{base(project_id, meeting['id'])}/recording/sessions/{session['id']}/transcribe"
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "consent_revoked"
    assert transcript_rows() == 0


def test_api_transcribe_is_member_only_and_project_scoped(owner: Account):
    project_id, meeting, session = recording_with_chunks(owner, chunks=1)
    viewer = add_member(owner, "viewer")
    outsider = sign_up()
    path = f"{base(project_id, meeting['id'])}/recording/sessions/{session['id']}/transcribe"
    assert viewer.client.post(path).status_code == 403
    assert outsider.client.post(path).status_code == 404


def ask(account: Account, project_id: str, meeting_id: str) -> dict:
    response = account.client.post(
        f"{base(project_id, meeting_id)}/advisor/ask", json={"question": "下周做什么？"}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_api_tts_returns_real_audio_artifact(owner: Account, model_api, settings, media_server):
    project_id, meeting, session = recording_with_chunks(owner, chunks=1)
    added = owner.client.post(
        f"{base(project_id, meeting['id'])}/recording/sessions/{session['id']}/segments",
        json={
            "segments": [
                {
                    "start_ms": 0,
                    "end_ms": 2000,
                    "text": "下周做消融实验。",
                    "speaker_id": "speaker_1",
                    "source": "manual",
                }
            ]
        },
    )
    assert added.status_code == 201, added.text

    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "answer": "下周做消融实验。",
                    "citations": [
                        {"segment_id": 1, "quote": "下周做消融实验。"}
                    ],
                }
            )
        )
    )
    turn = ask(owner, project_id, meeting["id"])

    audio = wav_bytes()
    server = media_server(
        lambda path, headers, body: (200, {"Content-Type": "audio/wav"}, audio)
    )
    settings.set(media_tts_backend="cosyvoice", media_cosyvoice_base_url=server.url)
    response = owner.client.post(
        f"{base(project_id, meeting['id'])}/advisor/turns/{turn['id']}/tts",
        json={"voice": "中文女", "speed": 1.2},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "cosyvoice"
    assert body["content_type"] == "audio/wav"
    assert body["size_bytes"] == len(audio)
    assert body["sha256"] == hashlib.sha256(audio).hexdigest()
    assert body["voice"] == "中文女"
    assert body["speed"] == 1.2
    assert base64.b64decode(body["audio_base64"]) == audio
    form = parse_qs(server.requests[0]["body"].decode())
    assert form["tts_text"] == ["下周做消融实验。"]
    assert form["spk_id"] == ["中文女"]


def test_api_tts_disabled_is_explicit(owner: Account, model_api, settings):
    project_id, meeting, session = recording_with_chunks(owner, chunks=1)
    owner.client.post(
        f"{base(project_id, meeting['id'])}/recording/sessions/{session['id']}/segments",
        json={
            "segments": [
                {
                    "start_ms": 0,
                    "end_ms": 2000,
                    "text": "下周做消融实验。",
                    "speaker_id": "speaker_1",
                    "source": "manual",
                }
            ]
        },
    )
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "answer": "下周做消融实验。",
                    "citations": [],
                }
            )
        )
    )
    turn = ask(owner, project_id, meeting["id"])
    settings.set(media_tts_backend="disabled")

    response = owner.client.post(
        f"{base(project_id, meeting['id'])}/advisor/turns/{turn['id']}/tts", json={}
    )
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "tts_unavailable"
    assert "audio_base64" not in response.json()


def test_tts_turn_is_project_scoped(owner: Account, model_api, settings):
    project_id, meeting, session = recording_with_chunks(owner, chunks=1)
    owner.client.post(
        f"{base(project_id, meeting['id'])}/recording/sessions/{session['id']}/segments",
        json={
            "segments": [
                {
                    "start_ms": 0,
                    "end_ms": 2000,
                    "text": "下周做消融实验。",
                    "speaker_id": "speaker_1",
                    "source": "manual",
                }
            ]
        },
    )
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {"answerable": True, "answer": "下周做消融实验。", "citations": []}
            )
        )
    )
    turn = ask(owner, project_id, meeting["id"])
    other = owner.new_project("Other")["id"]
    response = owner.client.post(
        f"/api/v1/projects/{other}/meetings/{meeting['id']}/advisor/turns/{turn['id']}/tts",
        json={},
    )
    assert response.status_code == 404
