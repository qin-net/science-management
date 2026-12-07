"""LAB-12/LAB-21: explicit bridge execution, logs, environment snapshots and reruns.

Every bridge in this module is local: a replaced ``get_runner`` or a tiny HTTP server. No
experiment code runs and no external endpoint is contacted.
"""

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from researchos import lab_runner
from tests.conftest import add_member


class FakeRunner:
    status = "available"
    name = "fake-bridge"

    def __init__(self) -> None:
        self.submitted: list[dict] = []
        self.polled: list[str] = []
        self.outcome = {"status": "running", "logs": "step 1\n", "duration_ms": None}

    def submit(self, job: dict) -> dict:
        self.submitted.append(job)
        return {"status": "submitted", "job_id": "job-1", "backend": self.name}

    def poll(self, job_id: str) -> dict:
        self.polled.append(job_id)
        return dict(self.outcome)


def _project_with_run(owner):
    project = owner.new_project()
    pid = project["id"]
    inputs = f"/api/v1/projects/{pid}/experiment-input-versions"
    runs = f"/api/v1/projects/{pid}/experiment-runs"
    dataset = owner.client.post(
        inputs,
        json={"kind": "dataset", "name": "Evaluation", "version": "v1", "sha256": "B" * 64},
    ).json()
    environment = owner.client.post(
        inputs, json={"kind": "environment", "name": "CPU", "version": "3.12"}
    ).json()
    run = owner.client.post(
        runs,
        json={
            "title": "Bridge run",
            "commit": "a" * 40,
            "seed": 7,
            "parameters": "batch=4",
            "result": "external result",
            "outcome": "completed",
            "dataset_input_id": dataset["id"],
            "environment_input_id": environment["id"],
            "metrics": [{"name": "Error", "unit": "%", "value": 3.5}],
        },
    )
    assert run.status_code == 201, run.text
    return pid, runs, run.json(), dataset, environment


def test_execute_refuses_without_a_configured_bridge(owner, outsider, settings):
    settings.set(notebook_runner_url="")
    pid, runs, run, _dataset, _environment = _project_with_run(owner)
    viewer = add_member(owner, "viewer")
    base = f"{runs}/{run['id']}"
    assert viewer.client.post(f"{base}/execute").status_code == 403
    assert outsider.client.post(f"{base}/execute").status_code == 404
    other = owner.new_project()["id"]
    assert owner.client.post(f"{base}/execute".replace(pid, other)).status_code == 404
    rejected = owner.client.post(f"{base}/execute")
    assert rejected.status_code == 503
    assert rejected.json()["error"]["code"] == "runner_unavailable"
    assert owner.client.get(f"{base}/execution").status_code == 404
    assert owner.client.get(f"{base}/logs").status_code == 404


def test_execute_submits_and_polls_real_runner_answers(owner, monkeypatch):
    pid, runs, run, dataset, environment = _project_with_run(owner)
    viewer = add_member(owner, "viewer")
    fake = FakeRunner()
    monkeypatch.setattr(lab_runner, "get_runner", lambda: fake)
    base = f"{runs}/{run['id']}"

    submitted = owner.client.post(f"{base}/execute")
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["status"] == "submitted"
    assert body["job_id"] == "job-1"
    assert body["backend"] == "fake-bridge"

    (job,) = fake.submitted
    assert job["contract"] == lab_runner.RUNNER_CONTRACT
    assert job["kind"] == "experiment_flow"
    experiment = job["experiment"]
    assert experiment["run_id"] == run["id"]
    assert experiment["dataset_input_id"] == dataset["id"]
    assert experiment["environment_input_id"] == environment["id"]
    assert experiment["parameters"] == "batch=4"
    assert experiment["metrics"] == [{"name": "Error", "unit": "%", "value": 3.5}]
    assert experiment["seed"] == 7

    running = viewer.client.get(f"{base}/execution")
    assert running.status_code == 200, running.text
    assert running.json()["status"] == "running"
    assert running.json()["logs"] == "step 1\n"
    assert fake.polled == ["job-1"]

    fake.outcome = {
        "status": "succeeded",
        "logs": "all steps done",
        "output": "accuracy=0.9",
        "duration_ms": 1234,
    }
    finished = owner.client.get(f"{base}/execution").json()
    assert finished["status"] == "succeeded"
    assert finished["logs"] == "all steps done"
    assert finished["output"] == "accuracy=0.9"
    assert finished["duration_ms"] == 1234

    stored = owner.client.get(f"{base}").json()
    assert stored["execution"]["status"] == "succeeded"
    logs = owner.client.get(f"{base}/logs").json()
    assert logs == {
        "job_id": "job-1",
        "backend": "fake-bridge",
        "status": "succeeded",
        "logs": "all steps done",
        "output": "accuracy=0.9",
        "error": None,
        "duration_ms": 1234,
    }
    # A second execution while a job is active is refused; this job is finished so it succeeds.
    assert owner.client.post(f"{base}/execute").status_code == 200


