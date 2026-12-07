"""EXTRA-08: compare an experiment record with current rows without claiming execution."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from researchos.api.reproducibility import ARTIFACT_MAX_BYTES, _input_check
from researchos.db import get_engine
from researchos.models import ExperimentArtifact, ExperimentInputVersion, ExperimentRun
from tests.conftest import add_member


def _project_with_run(owner, *, linked: bool = True):
    project = owner.new_project()
    pid = project["id"]
    runs = f"/api/v1/projects/{pid}/experiment-runs"
    payload = {
        "title": "Reproduce me",
        "commit": "c" * 40,
        "seed": 3,
        "parameters": "lr=0.1",
        "result": "observed",
        "outcome": "completed",
    }
    if linked:
        inputs = f"/api/v1/projects/{pid}/experiment-input-versions"
        dataset = owner.client.post(
            inputs, json={"kind": "dataset", "name": "Bench", "version": "v2"}
        ).json()
        environment = owner.client.post(
            inputs, json={"kind": "environment", "name": "CUDA", "version": "12.1"}
        ).json()
        payload.update(
            {"dataset_input_id": dataset["id"], "environment_input_id": environment["id"]}
        )
    else:
        payload.update({"dataset_version": "manual data", "environment": "manual env"})
    run = owner.client.post(runs, json=payload)
    assert run.status_code == 201, run.text
    return pid, runs, run.json()


def _upload_artifact(
    owner, runs: str, run_id: str, data: bytes = b"result bytes", filename: str = "result.bin"
):
    response = owner.client.post(
        f"{runs}/{run_id}/artifacts",
        params={"filename": filename},
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _archive(account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    response = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert response.status_code == 200, response.text


def _pending_reruns(project_id: str, original_id: str) -> list[ExperimentRun]:
    with Session(get_engine()) as db:
        rows = list(
            db.scalars(
                select(ExperimentRun).where(
                    ExperimentRun.project_id == uuid.UUID(project_id)
                )
            )
        )
    return [
        row
        for row in rows
        if row.record.get("rerun_of") == original_id
        and row.record.get("outcome") == "pending"
    ]


def test_reproduce_reports_present_inputs_and_artifacts(owner, outsider):
    pid, runs, run = _project_with_run(owner)
    _upload_artifact(owner, runs, run["id"])
    viewer = add_member(owner, "viewer")
    url = f"{runs}/{run['id']}/reproduce"
    assert viewer.client.post(url).status_code == 200
    assert outsider.client.post(url).status_code == 404

    response = owner.client.post(url)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["status"] == "reproducible"
    assert body["execution_claimed"] is False
    assert [item["kind"] for item in body["items"]] == [
        "dataset",
        "environment",
        "artifact",
    ]
    assert all(item["status"] == "present" for item in body["items"])
    assert all(item["detail"] for item in body["items"])
    assert body["rerun"] is None
    assert body["rerun_of"] is None and body["rerun_chain"] == []


def test_reproduce_is_incomplete_without_linked_versions(owner):
    _pid, runs, run = _project_with_run(owner, linked=False)
    body = owner.client.post(f"{runs}/{run['id']}/reproduce").json()
    assert body["status"] == "incomplete"
    missing = [item for item in body["items"] if item["status"] == "missing"]
    assert {item["kind"] for item in missing} == {"dataset", "environment"}
    assert all("does not link" in (item["detail"] or "") for item in missing)
    assert body["execution_claimed"] is False


def test_multiple_artifacts_have_independent_statuses_and_stable_order(owner):
    _pid, runs, run = _project_with_run(owner)
    present = _upload_artifact(owner, runs, run["id"], b"present-bytes", "present.bin")
    changed = _upload_artifact(owner, runs, run["id"], b"original-bytes", "changed.bin")
    missing = _upload_artifact(owner, runs, run["id"], b"x", "missing.bin")
    with Session(get_engine()) as db:
        db.execute(
            update(ExperimentArtifact)
            .where(ExperimentArtifact.id == uuid.UUID(changed["id"]))
            .values(content=b"tampered")
        )
        # Empty bytes are reachable only through storage damage, and must be reported as missing
        # instead of silently hashing an empty blob as if it were the recorded artifact.
        db.execute(
            update(ExperimentArtifact)
            .where(ExperimentArtifact.id == uuid.UUID(missing["id"]))
            .values(content=b"")
        )
        db.commit()

    first = owner.client.post(f"{runs}/{run['id']}/reproduce").json()
    second = owner.client.post(f"{runs}/{run['id']}/reproduce").json()
    assert first["items"] == second["items"]
    assert first["status"] == "incomplete"
    assert first["execution_claimed"] is False
    statuses = {
        item["label"]: item["status"] for item in first["items"] if item["kind"] == "artifact"
    }
    assert statuses == {
        "present.bin": "present",
        "changed.bin": "changed",
        "missing.bin": "missing",
    }
    details = {
        item["label"]: item["detail"] for item in first["items"] if item["kind"] == "artifact"
    }
    assert "SHA-256" in details["changed.bin"]
    assert "empty" in details["missing.bin"]
    assert "matched" in details["present.bin"]
    assert f"{present['size_bytes']} bytes" in details["present.bin"]


def test_deleted_and_renamed_input_rows_are_reported(owner):
    pid, runs, run = _project_with_run(owner)
    other = owner.new_project()
    with Session(get_engine()) as db:
        # A row moved to another project is no longer usable by this run.
        db.execute(
            update(ExperimentInputVersion)
            .where(ExperimentInputVersion.id == uuid.UUID(run["dataset_input_id"]))
            .values(project_id=uuid.UUID(other["id"]))
        )
        db.execute(
            update(ExperimentInputVersion)
            .where(ExperimentInputVersion.id == uuid.UUID(run["environment_input_id"]))
            .values(name="CUDA", version="12.4")
        )
        db.commit()

    body = owner.client.post(f"{runs}/{run['id']}/reproduce").json()
    assert body["status"] == "incomplete"
    dataset = next(item for item in body["items"] if item["kind"] == "dataset")
    environment = next(item for item in body["items"] if item["kind"] == "environment")
    assert dataset["status"] == "missing"
    assert "another project" in dataset["detail"]
    assert environment["status"] == "changed"
    assert "recorded label" in environment["detail"]

    # The FK normally prevents deleting a referenced row; the check still has to be explicit if
    # one is absent (historical rows or a database repaired out of band).
    with Session(get_engine()) as db:
        item = _input_check(
            db, uuid.UUID(pid), uuid.uuid4(), "dataset", str(run["dataset_version"])
        )
    assert item.status == "missing"
    assert "deleted" in (item.detail or "")


def test_archived_project_can_be_checked_but_not_rerun(owner):
    pid, runs, run = _project_with_run(owner)
    _archive(owner, pid)
    url = f"{runs}/{run['id']}/reproduce"

    checked = owner.client.post(url)
    assert checked.status_code == 200, checked.text
    assert checked.json()["status"] == "reproducible"

    refused = owner.client.post(url, params={"rerun": "true"})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "project_archived"
    assert len(_pending_reruns(pid, run["id"])) == 0


def test_rerun_permissions_are_checked_before_any_write(owner, outsider):
    pid, runs, run = _project_with_run(owner)
    viewer = add_member(owner, "viewer")
    member = add_member(owner, "member")
    url = f"{runs}/{run['id']}/reproduce"

    assert viewer.client.post(url).status_code == 200
    denied = viewer.client.post(url, params={"rerun": "true"})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"
    assert len(_pending_reruns(pid, run["id"])) == 0

    assert outsider.client.post(url).status_code == 404
    assert outsider.client.post(url, params={"rerun": "true"}).status_code == 404
    assert len(_pending_reruns(pid, run["id"])) == 0

    created = member.client.post(url, params={"rerun": "true"})
    assert created.status_code == 200, created.text
    assert created.json()["rerun"]["performed"] is True
    assert created.json()["execution_claimed"] is False
    assert len(_pending_reruns(pid, run["id"])) == 1


def test_oversized_artifact_is_not_hashed_as_an_unbounded_blob(owner):
    _pid, runs, run = _project_with_run(owner)
    artifact = _upload_artifact(owner, runs, run["id"])
    with Session(get_engine()) as db:
        db.execute(
            update(ExperimentArtifact)
            .where(ExperimentArtifact.id == uuid.UUID(artifact["id"]))
            .values(content=b"x" * (ARTIFACT_MAX_BYTES + 8), size_bytes=ARTIFACT_MAX_BYTES)
        )
        db.commit()

    body = owner.client.post(f"{runs}/{run['id']}/reproduce").json()
    assert body["status"] == "drift"
    item = next(item for item in body["items"] if item["kind"] == "artifact")
    assert item["status"] == "changed"
    assert "safety limit" in item["detail"]
    assert "hash was not computed" in item["detail"]


def test_unicode_filename_and_partial_upload_do_not_change_the_check(owner):
    _pid, runs, run = _project_with_run(owner)
    saved = _upload_artifact(owner, runs, run["id"], b"result bytes", "结果-Δ.bin")
    assert saved["filename"] == "结果-Δ.bin"

    # A stream that fails midway must leave no attachment row and no trace in the check.
    partial = owner.client.post(
        f"{runs}/{run['id']}/artifacts",
        params={"filename": "partial.bin"},
        content=iter([b"x" * 600000] * 2),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert partial.status_code == 413

    body = owner.client.post(f"{runs}/{run['id']}/reproduce").json()
    artifacts = [item for item in body["items"] if item["kind"] == "artifact"]
    assert body["status"] == "reproducible"
    assert [item["label"] for item in artifacts] == ["结果-Δ.bin"]
    assert artifacts[0]["status"] == "present"


def test_repeated_rerun_reuses_one_pending_row(owner):
    pid, runs, run = _project_with_run(owner)
    url = f"{runs}/{run['id']}/reproduce"

    first = owner.client.post(url, params={"rerun": "true"}).json()
    assert first["rerun"]["performed"] is True
    assert first["rerun"].get("reused") is False
    first_id = first["rerun"]["run_id"]

    second_response = owner.client.post(url, params={"rerun": "true"})
    assert second_response.status_code == 200, second_response.text
    second = second_response.json()
    assert second["status"] == "reproducible"
    assert second["execution_claimed"] is False
    assert second["rerun"]["performed"] is True
    assert second["rerun"]["reused"] is True
    assert second["rerun"]["run_id"] == first_id

    pending = _pending_reruns(pid, run["id"])
    assert [str(row.id) for row in pending] == [first_id]
    fresh = owner.client.get(f"{runs}/{first_id}").json()
    assert fresh["rerun_of"] == run["id"]
    assert fresh["outcome"] == "pending"
    assert fresh["result"] == "" and fresh["metrics"] == []
    # The source record is untouched by either request.
    assert owner.client.get(f"{runs}/{run['id']}").json()["outcome"] == "completed"


def test_concurrent_rerun_creates_exactly_one_pending_row(owner):
    pid, runs, run = _project_with_run(owner)
    member = add_member(owner, "member")
    url = f"{runs}/{run['id']}/reproduce"
    barrier = Barrier(2)

    def request(account):
        barrier.wait()
        return account.client.post(url, params={"rerun": "true"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(request, (owner, member)))

    assert [response.status_code for response in responses] == [200, 200], [
        response.text for response in responses
    ]
    bodies = [response.json() for response in responses]
    assert bodies[0]["rerun"]["run_id"] == bodies[1]["rerun"]["run_id"]
    assert all(body["execution_claimed"] is False for body in bodies)
    pending = _pending_reruns(pid, run["id"])
    assert len(pending) == 1
    assert str(pending[0].id) == bodies[0]["rerun"]["run_id"]


def test_rerun_chain_is_explicit_and_pending_runs_are_not_rerun(owner):
    _pid, runs, run = _project_with_run(owner)
    url = f"{runs}/{run['id']}/reproduce"

    child = owner.client.post(url, params={"rerun": "true"}).json()["rerun"]["run_id"]
    child_url = f"{runs}/{child}"

    # The child is a rerun of the original and is still pending: an explicit chain, no result.
    chain = owner.client.post(f"{child_url}/reproduce").json()
    assert chain["rerun_of"] == run["id"]
    assert chain["rerun_chain"] == [run["id"]]

    refused = owner.client.post(f"{child_url}/reproduce", params={"rerun": "true"}).json()
    assert refused["rerun"]["performed"] is False
    assert "pending" in refused["rerun"]["reason"]

    # Once the child has an observed result, rerunning it creates a chain of two generations.
    with Session(get_engine()) as db:
        row = db.get(ExperimentRun, uuid.UUID(child))
        row.record = {**row.record, "outcome": "completed", "result": "observed again"}
        db.commit()

    grandchild_response = owner.client.post(f"{child_url}/reproduce", params={"rerun": "true"})
    assert grandchild_response.status_code == 200, grandchild_response.text
    grandchild = grandchild_response.json()["rerun"]
    assert grandchild["performed"] is True
    grandchild_id = grandchild["run_id"]
    assert owner.client.get(f"{runs}/{grandchild_id}").json()["rerun_of"] == child

    lineage = owner.client.post(f"{runs}/{grandchild_id}/reproduce").json()
    assert lineage["rerun_of"] == child
    assert lineage["rerun_chain"] == [child, run["id"]]
    assert lineage["execution_claimed"] is False
