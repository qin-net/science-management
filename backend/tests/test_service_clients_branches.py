"""Deterministic branch coverage for the optional external-service clients.

Every test here fakes its transport: in-memory ``httpx`` handlers, fake SDK objects and fake
websocket sockets. Nothing opens a socket or needs a running GROBID, Keycloak, MLflow or
Jupyter service. Each test is independent and safe to run in any order.
"""

import base64
import hashlib
import json
import os
import threading
import time
import uuid
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from researchos import grobid, jupyter_runner, mlflow_tracking, oidc, runner
from researchos.config import get_settings
from researchos.errors import ApiError

# ---------------------------------------------------------------------------
# GROBID: HTTP streaming, size/status mapping and TEI normalisation edges
# ---------------------------------------------------------------------------


class _GrobidStream:
    def __init__(self, status_code=200, chunks=(), error=None):
        self.status_code = status_code
        self._chunks = list(chunks)
        self._error = error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        if self._error is not None:
            raise self._error
        yield from self._chunks


class _GrobidClient:
    def __init__(self, response=None, fail=None, **_kwargs):
        self.response = response
        self.fail = fail
        self.calls = []

    def __enter__(self):
        if self.fail == "enter":
            raise OSError("boom")
        return self

    def __exit__(self, *exc):
        return False

    def stream(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.fail == "stream":
            raise httpx.ConnectError("boom")
        return self.response


def _patch_grobid_http(monkeypatch, *, response=None, fail=None):
    holder = {}

    def factory(**kwargs):
        client = _GrobidClient(response, fail=fail, **kwargs)
        holder["client"] = client
        return client

    monkeypatch.setattr(grobid.httpx, "Client", factory)
    return holder


def _pdf(tmp_path):
    path = tmp_path / "paper.pdf"
    path.write_bytes(b"%PDF-1.7 test payload")
    return path


def test_grobid_fetch_requires_configuration_and_rejects_empty_body(
    settings, tmp_path, monkeypatch
):
    settings.set(grobid_base_url="")
    with pytest.raises(grobid.GrobidError):
        grobid.fetch_tei(get_settings(), _pdf(tmp_path))

    settings.set(grobid_base_url="http://grobid.test")
    _patch_grobid_http(monkeypatch, response=_GrobidStream(chunks=[]))
    with pytest.raises(grobid.GrobidError, match="empty"):
        grobid.fetch_tei(get_settings(), _pdf(tmp_path))


def test_grobid_fetch_maps_status_size_and_transport_failures(
    settings, tmp_path, monkeypatch
):
    settings.set(grobid_base_url="http://grobid.test", grobid_timeout_seconds=1)
    path = _pdf(tmp_path)

    _patch_grobid_http(monkeypatch, response=_GrobidStream(status_code=503))
    with pytest.raises(grobid.GrobidError, match="HTTP 503"):
        grobid.fetch_tei(get_settings(), path)

    _patch_grobid_http(
        monkeypatch,
        response=_GrobidStream(chunks=[b"x" * (grobid.MAX_TEI_BYTES + 1)]),
    )
    with pytest.raises(grobid.GrobidError, match="too large"):
        grobid.fetch_tei(get_settings(), path)

    for fail in ("stream", "enter"):
        _patch_grobid_http(monkeypatch, fail=fail)
        with pytest.raises(grobid.GrobidError, match="unreachable"):
            grobid.fetch_tei(get_settings(), path)


def test_grobid_fetch_builds_url_and_returns_streamed_body(settings, tmp_path, monkeypatch):
    settings.set(grobid_base_url="http://grobid.test/", grobid_timeout_seconds=2)
    holder = _patch_grobid_http(
        monkeypatch, response=_GrobidStream(chunks=[b"<TEI>", b"</TEI>"])
    )

    body = grobid.fetch_tei(get_settings(), _pdf(tmp_path))

    assert body == b"<TEI></TEI>"
    method, url, request_kwargs = holder["client"].calls[0]
    assert method == "POST"
    assert url == "http://grobid.test/api/processFulltextDocument"
    assert request_kwargs["headers"] == {"Accept": "application/xml"}
    assert request_kwargs["data"]["consolidateHeader"] == "1"
    assert request_kwargs["files"]["input"][2] == "application/pdf"


def test_grobid_parse_rejects_oversized_and_normalises_flat_variants():
    with pytest.raises(grobid.GrobidError, match="too large"):
        grobid.parse_tei(b"x" * (grobid.MAX_TEI_BYTES + 1))

    payload = (
        b'<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><back><div><listBibl>'
        b"<biblStruct><monogr><title>Only monograph</title></monogr>"
        b"<author>Some Organization</author>"
        b'<ptr target="https://doi.org/10.5555/ABC.9."/>'
        b'<imprint><date when="2021"/></imprint></biblStruct>'
        b"<bibl></bibl>"
        b"<bibl><title>Fallback title</title></bibl>"
        b"</listBibl></div></back></text></TEI>"
    )

    references = grobid.parse_tei(payload)

    assert len(references) == 2
    first = references[0]
    assert first.title == "Only monograph"
    assert first.authors == ["Some Organization"]
    assert first.doi == "10.5555/ABC.9"
    assert first.year == 2021
    assert references[1].raw_text == "Fallback title"


def test_grobid_parse_skips_the_same_element_yielded_twice(monkeypatch):
    from defusedxml import ElementTree as DefusedElementTree

    payload = (
        b'<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><back><div><listBibl>'
        b"<bibl><title>Once</title></bibl>"
        b"</listBibl></div></back></text></TEI>"
    )
    root = DefusedElementTree.fromstring(payload)
    bibl = next(element for element in root.iter() if element.tag.endswith("bibl"))

    class _Twice:
        def iter(self):
            yield from root.iter()
            yield bibl

    monkeypatch.setattr(grobid.ET, "fromstring", lambda _payload: _Twice())

    assert len(grobid.parse_tei(b"ignored")) == 1


# ---------------------------------------------------------------------------
# OIDC: discovery, JWKS, token exchange, state/PKCE helpers and algorithm gate
# ---------------------------------------------------------------------------


def _patch_oidc_http(monkeypatch, handler):
    def factory(**_kwargs):
        return httpx.Client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(oidc, "http_client", factory)


def _oidc_metadata(issuer):
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/auth",
        "token_endpoint": f"{issuer}/token",
        "jwks_uri": f"{issuer}/certs",
    }


