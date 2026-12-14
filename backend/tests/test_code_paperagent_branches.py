"""Branch coverage for ``researchos.code_test`` and ``researchos.paperagent``.

Everything here is deterministic and local: no real socket, no API and no database row is
created. The HTTP bridge and PaperAgent transport are replaced with in-memory objects.
"""

import json
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.error import URLError

import httpx
import pytest
from pydantic import SecretStr

from researchos import code_test, paperagent
from researchos.config import get_settings
from researchos.errors import ApiError

# --- researchos.code_test: pure helpers and the injected HTTP bridge ---------------------


def test_snapshot_files_rejects_oversize_count_and_bytes():
    rows = [
        SimpleNamespace(path=f"f{i}.py", content="")
        for i in range(code_test.MAX_SNAPSHOT_FILES + 1)
    ]
    with pytest.raises(ApiError) as exc:
        code_test.snapshot_files(rows)
    assert (exc.value.status, exc.value.code) == (422, "code_test_snapshot_too_large")
    assert exc.value.details == {"files": 501, "limit": code_test.MAX_SNAPSHOT_FILES}

    big = "x" * (code_test.MAX_SNAPSHOT_BYTES + 1)
    with pytest.raises(ApiError) as exc:
        code_test.snapshot_files([SimpleNamespace(path="big.bin", content=big)])
    assert exc.value.details == {"bytes": len(big), "limit": code_test.MAX_SNAPSHOT_BYTES}

    files, total = code_test.snapshot_files([SimpleNamespace(path="a.py", content="hé")])
    assert files == ({"path": "a.py", "content": "hé"},)
    assert total == len("hé".encode())


def test_log_parsing_and_failed_case_branches():
    cargo = "test result: ok. 3 passed; 1 failed; 2 ignored; 0 measured; 0 filtered out\n"
    assert code_test.parse_counts(cargo, "cargo_test") == {"passed": 3, "failed": 1, "skipped": 2}
    assert set(code_test.parse_counts("test result: crashed", "cargo_test").values()) == {None}
    go = "--- PASS: TestA\n--- PASS: TestB\n--- FAIL: TestC\n--- SKIP: TestD\n"
    assert code_test.parse_counts(go, "go_test") == {"passed": 2, "failed": 1, "skipped": 1}
    assert set(code_test.parse_counts("no markers", "go_test").values()) == {None}

    log = (
        "FAILED tests/a.py::test_a\n"
        "FAILED tests/a.py::test_a\n"
        "FAILED tests/b.py::test_b - assert 1 == 2\n"
    )
    assert code_test.parse_failed_cases(log, "pytest") == [
        "tests/a.py::test_a",
        "tests/b.py::test_b",
    ]
    many = "\n".join(f"FAILED tests/t{i}.py::test_{i}" for i in range(55))
    capped = code_test.parse_failed_cases(many, "pytest")
    assert len(capped) == code_test.MAX_FAILED_CASES
    assert capped[-1] == "tests/t49.py::test_49"

    assert code_test.clean_failed_cases(None) == []
    assert code_test.clean_failed_cases("not-a-list") == []
    assert code_test.clean_failed_cases(("a",)) == ["a"]
    assert code_test.clean_failed_cases([1, None, "  ", "dup", "dup", "x" * 400]) == [
        "dup", "x" * code_test.MAX_CASE_CHARS
    ]
    assert len(code_test.clean_failed_cases([f"case-{i}" for i in range(55)])) == 50


@contextmanager
def _http_response(payload):
    yield SimpleNamespace(read=lambda size: payload[:size])


class _FakeUrl:
    def __init__(self, payload: bytes, exc: Exception | None = None):
        self._payload = payload
        self._exc = exc

    def __call__(self, request, timeout):
        if self._exc is not None:
            raise self._exc
        return _http_response(self._payload)


def _run_http(monkeypatch, *, payload=None, raw=None, exc=None, timeout=120):
    data = raw if raw is not None else json.dumps(payload or {}).encode("utf-8")
    monkeypatch.setattr(code_test, "urlopen", _FakeUrl(data, exc))
    job = code_test.CodeTestJob(
        uuid.uuid4(), uuid.uuid4(), "commit", "python", "pytest", "pytest -q", timeout
    )
    return code_test.HttpCodeTestRunner("http://bridge/", "tok", "bridge-runner").run(job)


