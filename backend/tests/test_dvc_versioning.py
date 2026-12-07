"""Real DVC integration on a temporary local repository (specs/dvc-versioning.md).

No remote, Git server or network is used: ``Repo.init(no_scm=True)`` keeps the repository
local and ``dvc.api.read`` reads the exported bytes back. One test also exercises the API
against PostgreSQL and the existing experiment-run/artifact records.
"""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from researchos import dvc_store
from tests.conftest import add_member

# The real-package tests exercise the dvc extra; without it the adapter is explicitly
# unavailable, which is its documented default deployment. Skipping keeps the suite
# meaningful on installations that do not opt in.
requires_dvc = pytest.mark.skipif(
    importlib.util.find_spec("dvc") is None, reason="the dvc extra is not installed"
)

RUN_PAYLOAD = {
    "title": "DVC export run",
    "commit": "b" * 40,
    "seed": 7,
    "outcome": "completed",
    "dataset_version": "v1",
    "environment": "CPU",
    "result": "Reported",
}


@requires_dvc
def test_local_dvc_repo_roundtrip_without_remote(tmp_path, settings):
    settings.set(dvc_enabled=True, dvc_repo_dir=tmp_path / "dvc-repo")
    root = dvc_store.require_enabled()
    body = b"dataset,score\nmmmu,0.71\n"

    metadata = dvc_store._write_and_add(root, "demo/dataset.csv", body)

    assert metadata["backend"] == "dvc"
    assert len(metadata["hash"]) >= 32
    assert metadata["hash_name"] == "md5"
    assert metadata["sha256"] == hashlib.sha256(body).hexdigest()
    pointer = root / metadata["pointer"]
    assert pointer.is_file()
    assert pointer.name.endswith(".dvc")
    assert "md5" in pointer.read_text(encoding="utf-8")
    # dvc.api.read is the same round trip the API uses.
    assert dvc_store.read_metadata(metadata) == body
    # No remote is configured anywhere in the local repo.
    config = (root / ".dvc" / "config").read_text(encoding="utf-8")
    assert "remote" not in config.split("[core]")[0]
    assert "[remote" not in config


def test_dvc_disabled_is_explicit(tmp_path, settings):
    settings.set(dvc_enabled=False, dvc_repo_dir=tmp_path / "dvc-repo")
    with pytest.raises(dvc_store.DvcUnavailable):
        dvc_store.require_enabled()
    assert dvc_store.status()["enabled"] is False


@requires_dvc
def test_export_project_dataset_and_artifact_via_api(owner, outsider, tmp_path, settings):
    settings.set(dvc_enabled=True, dvc_repo_dir=tmp_path / "dvc-repo")
    project = owner.new_project("DVC project")
    pid = project["id"]
    root = f"/api/v1/projects/{pid}"
    run = owner.client.post(f"{root}/experiment-runs", json=RUN_PAYLOAD)
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]
    content = b"\x00\xffopaque artifact\r\n"
    artifact = owner.client.post(
        f"{root}/experiment-runs/{run_id}/artifacts",
        params={"filename": "result.bin"},
        content=content,
    )
    assert artifact.status_code == 201, artifact.text
    artifact_id = artifact.json()["id"]

    status = owner.client.get(f"{root}/dvc/status")
    assert status.status_code == 200 and status.json()["enabled"] is True

    exported = owner.client.post(f"{root}/dvc/experiment-dataset")
    assert exported.status_code == 201, exported.text
    data = exported.json()
    assert data["input_version_id"] and data["version"]
    assert data["hash"] and data["pointer"].endswith(".dvc")
    assert (tmp_path / "dvc-repo" / data["pointer"]).is_file()

    read = owner.client.get(f"{root}/dvc/experiment-dataset/{data['input_version_id']}")
    assert read.status_code == 200, read.text
    payload = read.json()
    assert payload["schema"] == dvc_store.DATASET_SCHEMA
    assert payload["runs"][0]["id"] == run_id
    assert payload["runs"][0]["artifacts"][0]["id"] == artifact_id

    # Repeated export of unchanged data is the same DVC version, not a duplicate row.
    again = owner.client.post(f"{root}/dvc/experiment-dataset")
    assert again.status_code == 201
    assert again.json()["version"] == data["version"]
    assert again.json()["created"] is False

    artifact_export = owner.client.post(
        f"{root}/dvc/experiment-runs/{run_id}/artifacts/{artifact_id}"
    )
    assert artifact_export.status_code == 200, artifact_export.text
    assert artifact_export.json()["hash"]
    artifact_read = owner.client.get(
        f"{root}/dvc/experiment-runs/{run_id}/artifacts/{artifact_id}"
    )
    assert artifact_read.status_code == 200
    assert artifact_read.content == content

    # Viewer can read but cannot export; non-members see 404.
    viewer = add_member(owner, "viewer")
    assert viewer.client.get(f"{root}/dvc/status").status_code == 200
    assert viewer.client.post(f"{root}/dvc/experiment-dataset").status_code == 403
    assert outsider.client.get(f"{root}/dvc/status").status_code == 404


@requires_dvc
def test_export_agent_evaluation_revision(owner, tmp_path, settings):
    settings.set(dvc_enabled=True, dvc_repo_dir=tmp_path / "dvc-repo")
    project = owner.new_project("DVC evaluation")
    pid = project["id"]
    created = owner.client.post(
        f"/api/v1/projects/{pid}/agent-evaluation/datasets",
        json={
            "name": "Frozen retrieval",
            "task_kind": "retrieval_qa",
            "description": "",
            "cases": [
                {"case_key": "q1", "question": "Unanswered?", "no_answer": True}
            ],
        },
    )
    assert created.status_code == 201, created.text
    revision_id = created.json()["revision"]["id"]

    exported = owner.client.post(f"/api/v1/projects/{pid}/dvc/agent-eval/{revision_id}")
    assert exported.status_code == 200, exported.text
    data = exported.json()
    assert data["hash"] and data["pointer"].endswith(".dvc")

    read = owner.client.get(f"/api/v1/projects/{pid}/dvc/agent-eval/{revision_id}")
    assert read.status_code == 200
    payload = read.json()
    assert payload["schema"] == dvc_store.AGENT_EVAL_SCHEMA
    assert payload["revision_no"] == 1
    assert payload["cases"][0]["case_key"] == "q1"
    assert payload["cases"][0]["no_answer"] is True


@requires_dvc
def test_export_requires_available_pointer(owner, tmp_path, settings):
    settings.set(dvc_enabled=True, dvc_repo_dir=tmp_path / "dvc-repo")
    project = owner.new_project("Empty DVC project")
    pid = project["id"]
    response = owner.client.post(f"/api/v1/projects/{pid}/dvc/experiment-dataset")
    assert response.status_code == 201, response.text
    payload = response.json()
    exported = Path(tmp_path / "dvc-repo" / payload["path"])
    assert exported.is_file()
    body = json.loads(dvc_store.read_metadata(
        {"path": payload["path"]}
    ))
    assert body["project_id"] == pid and body["runs"] == []