def test_oidc_discover_rejects_misconfiguration_and_bad_responses(monkeypatch):
    with pytest.raises(ApiError) as raised:
        oidc.discover("   ")
    assert raised.value.status == 503
    assert raised.value.code == "oidc_misconfigured"

    def unreachable(_request):
        raise httpx.ConnectError("down")

    _patch_oidc_http(monkeypatch, unreachable)
    with pytest.raises(ApiError) as raised:
        oidc.discover("https://idp.test/realms/r")
    assert raised.value.code == "oidc_discovery_unavailable"

    _patch_oidc_http(monkeypatch, lambda _request: httpx.Response(500))
    with pytest.raises(ApiError) as raised:
        oidc.discover("https://idp.test/realms/r")
    assert raised.value.code == "oidc_discovery_unavailable"

    _patch_oidc_http(
        monkeypatch, lambda _request: httpx.Response(200, content=b"not json")
    )
    with pytest.raises(ApiError) as raised:
        oidc.discover("https://idp.test/realms/r")
    assert raised.value.code == "oidc_discovery_invalid"

    _patch_oidc_http(
        monkeypatch, lambda _request: httpx.Response(200, json=["not", "an", "object"])
    )
    with pytest.raises(ApiError) as raised:
        oidc.discover("https://idp.test/realms/r")
    assert raised.value.code == "oidc_discovery_invalid"