def test_http_runner_contract_and_error_mapping(monkeypatch):
    captured = {}
    payload = {
        "status": "failed", "exit_code": 1, "duration_ms": 12,
        "passed": 2, "failed": 1, "skipped": 0,
        "log": "2 failed, 1 passed in 0.1s",
        "failed_cases": [None, " clean ", "clean", "x" * 400],
        "error_code": "e" * 80, "error_message": "m" * 600,
    }

    def fake(request, timeout):
        captured.update(request=request, timeout=timeout)
        return _http_response(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(code_test, "urlopen", fake)
    job = code_test.CodeTestJob(
        uuid.uuid4(), uuid.uuid4(), "commit", "python", "pytest", "pytest -q", 120,
        ({"path": "a.py", "content": "x"},),
    )
    out = code_test.HttpCodeTestRunner("http://bridge/", "tok", "r" * 100).run(job)
    assert captured["timeout"] == 125
    assert captured["request"].full_url == "http://bridge/test-runs"
    assert captured["request"].get_header("Authorization") == "Bearer tok"
    sent = json.loads(captured["request"].data)
    assert sent["kind"] == "code_test" and sent["files"] == [{"path": "a.py", "content": "x"}]
    assert sent["command"] == {"label": "pytest", "text": "pytest -q"}
    assert out.status == "failed" and (out.exit_code, out.duration_ms) == (1, 12)
    assert (out.passed, out.failed, out.skipped) == (2, 1, 0)
    assert out.failed_cases == ("clean", "x" * code_test.MAX_CASE_CHARS)
    assert len(out.error_code) == 64 and len(out.error_message) == 500

    for exc in (TimeoutError(), URLError(TimeoutError())):
        with pytest.raises(code_test.CodeTestTimeout) as err:
            _run_http(monkeypatch, exc=exc)
        assert str(err.value) == code_test.TIMEOUT_MESSAGE
    for exc in (OSError("down"), URLError(OSError("down"))):
        with pytest.raises(code_test.CodeTestRunnerError) as err:
            _run_http(monkeypatch, exc=exc)
        assert str(err.value) == code_test.RUNNER_ERROR_MESSAGE
    with pytest.raises(code_test.CodeTestRunnerError) as err:
        _run_http(monkeypatch, raw=b"x" * (code_test.MAX_RESPONSE_BYTES + 1))
    assert "too large" in str(err.value)
    for raw, message in (
        (b"not json", "not valid JSON"),
        (b"[]", "not a JSON object"),
        (b'{"status": "weird"}', "unknown status"),
        (b'{"status": "succeeded", "log": 5}', "log is not text"),
    ):
        with pytest.raises(code_test.CodeTestRunnerError) as err:
            _run_http(monkeypatch, raw=raw)
        assert message in str(err.value)


def test_get_adapter_requires_a_configured_endpoint(settings):
    settings.set(code_test_runner_url="   ", code_test_runner_token=SecretStr(""))
    assert code_test.get_adapter(get_settings()) is None
    settings.set(
        code_test_runner_url="http://bridge/",
        code_test_runner_token=SecretStr("tok"),
        code_test_runner_name="n" * 80,
    )
    adapter = code_test.get_adapter(get_settings())
    assert isinstance(adapter, code_test.HttpCodeTestRunner) and adapter.name == "n" * 64


# --- researchos.paperagent: error helpers and transport seams ---------------------------


def _pa(**over):
    values = dict(
        paperagent_base_url="http://pa.invalid", paperagent_timeout_seconds=1.0,
        paperagent_email="", paperagent_password="", paperagent_token="",
        paperagent_username="ResearchOS", paperagent_auto_register=False,
    )
    values.update(over)
    return paperagent.PaperAgentClient(SimpleNamespace(**values))


def test_error_detail_helpers_are_bounded_and_structured():
    assert paperagent._clean_detail({"a": 1}) == '{"a": 1}'
    assert paperagent._clean_detail(["x"]) == '["x"]'
    assert paperagent._clean_detail("a\x00b\n") == "a b"
    assert paperagent._clean_detail("z" * 600) == "z" * paperagent.MAX_ERROR_DETAIL
    assert paperagent._parse_detail(b"not json\x00") == "not json"
    assert paperagent._parse_detail(b'["x"]') == '["x"]'
    assert paperagent._parse_detail(b'{"detail": " boom \\u0001 "}') == "boom"
    assert paperagent._parse_detail(b'{"detail": " boom \x01 "}') == '{"detail": " boom   "}'
    assert paperagent._parse_detail(b'{"message": "msg"}') == "msg"
    assert paperagent._parse_detail(b'{"other": 1}') == '{"other": 1}'


def test_error_maps_unreadable_body_and_attachment_conflict():
    def unreadable():
        raise RuntimeError("stream closed")

    err = _pa()._error(SimpleNamespace(status_code=500, read=unreadable), path="/api/x")
    assert err.code == "paperagent_http_error" and err.upstream_status == 500
    assert err.details == {"upstream_status": 500, "path": "/api/x"}

    conflict = SimpleNamespace(
        status_code=409, read=lambda: '{"detail": "已经存在"}'.encode()
    )
    err = _pa()._error(conflict, path="/api/works/w1/attachment")
    assert (err.code, err.message) == ("paperagent_attachment_exists", "已经存在")

    err = _pa()._error(SimpleNamespace(status_code=409, read=lambda: b""), path="/other")
    assert err.code == "paperagent_http_error"
    assert err.message == "PaperAgent returned HTTP 409"


class _Body:
    def __init__(self, status=200, headers=None, chunks=(), body=b""):
        self.status_code = status
        self.headers = headers or {}
        self.is_success = status < 400
        self._chunks = list(chunks)
        self._body = body

    def iter_bytes(self):
        yield from self._chunks

    def read(self):
        return self._body


@contextmanager
def _stream_ctx(response):
    yield response


class _FakeClient:
    def __init__(self, response=None, exc=None):
        self._response = response
        self._exc = exc

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def stream(self, method, path, headers=None):
        if self._exc is not None:
            raise self._exc
        return _stream_ctx(self._response)


def _stream_client(response=None, exc=None):
    client = _pa(paperagent_token="tok")
    client._http = lambda: _FakeClient(response, exc)
    return client


def test_stream_handles_missing_oversize_and_transport_errors():
    with pytest.raises(paperagent.PaperAgentError) as err:
        _stream_client(_Body(status=404))._stream("/f", max_bytes=10, allow_missing=True)
    assert (err.value.code, err.value.upstream_status) == ("paperagent_output_not_found", 404)

    with pytest.raises(paperagent.PaperAgentError) as err:
        _stream_client(_Body(status=500, body=b'{"detail": "down"}'))._stream("/f", max_bytes=10)
    assert (err.value.code, err.value.message) == ("paperagent_http_error", "down")

    declared = _Body(status=200, headers={"content-length": "999"}, chunks=[b"x"])
    with pytest.raises(paperagent.PaperAgentError) as err:
        _stream_client(declared)._stream("/f", max_bytes=10)
    assert err.value.code == "paperagent_response_too_large"
    assert "file exceeds 10 bytes" in err.value.message

    chunked = _Body(status=200, chunks=[b"123456", b"7890"])
    with pytest.raises(paperagent.PaperAgentError) as err:
        _stream_client(chunked)._stream("/f", max_bytes=5)
    assert err.value.code == "paperagent_response_too_large"

    with pytest.raises(paperagent.PaperAgentError) as err:
        _stream_client(exc=httpx.ConnectError("down"))._stream("/f", max_bytes=10)
    assert err.value.code == "paperagent_unreachable"


def test_login_registration_and_auto_register_branches():
    with pytest.raises(paperagent.PaperAgentError) as err:
        _pa()._login()
    assert err.value.code == "paperagent_auth_failed"
    assert err.value.message == "PaperAgent email and password are not configured"

    client = _pa(paperagent_email="a@b.c", paperagent_password="pw")

    def bad_json():
        raise ValueError("nope")

    client._request = lambda *a, **k: SimpleNamespace(json=bad_json)
    with pytest.raises(paperagent.PaperAgentError) as err:
        client._login()
    assert err.value.code == "paperagent_protocol_error"
    assert err.value.message == "PaperAgent login response was not valid JSON"

    client._request = lambda *a, **k: SimpleNamespace(json=lambda: {})
    with pytest.raises(paperagent.PaperAgentError) as err:
        client._login()
    assert err.value.message == "PaperAgent login did not return an access token"

    client._request = lambda *a, **k: SimpleNamespace(json=lambda: {"access_token": "tok"})
    assert client._ensure_token() == "tok"

    reg = _pa(paperagent_email="new@example.com", paperagent_password="pw")
    seen = []
    reg._request = lambda method, path, **kw: seen.append((method, path, kw)) or object()
    reg._register()
    assert seen[0][0:2] == ("POST", "/auth/register") and seen[0][2]["auth"] is False
    assert seen[0][2]["json"] == {
        "email": "new@example.com", "password": "pw", "username": "ResearchOS"
    }
    for code in ("paperagent_http_error", "paperagent_auth_failed"):
        def known(*a, code=code, **k):
            raise paperagent.PaperAgentError(code, "known")

        reg._request = known
        assert reg._register() is None

    def fatal(*a, **k):
        raise paperagent.PaperAgentError("paperagent_unreachable", "no")

    reg._request = fatal
    with pytest.raises(paperagent.PaperAgentError) as err:
        reg._register()
    assert err.value.code == "paperagent_unreachable"

    auto = _pa(paperagent_email="x@y.z", paperagent_password="pw", paperagent_auto_register=True)
    calls, state = [], {"first": True}

    def login():
        calls.append("login")
        if state["first"]:
            state["first"] = False
            raise paperagent.PaperAgentError("paperagent_auth_failed", "nope")
        auto._token = "auto-token"

    auto._login = login
    auto._register = lambda: calls.append("register")
    assert auto._ensure_token() == "auto-token"
    assert calls == ["login", "register", "login"]

    stopped = _pa(
        paperagent_email="x@y.z", paperagent_password="pw", paperagent_auto_register=False
    )

    def refuse():
        raise paperagent.PaperAgentError("paperagent_auth_failed", "nope")

    stopped._login = refuse
    with pytest.raises(paperagent.PaperAgentError) as err:
        stopped._ensure_token()
    assert err.value.code == "paperagent_auth_failed"
