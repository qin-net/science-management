"""Real JupyterHub/Jupyter Server client behind the notebook runner seam (LAB-08/09)."""

import json
import threading
import time
import uuid

import pytest
from pydantic import SecretStr

from researchos import jupyter_runner, runner
from researchos.config import get_settings
from tests.fake_services import FakeJupyter, RunningApp


def _wait(predicate, timeout: float = 15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value is not None and value is not False:
            return value
        time.sleep(0.05)
    raise AssertionError("condition did not become true")


def _configure(settings, server_url: str, *, hub: bool) -> None:
    settings.set(
        notebook_runner_backend="jupyterhub",
        jupyterhub_api_url=f"{server_url}/hub/api" if hub else "",
        jupyterhub_public_url="",
        jupyterhub_token=SecretStr("hub-token"),
        jupyterhub_username="researchos-runner",
        jupyter_server_url="" if hub else f"{server_url}/user/researchos-runner",
        jupyter_server_token=SecretStr(""),
        jupyter_spawn_poll_seconds=0.05,
        jupyter_spawn_timeout_seconds=5.0,
        jupyter_http_timeout_seconds=2.0,
        jupyter_execution_timeout_seconds=5.0,
        jupyter_notebook_dir="researchos",
    )


def _job(code: str = "print(42)") -> runner.RunnerJob:
    return runner.RunnerJob(
        project_id=uuid.uuid4(),
        notebook_id=uuid.uuid4(),
        version_id=uuid.uuid4(),
        cell_id="cell-0001",
        code=code,
        timeout_seconds=5,
    )


def test_direct_jupyter_server_uploads_notebook_executes_kernel_and_maps_output(settings):
    fake = FakeJupyter()
    with RunningApp(fake.app) as server:
        _configure(settings, server.url, hub=False)
        adapter = runner.get_adapter(get_settings())
        assert isinstance(adapter, jupyter_runner.JupyterRunnerAdapter)
        job_id = adapter.submit(_job("print(42)"))

        def polled():
            outcome = adapter.poll(job_id)
            return outcome if outcome.status != "running" else None

        outcome = _wait(polled)

    assert outcome.status == "succeeded"
    assert "ran:print(42)" in (outcome.output or "")
    assert "result-42" in (outcome.output or "")
    assert outcome.duration_ms is not None
    assert fake.spawns == 0
    assert fake.executions == ["print(42)"]
    assert len(fake.kernels) == 1 and fake.deleted == fake.kernels
    notebook = fake.notebooks[-1]
    assert notebook["path"].endswith("cell-0001.ipynb")
    assert notebook["body"]["type"] == "notebook"
    assert notebook["body"]["content"]["cells"][0]["source"] == ["print(42)"]
    assert fake.ws_token == "token hub-token"


def test_jupyterhub_spawns_user_server_and_executes_through_notebook_api(
    owner, settings
):
    fake = FakeJupyter()
    with RunningApp(fake.app) as server:
        _configure(settings, server.url, hub=True)
        project = owner.new_project()
        pid = project["id"]
        created = owner.client.post(
            f"/api/v1/projects/{pid}/notebooks",
            json={
                "name": "Analysis",
                "description": "",
                "cells": [{"type": "code", "content": "print('hub')"}],
            },
        )
        assert created.status_code == 201, created.text
        item = created.json()

        status = owner.client.get(f"/api/v1/projects/{pid}/notebooks/runner-status")
        assert status.status_code == 200, status.text
        assert status.json() == {
            "backend": "jupyterhub",
            "configured": True,
            "name": "jupyterhub",
        }

        execution = owner.client.post(
            f"/api/v1/projects/{pid}/notebooks/{item['id']}/executions",
            json={"version_id": item["version_id"], "cell_id": item["cells"][0]["id"]},
        )
        assert execution.status_code == 201, execution.text
        assert execution.json()["status"] == "running"
        assert execution.json()["runner_name"] == "jupyterhub"

        def resolved():
            response = owner.client.get(
                f"/api/v1/projects/{pid}/notebooks/{item['id']}/executions/"
                f"{execution.json()['id']}"
            )
            return response.json() if response.json()["status"] != "running" else None

        done = _wait(resolved)
    assert done["status"] == "succeeded"
    assert "ran:print('hub')" in done["output"]
    assert done["finished_at"] is not None
    assert fake.spawns == 1
    assert any(header == "token hub-token" for header in fake.auth_headers)


def test_jupyterhub_unconfigured_is_explicitly_unavailable(owner, settings):
    settings.set(
        notebook_runner_backend="jupyterhub",
        jupyterhub_api_url="",
        jupyterhub_public_url="",
        jupyterhub_token=SecretStr(""),
        jupyter_server_url="",
        jupyter_server_token=SecretStr(""),
    )
    assert jupyter_runner.get_adapter(get_settings()) is None

    project = owner.new_project()
    pid = project["id"]
    status = owner.client.get(f"/api/v1/projects/{pid}/notebooks/runner-status")
    assert status.status_code == 503
    assert status.json()["error"]["code"] == "runner_unavailable"
    assert status.json()["error"]["details"]["backend"] == "jupyterhub"

    created = owner.client.post(
        f"/api/v1/projects/{pid}/notebooks",
        json={
            "name": "Analysis",
            "cells": [{"type": "code", "content": "print('never')"}],
        },
    ).json()
    execution = owner.client.post(
        f"/api/v1/projects/{pid}/notebooks/{created['id']}/executions",
        json={"version_id": created["version_id"], "cell_id": created["cells"][0]["id"]},
    )
    assert execution.status_code == 201, execution.text
    assert execution.json()["status"] == "unavailable"
    assert execution.json()["error_code"] == "runner_unavailable"
    assert execution.json()["output"] is None


def test_jupyterhub_spawn_failure_records_unavailable(owner, settings):
    fake = FakeJupyter()
    fake.spawn_status = 503
    with RunningApp(fake.app) as server:
        _configure(settings, server.url, hub=True)
        project = owner.new_project()
        pid = project["id"]
        created = owner.client.post(
            f"/api/v1/projects/{pid}/notebooks",
            json={"name": "Analysis", "cells": [{"type": "code", "content": "print(1)"}]},
        ).json()
        execution = owner.client.post(
            f"/api/v1/projects/{pid}/notebooks/{created['id']}/executions",
            json={"version_id": created["version_id"], "cell_id": created["cells"][0]["id"]},
        )
    assert execution.status_code == 201, execution.text
    assert execution.json()["status"] == "unavailable"
    assert execution.json()["runner_job_id"] is None
    assert fake.executions == []


# --- local fakes: no Jupyter server and no WebSocket are contacted in these tests ---------


def _msg(kind: str, **content) -> str:
    return json.dumps({"header": {"msg_type": kind}, "content": content})


class _FakeSocket:
    """Minimal stand-in for the sync websockets client used by ``execute``."""

    def __init__(self, messages, error: BaseException | None = None) -> None:
        self.messages = list(messages)
        self.error = error
        self.sent: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def send(self, raw: str) -> None:
        self.sent.append(raw)

    def recv(self, timeout: float | None = None):
        if self.messages:
            item = self.messages.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        if self.error is not None:
            raise self.error
        raise TimeoutError("no message")


def _client(max_output: int = 20_000) -> jupyter_runner.JupyterServerClient:
    return jupyter_runner.JupyterServerClient(
        "http://127.0.0.1:1", "token", 0.5, "python3", max_output
    )


def _use_socket(monkeypatch, socket: _FakeSocket) -> None:
    monkeypatch.setattr("websockets.sync.client.connect", lambda *a, **k: socket)


def test_output_bounds_marker_and_utf8_sanitizing():
    assert runner.bound_output(None) is None
    assert runner.bound_output("") is None
    assert runner.bound_output("plain") == "plain"

    bounded = runner.bound_output("x" * 200, 40)
    assert bounded is not None and len(bounded) == 40
    assert bounded.endswith(runner.TRUNCATION_MARKER)

    assert runner.sanitize_text("a\x00b") == "ab"
    surrogate = runner.bound_output("pre\ud800post")
    assert surrogate is not None
    surrogate.encode("utf-8")  # must remain encodable
    assert "\ud800" not in surrogate

    buffer = jupyter_runner._OutputBuffer(40)
    for _ in range(1000):
        buffer.append("abcdef")
    result = buffer.result()
    assert result is not None and len(result) == 40
    assert result.endswith(runner.TRUNCATION_MARKER)


def test_execute_maps_kernel_death_timeout_and_interrupt(monkeypatch):
    from websockets.exceptions import WebSocketException

    dead = _FakeSocket(
        [_msg("stream", text="partial\n")], error=WebSocketException("channel closed")
    )
    _use_socket(monkeypatch, dead)
    outcome = _client().execute("kernel-1", "print(1)", 0.5)
    assert outcome.status == "failed"
    assert outcome.error_code == jupyter_runner.KERNEL_DEAD_CODE
    assert outcome.output == "partial\n"

    timeout = _FakeSocket([_msg("stream", text="so far\n")])
    _use_socket(monkeypatch, timeout)
    client = _client()
    interrupts: list[str] = []
    monkeypatch.setattr(client, "interrupt_kernel", lambda kernel_id: interrupts.append(kernel_id))
    outcome = client.execute("kernel-2", "slow()", 0.05)
    assert outcome.status == "failed"
    assert outcome.error_code == jupyter_runner.TIMEOUT_CODE
    assert outcome.output == "so far\n"
    assert interrupts == ["kernel-2"]

    aborted = _FakeSocket(
        [_msg("stream", text="started\n"), _msg("execute_reply", status="aborted")]
    )
    _use_socket(monkeypatch, aborted)
    outcome = _client().execute("kernel-3", "interrupted()", 0.5)
    assert outcome.status == "failed"
    assert outcome.error_code == jupyter_runner.INTERRUPTED_CODE
    assert outcome.output == "started\n"


def test_execute_preserves_partial_output_on_kernel_error_and_handles_binary(monkeypatch):
    failed = _FakeSocket(
        [
            _msg("stream", text="before\n"),
            _msg("error", ename="ValueError", evalue="bad notebook"),
            _msg("execute_reply", status="error"),
        ]
    )
    _use_socket(monkeypatch, failed)
    outcome = _client().execute("kernel-1", "raise ValueError()", 0.5)
    assert outcome.status == "failed"
    assert outcome.error_code == "ValueError"
    assert outcome.error_message == "bad notebook"
    assert outcome.output == "before\n"

    # A binary frame with a non-UTF-8 byte must not crash decoding.
    binary = _FakeSocket(
        [
            b'{"header": {"msg_type": "stream"}, "content": {"text": "bin\xff"}}',
            _msg("execute_reply", status="ok"),
        ]
    )
    _use_socket(monkeypatch, binary)
    outcome = _client().execute("kernel-2", "print(bytes)", 0.5)
    assert outcome.status == "succeeded"
    assert outcome.output is not None and "bin" in outcome.output
    outcome.output.encode("utf-8")


def test_execute_bounds_large_stream_and_marks_truncation(monkeypatch):
    messages = [_msg("stream", text="A" * 40) for _ in range(20)]
    messages.append(_msg("execute_reply", status="ok"))
    _use_socket(monkeypatch, _FakeSocket(messages))
    outcome = _client(max_output=50).execute("kernel-1", "lots()", 0.5)
    assert outcome.status == "succeeded"
    assert outcome.output is not None and len(outcome.output) == 50
    assert outcome.output.endswith(runner.TRUNCATION_MARKER)


class _SerialFakeServer:
    """Fake Jupyter server that records overlap and execution order."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.order: list[str] = []
        self.kernels: list[str] = []
        self.deleted: list[str] = []

    def upload_notebook(self, path: str, code: str) -> None:
        return None

    def create_kernel(self) -> str:
        with self.lock:
            kernel_id = f"kernel-{len(self.kernels)}"
            self.kernels.append(kernel_id)
            return kernel_id

    def execute(self, kernel_id: str, code: str, timeout: float) -> runner.RunnerOutcome:
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.order.append(code)
        time.sleep(0.05)
        with self.lock:
            self.active -= 1
        return runner.RunnerOutcome(status="succeeded", output=f"done:{code}")

    def delete_kernel(self, kernel_id: str) -> None:
        self.deleted.append(kernel_id)

    def close(self) -> None:
        return None


def _job_for(
    project_id: uuid.UUID, notebook_id: uuid.UUID, code: str, cell_id: str
) -> runner.RunnerJob:
    return runner.RunnerJob(
        project_id=project_id,
        notebook_id=notebook_id,
        version_id=uuid.uuid4(),
        cell_id=cell_id,
        code=code,
        timeout_seconds=5,
    )


def test_concurrent_executions_on_one_notebook_are_serialized_in_order(settings, monkeypatch):
    settings.set(
        notebook_runner_backend="jupyterhub",
        jupyter_server_url="http://127.0.0.1:9",
        jupyter_server_token=SecretStr("token"),
        jupyterhub_api_url="",
        jupyterhub_token=SecretStr(""),
        jupyter_execution_timeout_seconds=5.0,
        jupyter_max_output_chars=20_000,
    )
    adapter = jupyter_runner.JupyterRunnerAdapter(get_settings())
    fake = _SerialFakeServer()
    monkeypatch.setattr(adapter, "_server", lambda base_url: fake)

    project_id = uuid.uuid4()
    notebook_id = uuid.uuid4()
    first_id = adapter.submit(_job_for(project_id, notebook_id, "first", "cell-a"))
    second_id = adapter.submit(_job_for(project_id, notebook_id, "second", "cell-b"))

    def terminal(job_id: str):
        outcome = adapter.poll(job_id)
        return outcome if outcome.status != "running" else None

    first = _wait(lambda: terminal(first_id))
    second = _wait(lambda: terminal(second_id))

    assert first.status == "succeeded" and first.output == "done:first"
    assert second.status == "succeeded" and second.output == "done:second"
    assert fake.max_active == 1
    assert fake.order == ["first", "second"]
    assert sorted(fake.deleted) == sorted(fake.kernels)


def test_poll_is_idempotent_and_unknown_jobs_are_explicit():
    registry = jupyter_runner._Registry()
    pending = jupyter_runner._PendingJob(
        event=threading.Event(), created_at=time.monotonic()
    )
    assert registry.add("job-1", pending) is True
    assert pending.event.is_set() is False

    outcome = runner.RunnerOutcome(status="succeeded", output="ok")
    pending.complete(outcome)
    pending.complete(runner.RunnerOutcome(status="failed", error_code="late"))
    assert pending.outcome is outcome

    assert registry.get("job-1") is pending
    assert registry.get("missing") is None
    registry.discard("job-1")
    assert registry.get("job-1") is None


def test_bridge_poll_bounds_output_and_rejects_unknown_status(monkeypatch):
    adapter = runner.HttpRunnerAdapter("http://127.0.0.1:9", "", "bridge", 1.0)
    monkeypatch.setattr(
        adapter,
        "_request",
        lambda method, path: {
            "status": "succeeded",
            "output": "A" * 30_000,
            "error_code": "x" * 100,
            "error_message": "m" * 2000,
            "duration_ms": -5,
        },
    )
    outcome = adapter.poll("job-1")
    assert outcome.output is not None and len(outcome.output) == runner.MAX_OUTPUT_CHARS
    assert outcome.output.endswith(runner.TRUNCATION_MARKER)
    assert outcome.error_code == "x" * 64
    assert outcome.error_message == "m" * 500
    assert outcome.duration_ms is None

    monkeypatch.setattr(adapter, "_request", lambda method, path: {"status": "weird"})
    with pytest.raises(runner.RunnerError):
        adapter.poll("job-2")
