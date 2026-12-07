"""Real HTTP tests for the trace-export adapters (AUDIT-09)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from pydantic import SecretStr

from researchos import agent_eval, trace_export

TOKEN = "THE-SECRET-TOKEN"


class FakeIngest:
    """A tiny local HTTP server that records POST bodies and can fail on purpose."""

    def __init__(self, status: int = 200, body: bytes = b'{"success": true}') -> None:
        self.status = status
        self.reply = body
        self.drop = False
        self.requests: list[dict] = []
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length)
                with fake.lock:
                    fake.requests.append(
                        {
                            "method": self.command,
                            "path": urlsplit(self.path).path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "raw": raw,
                        }
                    )
                if fake.drop:
                    self.close_connection = True
                    self.connection.close()
                    return
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(fake.reply)))
                self.end_headers()
                self.wfile.write(fake.reply)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def start(self) -> "FakeIngest":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def count(self) -> int:
        return len(self.requests)

    def last_json(self) -> dict:
        return json.loads(self.requests[-1]["raw"])

    def last_text(self) -> str:
        return self.requests[-1]["raw"].decode("utf-8", "replace")


@pytest.fixture
def ingest():
    server = FakeIngest().start()
    try:
        yield server
    finally:
        server.stop()


def _settings(**overrides) -> SimpleNamespace:
    values = {
        "agent_eval_trace_adapter": "langfuse",
        "agent_eval_trace_url": "",
        "agent_eval_trace_token": SecretStr(""),
        "agent_eval_trace_timeout_seconds": 2.0,
        "mlflow_enabled": False,
        "mlflow_tracking_uri": "file:///tmp/researchos-mlflow-test",
        "mlflow_experiment_name": "researchos-test",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _report() -> dict:
    return {
        "run_id": "run-1",
        "dataset_id": "dataset-1",
        "dataset_revision_id": "revision-1",
        "revision_no": 1,
        "sample_count": 2,
        "case_count": 2,
        "submitted_results": 1,
        "missing_results": 1,
        "status": "completed",
        "model_name": "model-a",
        "metrics": [{"name": "task_completion_rate", "value": 1.0}],
        "cost": {"measured_cases": 1, "total_tokens": 42},
        "cases": [{"case_key": "q1", "observed": {"text": "x"}}],
        # Both a sensitive key and inline token text must be redacted.
        "api_token": "must-not-leak",
        "trace_export": {"token": TOKEN},
        "note": f"an inline {TOKEN} value",
    }


def _langfuse(ingest, **overrides) -> SimpleNamespace:
    base = {
        "agent_eval_trace_url": ingest.url,
        "agent_eval_trace_token": SecretStr(TOKEN),
    }
    base.update(overrides)
    return _settings(**base)


def test_langfuse_payload_shape_and_auth_header(ingest):
    result = trace_export.export(_report(), [{"path": "/tmp/run.log"}], _langfuse(ingest))

    assert result.state == "sent"
    assert result.status == "sent"
    assert result.uploaded is True
    assert result.status_code == 200
    assert result.reason is None
    assert ingest.count == 1

    request = ingest.requests[0]
    assert request["method"] == "POST"
    assert request["path"] == "/api/public/ingestion"
    assert request["headers"]["authorization"] == f"Bearer {TOKEN}"
    assert request["headers"]["content-type"].startswith("application/json")

    payload = ingest.last_json()
    assert list(payload) == ["batch"]
    assert [event["type"] for event in payload["batch"]] == ["trace-create", "span-create"]
    for event in payload["batch"]:
        assert event["id"]
        assert event["timestamp"].endswith("Z")
    trace = payload["batch"][0]["body"]
    assert trace["id"]
    assert trace["name"] == trace_export.TRACE_NAME
    assert trace["input"]["run_id"] == "run-1"
    assert trace["metadata"]["run_id"] == "run-1"
    assert trace["input"]["api_token"] == "[redacted]"
    assert trace["input"]["trace_export"]["token"] == "[redacted]"
    assert "[redacted]" in trace["input"]["note"]
    span = payload["batch"][1]["body"]
    assert span["traceId"] == trace["id"]
    assert span["input"]["artifacts"][0]["path"] == "/tmp/run.log"

    text = ingest.last_text()
    assert TOKEN not in text
    assert "must-not-leak" not in text


@pytest.mark.parametrize("status", [400, 403, 500, 503])
def test_http_errors_are_failed_and_body_is_hidden(ingest, status):
    ingest.status = status
    ingest.reply = b'{"error": "RAW-SERVER-BODY-SECRET"}'
    settings = _langfuse(ingest)

    result = trace_export.export(_report(), [], settings)

    assert result.state == "failed"
    assert result.uploaded is False
    assert result.status_code == status
    assert result.reason == f"http_{status}"
    assert "RAW-SERVER-BODY-SECRET" not in result.detail
    assert TOKEN not in result.detail
    assert ingest.url not in result.detail
    assert ingest.count == 1


def test_connection_error_is_failed_and_sanitized(ingest):
    ingest.drop = True

    result = trace_export.export(_report(), [], _langfuse(ingest))

    assert result.state == "failed"
    assert result.uploaded is False
    assert result.reason == "transport_error"
    assert TOKEN not in result.detail
    assert ingest.url not in result.detail
    assert "不上传" not in result.detail
    assert ingest.count == 1


def test_invalid_url_is_failed_without_contacting_anything():
    settings = _settings(
        agent_eval_trace_url="not-a-url",
        agent_eval_trace_token=SecretStr(TOKEN),
    )

    result = trace_export.export(_report(), [], settings)

    assert result.state == "failed"
    assert result.reason == "invalid_url"
    assert TOKEN not in result.detail


def test_missing_url_or_token_is_configured_not_sent(ingest):
    no_url = trace_export.export(
        _report(), [], _settings(agent_eval_trace_token=SecretStr(TOKEN))
    )
    assert no_url.state == "configured_not_sent"
    assert no_url.uploaded is False
    assert no_url.reason == "missing_url"
    assert "不上传" in no_url.detail

    no_token = trace_export.export(
        _report(), [], _settings(agent_eval_trace_url=ingest.url)
    )
    assert no_token.state == "configured_not_sent"
    assert no_token.uploaded is False
    assert no_token.reason == "missing_token"
    assert ingest.count == 0


def test_no_or_unknown_adapter_is_configured_not_sent(ingest):
    disabled = trace_export.export(
        _report(), [], _settings(agent_eval_trace_adapter="")
    )
    assert disabled.state == "configured_not_sent"
    assert disabled.reason == "adapter_not_configured"
    assert disabled.adapter == "none"

    unknown = trace_export.export(
        _report(),
        [],
        _settings(
            agent_eval_trace_adapter="zipkin",
            agent_eval_trace_url=ingest.url,
            agent_eval_trace_token=SecretStr(TOKEN),
        ),
    )
    assert unknown.state == "configured_not_sent"
    assert unknown.reason == "adapter_not_supported"
    assert unknown.adapter == "zipkin"
    assert ingest.count == 0


def test_mlflow_disabled_is_configured_not_sent(monkeypatch):
    def explode():
        raise AssertionError("mlflow must not be imported when disabled")

    monkeypatch.setattr(trace_export, "_import_mlflow", explode)
    settings = _settings(agent_eval_trace_adapter="mlflow", mlflow_enabled=False)

    result = trace_export.export(_report(), [], settings)

    assert result.state == "configured_not_sent"
    assert result.reason == "mlflow_disabled"


def test_mlflow_not_installed_is_configured_not_sent(monkeypatch):
    def missing():
        raise ImportError("mlflow is not installed")

    monkeypatch.setattr(trace_export, "_import_mlflow", missing)
    settings = _settings(agent_eval_trace_adapter="mlflow", mlflow_enabled=True)

    result = trace_export.export(_report(), [], settings)

    assert result.state == "configured_not_sent"
    assert result.reason == "mlflow_not_installed"
    assert result.uploaded is False
    assert "不上传" in result.detail


def test_mlflow_logs_report_artifact_and_metrics(monkeypatch):
    class FakeRun:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class FakeMlflow:
        def __init__(self):
            self.artifacts: dict[str, dict] = {}
            self.metrics: dict[str, float] = {}
            self.run_name = ""

        def set_tracking_uri(self, uri):
            self.uri = uri

        def set_experiment(self, name):
            self.experiment = name

        def start_run(self, run_name):
            self.run_name = run_name
            return FakeRun()

        def log_dict(self, payload, name):
            self.artifacts[name] = payload

        def log_metrics(self, metrics):
            self.metrics.update(metrics)

    fake = FakeMlflow()
    monkeypatch.setattr(trace_export, "_import_mlflow", lambda: fake)
    settings = _settings(
        agent_eval_trace_adapter="mlflow",
        mlflow_enabled=True,
        agent_eval_trace_token=SecretStr(TOKEN),
    )

    result = trace_export.export(_report(), [{"path": "/tmp/run.log"}], settings)

    assert result.state == "sent"
    assert result.uploaded is True
    assert result.adapter == "mlflow"
    assert fake.experiment == "researchos-test"
    assert fake.run_name == "agent-eval-run-1"
    assert fake.artifacts["agent_eval_report.json"]["run_id"] == "run-1"
    assert fake.artifacts["agent_eval_report.json"]["api_token"] == "[redacted]"
    assert fake.metrics["task_completion_rate"] == 1.0
    assert fake.metrics["total_tokens"] == 42.0
    assert TOKEN not in json.dumps(fake.artifacts)


def test_oversized_report_is_truncated_to_cap(ingest):
    report = _report()
    report["cases"] = [
        {"case_key": f"case-{index}", "observed_output": "x" * 5_000}
        for index in range(100)
    ]

    result = trace_export.export(report, [], _langfuse(ingest))

    assert result.state == "sent"
    payload = ingest.last_json()
    trace_input = payload["batch"][0]["body"]["input"]
    assert trace_input["truncated"] is True
    assert trace_input["note"].startswith("report exceeded")
    encoded = json.dumps(trace_input, ensure_ascii=False, separators=(",", ":")).encode()
    assert len(encoded) <= trace_export.MAX_REPORT_BYTES
    assert len(ingest.requests[0]["raw"]) <= trace_export.MAX_REPORT_BYTES + 8 * 1024


def test_trace_export_state_wires_the_adapter(ingest):
    settings = _langfuse(ingest)

    state = agent_eval.trace_export_state(settings, report=_report())

    assert state["status"] == "sent"
    assert state["state"] == "sent"
    assert state["uploaded"] is True
    assert state["adapter"] == "langfuse"
    assert ingest.count == 1

    disabled = agent_eval.trace_export_state(_settings(agent_eval_trace_adapter=""))
    assert disabled["status"] == "configured_not_sent"
    assert disabled["reason"] == "adapter_not_configured"
    assert disabled["uploaded"] is False