def test_oidc_discover_validates_issuer_endpoints_and_builds_authorization_url(monkeypatch):
    issuer = "http://127.0.0.1:8080/realms/test"
    metadata = _oidc_metadata(issuer)

    _patch_oidc_http(
        monkeypatch,
        lambda _request: httpx.Response(
            200, json={**metadata, "issuer": "https://other.test/realms/test"}
        ),
    )
    with pytest.raises(ApiError) as raised:
        oidc.discover(issuer)
    assert raised.value.code == "oidc_discovery_invalid"

    missing = dict(metadata)
    missing.pop("jwks_uri")
    _patch_oidc_http(monkeypatch, lambda _request: httpx.Response(200, json=missing))
    with pytest.raises(ApiError) as raised:
        oidc.discover(issuer)
    assert raised.value.code == "oidc_discovery_invalid"

    insecure = {**metadata, "jwks_uri": "http://idp.test/certs"}
    _patch_oidc_http(monkeypatch, lambda _request: httpx.Response(200, json=insecure))
    with pytest.raises(ApiError) as raised:
        oidc.discover(issuer)
    assert raised.value.code == "oidc_discovery_invalid"

    _patch_oidc_http(monkeypatch, lambda _request: httpx.Response(200, json=metadata))
    assert oidc.discover(issuer) == metadata

    with pytest.raises(ApiError) as raised:
        oidc._require_secure_endpoint("http://idp.test/token", "token_endpoint")
    assert raised.value.code == "oidc_discovery_invalid"
    oidc._require_secure_endpoint("https://idp.test/token", "token_endpoint")
    oidc._require_secure_endpoint("http://localhost:8080/token", "token_endpoint")

    common = {
        "client_id": "researchos",
        "redirect_uri": "http://app.test/callback",
        "scopes": "openid profile email",
        "state": "state-1",
        "nonce": "nonce-1",
        "challenge": "challenge-1",
    }
    with_query = oidc.authorization_url(
        {"authorization_endpoint": "https://idp.test/auth?realm=researchos"}, **common
    )
    assert "&response_type=code" in with_query
    query = parse_qs(urlsplit(with_query).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["client_id"] == ["researchos"]

    plain = oidc.authorization_url(
        {"authorization_endpoint": "https://idp.test/auth"}, **common
    )
    assert "?response_type=code" in plain


def test_oidc_fetch_jwks_maps_failures_and_returns_keys(monkeypatch):
    def unreachable(_request):
        raise httpx.ConnectError("down")

    _patch_oidc_http(monkeypatch, unreachable)
    with pytest.raises(ApiError) as raised:
        oidc._fetch_jwks("https://idp.test/certs")
    assert raised.value.code == "oidc_jwks_unavailable"

    _patch_oidc_http(monkeypatch, lambda _request: httpx.Response(503))
    with pytest.raises(ApiError) as raised:
        oidc._fetch_jwks("https://idp.test/certs")
    assert raised.value.code == "oidc_jwks_unavailable"

    _patch_oidc_http(
        monkeypatch, lambda _request: httpx.Response(200, content=b"not json")
    )
    with pytest.raises(ApiError) as raised:
        oidc._fetch_jwks("https://idp.test/certs")
    assert raised.value.code == "oidc_jwks_invalid"

    _patch_oidc_http(
        monkeypatch, lambda _request: httpx.Response(200, json={"keys": "bad"})
    )
    with pytest.raises(ApiError) as raised:
        oidc._fetch_jwks("https://idp.test/certs")
    assert raised.value.code == "oidc_jwks_invalid"

    _patch_oidc_http(
        monkeypatch, lambda _request: httpx.Response(200, json={"keys": []})
    )
    assert oidc._fetch_jwks("https://idp.test/certs") == {"keys": []}


class _TokenClient:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.closed = False

    def fetch_token(self, *_args, **_kwargs):
        if self.error is not None:
            raise self.error
        return self.result

    def close(self):
        self.closed = True


def test_oidc_exchange_code_maps_failures_and_requires_id_token(monkeypatch):
    metadata = {"token_endpoint": "https://idp.test/token"}
    arguments = {
        "code": "code-1",
        "redirect_uri": "http://app.test/callback",
        "verifier": "verifier-1",
        "client_id": "researchos",
        "client_secret": "secret",
    }

    for error in (ValueError("bad"), httpx.ConnectError("down"), KeyError("missing")):
        client = _TokenClient(error=error)
        monkeypatch.setattr(oidc, "oauth_client", lambda *_a, client=client, **_kwargs: client)
        with pytest.raises(ApiError) as raised:
            oidc.exchange_code(metadata, **arguments)
        assert raised.value.status == 400
        assert raised.value.code == "oidc_token_exchange_failed"
        assert client.closed is True

    client = _TokenClient(result={"access_token": "not-an-id-token"})
    monkeypatch.setattr(oidc, "oauth_client", lambda **_kwargs: client)
    with pytest.raises(ApiError) as raised:
        oidc.exchange_code(metadata, **arguments)
    assert raised.value.code == "oidc_token_exchange_failed"
    assert client.closed is True

    client = _TokenClient(result={"id_token": "signed-token"})
    monkeypatch.setattr(oidc, "oauth_client", lambda **_kwargs: client)
    assert oidc.exchange_code(metadata, **arguments) == {"id_token": "signed-token"}
    assert client.closed is True


def test_oidc_state_pkce_helpers_and_algorithm_screening(monkeypatch):
    assert oidc.new_state()
    assert oidc.new_nonce()
    verifier = oidc.new_code_verifier()
    assert 43 <= len(verifier) <= 128

    def encoded(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    assert oidc._reject_unsupported_algorithm(encoded(b'{"alg":"RS256"}') + ".sig") is None
    for header in (b'{"alg":"none"}', b'{"alg":"HS256"}', b"[1, 2]"):
        with pytest.raises(ApiError) as raised:
            oidc._reject_unsupported_algorithm(encoded(header) + ".sig")
        assert raised.value.status == 401
        assert raised.value.code == "oidc_id_token_invalid"

    with pytest.raises(ApiError) as raised:
        oidc._reject_unsupported_algorithm(encoded(b"\xff\xff") + ".sig")
    assert raised.value.status == 401

    pytest.importorskip("authlib")
    expected = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    assert oidc.code_challenge(verifier) == expected

    http = oidc.http_client(timeout=1.0)
    http.close()
    oauth = oidc.oauth_client(timeout=1.0)
    oauth.close()


# ---------------------------------------------------------------------------
# MLflow: URI redaction, guard/parameter helpers and SDK failure mapping
# ---------------------------------------------------------------------------


def _install_mlflow_client(monkeypatch, client):
    monkeypatch.setattr(
        mlflow_tracking,
        "_import_mlflow",
        lambda: (SimpleNamespace(), lambda **_kwargs: client),
    )


def _install_mlflow_failure(monkeypatch):
    def factory(**_kwargs):
        raise RuntimeError("sdk exploded")

    monkeypatch.setattr(
        mlflow_tracking, "_import_mlflow", lambda: (SimpleNamespace(), factory)
    )


class _MlflowClient:
    def __init__(self, experiment=None, runs=(), error=None):
        self.experiment = experiment
        self.runs = list(runs)
        self.error = error

    def get_experiment_by_name(self, _name):
        if self.error is not None:
            raise self.error
        return self.experiment

    def search_runs(self, **_kwargs):
        return list(self.runs)

    def create_experiment(self, _name):
        return "created-experiment"


def test_mlflow_safe_uri_redacts_credentials_and_sensitive_query():
    assert mlflow_tracking._safe_uri("") == ""
    assert mlflow_tracking._safe_uri("http://[::1") == ""

    redacted = mlflow_tracking._safe_uri(
        "https://user:pass@mlflow.example:8443/path"
        "?token=abc&plain=1&password=x&sig=y#frag"
    )
    assert redacted == (
        "https://mlflow.example:8443/path"
        "?token=***&plain=1&password=***&sig=***#frag"
    )


def test_mlflow_guard_local_store_and_param_value_branches(settings, monkeypatch):
    settings.set(mlflow_enabled=True, mlflow_tracking_uri="   ")
    state, context = mlflow_tracking._guard(get_settings())
    assert state["status"] == "unavailable"
    assert context is None

    monkeypatch.delenv("MLFLOW_ALLOW_FILE_STORE", raising=False)
    mlflow_tracking._allow_local_file_store("http://[::1")
    assert "MLFLOW_ALLOW_FILE_STORE" not in os.environ
    mlflow_tracking._allow_local_file_store("file:///tmp/mlruns")
    assert os.environ["MLFLOW_ALLOW_FILE_STORE"] == "true"

    assert mlflow_tracking._param_value(True) == "true"
    assert mlflow_tracking._param_value(False) == "false"
    assert mlflow_tracking._param_value(None) == ""
    assert mlflow_tracking._param_value("text") == "text"
    assert mlflow_tracking._param_value(3) == "3"
    assert json.loads(mlflow_tracking._param_value({"b": 1, "a": [2]})) == {
        "a": [2],
        "b": 1,
    }


def test_mlflow_ui_url_rejects_invalid_and_non_http_uris(settings):
    settings.set(mlflow_tracking_uri="http://[::1")
    assert mlflow_tracking._ui_url(get_settings(), "1", "run-1") is None

    settings.set(mlflow_tracking_uri="file:///tmp/mlruns")
    assert mlflow_tracking._ui_url(get_settings(), "1", "run-1") is None

    settings.set(mlflow_tracking_uri="https://mlflow.example/")
    assert mlflow_tracking._ui_url(get_settings(), "7", "run-7") == (
        "https://mlflow.example/#/experiments/7/runs/run-7"
    )


def test_mlflow_discover_reports_not_logged_and_unavailable(settings, monkeypatch):
    settings.set(mlflow_enabled=True, mlflow_tracking_uri="http://mlflow.test")

    _install_mlflow_client(
        monkeypatch,
        _MlflowClient(experiment=SimpleNamespace(experiment_id="1"), runs=[]),
    )
    state = mlflow_tracking.eval_run_state(get_settings(), "missing")
    assert state["status"] == "not_logged"
    assert state["run_id"] is None

    _install_mlflow_client(monkeypatch, _MlflowClient(experiment=None))
    assert mlflow_tracking.eval_run_state(get_settings(), "missing")["status"] == "not_logged"

    _install_mlflow_client(monkeypatch, _MlflowClient(error=RuntimeError("boom")))
    state = mlflow_tracking.eval_run_state(get_settings(), "missing")
    assert state["status"] == "unavailable"
    assert state["run_id"] is None


def test_mlflow_log_eval_report_returns_existing_run_and_maps_sdk_errors(
    settings, monkeypatch
):
    settings.set(mlflow_enabled=True, mlflow_tracking_uri="https://mlflow.example")
    info = SimpleNamespace(
        experiment_id="exp-1",
        run_id="run-1",
        run_name="eval-1",
        artifact_uri="file:///artifacts/run-1",
    )
    _install_mlflow_client(
        monkeypatch,
        _MlflowClient(
            experiment=SimpleNamespace(experiment_id="exp-1"),
            runs=[SimpleNamespace(info=info)],
        ),
    )

    state = mlflow_tracking.log_eval_report(
        get_settings(), project_id="project", eval_run_id="same", report={}
    )
    assert state["status"] == "logged"
    assert state["run_id"] == "run-1"
    assert state["ui_url"] == "https://mlflow.example/#/experiments/exp-1/runs/run-1"

    _install_mlflow_failure(monkeypatch)
    state = mlflow_tracking.log_eval_report(
        get_settings(), project_id="project", eval_run_id="same", report={}
    )
    assert state["status"] == "unavailable"
    assert state["run_id"] is None


def test_mlflow_experiment_helpers_and_log_run_branches(settings, monkeypatch):
    params = mlflow_tracking._experiment_params(
        {
            "title": "trial",
            "dataset_input_id": "dataset-1",
            "environment_input_id": "environment-1",
        }
    )
    assert params["dataset_input_id"] == "dataset-1"
    assert params["environment_input_id"] == "environment-1"

    metrics = mlflow_tracking._experiment_metrics(
        {
            "metrics": [
                {"name": "broken", "value": object()},
                {"name": "missing"},
                {"name": "accuracy", "unit": "%", "value": "1.5"},
            ]
        }
    )
    assert metrics == {mlflow_tracking._metric_key("accuracy", "%"): 1.5}

    settings.set(mlflow_enabled=True, mlflow_tracking_uri="http://mlflow.test")
    info = SimpleNamespace(
        experiment_id="exp-2",
        run_id="run-2",
        run_name="experiment-2",
        artifact_uri="file:///artifacts/run-2",
    )
    _install_mlflow_client(
        monkeypatch,
        _MlflowClient(
            experiment=SimpleNamespace(experiment_id="exp-2"),
            runs=[SimpleNamespace(info=info)],
        ),
    )
    state = mlflow_tracking.log_experiment_run(
        get_settings(),
        project_id="project",
        run_id="same",
        record={"outcome": "completed"},
    )
    assert state["status"] == "logged"
    assert state["run_id"] == "run-2"

    _install_mlflow_failure(monkeypatch)
    state = mlflow_tracking.log_experiment_run(
        get_settings(), project_id="project", run_id="same", record={}
    )
    assert state["status"] == "unavailable"
    assert state["run_id"] is None


# ---------------------------------------------------------------------------
# Jupyter: REST/websocket error mapping, output bounds and adapter limits
# ---------------------------------------------------------------------------


class _FakeHTTPResponse:
    def __init__(self, status=200, json_data=None, content=None, json_error=None):
        self.status_code = status
        if content is None:
            content = json.dumps(json_data).encode() if json_data is not None else b""
        self.content = content
        self._json_data = json_data
        self._json_error = json_error

    def json(self):
        if self._json_error is not None:
            raise self._json_error
        return self._json_data


class _FakeHTTPClient:
    def __init__(self, handler):
        self._handler = handler

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def request(self, method, url, **kwargs):
        return self._handler(method, url, **kwargs)


def _patch_jupyter_http(monkeypatch, handler):
    monkeypatch.setattr(
        jupyter_runner.httpx, "Client", lambda **_kwargs: _FakeHTTPClient(handler)
    )


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _RecordSocket:
    def __init__(self, messages=(), error=None, enter_error=None, send_error=None):
        self.messages = list(messages)
        self.error = error
        self.enter_error = enter_error
        self.send_error = send_error

    def __enter__(self):
        if self.enter_error is not None:
            raise self.enter_error
        return self

    def __exit__(self, *exc):
        return False

    def send(self, _raw):
        if self.send_error is not None:
            raise self.send_error

    def recv(self, timeout=None):
        if self.messages:
            item = self.messages.pop(0)
            if isinstance(item, BaseException):
                raise item
            return json.dumps(item) if isinstance(item, dict) else item
        if self.error is not None:
            raise self.error
        raise TimeoutError("no message")


def _patch_websocket(monkeypatch, socket):
    monkeypatch.setattr("websockets.sync.client.connect", lambda *_a, **_k: socket)


def _jupyter_server(max_output=1000):
    return jupyter_runner.JupyterServerClient(
        "http://jupyter.test", "token", 0.5, "python3", max_output
    )


def test_jupyter_output_buffer_and_bounded_json_branches():
    buffer = jupyter_runner._OutputBuffer(10)
    buffer.append(None)
    buffer.append(["ab", "cd"])
    buffer.append(123)
    buffer.append("\x00")
    assert buffer.result() == "abcd"

    with pytest.raises(jupyter_runner.JupyterError):
        jupyter_runner._bounded_json(
            _FakeHTTPResponse(content=b"x" * (jupyter_runner.MAX_RESPONSE_BYTES + 1))
        )
    with pytest.raises(jupyter_runner.JupyterError):
        jupyter_runner._bounded_json(_FakeHTTPResponse(json_error=ValueError("bad")))
    assert jupyter_runner._bounded_json(_FakeHTTPResponse(json_data={"ok": True})) == {
        "ok": True
    }


def test_jupyterhub_client_lookups_and_url_resolution(monkeypatch):
    hub = jupyter_runner.JupyterHubClient(
        "http://hub.test:8000/hub/api", "", "token", "alice", 1.0, 1.0, 0.05
    )
    assert hub._public == "http://hub.test:8000"
    assert hub.absolute_url(None) is None
    assert hub.absolute_url("https://elsewhere.test/user/") == "https://elsewhere.test/user"
    assert hub.absolute_url("/user/alice/") == "http://hub.test:8000/user/alice"

    _patch_jupyter_http(monkeypatch, lambda *_a, **_k: _FakeHTTPResponse(status=404))
    assert hub.user() is None

    _patch_jupyter_http(monkeypatch, lambda *_a, **_k: _FakeHTTPResponse(status=500))
    with pytest.raises(jupyter_runner.JupyterError):
        hub.user()

    _patch_jupyter_http(
        monkeypatch, lambda *_a, **_k: _FakeHTTPResponse(json_data=[1, 2])
    )
    with pytest.raises(jupyter_runner.JupyterError):
        hub.user()

    def unreachable(*_args, **_kwargs):
        raise httpx.ConnectError("down")

    _patch_jupyter_http(monkeypatch, unreachable)
    with pytest.raises(jupyter_runner.JupyterUnavailable):
        hub.user()


def test_jupyterhub_server_state_and_spawn_timeout(monkeypatch):
    hub = jupyter_runner.JupyterHubClient(
        "http://hub.test:8000/hub/api", "", "token", "alice", 1.0, 0.3, 0.05
    )

    monkeypatch.setattr(hub, "user", lambda: None)
    assert hub.server_state() == {
        "present": False,
        "ready": False,
        "pending": False,
        "url": None,
    }

    monkeypatch.setattr(hub, "user", lambda: {"server": "/user/alice/"})
    state = hub.server_state()
    assert state["ready"] is True
    assert state["url"] == "/user/alice/"

    ready = {"present": True, "ready": True, "pending": False, "url": "/user/alice/"}
    monkeypatch.setattr(hub, "server_state", lambda: dict(ready))
    assert hub.ensure_server() == "http://hub.test:8000/user/alice"

    spawns = []
    monkeypatch.setattr(
        hub,
        "server_state",
        lambda: {"present": False, "ready": False, "pending": False, "url": None},
    )
    monkeypatch.setattr(hub, "spawn", lambda: spawns.append(1))
    clock = _Clock()
    monkeypatch.setattr(jupyter_runner.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(jupyter_runner.time, "sleep", clock.sleep)

    with pytest.raises(jupyter_runner.JupyterUnavailable):
        hub.ensure_server()
    assert len(spawns) >= 2


def test_jupyter_server_unreachable_requests_and_best_effort_cleanup(monkeypatch):
    server = _jupyter_server()

    def unreachable(*_args, **_kwargs):
        raise httpx.ConnectError("down")

    _patch_jupyter_http(monkeypatch, unreachable)
    with pytest.raises(jupyter_runner.JupyterUnavailable):
        server._request("GET", "/api/contents")
    server.delete_kernel("kernel-1")
    server.interrupt_kernel("kernel-1")


def test_jupyter_server_directory_upload_and_kernel_error_mapping(monkeypatch):
    server = _jupyter_server()

    _patch_jupyter_http(monkeypatch, lambda *_a, **_k: _FakeHTTPResponse(status=500))
    with pytest.raises(jupyter_runner.JupyterError):
        server.ensure_directory("bad/dir/cell.ipynb")

    with pytest.raises(jupyter_runner.JupyterError):
        server.upload_notebook(
            "cell.ipynb", "x" * (jupyter_runner.MAX_NOTEBOOK_BYTES + 1)
        )

    def reject_notebook(_method, _url, **kwargs):
        payload = kwargs.get("json") or {}
        status = 400 if payload.get("type") == "notebook" else 201
        return _FakeHTTPResponse(status=status)

    _patch_jupyter_http(monkeypatch, reject_notebook)
    with pytest.raises(jupyter_runner.JupyterError):
        server.upload_notebook("dir/cell.ipynb", "print(1)")

    _patch_jupyter_http(monkeypatch, lambda *_a, **_k: _FakeHTTPResponse(status=500))
    with pytest.raises(jupyter_runner.JupyterError):
        server.create_kernel()

    _patch_jupyter_http(monkeypatch, lambda *_a, **_k: _FakeHTTPResponse(json_data={}))
    with pytest.raises(jupyter_runner.JupyterError):
        server.create_kernel()


def test_execute_deadline_and_unexpected_frames(monkeypatch):
    client = _jupyter_server()
    interrupts = []
    monkeypatch.setattr(
        client, "interrupt_kernel", lambda kernel_id: interrupts.append(kernel_id)
    )

    _patch_websocket(monkeypatch, _RecordSocket())
    outcome = client.execute("kernel-1", "slow()", 0.0)
    assert outcome.status == "failed"
    assert outcome.error_code == jupyter_runner.TIMEOUT_CODE
    assert interrupts == ["kernel-1"]

    frames = [
        "not json",
        "[1, 2]",
        b'{"header": {"msg_type": "stream"}, "content": {"text": "bin"}}',
        {"header": {"msg_type": "display_data"}, "content": "not-a-dict"},
        {
            "header": {"msg_type": "execute_result"},
            "content": {"data": {"text/plain": ["a", "b"]}},
        },
        {"header": {"msg_type": "execute_reply"}, "content": {"status": "ok"}},
    ]
    _patch_websocket(monkeypatch, _RecordSocket(frames))
    outcome = client.execute("kernel-2", "print(1)", 0.5)
    assert outcome.status == "succeeded"
    assert outcome.output == "binab\n"

    _patch_websocket(monkeypatch, _RecordSocket(error=RuntimeError("odd frame")))
    outcome = client.execute("kernel-3", "x()", 0.5)
    assert outcome.error_code == jupyter_runner.KERNEL_DEAD_CODE

    _patch_websocket(
        monkeypatch,
        _RecordSocket(
            [{"header": {"msg_type": "execute_reply"}, "content": {"status": "error"}}]
        ),
    )
    outcome = client.execute("kernel-4", "y()", 0.5)
    assert outcome.error_code == jupyter_runner.EXECUTION_ERROR_CODE


def test_execute_connection_failures(monkeypatch):
    client = _jupyter_server()

    def refuse(*_args, **_kwargs):
        raise OSError("refused")

    monkeypatch.setattr("websockets.sync.client.connect", refuse)
    with pytest.raises(jupyter_runner.JupyterError):
        client.execute("kernel-1", "x()", 0.5)

    _patch_websocket(monkeypatch, _RecordSocket(enter_error=RuntimeError("bad handshake")))
    with pytest.raises(jupyter_runner.JupyterError):
        client.execute("kernel-2", "x()", 0.5)

    _patch_websocket(monkeypatch, _RecordSocket(send_error=RuntimeError("send failed")))
    outcome = client.execute("kernel-3", "x()", 0.5)
    assert outcome.status == "failed"
    assert outcome.error_code == jupyter_runner.KERNEL_DEAD_CODE


def test_registry_and_serial_executor_bounds_and_pruning(monkeypatch):
    monkeypatch.setattr(jupyter_runner, "MAX_PENDING_JOBS", 1)
    registry = jupyter_runner._Registry()
    first = jupyter_runner._PendingJob(
        event=threading.Event(), created_at=time.monotonic()
    )
    second = jupyter_runner._PendingJob(
        event=threading.Event(), created_at=time.monotonic()
    )
    assert registry.add("first", first) is True
    assert registry.add("second", second) is False

    monkeypatch.setattr(jupyter_runner, "MAX_PENDING_JOBS", 10)
    monkeypatch.setattr(jupyter_runner, "PENDING_JOB_TTL_SECONDS", 0.0)
    registry = jupyter_runner._Registry()
    old = jupyter_runner._PendingJob(
        event=threading.Event(), created_at=time.monotonic() - 10
    )
    old.complete(runner.RunnerOutcome(status="succeeded"))
    assert registry.add("old", old) is True
    fresh = jupyter_runner._PendingJob(
        event=threading.Event(), created_at=time.monotonic()
    )
    assert registry.add("fresh", fresh) is True
    assert registry.get("old") is None

    empty = jupyter_runner._KeyedSerialExecutor(max_queued=0)
    assert empty.submit("key", lambda: None) is False

    executor = jupyter_runner._KeyedSerialExecutor(max_queued=5)
    ran = threading.Event()

    def broken():
        ran.set()
        raise RuntimeError("task exploded")

    assert executor.submit("key", broken) is True
    assert ran.wait(2.0)
    deadline = time.monotonic() + 2.0
    while executor._workers and time.monotonic() < deadline:
        time.sleep(0.005)
    assert not executor._workers


class _AdapterServer:
    def __init__(self, execute_error=None):
        self.execute_error = execute_error
        self.kernels = []
        self.deleted = []
        self.closed = False
        self.executed = []

    def upload_notebook(self, _path, _code):
        return None

    def create_kernel(self):
        kernel = f"kernel-{len(self.kernels)}"
        self.kernels.append(kernel)
        return kernel

    def execute(self, _kernel_id, code, _timeout):
        self.executed.append(code)
        if self.execute_error is not None:
            raise self.execute_error
        return runner.RunnerOutcome(status="succeeded", output="ok")

    def delete_kernel(self, kernel_id):
        self.deleted.append(kernel_id)

    def close(self):
        self.closed = True


def _configure_adapter(settings):
    settings.set(
        notebook_runner_backend="jupyterhub",
        jupyter_server_url="http://jupyter.test",
        jupyter_server_token=SecretStr("token"),
        jupyterhub_api_url="",
        jupyterhub_token=SecretStr(""),
        jupyter_notebook_dir="researchos",
        jupyter_kernel_name="python3",
        jupyter_max_output_chars=1000,
        jupyter_http_timeout_seconds=1.0,
        jupyter_execution_timeout_seconds=1.0,
    )


def _job(code="print(1)"):
    return runner.RunnerJob(
        project_id=uuid.uuid4(),
        notebook_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        cell_id="cell-1",
        code=code,
        timeout_seconds=2,
    )


def _wait_outcome(adapter, job_id, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        outcome = adapter.poll(job_id)
        if outcome.status != "running":
            return outcome
        time.sleep(0.005)
    raise AssertionError("adapter job did not finish")


def test_adapter_submit_limits_poll_unknown_and_configuration_gating(settings, monkeypatch):
    _configure_adapter(settings)
    adapter = jupyter_runner.JupyterRunnerAdapter(get_settings())
    server = _AdapterServer()
    monkeypatch.setattr(adapter, "_server", lambda _base_url: server)
    monkeypatch.setattr(jupyter_runner, "_REGISTRY", jupyter_runner._Registry())

    monkeypatch.setattr(jupyter_runner, "MAX_PENDING_JOBS", 0)
    with pytest.raises(runner.RunnerError):
        adapter.submit(_job())
    assert server.deleted == server.kernels
    assert server.closed is True

    monkeypatch.setattr(jupyter_runner, "MAX_PENDING_JOBS", 10)
    monkeypatch.setattr(jupyter_runner._EXECUTOR, "submit", lambda _key, _task: False)
    with pytest.raises(runner.RunnerError):
        adapter.submit(_job())
    assert len(server.deleted) == len(server.kernels)

    with pytest.raises(runner.RunnerError):
        adapter.poll("unknown")

    settings.set(
        notebook_runner_backend="http",
        jupyter_server_url="",
        jupyterhub_api_url="",
    )
    assert jupyter_runner.configured(get_settings()) is False

    settings.set(
        notebook_runner_backend="jupyterhub",
        jupyterhub_api_url="http://hub.test/hub/api",
        jupyter_server_url="",
        jupyterhub_token=SecretStr(""),
    )
    assert jupyter_runner.configured(get_settings()) is False

    settings.set(jupyterhub_token=SecretStr("hub-token"))
    assert jupyter_runner.configured(get_settings()) is True

    settings.set(jupyterhub_api_url="", jupyter_server_url="http://jupyter.test")
    assert jupyter_runner.configured(get_settings()) is True


def test_adapter_maps_execution_and_unexpected_kernel_failures(settings, monkeypatch):
    _configure_adapter(settings)
    adapter = jupyter_runner.JupyterRunnerAdapter(get_settings())
    monkeypatch.setattr(jupyter_runner, "_REGISTRY", jupyter_runner._Registry())
    monkeypatch.setattr(jupyter_runner, "_EXECUTOR", jupyter_runner._KeyedSerialExecutor())

    expected = _AdapterServer(execute_error=jupyter_runner.JupyterError("kernel boom"))
    monkeypatch.setattr(adapter, "_server", lambda _base_url: expected)
    outcome = _wait_outcome(adapter, adapter.submit(_job()))
    assert outcome.status == "failed"
    assert outcome.error_code == jupyter_runner.EXECUTION_ERROR_CODE
    assert outcome.error_message == "kernel boom"
    assert expected.deleted == expected.kernels

    unexpected = _AdapterServer(execute_error=RuntimeError("unexpected"))
    monkeypatch.setattr(adapter, "_server", lambda _base_url: unexpected)
    outcome = _wait_outcome(adapter, adapter.submit(_job()))
    assert outcome.status == "failed"
    assert outcome.error_code == jupyter_runner.EXECUTION_ERROR_CODE
    assert "failed unexpectedly" in (outcome.error_message or "")
    assert unexpected.deleted == unexpected.kernels
