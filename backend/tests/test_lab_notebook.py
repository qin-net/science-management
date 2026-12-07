"""Notebook snapshots, the external runner seam and GPU allocation rules (LAB-08/09/11)."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from researchos import runner
from researchos.db import get_engine
from researchos.models import GpuAllocation
from tests.conftest import add_member


def _cells(*items):
    return [{"type": kind, "content": content} for kind, content in items]


def _create(account, project_id, name="Analysis", cells=None):
    response = account.client.post(
        f"/api/v1/projects/{project_id}/notebooks",
        json={"name": name, "description": "", "cells": cells or _cells(("code", "print(1)"))},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _archive(account, project):
    response = account.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert response.status_code == 200, response.text


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    return parsed.astimezone(UTC)


def test_notebook_permissions_and_archived_readonly(owner, outsider):
    project = owner.new_project()
    other = owner.new_project()
    viewer = add_member(owner, "viewer")
    pid = project["id"]
    path = f"/api/v1/projects/{pid}/notebooks"
    payload = {"name": "分析", "description": "说明", "cells": _cells(("code", "print(1)"))}

    assert viewer.client.post(path, json=payload).status_code == 403
    assert outsider.client.get(path).status_code == 404
    assert outsider.client.post(path.replace(pid, other["id"]), json=payload).status_code == 404

    created = owner.client.post(path, json=payload)
    assert created.status_code == 201, created.text
    item = created.json()
    assert created.headers["cache-control"] == "private, no-store"
    assert item["current_version"] == 1
    assert [cell["index"] for cell in item["cells"]] == [0]
    assert item["cells"][0]["type"] == "code"
    assert _utc(item["created_at"]).tzinfo is UTC

    assert viewer.client.get(f"{path}/{item['id']}").json() == item
    assert viewer.client.put(
        f"{path}/{item['id']}",
        json={**payload, "expected_version": 1},
    ).status_code == 403
    assert outsider.client.get(f"{path}/{item['id']}").status_code == 404
    assert owner.client.get(f"{path}/{item['id']}".replace(pid, other["id"])).status_code == 404

    duplicate = owner.client.post(path, json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "notebook_name_exists"

    saved = owner.client.put(
        f"{path}/{item['id']}",
        json={
            "name": "分析",
            "description": "更新",
            "expected_version": 1,
            "cells": _cells(("markdown", "# 标题"), ("code", "print(2)")),
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["current_version"] == 2
    assert [cell["type"] for cell in saved.json()["cells"]] == ["markdown", "code"]
    assert viewer.client.get(f"{path}/{item['id']}").json()["current_version"] == 2
    assert viewer.client.get(path).json()[0]["cell_count"] == 2
    assert viewer.client.get(path).headers["cache-control"] == "private, no-store"

    _archive(owner, project)
    assert owner.client.post(path, json={**payload, "name": "另一个"}).status_code == 409
    assert owner.client.put(
        f"{path}/{item['id']}",
        json={**payload, "expected_version": 2},
    ).status_code == 409
    assert viewer.client.get(f"{path}/{item['id']}").status_code == 200


def test_notebook_versions_are_immutable_and_conflict(owner, outsider):
    project = owner.new_project()
    viewer = add_member(owner, "viewer")
    pid = project["id"]
    base = f"/api/v1/projects/{pid}/notebooks"
    item = _create(owner, pid, cells=_cells(("code", "v1")))
    url = f"{base}/{item['id']}"

    second = owner.client.put(
        url,
        json={
            "name": "Analysis",
            "expected_version": 1,
            "cells": _cells(("code", "v2"), ("markdown", "note")),
        },
    )
    assert second.status_code == 200, second.text
    conflict = owner.client.put(
        url,
        json={"name": "Analysis", "expected_version": 1, "cells": _cells(("code", "stale"))},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "notebook_version_conflict"
    assert conflict.json()["error"]["details"]["current_version"] == 2

    v1 = viewer.client.get(f"{url}/versions/1")
    assert v1.status_code == 200
    assert v1.headers["cache-control"] == "private, no-store"
    assert [cell["content"] for cell in v1.json()["cells"]] == ["v1"]
    v2 = owner.client.get(f"{url}/versions/2").json()
    assert [cell["content"] for cell in v2["cells"]] == ["v2", "note"]

    third = owner.client.put(
        url,
        json={"name": "Analysis", "expected_version": 2, "cells": _cells(("code", "v3"))},
    )
    assert third.status_code == 200
    still_v1 = viewer.client.get(f"{url}/versions/1").json()
    assert [cell["content"] for cell in still_v1["cells"]] == ["v1"]
    still_v2 = viewer.client.get(f"{url}/versions/2").json()
    assert [cell["content"] for cell in still_v2["cells"]] == ["v2", "note"]

    versions = viewer.client.get(url + "/versions").json()
    assert [row["version_no"] for row in versions] == [3, 2, 1]
    assert [row["cell_count"] for row in versions] == [1, 2, 1]
    assert owner.client.get(f"{url}/versions/9").status_code == 404
    assert outsider.client.get(url + "/versions").status_code == 404


def test_notebook_cell_order_types_and_bounds(owner):
    project = owner.new_project()
    pid = project["id"]
    base = f"/api/v1/projects/{pid}/notebooks"

    item = _create(
        owner,
        pid,
        cells=_cells(("markdown", "# A"), ("code", "x = 1"), ("markdown", "- B")),
    )
    assert [cell["index"] for cell in item["cells"]] == [0, 1, 2]
    assert [cell["type"] for cell in item["cells"]] == ["markdown", "code", "markdown"]
    assert len({cell["id"] for cell in item["cells"]}) == 3

    assert owner.client.post(
        base, json={"name": " ", "cells": _cells(("code", "x"))}
    ).status_code == 422
    assert owner.client.post(
        base, json={"name": "bad", "cells": [{"type": "python", "content": "x"}]}
    ).status_code == 422
    assert owner.client.post(
        base, json={"name": "long", "cells": _cells(("code", "x" * 20001))}
    ).status_code == 422
    assert owner.client.post(
        base,
        json={
            "name": "many",
            "cells": [{"type": "code", "content": "x"} for _ in range(101)],
        },
    ).status_code == 422
    assert owner.client.post(
        base,
        json={
            "name": "total",
            "cells": [{"type": "code", "content": "x" * 20000} for _ in range(11)],
        },
    ).status_code == 422

    executions = f"{base}/{item['id']}/executions"
    markdown = item["cells"][0]
    assert owner.client.post(
        executions, json={"version_id": item["version_id"], "cell_id": markdown["id"]}
    ).status_code == 422
    assert owner.client.post(
        executions, json={"version_id": item["version_id"], "cell_id": "missing"}
    ).status_code == 422

    empty = owner.client.put(
        f"{base}/{item['id']}",
        json={
            "name": "Analysis",
            "expected_version": 1,
            "cells": [{"type": "code", "content": ""}],
        },
    )
    assert empty.status_code == 200
    empty_version = empty.json()
    assert owner.client.post(
        executions,
        json={
            "version_id": empty_version["version_id"],
            "cell_id": empty_version["cells"][0]["id"],
        },
    ).status_code == 422


def test_execution_is_unavailable_without_runner_and_never_runs_in_process(
    owner, outsider, tmp_path
):
    project = owner.new_project()
    viewer = add_member(owner, "viewer")
    pid = project["id"]
    marker = tmp_path / "must-not-exist.txt"
    code = f"open({str(marker)!r}, 'w').write('ran')"
    item = _create(owner, pid, cells=_cells(("code", code)))
    base = f"/api/v1/projects/{pid}/notebooks/{item['id']}"
    cell = item["cells"][0]

    assert viewer.client.post(
        f"{base}/executions", json={"version_id": item["version_id"], "cell_id": cell["id"]}
    ).status_code == 403
    assert outsider.client.post(
        f"{base}/executions", json={"version_id": item["version_id"], "cell_id": cell["id"]}
    ).status_code == 404

    created = owner.client.post(
        f"{base}/executions", json={"version_id": item["version_id"], "cell_id": cell["id"]}
    )
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "private, no-store"
    execution = created.json()
    assert execution["status"] == "unavailable"
    assert execution["error_code"] == "runner_unavailable"
    assert execution["runner_job_id"] is None and execution["output"] is None
    assert execution["started_at"] is None and execution["finished_at"] is None
    assert not marker.exists()

    fetched = viewer.client.get(f"{base}/executions/{execution['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "unavailable"
    assert not marker.exists()
    listed = viewer.client.get(f"{base}/executions").json()
    assert [row["id"] for row in listed] == [execution["id"]]
    assert viewer.client.get(f"{base}/executions").headers["cache-control"] == "private, no-store"

    _archive(owner, project)
    assert owner.client.post(
        f"{base}/executions", json={"version_id": item["version_id"], "cell_id": cell["id"]}
    ).status_code == 409
    assert viewer.client.get(f"{base}/executions/{execution['id']}").status_code == 200


class FakeAdapter:
    name = "fake-runner"

    def __init__(self, outcomes=None, submit_error=False):
        self.outcomes = list(outcomes or [])
        self.submit_error = submit_error
        self.jobs = []
        self.polls = []

    def submit(self, job):
        self.jobs.append(job)
        if self.submit_error:
            raise runner.RunnerError("bridge down")
        return "job-001"

    def poll(self, job_id):
        self.polls.append(job_id)
        return self.outcomes.pop(0)


def test_execution_lifecycle_with_injected_adapter(owner, outsider, monkeypatch):
    project = owner.new_project()
    other = owner.new_project()
    pid = project["id"]
    item = _create(owner, pid, cells=_cells(("code", "print(42)")))
    base = f"/api/v1/projects/{pid}/notebooks/{item['id']}"
    cell = item["cells"][0]
    payload = {"version_id": item["version_id"], "cell_id": cell["id"]}

    adapter = FakeAdapter(
        [
            runner.RunnerOutcome(
                status="succeeded", output="42\n", duration_ms=17
            )
        ]
    )
    monkeypatch.setattr(runner, "get_adapter", lambda settings: adapter)
    created = owner.client.post(f"{base}/executions", json=payload)
    assert created.status_code == 201, created.text
    execution = created.json()
    assert execution["status"] == "running"
    assert execution["runner_name"] == "fake-runner"
    assert execution["runner_job_id"] == "job-001"
    assert execution["started_at"] is not None and execution["finished_at"] is None
    assert adapter.jobs[0].code == "print(42)"
    assert str(adapter.jobs[0].version_id) == item["version_id"]

    done = owner.client.get(f"{base}/executions/{execution['id']}")
    assert done.status_code == 200
    assert done.json()["status"] == "succeeded"
    assert done.json()["output"] == "42\n"
    assert done.json()["duration_ms"] == 17
    assert done.json()["finished_at"] is not None
    assert adapter.polls == ["job-001"]
    assert owner.client.get(f"{base}/executions/{execution['id']}").json() == done.json()

    failed_adapter = FakeAdapter(
        [
            runner.RunnerOutcome(
                status="failed",
                error_code="oom",
                error_message="CUDA out of memory",
                duration_ms=9,
            )
        ]
    )
    monkeypatch.setattr(runner, "get_adapter", lambda settings: failed_adapter)
    failed = owner.client.post(f"{base}/executions", json=payload).json()
    assert failed["status"] == "running"
    resolved = owner.client.get(f"{base}/executions/{failed['id']}").json()
    assert resolved["status"] == "failed"
    assert resolved["error_code"] == "oom"
    assert resolved["error_message"] == "CUDA out of memory"

    broken = FakeAdapter(submit_error=True)
    monkeypatch.setattr(runner, "get_adapter", lambda settings: broken)
    unavailable = owner.client.post(f"{base}/executions", json=payload).json()
    assert unavailable["status"] == "unavailable"
    assert unavailable["runner_job_id"] is None and unavailable["output"] is None
    assert unavailable["error_code"] == "runner_unavailable"

    foreign = _create(owner, other["id"])
    assert owner.client.post(
        f"{base}/executions",
        json={"version_id": foreign["version_id"], "cell_id": foreign["cells"][0]["id"]},
    ).status_code == 404
    assert outsider.client.post(f"{base}/executions", json=payload).status_code == 404


def test_gpu_capacity_queue_and_deny_rules(owner, outsider):
    project = owner.new_project()
    other = owner.new_project()
    viewer = add_member(owner, "viewer")
    pid = project["id"]
    base = f"/api/v1/projects/{pid}"
    resources = f"{base}/gpu-resources"
    allocations = f"{base}/gpu-allocations"
    payload = {"name": "A100", "gpu_model": "A100 80GB", "memory_gb": 80, "total_count": 2}

    assert viewer.client.post(resources, json=payload).status_code == 403
    assert outsider.client.get(resources).status_code == 404
    assert viewer.client.post(
        allocations,
        json={
            "resource_id": "00000000-0000-0000-0000-000000000000",
            "gpu_count": 1,
            "duration_minutes": 1,
        },
    ).status_code == 403

    created = owner.client.post(resources, json=payload)
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "private, no-store"
    resource = created.json()
    assert resource["available"] == 2 and resource["active_grants"] == 0
    assert _utc(resource["created_at"]).tzinfo is UTC
    assert owner.client.post(resources, json=payload).status_code == 409
    assert owner.client.post(
        resources, json={**payload, "name": "zero", "total_count": 0}
    ).status_code == 422
    assert owner.client.post(
        resources, json={**payload, "name": "big", "total_count": 65}
    ).status_code == 422
    assert owner.client.post(
        resources, json={**payload, "name": "memory", "memory_gb": 0}
    ).status_code == 422

    first = owner.client.post(
        allocations,
        json={
            "resource_id": resource["id"],
            "gpu_count": 2,
            "duration_minutes": 60,
            "purpose": "训练",
        },
    )
    assert first.status_code == 201, first.text
    granted = first.json()
    assert granted["status"] == "granted" and granted["resource_name"] == "A100"
    assert granted["expires_at"] is not None
    assert _utc(granted["expires_at"]) > _utc(granted["granted_at"])

    queued = owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 30},
    ).json()
    assert queued["status"] == "queued" and queued["expires_at"] is None
    too_big = owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 3, "duration_minutes": 30},
    ).json()
    assert too_big["status"] == "denied"
    assert too_big["reason"] == "gpu_capacity_exceeded"
    assert owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 0, "duration_minutes": 30},
    ).status_code == 422
    assert owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 1441},
    ).status_code == 422

    disabled = owner.client.patch(
        f"{resources}/{resource['id']}", json={"status": "disabled"}
    )
    assert disabled.status_code == 200 and disabled.json()["status"] == "disabled"
    denied = owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 30},
    ).json()
    assert denied["status"] == "denied"
    assert denied["reason"] == "gpu_resource_disabled"
    assert owner.client.patch(
        f"{resources}/{resource['id']}", json={"status": "active"}
    ).status_code == 200

    cancelled = viewer.client.post(f"{allocations}/{granted['id']}/cancel")
    assert cancelled.status_code == 403
    promoted = owner.client.post(f"{allocations}/{granted['id']}/cancel")
    assert promoted.status_code == 200
    assert promoted.json()["status"] == "cancelled"
    listed = viewer.client.get(allocations).json()
    promoted_row = next(row for row in listed if row["id"] == queued["id"])
    assert promoted_row["status"] == "granted"
    assert promoted_row["granted_at"] is not None

    capacity = owner.client.get(resources).json()[0]
    assert capacity["active_grants"] == 1 and capacity["available"] == 1
    assert capacity["queued_requests"] == 0

    extra = owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 15},
    ).json()
    assert extra["status"] == "granted"
    waiting = owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 15},
    ).json()
    assert waiting["status"] == "queued"
    assert owner.client.post(f"{allocations}/{waiting['id']}/cancel").json()["status"] == (
        "cancelled"
    )
    closed = owner.client.post(f"{allocations}/{waiting['id']}/cancel")
    assert closed.status_code == 409
    assert closed.json()["error"]["code"] == "gpu_allocation_closed"

    assert viewer.client.get(f"{allocations}?resource_id={resource['id']}").status_code == 200
    assert outsider.client.get(allocations).status_code == 404
    assert owner.client.get(f"{allocations}?resource_id={other['id']}").status_code == 404

    _archive(owner, project)
    assert owner.client.post(resources, json={**payload, "name": "later"}).status_code == 409
    assert owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 15},
    ).status_code == 409
    assert viewer.client.get(resources).status_code == 200


def test_execution_output_is_bounded_sanitized_and_keeps_partial_failure(
    owner, monkeypatch
):
    project = owner.new_project()
    pid = project["id"]
    item = _create(owner, pid, cells=_cells(("code", "print(1)")))
    base = f"/api/v1/projects/{pid}/notebooks/{item['id']}"
    payload = {"version_id": item["version_id"], "cell_id": item["cells"][0]["id"]}

    huge = FakeAdapter(
        [runner.RunnerOutcome(status="succeeded", output="A" * 30_000 + "\ud800")]
    )
    monkeypatch.setattr(runner, "get_adapter", lambda settings: huge)
    created = owner.client.post(f"{base}/executions", json=payload).json()
    resolved = owner.client.get(f"{base}/executions/{created['id']}").json()
    assert resolved["status"] == "succeeded"
    output = resolved["output"]
    assert output is not None and len(output) <= 20_000
    assert output.endswith(runner.TRUNCATION_MARKER)
    output.encode("utf-8")  # lone surrogates were removed, not propagated

    partial = FakeAdapter(
        [
            runner.RunnerOutcome(
                status="failed",
                output="before the kernel died\n",
                error_code="jupyter_kernel_dead",
                error_message="the kernel channel closed",
            )
        ]
    )
    monkeypatch.setattr(runner, "get_adapter", lambda settings: partial)
    dying = owner.client.post(f"{base}/executions", json=payload).json()
    failed = owner.client.get(f"{base}/executions/{dying['id']}").json()
    assert failed["status"] == "failed"
    assert failed["output"] == "before the kernel died\n"
    assert failed["error_code"] == "jupyter_kernel_dead"


def test_terminal_execution_polling_is_idempotent_and_out_of_order_safe(owner, monkeypatch):
    project = owner.new_project()
    pid = project["id"]
    item = _create(owner, pid, cells=_cells(("code", "print(1)")))
    base = f"/api/v1/projects/{pid}/notebooks/{item['id']}"

    adapter = FakeAdapter(
        [
            runner.RunnerOutcome(status="succeeded", output="42\n", duration_ms=5),
            # A later/duplicate poll reports running; it must not regress the terminal row.
            runner.RunnerOutcome(status="running"),
        ]
    )
    monkeypatch.setattr(runner, "get_adapter", lambda settings: adapter)
    created = owner.client.post(
        f"{base}/executions",
        json={"version_id": item["version_id"], "cell_id": item["cells"][0]["id"]},
    ).json()
    first = owner.client.get(f"{base}/executions/{created['id']}").json()
    second = owner.client.get(f"{base}/executions/{created['id']}").json()
    assert first["status"] == "succeeded" and first["output"] == "42\n"
    assert second == first
    assert adapter.polls == ["job-001"]


def test_gpu_lease_expires_at_exact_boundary_and_promotes_queue(owner, monkeypatch):
    import researchos.api.lab_notebook as lab_notebook_api

    project = owner.new_project()
    pid = project["id"]
    resources = f"/api/v1/projects/{pid}/gpu-resources"
    allocations = f"/api/v1/projects/{pid}/gpu-allocations"

    resource = owner.client.post(
        resources,
        json={"name": "A100", "gpu_model": "A100 80GB", "memory_gb": 80, "total_count": 1},
    ).json()
    first = owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 60},
    ).json()
    waiting = owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 15},
    ).json()
    assert first["status"] == "granted" and waiting["status"] == "queued"

    boundary = datetime(2030, 1, 1, tzinfo=UTC)
    with Session(get_engine()) as session:
        session.execute(
            update(GpuAllocation)
            .where(GpuAllocation.id == uuid.UUID(first["id"]))
            .values(expires_at=boundary)
        )
        session.commit()

    # One second before the boundary the grant is still active and the queue waits.
    monkeypatch.setattr(
        lab_notebook_api, "utcnow", lambda: boundary - timedelta(seconds=1)
    )
    before = owner.client.get(allocations).json()
    assert next(row for row in before if row["id"] == first["id"])["status"] == "granted"
    assert next(row for row in before if row["id"] == waiting["id"])["status"] == "queued"

    # At exactly expires_at the lease is expired and the FIFO waiter is promoted.
    monkeypatch.setattr(lab_notebook_api, "utcnow", lambda: boundary)
    at_boundary = owner.client.get(allocations).json()
    expired = next(row for row in at_boundary if row["id"] == first["id"])
    promoted = next(row for row in at_boundary if row["id"] == waiting["id"])
    assert expired["status"] == "expired"
    assert promoted["status"] == "granted"
    assert promoted["granted_at"] is not None and promoted["expires_at"] is not None


def test_disabled_gpu_resource_does_not_promote_queued(owner):
    project = owner.new_project()
    pid = project["id"]
    resources = f"/api/v1/projects/{pid}/gpu-resources"
    allocations = f"/api/v1/projects/{pid}/gpu-allocations"
    resource = owner.client.post(
        resources,
        json={"name": "A100", "gpu_model": "A100 80GB", "memory_gb": 80, "total_count": 1},
    ).json()
    granted = owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 60},
    ).json()
    waiting = owner.client.post(
        allocations,
        json={"resource_id": resource["id"], "gpu_count": 1, "duration_minutes": 15},
    ).json()
    assert granted["status"] == "granted" and waiting["status"] == "queued"

    assert owner.client.patch(
        f"{resources}/{resource['id']}", json={"status": "disabled"}
    ).status_code == 200
    # Cancelling the granted lease frees capacity, but a disabled resource must not promote.
    assert owner.client.post(f"{allocations}/{granted['id']}/cancel").status_code == 200
    listed = owner.client.get(allocations).json()
    assert next(row for row in listed if row["id"] == waiting["id"])["status"] == "queued"
    capacity = owner.client.get(resources).json()[0]
    assert capacity["status"] == "disabled"
    assert capacity["active_grants"] == 0 and capacity["queued_requests"] == 1

    # Re-enabling the resource runs the same sweep and promotes the FIFO waiter.
    assert owner.client.patch(
        f"{resources}/{resource['id']}", json={"status": "active"}
    ).status_code == 200
    listed = owner.client.get(allocations).json()
    assert next(row for row in listed if row["id"] == waiting["id"])["status"] == "granted"