def test_environment_snapshot_is_deterministic_and_safe(owner, outsider):
    pid, runs, run, dataset, environment = _project_with_run(owner)
    viewer = add_member(owner, "viewer")
    base = f"{runs}/{run['id']}/environment-snapshot"
    assert viewer.client.post(base).status_code == 403
    assert outsider.client.post(base).status_code == 404

    first = owner.client.post(base)
    second = owner.client.post(base)
    assert first.status_code == 200, first.text
    assert first.json() == second.json()
    snapshot = first.json()
    assert snapshot["dataset"]["id"] == dataset["id"]
    assert snapshot["dataset"]["sha256"] == "b" * 64
    assert snapshot["environment"]["id"] == environment["id"]
    assert snapshot["parameters"] == "batch=4"
    assert snapshot["seed"] == 7
    assert set(snapshot["runtime"]) == {
        "python_version",
        "python_implementation",
        "platform",
        "machine",
    }
    core = {key: value for key, value in snapshot.items() if key != "sha256"}
    expected = hashlib.sha256(
        json.dumps(
            core, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    assert snapshot["sha256"] == expected
    assert "SECRET" not in json.dumps(snapshot)


def test_rerun_creates_a_distinct_row_and_leaves_the_original_alone(
    owner, outsider, monkeypatch
):
    pid, runs, run, dataset, environment = _project_with_run(owner)
    viewer = add_member(owner, "viewer")
    base = f"{runs}/{run['id']}"
    assert viewer.client.post(f"{base}/rerun").status_code == 403
    assert outsider.client.post(f"{base}/rerun").status_code == 404
    other = owner.new_project()["id"]
    assert owner.client.post(f"{base}/rerun".replace(pid, other)).status_code == 404

    created = owner.client.post(f"{base}/rerun")
    assert created.status_code == 201, created.text
    fresh = created.json()
    assert fresh["id"] != run["id"]
    assert fresh["rerun_of"] == run["id"]
    assert fresh["dataset_input_id"] == dataset["id"]
    assert fresh["environment_input_id"] == environment["id"]
    assert fresh["parameters"] == "batch=4"
    # Inputs and parameters are inherited; the observed result is not. A pending rerun must
    # never be counted as a completed trial before it has produced its own measurement.
    assert fresh["outcome"] == "pending"
    assert fresh["result"] == ""
    assert fresh["metrics"] == []
    assert "execution" not in fresh or fresh["execution"] is None

    original = owner.client.get(f"{base}").json()
    assert original["id"] == run["id"]
    assert original["rerun_of"] is None
    assert original["execution"] is None

    fake = FakeRunner()
    monkeypatch.setattr(lab_runner, "get_runner", lambda: fake)
    submitted = owner.client.post(f"{base}/rerun", params={"submit": "true"})
    assert submitted.status_code == 201, submitted.text
    second = submitted.json()
    assert second["execution"]["status"] == "submitted"
    assert fake.submitted[0]["experiment"]["run_id"] == second["id"]
    assert owner.client.get(f"{base}").json()["execution"] is None


class _Bridge(BaseHTTPRequestHandler):
    calls: list[dict] = []
    polls: list[str] = []

    def log_message(self, *_args) -> None:  # keep test output quiet
        return

    def _send(self, body: dict) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length", "0"))
        self.calls.append(json.loads(self.rfile.read(length)))
        self._send({"job_id": "http-job"})

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self.polls.append(self.path)
        self._send(
            {"status": "succeeded", "logs": "http logs", "output": "ok", "duration_ms": 9}
        )


def test_http_adapter_uses_the_configured_endpoint(settings):
    _Bridge.calls = []
    _Bridge.polls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Bridge)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        settings.set(
            notebook_runner_url=f"http://127.0.0.1:{server.server_address[1]}",
            notebook_runner_token="",
            notebook_runner_name="test-bridge",
        )
        runner = lab_runner.get_runner()
        assert isinstance(runner, lab_runner.HttpExperimentRunner)
        submission = runner.submit(
            {
                "contract": lab_runner.RUNNER_CONTRACT,
                "kind": "experiment_flow",
                "experiment": {"run_id": "r1"},
            }
        )
        assert submission == {
            "status": "submitted",
            "code": "",
            "job_id": "http-job",
            "backend": "test-bridge",
        }
        assert _Bridge.calls[0]["kind"] == "experiment_flow"
        outcome = runner.poll("http-job")
        assert outcome == {
            "status": "succeeded",
            "logs": "http logs",
            "output": "ok",
            "error": None,
            "duration_ms": 9,
        }
        assert _Bridge.polls == ["/jobs/http-job"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
