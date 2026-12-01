"""Exercise bounded, project-scoped uploads and immutable attachment bytes."""

import hashlib

from researchos.api import experiment_artifacts
from tests.conftest import add_member


def test_attachment_is_immutable_and_scoped(owner, outsider, monkeypatch):
    project = owner.new_project()
    other = owner.new_project()
    pid = project["id"]
    root = f"/api/v1/projects/{pid}/experiment-runs"
    payload = {
        "title": "External",
        "commit": "a" * 40,
        "seed": 1,
        "outcome": "completed",
        "dataset_version": "v1",
        "environment": "CPU",
        "result": "Reported",
    }
    run = owner.client.post(root, json=payload)
    assert run.status_code == 201, run.text
    path = f"{root}/{run.json()['id']}/artifacts"
    viewer = add_member(owner, "viewer")
    content = b"\x00\xffcontrol\r\n"

    def upload(actor, data):
        return actor.client.post(path, params={"filename": "../结果.csv"}, content=data)

    assert upload(viewer, content).status_code == 403
    assert upload(outsider, content).status_code == 404
    assert upload(owner, b"").status_code == 422
    assert upload(owner, b"x" * 1048577).status_code == 413
    assert (
        owner.client.post(
            path, params={"filename": "big.bin"}, content=iter([b"x" * 600000] * 2)
        ).status_code
        == 413
    )
    first = upload(owner, content)
    assert first.status_code == 201, first.text
    second = upload(owner, b"other")
    assert second.status_code == 201, second.text
    saved = first.json()
    assert saved["filename"] == "结果.csv"
    assert saved["sha256"] == hashlib.sha256(content).hexdigest()
    assert saved["id"] != second.json()["id"]
    assert viewer.client.get(path).json() == [saved, second.json()]
    download = f"{path}/{saved['id']}/file"
    result = viewer.client.get(download)
    assert result.status_code == 200 and result.content == content
    assert result.headers["content-type"] == "application/octet-stream"
    assert result.headers["cache-control"] == "private, no-store"
    assert result.headers["x-content-type-options"] == "nosniff"
    assert "attachment; filename*=UTF-8''" in result.headers["content-disposition"]
    assert outsider.client.get(download).status_code == 404
    assert (
        owner.client.get(
            download.replace(f"/projects/{pid}/", f"/projects/{other['id']}/")
        ).status_code
        == 404
    )
    manifest_url = path.removesuffix("/artifacts") + "/manifest"
    manifest_response = viewer.client.get(manifest_url)
    assert manifest_response.status_code == 200
    assert manifest_response.headers["cache-control"] == "private, no-store"
    assert "attachment" in manifest_response.headers["content-disposition"]
    manifest = manifest_response.json()
    assert manifest["run"] == run.json()
    assert manifest["artifacts"] == [saved, second.json()]
    assert manifest["reproduction_status"] == "not_verified"
    assert outsider.client.get(manifest_url).status_code == 404
    assert owner.client.get(manifest_url.replace(pid, other["id"])).status_code == 404
    another_run = owner.client.post(root, json=payload).json()["id"]
    assert (
        owner.client.get(download.replace(f"/{run.json()['id']}/", f"/{another_run}/")).status_code
        == 404
    )
    monkeypatch.setattr(experiment_artifacts, "MAX_FILES", 2)
    assert upload(owner, b"full").status_code == 409
    assert (
        owner.client.patch(
            f"/api/v1/projects/{pid}",
            json={"status": "archived", "expected_version": project["version"]},
        ).status_code
        == 200
    )
    assert upload(owner, b"archived").json()["error"]["code"] == "project_archived"
    assert viewer.client.get(download).content == content
