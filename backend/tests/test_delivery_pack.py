"""EXTRA-10: an in-memory, bounded project delivery ZIP with explicit missing items."""

import hashlib
import io
import json
from zipfile import ZipFile

from tests.conftest import add_member


def _manifest(owner, pid: str) -> dict:
    response = owner.client.get(
        f"/api/v1/projects/{pid}/delivery-pack", params={"manifest_only": "true"}
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def test_delivery_pack_lists_missing_material_for_an_empty_project(owner, outsider):
    project = owner.new_project("Empty pack")
    pid = project["id"]
    viewer = add_member(owner, "viewer")
    assert outsider.client.get(f"/api/v1/projects/{pid}/delivery-pack").status_code == 404
    assert viewer.client.get(f"/api/v1/projects/{pid}/delivery-pack").status_code == 200

    manifest = _manifest(owner, pid)
    assert manifest["schema_version"] == 1
    assert manifest["project_id"] == pid
    assert manifest["project_name"] == "Empty pack"
    assert manifest["complete"] is False
    assert manifest["members"] == []
    assert {item["item"] for item in manifest["missing"]} == {
        "manuscript",
        "weekly_report_archive",
        "literature_matrix",
        "experiment_manifests",
    }

    response = owner.client.get(f"/api/v1/projects/{pid}/delivery-pack")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].startswith("attachment;")
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == ["manifest.json"]
        stored = json.loads(archive.read("manifest.json"))
    # ``generated_at`` is a real clock reading and differs between two builds.
    assert {key: value for key, value in stored.items() if key != "generated_at"} == {
        key: value for key, value in manifest.items() if key != "generated_at"
    }


def test_delivery_pack_contains_manuscript_and_experiment_manifests(owner):
    project = owner.new_project("Full pack")
    pid = project["id"]
    base = f"/api/v1/projects/{pid}"
    question = owner.client.post(
        f"{base}/research-questions", json={"question": "What is reproducible?"}
    ).json()
    saved = owner.client.put(
        f"{base}/research-questions/{question['id']}/manuscript",
        json={
            "title": "Delivery draft",
            "outline": "Outline",
            "draft": "A complete draft.",
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    run = owner.client.post(
        f"{base}/experiment-runs",
        json={
            "title": "Pack run",
            "commit": "d" * 40,
            "dataset_version": "v1",
            "environment": "CPU",
            "seed": 0,
            "result": "observed",
            "outcome": "completed",
        },
    )
    assert run.status_code == 201, run.text

    manifest = _manifest(owner, pid)
    paths = [member["path"] for member in manifest["members"]]
    assert paths == sorted(paths)
    assert any(path.startswith("manuscript/") for path in paths)
    assert f"experiments/run-{run.json()['id']}.json" in paths
    assert not any(path.startswith("literature/") for path in paths)
    assert {item["item"] for item in manifest["missing"]} == {
        "weekly_report_archive",
        "literature_matrix",
    }

    response = owner.client.get(f"{base}/delivery-pack")
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        stored = json.loads(archive.read("manifest.json"))
        for member in stored["members"]:
            assert member["path"] in names
            data = archive.read(member["path"])
            assert member["size_bytes"] == len(data)
            assert member["sha256"] == hashlib.sha256(data).hexdigest()
        assert names[-1] == "manifest.json"
