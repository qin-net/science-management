"""S025: scoped event snapshots, precise boundaries and immutable report versions."""

import uuid
from datetime import UTC, datetime, timedelta

from researchos.api import weekly_reports
from researchos.db import session_factory
from researchos.models import ResearchEvent
from tests.conftest import add_member


def test_report_scopes_events_versions_and_downloads(owner, outsider, monkeypatch):
    project = owner.new_project()["id"]
    other = owner.new_project()["id"]
    viewer = add_member(owner, "viewer")
    raw = f"/api/v1/projects/{project}/weekly-report"
    params = "start=2026-11-29&end=2026-11-29&timezone=Asia/Shanghai"
    base = f"{raw}?{params}"
    start = datetime(2026, 11, 28, 16, tzinfo=UTC)
    workspace = uuid.UUID(owner.workspace_id)
    monkeypatch.setattr(weekly_reports, "EVENT_LIMIT", 2)

    def event(project_id: str, kind: str, at: datetime) -> str:
        ident = uuid.uuid4()
        with session_factory()() as db:
            db.add(
                ResearchEvent(
                    id=ident,
                    workspace_id=workspace,
                    project_id=uuid.UUID(project_id),
                    event_type=kind,
                    object_type="task",
                    object_id=uuid.uuid4(),
                    created_at=at,
                    payload={"secret_test_value": "not copied"},
                )
            )
            db.commit()
        return str(ident)

    included = event(project, "task.created", start)
    event(project, "task.updated", start - timedelta(microseconds=1))
    event(project, "task.updated", start + timedelta(days=1))
    event(other, "task.updated", start)
    event(project, "some.other_event", start)
    assert outsider.client.get(base).status_code == 404
    assert viewer.client.get(f"{raw}/preview?{params}").status_code == 403
    assert owner.client.get(f"{raw}/preview?start=2026-11-01&end=2026-11-08").status_code == 422
    snapshot = owner.client.get(f"{raw}/preview?{params}").json()["snapshot"]
    assert snapshot["counts"] == {"task.created": 1}
    assert snapshot["sources"][0]["id"] == included
    assert viewer.client.get(base).status_code == 404
    body = {"expected_version": 0, "results": "Verified baseline"}
    assert viewer.client.put(base, json=body).status_code == 403
    saved = owner.client.put(base, json=body)
    assert saved.status_code == 200, saved.text
    first = saved.json()
    assert first == viewer.client.get(base).json() and first["version"] == 1
    assert owner.client.put(base, json=body).status_code == 409

    event(project, "note.created", start + timedelta(minutes=1))
    event(project, "meeting.created", start + timedelta(minutes=2))
    second = owner.client.put(base, json={"expected_version": 1, "next_steps": "Replicate"}).json()
    assert second["version"] == 2 and second["truncated"]
    assert second["counts"] == {"note.created": 1, "meeting.created": 1}
    assert viewer.client.get(f"{base}&version=1").json() == first
    downloaded = viewer.client.get(f"{raw}/file?{params}&version=1")
    assert (
        downloaded.status_code == 200 and downloaded.headers["cache-control"] == "private, no-store"
    )
    assert "Verified baseline" in downloaded.text and included in downloaded.text
    assert "not copied" not in downloaded.text and "Replicate" not in downloaded.text
    assert outsider.client.get(f"{raw}/file?{params}").status_code == 404
    assert (
        owner.client.patch(
            f"/api/v1/projects/{project}", json={"expected_version": 1, "status": "archived"}
        ).status_code
        == 200
    )
    assert owner.client.put(base, json={"expected_version": 2}).status_code == 409
    assert viewer.client.get(base).status_code == 200
