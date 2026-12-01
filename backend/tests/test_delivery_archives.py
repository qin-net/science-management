"""Version-bound project-private archive persistence and upload limits."""

import hashlib
import io
import json
from zipfile import ZipFile

from tests.conftest import add_member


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

    def bundle(content=txt, **changes):
        output = io.BytesIO()
        files = {"weekly-report.txt": content, "meeting.pptx": b"PK\x03\x04opaque fixture"}
        manifest = {
            "schema_version": 1,
            "complete": True,
            "failures": [],
            "input": {
                "project_id": pid,
                "report_id": report["id"],
                "report_version": 1,
                "period": report["period"],
                "source_count": 0,
                "sources_truncated": False,
            },
            "artifacts": [
                {"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                for path, data in files.items()
            ],
            **changes,
        }
        with ZipFile(output, "w") as zip_file:
            for name, data in files.items():
                zip_file.writestr(name, data)
            zip_file.writestr("manifest.json", json.dumps(manifest))
        return output.getvalue()

    blob = bundle()
    assert owner.client.post(archive, content=b"bad zip").status_code == 422
    assert owner.client.post(archive, content=bundle(b"wrong report")).status_code == 422
    assert owner.client.post(archive, content=bundle(artifacts=[])).status_code == 422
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
