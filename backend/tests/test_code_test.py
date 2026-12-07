"""Project test execution through an injected Runner bridge (AUDIT-06 / code.test)."""

import uuid
from datetime import UTC, datetime

from researchos import code_test
from tests.conftest import add_member


def _create_file(account, project_id, path, content, message="saved"):
    response = account.client.post(
        f"/api/v1/projects/{project_id}/code/files",
        json={"path": path, "content": content, "message": message},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _commands(account, project_id, change_set_id):
    return account.client.get(
        f"/api/v1/projects/{project_id}/code/test/commands",
        params={"change_set_id": change_set_id},
    )


def _run(account, project_id, change_set_id, command="pytest", timeout_seconds=120):
    return account.client.post(
        f"/api/v1/projects/{project_id}/code/test/runs",
        json={
            "change_set_id": change_set_id,
            "command": command,
            "timeout_seconds": timeout_seconds,
        },
    )


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    return parsed.astimezone(UTC)


def _commit_for(account, project_id, change_set_id):
    response = account.client.get(
        f"/api/v1/projects/{project_id}/code/git/commits", params={"limit": 50}
    )
    assert response.status_code == 200, response.text
    return next(
        item["commit"]
        for item in response.json()["items"]
        if item["change_set_id"] == change_set_id
    )


def _project_with_python_test(owner):
    project = owner.new_project()
    pid = project["id"]
    _create_file(owner, pid, "tests/test_calc.py", "def test_add():\n    assert 1 == 1\n")
    source = _create_file(owner, pid, "src/calc.py", "def add(a, b):\n    return a + b\n")
    return project, pid, source


class FakeRunner:
    name = "fake-test-runner"

    def __init__(self, outcome=None, raises=None):
        self.outcome = outcome
        self.raises = raises
        self.jobs = []

    def run(self, job):
        self.jobs.append(job)
        if self.raises is not None:
            raise self.raises
        return self.outcome


def test_code_test_permissions_archived_and_unavailable(owner, outsider, monkeypatch):
    project, pid, source = _project_with_python_test(owner)
    other = owner.new_project()
    viewer = add_member(owner, "viewer")
    change_set_id = source["change_set_id"]

    monkeypatch.setattr(code_test, "get_adapter", lambda settings: None)

    commands = _commands(viewer, pid, change_set_id)
    assert commands.status_code == 200, commands.text
    assert commands.headers["cache-control"] == "private, no-store"
    assert outsider.client.get(
        f"/api/v1/projects/{pid}/code/test/commands",
        params={"change_set_id": change_set_id},
    ).status_code == 404

    assert viewer.client.post(
        f"/api/v1/projects/{pid}/code/test/runs",
        json={"change_set_id": change_set_id, "command": "pytest"},
    ).status_code == 403
    assert outsider.client.post(
        f"/api/v1/projects/{pid}/code/test/runs",
        json={"change_set_id": change_set_id, "command": "pytest"},
    ).status_code == 404

    created = _run(owner, pid, change_set_id)
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "private, no-store"
    item = created.json()
    assert item["status"] == "unavailable"
    assert item["error_code"] == "code_test_runner_unavailable"
    assert item["exit_code"] is None
    assert item["passed"] is None and item["failed"] is None and item["skipped"] is None
    assert item["log"] is None and item["failed_cases"] == []
    assert item["started_at"] is None and item["finished_at"] is not None
    assert "不代表科研指标复现成功" in item["caveat"]
    assert _utc(item["created_at"]).tzinfo is UTC
    assert item["change_set_id"] == change_set_id
    assert item["commit"] == _commit_for(owner, pid, change_set_id)
    assert item["input_file_count"] == 2
    assert item["command"] == "pytest" and item["command_text"] == "pytest -q"

    run_url = f"/api/v1/projects/{pid}/code/test/runs/{item['id']}"
    assert viewer.client.get(run_url).status_code == 200
    assert viewer.client.get(run_url).headers["cache-control"] == "private, no-store"
    assert viewer.client.get(f"/api/v1/projects/{pid}/code/test/runs?limit=20").status_code == 200
    assert outsider.client.get(run_url).status_code == 404
    assert outsider.client.get(f"/api/v1/projects/{pid}/code/test/runs").status_code == 404
    assert owner.client.get(
        f"/api/v1/projects/{other['id']}/code/test/runs/{item['id']}"
    ).status_code == 404

    _archive = owner.client.patch(
        f"/api/v1/projects/{pid}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert _archive.status_code == 200, _archive.text
    assert _run(owner, pid, change_set_id).status_code == 409
    assert viewer.client.get(run_url).status_code == 200


def test_code_test_result_counts_and_version_binding(owner, monkeypatch):
    project, pid, source = _project_with_python_test(owner)
    change_set_id = source["change_set_id"]
    adapter = FakeRunner(
        code_test.CodeTestOutcome(
            status="succeeded",
            exit_code=0,
            duration_ms=812,
            passed=3,
            failed=0,
            skipped=1,
            log="3 passed, 1 skipped in 0.81s\n",
        )
    )
    monkeypatch.setattr(code_test, "get_adapter", lambda settings: adapter)

    response = _run(owner, pid, change_set_id, timeout_seconds=240)
    assert response.status_code == 201, response.text
    item = response.json()
    assert item["status"] == "succeeded"
    assert item["exit_code"] == 0
    assert item["duration_ms"] == 812
    assert (item["passed"], item["failed"], item["skipped"]) == (3, 0, 1)
    assert item["runner_name"] == "fake-test-runner"
    assert item["timeout_seconds"] == 240
    assert item["log"] == "3 passed, 1 skipped in 0.81s\n"
    assert item["log_truncated"] is False and item["log_parsed"] is True
    assert item["failed_cases"] == []
    assert item["started_at"] is not None and item["finished_at"] is not None

    assert len(adapter.jobs) == 1
    job = adapter.jobs[0]
    assert str(job.project_id) == pid
    assert str(job.change_set_id) == change_set_id
    assert job.commit == _commit_for(owner, pid, change_set_id)
    assert job.command_label == "pytest" and job.command_text == "pytest -q"
    assert job.language == "python" and job.timeout_seconds == 240
    files = {entry["path"]: entry["content"] for entry in job.files}
    assert set(files) == {"tests/test_calc.py", "src/calc.py"}
    assert "def add(a, b)" in files["src/calc.py"]

    listed = owner.client.get(f"/api/v1/projects/{pid}/code/test/runs")
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()["items"]] == [item["id"]]
    assert listed.json()["has_more"] is False


def test_code_test_failure_timeout_and_unparsable_log(owner, monkeypatch):
    _, pid, source = _project_with_python_test(owner)
    change_set_id = source["change_set_id"]

    failed = FakeRunner(
        code_test.CodeTestOutcome(
            status="failed",
            exit_code=1,
            log=(
                "2 passed, 1 failed in 0.20s\n"
                "FAILED tests/test_calc.py::test_add - assert 1 == 2\n"
            ),
        )
    )
    monkeypatch.setattr(code_test, "get_adapter", lambda settings: failed)
    response = _run(owner, pid, change_set_id)
    assert response.status_code == 201, response.text
    item = response.json()
    assert item["status"] == "failed"
    assert item["exit_code"] == 1
    assert item["passed"] == 2 and item["failed"] == 1
    assert item["failed_cases"] == ["tests/test_calc.py::test_add"]
    assert item["log_parsed"] is True
    assert item["failed_cases_note"] is None

    unparsable = FakeRunner(
        code_test.CodeTestOutcome(
            status="failed", exit_code=1, log="suite could not start: boom\n"
        )
    )
    monkeypatch.setattr(code_test, "get_adapter", lambda settings: unparsable)
    unclear = _run(owner, pid, change_set_id).json()
    assert unclear["status"] == "failed"
    assert unclear["passed"] is None and unclear["failed"] is None
    assert unclear["failed_cases"] == []
    assert unclear["log_parsed"] is False
    assert unclear["log"] == "suite could not start: boom\n"
    assert "未能从日志中安全解析" in unclear["failed_cases_note"]

    monkeypatch.setattr(
        code_test,
        "get_adapter",
        lambda settings: FakeRunner(raises=code_test.CodeTestTimeout("too slow")),
    )
    timed_out = _run(owner, pid, change_set_id).json()
    assert timed_out["status"] == "timeout"
    assert timed_out["error_code"] == "code_test_timeout"
    assert timed_out["finished_at"] is not None
    assert timed_out["status"] != "succeeded"

    monkeypatch.setattr(
        code_test,
        "get_adapter",
        lambda settings: FakeRunner(raises=code_test.CodeTestRunnerError("bridge down")),
    )
    broken = _run(owner, pid, change_set_id).json()
    assert broken["status"] == "error"
    assert broken["error_code"] == "code_test_runner_error"
    assert broken["exit_code"] is None and broken["passed"] is None

    statuses = [
        row["status"]
        for row in owner.client.get(
            f"/api/v1/projects/{pid}/code/test/runs"
        ).json()["items"]
    ]
    assert sorted(statuses) == sorted(["error", "timeout", "failed", "failed"])


def test_code_test_log_bounds_and_no_invented_counts(owner, monkeypatch):
    _, pid, source = _project_with_python_test(owner)
    change_set_id = source["change_set_id"]
    huge_log = ("测试" * 30_000) + "\nno machine summary here\n"
    names = [f"tests/test_calc.py::test_{index}" for index in range(60)]
    adapter = FakeRunner(
        code_test.CodeTestOutcome(status="succeeded", exit_code=0, log=huge_log)
    )
    monkeypatch.setattr(code_test, "get_adapter", lambda settings: adapter)
    item = _run(owner, pid, change_set_id).json()

    assert item["status"] == "succeeded"
    assert item["passed"] is None and item["failed"] is None and item["skipped"] is None
    assert item["log_parsed"] is False
    assert item["log_truncated"] is True
    log = item["log"]
    assert log is not None
    assert len(log.encode("utf-8")) <= 64 * 1024
    assert "[truncated" in log
    assert item["failed_cases"] == []

    long_names = tuple(("x" * 990) + f"{index:04d}" for index in range(60))
    adapter.outcome = code_test.CodeTestOutcome(
        status="failed", exit_code=1, failed_cases=long_names
    )
    second = _run(owner, pid, change_set_id).json()
    assert second["status"] == "failed"
    assert second["passed"] is None and second["failed"] is None
    assert len(second["failed_cases"]) == 50
    assert all(len(name) <= 300 for name in second["failed_cases"])

    adapter.outcome = code_test.CodeTestOutcome(
        status="failed", exit_code=1, failed_cases=tuple(names)
    )
    third = _run(owner, pid, change_set_id).json()
    assert third["failed_cases"] == names[:50]


def test_code_test_command_validation_and_snapshot(owner, monkeypatch):
    project = owner.new_project()
    pid = project["id"]
    first = _create_file(owner, pid, "a.py", "def test_a():\n    assert True\n")
    second = _create_file(owner, pid, "b.py", "def test_b():\n    assert True\n")
    assert first["change_set_id"] != second["change_set_id"]

    commands = _commands(owner, pid, first["change_set_id"]).json()
    by_label = {item["label"]: item for item in commands["items"]}
    assert by_label["pytest"]["available"] is True
    assert by_label["npm_test"]["available"] is False
    assert commands["commit"] == _commit_for(owner, pid, first["change_set_id"])
    assert commands["max_timeout_seconds"] == 600
    assert "不代表科研指标复现成功" in commands["caveat"]

    unknown = owner.client.post(
        f"/api/v1/projects/{pid}/code/test/runs",
        json={"change_set_id": first["change_set_id"], "command": "make test"},
    )
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "code_test_command_invalid"
    assert _run(owner, pid, first["change_set_id"], timeout_seconds=0).status_code == 422
    assert _run(owner, pid, first["change_set_id"], timeout_seconds=601).status_code == 422
    unavailable = _run(owner, pid, first["change_set_id"], command="npm_test")
    assert unavailable.status_code == 422
    assert unavailable.json()["error"]["code"] == "code_test_command_invalid"
    assert _run(owner, pid, str(uuid.uuid4())).status_code == 404
    assert owner.client.post(
        f"/api/v1/projects/{pid}/code/test/runs",
        json={
            "change_set_id": first["change_set_id"],
            "command": "pytest",
            "extra": "not allowed",
        },
    ).status_code == 422

    adapter = FakeRunner(
        code_test.CodeTestOutcome(status="succeeded", exit_code=0, log="1 passed in 0.01s")
    )
    monkeypatch.setattr(code_test, "get_adapter", lambda settings: adapter)
    old = _run(owner, pid, first["change_set_id"])
    assert old.status_code == 201, old.text
    assert [entry["path"] for entry in adapter.jobs[0].files] == ["a.py"]

    package = _create_file(owner, pid, "package.json", '{"scripts":{"test":"jest"}}\n')
    options = _commands(owner, pid, package["change_set_id"]).json()["items"]
    assert {item["label"] for item in options if item["available"]} == {
        "pytest",
        "npm_test",
    }
    npm = _run(owner, pid, package["change_set_id"], command="npm_test")
    assert npm.status_code == 201, npm.text
    assert npm.json()["command_text"] == "npm test"
    assert npm.json()["language"] == "javascript"
    assert adapter.jobs[-1].command_label == "npm_test"
