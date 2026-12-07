"""Version-bound project-private archive persistence and upload limits."""

import hashlib
import io
import json
from zipfile import ZipFile

from tests.conftest import add_member


def _bundle(project_id, report, text, snapshot=None, **changes):
    files = {"weekly-report.txt": text, "meeting.pptx": b"PK\x03\x04opaque fixture"}
    manifest = {
        "schema_version": 1,
        "complete": True,
        "failures": [],
        "input": {
            "project_id": project_id,
            "report_id": report["id"],
            "report_version": report["version"],
            "period": report["period"],
            "source_count": len(report["sources"]),
            "sources_truncated": report["truncated"],
        },
    }
    if snapshot is not None:
        files["gantt-snapshot.json"] = snapshot
        manifest["schema_version"] = 2
        manifest["tools"] = {
            "report_text": "weekly-report-v1",
            "template": "meeting-gantt-v2",
            "pptxgenjs": "4.0.1",
            "jszip": "3.10.2",
        }
    manifest["artifacts"] = [
        {"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        for path, data in files.items()
    ]
    output = io.BytesIO()
    with ZipFile(output, "w") as zip_file:
        for name, data in files.items():
            zip_file.writestr(name, data)
        zip_file.writestr("manifest.json", json.dumps({**manifest, **changes}))
    return output.getvalue()


def test_archive_versions_and_access(owner, outsider):
    pid = owner.new_project()["id"]
    viewer = add_member(owner, "viewer")
    base = f"/api/v1/projects/{pid}/weekly-report"
    params = "start=2026-11-23&end=2026-11-29&version=1"
    draft = owner.client.put(f"{base}?{params}", json={"expected_version": 0, "results": "first"})
    assert draft.status_code == 200, draft.text
    report = draft.json()
    archive = f"{base}/archive?{params}"
    assert viewer.client.get(archive).json()["error"]["code"] == "delivery_archive_missing"
    txt = owner.client.get(f"{base}/file?{params}").content

    blob = _bundle(pid, report, txt)
    assert owner.client.post(archive, content=b"bad zip").status_code == 422
    assert (
        owner.client.post(archive, content=_bundle(pid, report, b"wrong report")).status_code == 422
    )
    assert (
        owner.client.post(archive, content=_bundle(pid, report, txt, artifacts=[])).status_code
        == 422
    )
    assert owner.client.post(archive, content=b"x" * (2 * 1024 * 1024 + 1)).status_code == 413
    assert viewer.client.post(archive, content=blob).status_code == 403
    assert outsider.client.post(archive, content=blob).status_code == 404
    saved = owner.client.post(archive, content=blob)
    assert saved.status_code == 201, saved.text
    assert saved.json()["sha256"] == hashlib.sha256(blob).hexdigest()
    assert owner.client.post(archive, content=blob).status_code == 409
    assert (
        owner.client.put(
            f"{base}?{params}", json={"expected_version": 1, "results": "second"}
        ).status_code
        == 200
    )
    assert viewer.client.get(archive.replace("version=1", "version=2")).status_code == 404
    file = f"{base}/archive/file?{params}"
    assert outsider.client.get(file).status_code == 404
    response = viewer.client.get(file)
    assert response.content == blob and response.headers["cache-control"] == "private, no-store"
    assert "attachment" in response.headers["content-disposition"]


def test_schedule_archive_is_bound_to_authoritative_report_and_tasks(owner, outsider):
    pid = owner.new_project()["id"]
    viewer = add_member(owner, "viewer")
    project = f"/api/v1/projects/{pid}"
    base = f"{project}/weekly-report"
    params = "start=2026-11-23&end=2026-11-29&version=1"
    archive = f"{base}/archive?{params}"
    schedule_url = f"{base}/archive/schedule?{params}"
    report = owner.client.put(
        f"{base}?{params}", json={"expected_version": 0, "results": "Frozen"}
    ).json()
    txt = owner.client.get(f"{base}/file?{params}").content
    created = owner.client.post(
        f"{project}/tasks",
        json={"title": "Calibrate", "start_date": "2026-11-20", "due_date": "2026-11-24"},
    )
    assert created.status_code == 201, created.text
    task = created.json()

    def bundle(snapshot, **changes):
        return _bundle(pid, report, txt, snapshot, **changes)

    assert outsider.client.get(schedule_url).status_code == 404
    assert viewer.client.get(schedule_url.replace("version=1", "version=999")).status_code == 404
    initial = viewer.client.get(schedule_url)
    assert initial.status_code == 200 and initial.headers["cache-control"] == "private, no-store"
    assert viewer.client.post(archive, content=bundle(initial.content)).status_code == 403
    initial_json = initial.json()
    assert (
        initial_json["projectId"], initial_json["reportId"], initial_json["reportVersion"]
    ) == (pid, report["id"], 1)
    scheduled = initial_json["scheduled"]
    assert len(scheduled) == 1 and scheduled[0]["id"] == task["id"]
    assert scheduled[0]["visible"] == {"start": "2026-11-23", "due": "2026-11-24"}
    assert scheduled[0]["clippedStart"] is True and scheduled[0]["clippedDue"] is False
    assert owner.client.post(
        archive, content=bundle(initial.content, archive_verified_at="2020-01-01T00:00:00Z")
    ).status_code == 422
    assert owner.client.post(
        archive, content=bundle(initial.content, artifacts=[])
    ).status_code == 422

    for field, value in (("reportVersion", 2), ("outsideWindow", 58), ("omittedTaskCount", 7)):
        forged = {**initial_json, field: value}
        rejected = owner.client.post(archive, content=bundle(json.dumps(forged).encode()))
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "delivery_schedule_changed"

    changed = owner.client.patch(
        f"{project}/tasks/{task['id']}",
        json={"title": "Recalibrate", "expected_version": task["version"]},
    )
    assert changed.status_code == 200, changed.text
    stale = owner.client.post(archive, content=bundle(initial.content))
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "delivery_schedule_changed"
    current = owner.client.get(schedule_url)
    assert current.json()["scheduled"][0]["title"] == "Recalibrate"
    content = bundle(current.content)
    saved = owner.client.post(archive, content=content)
    assert saved.status_code == 201, saved.text
    file = f"{base}/archive/file?{params}"
    frozen = viewer.client.get(file)
    assert frozen.content != content
    assert saved.json()["sha256"] == hashlib.sha256(frozen.content).hexdigest()
    with ZipFile(io.BytesIO(frozen.content)) as zip_file:
        assert zip_file.read("gantt-snapshot.json") == current.content
        manifest = json.loads(zip_file.read("manifest.json"))
        assert manifest["archive_verified_at"].endswith("Z")
        assert manifest["artifacts"][-1]["sha256"] == hashlib.sha256(current.content).hexdigest()

    assert owner.client.patch(
        f"{project}/tasks/{task['id']}",
        json={"title": "Post-archive edit", "expected_version": changed.json()["version"]},
    ).status_code == 200
    assert owner.client.get(schedule_url).content != current.content
    assert owner.client.post(archive, content=content).status_code == 409
    assert outsider.client.get(file).status_code == 404
    assert viewer.client.get(file).content == frozen.content
