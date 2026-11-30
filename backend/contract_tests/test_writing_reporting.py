"""In-process HTTP contracts; test without PostgreSQL or local network listeners."""

import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from researchos.api import weekly_reports
from researchos.api.manuscripts import ManuscriptInput
from researchos.db import get_db
from researchos.errors import not_found
from researchos.main import create_app
from researchos.security import current_user


def test_weekly_report_missing_version_is_not_a_project_access_error(monkeypatch):
    app = create_app()
    db = Mock()
    db.scalar.return_value = None
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=uuid.uuid4())
    access = Mock()
    monkeypatch.setattr(weekly_reports, "require_project", access)
    url = f"/api/v1/projects/{uuid.uuid4()}/weekly-report?start=2026-11-29&end=2026-11-29"
    with TestClient(app) as client:
        missing = client.get(url)
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "weekly_report_not_saved"
        access.side_effect = not_found("workspace")
        forbidden = client.get(url)
        assert forbidden.status_code == 404
        assert forbidden.json()["error"]["code"] == "not_found"
        assert db.scalar.call_count == 1
        assert client.get(url.replace("end=2026-11-29", "end=2026-12-06")).status_code == 422


def test_inclusive_weekly_dates_map_to_half_open_utc_period():
    period = weekly_reports._period(date(2026, 11, 23), date(2026, 11, 29))
    assert period.bounds() == (
        datetime(2026, 11, 22, 16, tzinfo=UTC),
        datetime(2026, 11, 29, 16, tzinfo=UTC),
    )


def test_manuscript_allows_repeating_a_citation_but_rejects_invalid_bindings():
    cite = {"key": "source-1", "block_id": uuid.uuid4()}
    payload = dict(
        title="Draft", draft="[[cite:source-1]] then [[cite:source-1]]", expected_version=0
    )
    assert len(ManuscriptInput(**payload, citations=[cite]).citations) == 1
    for entries in ([], [cite, cite], [{**cite, "key": "unused"}]):
        try:
            ManuscriptInput(**payload, citations=entries)
        except ValidationError:
            continue
        raise AssertionError("invalid citation bindings were accepted")


def test_weekly_download_uses_saved_version_and_its_timezone(monkeypatch):
    ident, project_id = uuid.uuid4(), uuid.uuid4()
    db = Mock()
    viewer = SimpleNamespace(id=uuid.uuid4())
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[current_user] = lambda: viewer
    access = Mock()
    lookup = Mock(
        return_value=SimpleNamespace(
            id=uuid.uuid4(),
            version=1,
            created_at=datetime(2026, 11, 30, tzinfo=UTC),
            content={
                "sources": [
                    {
                        "id": str(ident),
                        "event_type": "task.created",
                        "created_at": "2026-11-28T16:00:00Z",
                    }
                ],
                "sections": {"results": "Saved snapshot"},
                "counts": {"task.created": 1},
                "truncated": False,
            },
        )
    )
    monkeypatch.setattr(weekly_reports, "require_project", access)
    monkeypatch.setattr(weekly_reports, "_find", lookup)
    url = (
        f"/api/v1/projects/{project_id}/weekly-report/file?"
        "start=2026-11-29&end=2026-11-29&version=1"
    )
    with TestClient(app) as client:
        response = client.get(url)
    access.assert_called_once_with(db, viewer, project_id)
    lookup.assert_called_once_with(
        db, project_id, weekly_reports._period(date(2026, 11, 29), date(2026, 11, 29)), 1
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="weekly-report-2026-11-29-v1.txt"'
    )
    assert f"2026-11-29T00:00:00+08:00 · 创建任务 · {ident}" in response.text
    assert "Saved snapshot" in response.text


def test_weekly_sample_selects_only_scoped_event_metadata_and_caps_counts(monkeypatch):
    project = SimpleNamespace(id=uuid.uuid4(), workspace_id=uuid.uuid4())
    period = weekly_reports._period(date(2026, 11, 29), date(2026, 11, 29))
    start, stop = period.bounds()
    ids = [uuid.uuid4() for _ in range(3)]
    db = Mock()
    db.execute.return_value.all.return_value = [
        (ids[0], "task.created", start),
        (ids[1], "note.created", start),
        (ids[2], "meeting.created", start),
    ]
    monkeypatch.setattr(weekly_reports, "EVENT_LIMIT", 2)
    result = weekly_reports._sample(db, project, period)
    query = db.execute.call_args.args[0]
    compiled = query.compile(dialect=postgresql.dialect())
    sql = " ".join(str(compiled).split())
    assert [column.key for column in query.selected_columns] == ["id", "event_type", "created_at"]
    assert "research_events.project_id =" in sql and "research_events.workspace_id =" in sql
    assert "research_events.created_at >=" in sql and "research_events.created_at <" in sql
    assert "research_events.event_type IN" in sql
    assert "ORDER BY research_events.created_at DESC, research_events.id DESC" in sql
    assert (
        project.id in compiled.params.values() and project.workspace_id in compiled.params.values()
    )
    assert start in compiled.params.values() and stop in compiled.params.values()
    assert list(weekly_reports.LABELS) in compiled.params.values() and 3 in compiled.params.values()
    assert result.truncated and result.counts == {"task.created": 1, "note.created": 1}
    assert [source.id for source in result.sources] == ids[:2]
