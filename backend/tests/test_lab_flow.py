"""Experiment-flow DAG editor, compile seam, run records and digital twin (LAB-18/19/20/22)."""

from researchos import lab_runner
from tests.conftest import add_member

NODE_LABELS = {
    "dataset": "数据集",
    "preprocess": "预处理",
    "train": "训练",
    "evaluate": "评价",
    "statistics": "统计",
    "chart": "图表",
}

PARAMS = {
    "dataset": {"source": "benchmark-v1"},
    "preprocess": {"method": "normalize"},
    "train": {"model": "resnet"},
    "evaluate": {"metric": "accuracy"},
    "statistics": {"test": "welch"},
    "chart": {"chart_type": "bar"},
}


def error_code(response) -> str:
    return response.json()["error"]["code"]


def issue_codes(response) -> set[str]:
    return {item["code"] for item in response.json()["error"]["details"]["errors"]}


def node(key: str, kind: str, **params) -> dict:
    return {
        "node_key": key,
        "node_type": kind,
        "label": NODE_LABELS[kind],
        "params": params or dict(PARAMS[kind]),
        "position": {"x": 0, "y": 0},
    }


def chain_nodes() -> list[dict]:
    return [
        node("dataset_1", "dataset"),
        node("preprocess_1", "preprocess"),
        node("train_1", "train"),
        node("evaluate_1", "evaluate"),
        node("statistics_1", "statistics"),
        node("chart_1", "chart"),
    ]


def chain_edges() -> list[dict]:
    def edge(source, source_port, target, target_port):
        return {
            "source_node_key": source,
            "source_port": source_port,
            "target_node_key": target,
            "target_port": target_port,
        }

    return [
        edge("dataset_1", "dataset", "preprocess_1", "data"),
        edge("preprocess_1", "data", "train_1", "data"),
        edge("dataset_1", "dataset", "evaluate_1", "data"),
        edge("train_1", "model", "evaluate_1", "model"),
        edge("evaluate_1", "metrics", "statistics_1", "metrics"),
        edge("statistics_1", "report", "chart_1", "report"),
    ]


def save(
    account,
    project_id: str,
    *,
    expected_version: int = 0,
    title: str = "Main flow",
    nodes: list[dict] | None = None,
    edges: list[dict] | None = None,
):
    return account.client.post(
        f"/api/v1/projects/{project_id}/lab/flows",
        json={
            "title": title,
            "expected_version": expected_version,
            "nodes": nodes if nodes is not None else chain_nodes(),
            "edges": edges if edges is not None else chain_edges(),
        },
    )


