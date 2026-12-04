"""EXTRA-08: compare an experiment record with current rows without claiming execution."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos.db import get_engine
from researchos.models import ExperimentArtifact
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


def _upload_artifact(owner, runs: str, run_id: str, data: bytes = b"result bytes"):
    response = owner.client.post(
        f"{runs}/{run_id}/artifacts",
        params={"filename": "result.bin"},
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 201, response.text
    return response.json()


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
    assert body["rerun"] is None


def test_reproduce_is_incomplete_without_linked_versions(owner):
    _pid, runs, run = _project_with_run(owner, linked=False)
    body = owner.client.post(f"{runs}/{run['id']}/reproduce").json()
    assert body["status"] == "incomplete"
    missing = [item for item in body["items"] if item["status"] == "missing"]
    assert {item["kind"] for item in missing} == {"dataset", "environment"}
    assert body["execution_claimed"] is False


def test_reproduce_detects_a_changed_stored_artifact(owner):
    _pid, runs, run = _project_with_run(owner)
    artifact = _upload_artifact(owner, runs, run["id"])
    with Session(get_engine()) as db:
        row = db.scalar(
            select(ExperimentArtifact).where(ExperimentArtifact.id == artifact["id"])
        )
        row.content = b"tampered"
        db.commit()

    body = owner.client.post(f"{runs}/{run['id']}/reproduce").json()
    assert body["status"] == "drift"
    artifact_item = next(item for item in body["items"] if item["kind"] == "artifact")
    assert artifact_item["status"] == "changed"
    assert "SHA-256" in (artifact_item["detail"] or "")


def test_reproduce_can_create_a_rerun_only_when_clean(owner):
    _pid, runs, run = _project_with_run(owner)
    original = owner.client.get(f"{runs}/{run['id']}").json()

    created = owner.client.post(f"{runs}/{run['id']}/reproduce", params={"rerun": "true"})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["status"] == "reproducible"
    assert body["rerun"]["performed"] is True
    fresh = owner.client.get(f"{runs}/{body['rerun']['run_id']}").json()
    assert fresh["rerun_of"] == original["id"]
    assert fresh["dataset_input_id"] == original["dataset_input_id"]
    assert fresh["environment_input_id"] == original["environment_input_id"]
    assert owner.client.get(f"{runs}/{run['id']}").json()["rerun_of"] is None

    # A hand-filled run is incomplete, so a rerun is refused without blocking the check.
    _pid2, runs2, manual = _project_with_run(owner, linked=False)
    refused = owner.client.post(
        f"{runs2}/{manual['id']}/reproduce", params={"rerun": "true"}
    )
    assert refused.status_code == 200
    assert refused.json()["status"] == "incomplete"
    assert refused.json()["rerun"]["performed"] is False
