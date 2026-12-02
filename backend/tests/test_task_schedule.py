"""Task dates for the timeline and calendar (specs/042 section 4). Real PostgreSQL, no mocks."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up


def api(project_id: str, tail: str = "") -> str:
    return f"/api/v1/projects/{project_id}{tail}"


def make(account: Account, project_id: str, title: str = "Task", **fields) -> dict:
    response = account.client.post(api(project_id, "/tasks"), json={"title": title, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def patch(account: Account, project_id: str, task: dict, **fields):
    return account.client.patch(
        api(project_id, f"/tasks/{task['id']}"),
        json={"expected_version": task["version"], **fields},
    )


def listing(account: Account, project_id: str) -> dict:
    response = account.client.get(api(project_id, "/tasks"))
    assert response.status_code == 200, response.text
    return response.json()


def count_tasks() -> int:
    with get_engine().connect() as conn:
        return conn.execute(text("SELECT count(*) FROM tasks")).scalar_one()


def error_code(response) -> str:
    return response.json()["error"]["code"]


@pytest.fixture
def project_id(owner: Account) -> str:
    return owner.new_project()["id"]


# --- S1: create and echo ------------------------------------------------------------------


def test_s1_create_accepts_each_date_shape(owner, project_id):
    shapes = [
        {"start_date": "2026-12-01"},
        {"due_date": "2026-12-03"},
        {"start_date": "2026-12-01", "due_date": "2026-12-03"},
        {"start_date": "2026-12-03", "due_date": "2026-12-03"},
        {},
    ]
    created = [make(owner, project_id, f"shape {i}", **fields) for i, fields in enumerate(shapes)]
    for task, fields in zip(created, shapes, strict=True):
        assert task["start_date"] == fields.get("start_date")
        assert task["due_date"] == fields.get("due_date")
    items = {t["id"]: t for t in listing(owner, project_id)["items"]}
    for task in created:
        assert items[task["id"]]["start_date"] == task["start_date"]
        assert items[task["id"]]["due_date"] == task["due_date"]


# --- S2: ordering is refused by the API and the database ----------------------------------


def test_s2_start_after_due_is_refused(owner, project_id):
    response = owner.client.post(
        api(project_id, "/tasks"),
        json={"title": "backwards", "start_date": "2026-12-05", "due_date": "2026-12-03"},
    )
    assert response.status_code == 422, response.text
    assert error_code(response) == "invalid_date_range"
    assert count_tasks() == 0

    task = make(owner, project_id, start_date="2026-12-01", due_date="2026-12-03")
    for fields in (
        {"start_date": "2026-12-04"},
        {"due_date": "2026-11-30"},
    ):
        refused = patch(owner, project_id, task, **fields)
        assert refused.status_code == 422, refused.text
        assert error_code(refused) == "invalid_date_range"
    unchanged = listing(owner, project_id)["items"][0]
    assert unchanged["start_date"] == "2026-12-01" and unchanged["due_date"] == "2026-12-03"
    assert unchanged["version"] == 1


def test_s2_database_check_also_rejects_backwards_dates(owner, project_id):
    task = make(owner, project_id, start_date="2026-12-01", due_date="2026-12-03")
    with pytest.raises(IntegrityError):
        with get_engine().begin() as conn:
            conn.execute(
                text("UPDATE tasks SET start_date = due_date + 1 WHERE id = :id"),
                {"id": task["id"]},
            )


# --- S3: partial updates and clearing -----------------------------------------------------


def test_s3_patch_changes_only_the_sent_dates(owner, project_id):
    task = make(owner, project_id, start_date="2026-12-01", due_date="2026-12-10")
    moved_start = patch(owner, project_id, task, start_date="2026-12-02").json()
    assert moved_start["start_date"] == "2026-12-02" and moved_start["due_date"] == "2026-12-10"
    moved_due = patch(owner, project_id, moved_start, due_date="2026-12-12").json()
    assert moved_due["start_date"] == "2026-12-02" and moved_due["due_date"] == "2026-12-12"
    both = patch(owner, project_id, moved_due, start_date="2026-12-05", due_date="2026-12-08")
    assert both.status_code == 200, both.text
    assert both.json()["start_date"] == "2026-12-05" and both.json()["due_date"] == "2026-12-08"
    assert both.json()["version"] == moved_due["version"] + 1

    cleared = patch(owner, project_id, both.json(), start_date=None, due_date=None).json()
    assert cleared["start_date"] is None and cleared["due_date"] is None


def test_s3_clearing_one_end_keeps_the_other_and_drops_the_order_rule(owner, project_id):
    task = make(owner, project_id, start_date="2026-12-01", due_date="2026-12-03")
    only_due = patch(owner, project_id, task, start_date=None).json()
    assert only_due["start_date"] is None and only_due["due_date"] == "2026-12-03"
    reopened = patch(owner, project_id, only_due, start_date="2026-11-01")
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["start_date"] == "2026-11-01"
    assert reopened.json()["due_date"] == "2026-12-03"


# --- S4: permissions ----------------------------------------------------------------------


def test_s4_viewer_cannot_save_dates_and_outsider_cannot_see(owner, project_id):
    task = make(owner, project_id, start_date="2026-12-01", due_date="2026-12-03")
    viewer = add_member(owner, "viewer")
    outsider = sign_up()
    assert listing(viewer, project_id)["items"][0]["editable"] is False
    assert patch(viewer, project_id, task, start_date="2026-12-02").status_code == 403
    assert outsider.client.get(api(project_id, "/tasks")).status_code == 404
    assert patch(outsider, project_id, task, start_date="2026-12-02").status_code == 404
    kept = listing(owner, project_id)["items"][0]
    assert kept["start_date"] == "2026-12-01" and kept["version"] == 1


def test_s4_archived_project_keeps_the_dates_readable(owner, project_id):
    task = make(owner, project_id, start_date="2026-12-01", due_date="2026-12-03")
    project = owner.client.get(api(project_id)).json()
    archived = owner.client.patch(
        api(project_id), json={"status": "archived", "expected_version": project["version"]}
    )
    assert archived.status_code == 200
    item = listing(owner, project_id)["items"][0]
    assert item["start_date"] == "2026-12-01" and item["editable"] is False
    refused = patch(owner, project_id, task, start_date="2026-12-02")
    assert refused.status_code == 409 and error_code(refused) == "project_archived"


# --- S5: optimistic concurrency -----------------------------------------------------------


def test_s5_a_stale_drag_cannot_overwrite_the_other_tab(owner, project_id):
    task = make(owner, project_id, start_date="2026-12-01", due_date="2026-12-03")
    first = patch(owner, project_id, task, start_date="2026-12-02", due_date="2026-12-04")
    assert first.status_code == 200
    stale = patch(owner, project_id, task, start_date="2026-12-08", due_date="2026-12-09")
    assert stale.status_code == 409 and error_code(stale) == "version_conflict"
    assert stale.json()["error"]["details"]["current_version"] == first.json()["version"]
    kept = listing(owner, project_id)["items"][0]
    assert kept["start_date"] == "2026-12-02" and kept["due_date"] == "2026-12-04"


# --- S6: events name the field, not the value ---------------------------------------------


def test_s6_events_record_the_changed_date_fields_without_values(owner, project_id):
    task = make(owner, project_id, start_date="2026-12-01", due_date="2026-12-03")
    changed = patch(owner, project_id, task, start_date="2026-12-02", due_date="2026-12-04")
    assert changed.status_code == 200
    events = owner.client.get(api(project_id, "/events")).json()
    updated = [e for e in events if e["event_type"] == "task.updated"]
    assert len(updated) == 1
    assert set(updated[0]["payload"]["changed"]) == {"start_date", "due_date"}
    assert "2026-12-02" not in str(updated[0]["payload"])
    assert "2026-12-04" not in str(updated[0]["payload"])


# --- isolation -----------------------------------------------------------------------------


def test_dates_do_not_leak_across_projects(owner, project_id):
    other = owner.new_project("Other")["id"]
    foreign = make(owner, other, start_date="2026-12-01", due_date="2026-12-03")
    assert patch(owner, project_id, foreign, start_date="2026-12-02").status_code == 404
    assert listing(owner, project_id)["items"] == []
    assert listing(owner, other)["items"][0]["start_date"] == "2026-12-01"