def test_permissions_private_utc_and_archived_read_only(owner, outsider):
    project = owner.new_project()
    pid = project["id"]
    viewer = add_member(owner, "viewer")
    member = add_member(owner, "member")
    flows = f"/api/v1/projects/{pid}/lab/flows"

    valid_body = {
        "title": "Main flow",
        "expected_version": 0,
        "nodes": chain_nodes(),
        "edges": chain_edges(),
    }
    assert viewer.client.post(flows, json=valid_body).status_code == 403
    assert outsider.client.get(flows).status_code == 404
    created = member.client.post(
        flows,
        json={
            "title": "Main flow",
            "expected_version": 0,
            "nodes": chain_nodes(),
            "edges": chain_edges(),
        },
    )
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "private, no-store"
    assert created.json()["created_at"].endswith(("Z", "+00:00"))
    version_id = created.json()["id"]

    listed = viewer.client.get(flows)
    assert listed.status_code == 200
    assert listed.headers["cache-control"] == "private, no-store"
    assert [item["id"] for item in listed.json()] == [version_id]
    assert viewer.client.get(f"{flows}/{version_id}").status_code == 200

    runs = f"/api/v1/projects/{pid}/lab/runs"
    assert outsider.client.get(runs).status_code == 404
    assert viewer.client.get(runs).headers["cache-control"] == "private, no-store"
    assert viewer.client.post(
        f"{flows}/{version_id}/compile", json={"max_attempts": 2, "budget_seconds": 600}
    ).status_code == 403

    archived = owner.client.patch(
        f"/api/v1/projects/{pid}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200
    assert owner.client.post(
        flows,
        json={
            "title": "After archive",
            "expected_version": 1,
            "nodes": chain_nodes(),
            "edges": chain_edges(),
        },
    ).status_code == 409
    archived_compile = owner.client.post(f"{flows}/{version_id}/compile", json={})
    assert archived_compile.status_code == 409
    assert error_code(archived_compile) == "project_archived"
    assert viewer.client.get(f"{flows}/{version_id}").status_code == 200


def test_rejects_cycles_ports_types_required_params_and_bounds(owner):
    pid = owner.new_project()["id"]
    flows = f"/api/v1/projects/{pid}/lab/flows"

    def edge(source, source_port, target, target_port):
        return {
            "source_node_key": source,
            "source_port": source_port,
            "target_node_key": target,
            "target_port": target_port,
        }

    cyclic_nodes = [
        node("pre_a", "preprocess"),
        node("pre_b", "preprocess"),
    ]
    cyclic_edges = [
        edge("pre_a", "data", "pre_b", "data"),
        edge("pre_b", "data", "pre_a", "data"),
    ]
    cycle = save(owner, pid, nodes=cyclic_nodes, edges=cyclic_edges)
    assert cycle.status_code == 422, cycle.text
    assert error_code(cycle) == "flow_invalid"
    assert "flow_cycle" in issue_codes(cycle)

    mismatch = save(
        owner,
        pid,
        nodes=[node("dataset_1", "dataset"), node("statistics_1", "statistics")],
        edges=[edge("dataset_1", "dataset", "statistics_1", "metrics")],
    )
    assert mismatch.status_code == 422
    assert "flow_edge_type_mismatch" in issue_codes(mismatch)

    missing_node = node("dataset_1", "dataset")
    missing_node["params"] = {}
    missing = save(owner, pid, nodes=[missing_node], edges=[])
    assert missing.status_code == 422
    assert "flow_required_param" in issue_codes(missing)

    unknown_port = save(
        owner,
        pid,
        nodes=[node("dataset_1", "dataset"), node("train_1", "train")],
        edges=[edge("dataset_1", "not_a_port", "train_1", "data")],
    )
    assert unknown_port.status_code == 422
    assert "flow_edge_port_unknown" in issue_codes(unknown_port)

    duplicate_input = save(
        owner,
        pid,
        nodes=[
            node("dataset_a", "dataset"),
            node("dataset_b", "dataset"),
            node("train_1", "train"),
        ],
        edges=[
            edge("dataset_a", "dataset", "train_1", "data"),
            edge("dataset_b", "dataset", "train_1", "data"),
        ],
    )
    assert duplicate_input.status_code == 422
    assert "flow_input_multiple" in issue_codes(duplicate_input)

    oversized = save(
        owner,
        pid,
        nodes=[node("dataset_1", "dataset", source="x" * 9000)],
        edges=[],
    )
    assert oversized.status_code == 422
    assert "flow_params_bounds" in issue_codes(oversized)

    too_many = save(
        owner,
        pid,
        nodes=[node(f"dataset_{index}", "dataset") for index in range(31)],
        edges=[],
    )
    assert too_many.status_code == 422
    assert error_code(too_many) == "validation_error"

    assert owner.client.get(flows).json() == []


def test_versions_are_immutable_and_optimistic(owner):
    pid = owner.new_project()["id"]
    flows = f"/api/v1/projects/{pid}/lab/flows"

    first = save(owner, pid, expected_version=0, title="v1")
    assert first.status_code == 201, first.text
    assert first.json()["version"] == 1
    assert first.json()["node_count"] == 6 and first.json()["edge_count"] == 6
    assert first.json()["validation"]["valid"] is True
    assert first.json()["validation"]["errors"] == []

    changed = chain_nodes()
    changed[1]["params"] = {"method": "standardize"}
    second = save(owner, pid, expected_version=1, title="v2", nodes=changed)
    assert second.status_code == 201, second.text
    assert second.json()["version"] == 2
    assert second.json()["checksum"] != first.json()["checksum"]

    conflict = save(owner, pid, expected_version=1, title="stale")
    assert conflict.status_code == 409
    assert error_code(conflict) == "flow_version_conflict"
    assert conflict.json()["error"]["details"]["current_version"] == 2

    history = owner.client.get(flows).json()
    assert [item["version"] for item in history] == [2, 1]
    old = owner.client.get(f"{flows}/{first.json()['id']}").json()
    assert old["title"] == "v1"
    old_nodes = {item["node_key"]: item for item in old["nodes"]}
    assert old_nodes["preprocess_1"]["params"] == {"method": "normalize"}
    viewer = add_member(owner, "viewer")
    assert viewer.client.get(f"{flows}/{first.json()['id']}").json()["title"] == "v1"


def test_compile_uses_explicit_unavailable_runner_and_never_fakes_success(owner, outsider):
    pid = owner.new_project()["id"]
    flows = f"/api/v1/projects/{pid}/lab/flows"
    version = save(owner, pid).json()

    compiled = owner.client.post(
        f"{flows}/{version['id']}/compile",
        json={"max_attempts": 3, "budget_seconds": 3600},
    )
    assert compiled.status_code == 201, compiled.text
    body = compiled.json()
    assert body["runner"]["status"] == "unavailable"
    assert body["runner"]["code"] == "runner_unavailable"
    assert body["status"] == "unavailable"
    assert "runner_unavailable" in body["failure_reason"]
    assert body["compiled_job"]["contract"] == "researchos.runner.job.v1"
    assert body["compiled_job"]["flow"]["checksum"] == version["checksum"]
    assert len(body["compiled_job"]["nodes"]) == 6
    assert "command" not in body["compiled_job"]
    assert all(node["status"] == "not_executed" for node in body["nodes"])
    assert not any(node["status"] == "succeeded" for node in body["nodes"])
    assert all(len(node["evidence_ids"]) == 2 for node in body["nodes"])
    assert body["created_at"].endswith(("Z", "+00:00"))

    run_id = body["id"]
    read = owner.client.get(f"/api/v1/projects/{pid}/lab/runs/{run_id}")
    assert read.status_code == 200
    assert read.headers["cache-control"] == "private, no-store"
    assert read.json() == body
    assert outsider.client.get(f"/api/v1/projects/{pid}/lab/runs/{run_id}").status_code == 404
    viewer = add_member(owner, "viewer")
    assert viewer.client.get(f"/api/v1/projects/{pid}/lab/runs/{run_id}").status_code == 200

    loop = owner.client.post(
        f"{flows}/{version['id']}/auto-loop",
        json={"max_attempts": 3, "budget_seconds": 600},
    )
    assert loop.status_code == 201, loop.text
    looped = loop.json()
    assert looped["mode"] == "auto_loop"
    assert looped["status"] == "unavailable"
    assert looped["loop"]["stop_on_failure"] is True
    assert looped["loop"]["stop_reason"] == "runner_unavailable"
    assert len(looped["loop"]["attempts"]) == 1
    assert not any(node["status"] == "succeeded" for node in looped["nodes"])

    assert owner.client.post(
        f"{flows}/{version['id']}/auto-loop",
        json={"max_attempts": 21, "budget_seconds": 600},
    ).status_code == 422
    assert owner.client.post(
        f"{flows}/{version['id']}/auto-loop",
        json={"max_attempts": 2, "budget_seconds": 10},
    ).status_code == 422


def test_runner_events_retry_and_blocked_downstream_are_real_records(owner):
    pid = owner.new_project()["id"]
    flows = f"/api/v1/projects/{pid}/lab/flows"
    runs = f"/api/v1/projects/{pid}/lab/runs"
    version = save(owner, pid).json()
    compiled = owner.client.post(
        f"{flows}/{version['id']}/compile", json={"max_attempts": 3}
    ).json()
    run_id = compiled["id"]

    events = [
        {
            "node_key": "dataset_1",
            "status": "succeeded",
            "outputs": {"rows": 1024},
            "resources": {"cpu": 0.4},
            "duration_ms": 1200,
        },
        {"node_key": "preprocess_1", "status": "succeeded", "duration_ms": 800},
        {"node_key": "train_1", "status": "succeeded", "duration_ms": 5000},
        {
            "node_key": "evaluate_1",
            "status": "failed",
            "failure_reason": "CUDA out of memory",
            "duration_ms": 300,
            "resources": {"gpu": 1},
        },
    ]
    recorded = owner.client.post(f"{runs}/{run_id}/events", json={"events": events})
    assert recorded.status_code == 200, recorded.text
    body = recorded.json()
    by_key = {node["node_key"]: node for node in body["nodes"]}
    assert by_key["dataset_1"]["status"] == "succeeded"
    assert by_key["dataset_1"]["outputs"] == {"rows": 1024}
    assert by_key["dataset_1"]["duration_ms"] == 1200
    assert by_key["evaluate_1"]["status"] == "failed"
    assert by_key["evaluate_1"]["failure_reason"] == "CUDA out of memory"
    assert by_key["statistics_1"]["status"] == "blocked"
    assert by_key["chart_1"]["status"] == "blocked"
    assert "evaluate_1" in by_key["statistics_1"]["failure_reason"]
    assert body["status"] == "failed"
    assert by_key["dataset_1"]["status"] != "not_executed"

    twin = owner.client.get(f"{runs}/{run_id}").json()
    assert twin["nodes"] == body["nodes"]
    assert twin["status"] == "failed"

    retried = owner.client.post(
        f"{runs}/{run_id}/retry", json={"node_key": "evaluate_1"}
    )
    assert retried.status_code == 200, retried.text
    retried_body = retried.json()
    retry_nodes = {node["node_key"]: node for node in retried_body["nodes"]}
    assert retry_nodes["evaluate_1"]["status"] == "pending"
    assert retry_nodes["evaluate_1"]["attempt"] == 2
    assert retry_nodes["evaluate_1"]["failure_reason"] is None
    assert retry_nodes["statistics_1"]["status"] == "blocked"
    assert "retried" in retry_nodes["statistics_1"]["failure_reason"]
    assert retried_body["runner"]["status"] == "unavailable"
    assert retried_body["status"] == "unavailable"
    again = owner.client.post(f"{runs}/{run_id}/retry", json={"node_key": "evaluate_1"})
    assert again.status_code == 409
    assert error_code(again) == "flow_run_state"

    unknown = owner.client.post(
        f"{runs}/{run_id}/events",
        json={"events": [{"node_key": "missing", "status": "succeeded"}]},
    )
    assert unknown.status_code == 422
    assert error_code(unknown) == "flow_node_unknown"
    no_reason = owner.client.post(
        f"{runs}/{run_id}/events",
        json={"events": [{"node_key": "evaluate_1", "status": "failed"}]},
    )
    assert no_reason.status_code == 422
    assert error_code(no_reason) == "flow_event_invalid"
    oversized = owner.client.post(
        f"{runs}/{run_id}/events",
        json={
            "events": [
                {
                    "node_key": "evaluate_1",
                    "status": "running",
                    "outputs": {"blob": "x" * 20000},
                }
            ]
        },
    )
    assert oversized.status_code == 422
    assert error_code(oversized) == "flow_event_bounds"


def test_retry_limit_and_archived_run_are_read_only(owner):
    project = owner.new_project()
    pid = project["id"]
    flows = f"/api/v1/projects/{pid}/lab/flows"
    runs = f"/api/v1/projects/{pid}/lab/runs"
    version = save(owner, pid).json()
    run = owner.client.post(
        f"{flows}/{version['id']}/compile", json={"max_attempts": 1}
    ).json()
    failed = owner.client.post(
        f"{runs}/{run['id']}/events",
        json={
            "events": [
                {
                    "node_key": "train_1",
                    "status": "failed",
                    "attempt": 1,
                    "failure_reason": "loss diverged",
                }
            ]
        },
    )
    assert failed.status_code == 200
    assert {item["node_key"]: item for item in failed.json()["nodes"]}["train_1"][
        "attempt"
    ] == 1
    capped = owner.client.post(
        f"{runs}/{run['id']}/retry", json={"node_key": "train_1"}
    )
    assert capped.status_code == 409
    assert error_code(capped) == "flow_retry_limit"

    archived = owner.client.patch(
        f"/api/v1/projects/{pid}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200
    assert owner.client.get(f"{runs}/{run['id']}").status_code == 200
    assert owner.client.post(
        f"{runs}/{run['id']}/retry", json={"node_key": "train_1"}
    ).status_code == 409
    assert owner.client.post(
        f"{runs}/{run['id']}/events",
        json={"events": [{"node_key": "dataset_1", "status": "succeeded"}]},
    ).status_code == 409


def test_twin_reads_the_version_bound_to_the_run_not_the_latest_draft(owner):
    pid = owner.new_project()["id"]
    flows = f"/api/v1/projects/{pid}/lab/flows"
    runs = f"/api/v1/projects/{pid}/lab/runs"
    first = save(owner, pid, title="bound version").json()
    run = owner.client.post(f"{flows}/{first['id']}/compile", json={}).json()
    changed = chain_nodes()
    changed[0]["label"] = "Renamed dataset"
    second = save(owner, pid, expected_version=1, title="new draft", nodes=changed)
    assert second.status_code == 201

    twin = owner.client.get(f"{runs}/{run['id']}").json()
    assert twin["flow_version"]["id"] == first["id"]
    assert twin["flow_version"]["version"] == 1
    assert {node["node_key"]: node["label"] for node in twin["nodes"]}["dataset_1"] == "数据集"
    assert all(node["status"] == "not_executed" for node in twin["nodes"])
    assert not any(node["status"] == "succeeded" for node in twin["nodes"])
    listed = owner.client.get(runs).json()
    assert listed["items"][0]["flow_version"]["id"] == first["id"]


class SubmittedRunner:
    name = "submitted-runner"

    def __init__(self):
        self.jobs = []

    def submit(self, job):
        self.jobs.append(job)
        return {
            "status": "submitted",
            "code": "",
            "job_id": "job-1",
            "backend": self.name,
        }


class FailingRunner:
    name = "failing-runner"

    def submit(self, job):
        raise lab_runner.RunnerError("bridge down")


def test_submitted_jobs_are_accepted_not_unavailable(owner, monkeypatch):
    pid = owner.new_project()["id"]
    flows = f"/api/v1/projects/{pid}/lab/flows"
    version = save(owner, pid).json()
    runner = SubmittedRunner()
    monkeypatch.setattr(lab_runner, "get_runner", lambda: runner)

    compiled = owner.client.post(f"{flows}/{version['id']}/compile", json={})
    assert compiled.status_code == 201, compiled.text
    body = compiled.json()
    assert body["status"] == "queued"
    assert body["runner"]["status"] == "available"
    assert body["failure_reason"] is None
    assert len(runner.jobs) == 1

    looped = owner.client.post(
        f"{flows}/{version['id']}/auto-loop",
        json={"max_attempts": 2, "budget_seconds": 600},
    )
    assert looped.status_code == 201, looped.text
    loop = looped.json()["loop"]
    # An accepted job is not terminal: the loop keeps its bounded attempts and records the id.
    assert loop["stop_reason"] == "attempt_cap"
    assert [item["status"] for item in loop["attempts"]] == ["submitted", "submitted"]
    assert [item["job_id"] for item in loop["attempts"]] == ["job-1", "job-1"]
    assert looped.json()["status"] == "queued"
    assert len(runner.jobs) == 3


def test_runner_errors_are_explicit_and_record_unavailable_state(owner, monkeypatch):
    pid = owner.new_project()["id"]
    flows = f"/api/v1/projects/{pid}/lab/flows"
    runs = f"/api/v1/projects/{pid}/lab/runs"
    version = save(owner, pid).json()
    run = owner.client.post(
        f"{flows}/{version['id']}/compile", json={"max_attempts": 3}
    ).json()
    failed = owner.client.post(
        f"{runs}/{run['id']}/events",
        json={
            "events": [
                {
                    "node_key": "train_1",
                    "status": "failed",
                    "attempt": 1,
                    "failure_reason": "loss diverged",
                }
            ]
        },
    )
    assert failed.status_code == 200, failed.text

    monkeypatch.setattr(lab_runner, "get_runner", lambda: FailingRunner())
    compiled = owner.client.post(f"{flows}/{version['id']}/compile", json={})
    assert compiled.status_code == 502
    assert error_code(compiled) == "runner_error"

    looped = owner.client.post(
        f"{flows}/{version['id']}/auto-loop",
        json={"max_attempts": 2, "budget_seconds": 600},
    )
    assert looped.status_code == 201, looped.text
    looped_body = looped.json()
    assert looped_body["status"] == "unavailable"
    assert looped_body["loop"]["stop_reason"] == "runner_unavailable"
    assert len(looped_body["loop"]["attempts"]) == 1
    assert looped_body["loop"]["attempts"][0]["status"] == "unavailable"
    assert all(node["status"] == "not_executed" for node in looped_body["nodes"])

    retried = owner.client.post(f"{runs}/{run['id']}/retry", json={"node_key": "train_1"})
    assert retried.status_code == 502
    assert error_code(retried) == "runner_error"
    # The retry itself was recorded, but the run stays explicitly unavailable.
    after = owner.client.get(f"{runs}/{run['id']}").json()
    assert after["status"] == "unavailable"
    retried_node = {node["node_key"]: node for node in after["nodes"]}["train_1"]
    assert retried_node["attempt"] == 2 and retried_node["status"] == "pending"


def test_flow_history_pages_through_older_versions(owner):
    pid = owner.new_project()["id"]
    flows = f"/api/v1/projects/{pid}/lab/flows"
    for version in range(3):
        saved = save(owner, pid, expected_version=version, title=f"Flow v{version + 1}")
        assert saved.status_code == 201, saved.text

    newest = owner.client.get(flows, params={"limit": 2}).json()
    assert [item["version"] for item in newest] == [3, 2]

    older = owner.client.get(flows, params={"limit": 1, "offset": 2}).json()
    assert [item["version"] for item in older] == [1]

    for params in ({"limit": 0}, {"limit": 51}, {"offset": -1}):
        assert owner.client.get(flows, params=params).status_code == 422
