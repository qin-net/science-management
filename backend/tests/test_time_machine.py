"""Research Time Machine (EXTRA-02): read-only range replay and recorded snapshots."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from researchos.db import get_engine
from researchos.models import ResearchEvent
from tests.conftest import Account, add_member
from tests.pdf_samples import text_pdf


def tm(account: Account, since: datetime, until: datetime, **params):
    query = {"since": since.isoformat(), "until": until.isoformat(), **params}
    return account.client.get(
        f"/api/v1/workspaces/{account.workspace_id}/time-machine", params=query
    )


def seed(
    workspace_id: str,
    project_id: str,
    actor_id: str | None,
    event_type: str,
    *,
    object_type: str = "task",
    object_id: uuid.UUID | None = None,
    created_at: datetime | None = None,
    payload: dict | None = None,
) -> uuid.UUID:
    ident = uuid.uuid4()
    with Session(get_engine()) as db:
        db.add(
            ResearchEvent(
                id=ident,
                workspace_id=uuid.UUID(workspace_id),
                project_id=uuid.UUID(project_id),
                actor_id=uuid.UUID(actor_id) if actor_id else None,
                event_type=event_type,
                object_type=object_type,
                object_id=object_id or uuid.uuid4(),
                payload=payload or {},
                created_at=created_at or datetime.now(UTC),
            )
        )
        db.commit()
    return ident


def project_events(account: Account, project_id: str) -> list[dict]:
    response = account.client.get(f"/api/v1/projects/{project_id}/events", params={"limit": 200})
    assert response.status_code == 200, response.text
    return response.json()


def snapshot(account: Account, **params):
    return account.client.get(
        f"/api/v1/workspaces/{account.workspace_id}/time-machine/snapshot", params=params
    )


def archived(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    response = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert response.status_code == 200, response.text


# --- Range boundaries and UTC serialization -------------------------------------------------


def test_range_includes_both_boundaries_and_serializes_utc(owner: Account):
    project = owner.new_project()["id"]
    since = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
    until = since + timedelta(hours=1)
    inside = {
        seed(owner.workspace_id, project, owner.user["id"], "task.created", created_at=at)
        for at in (since, since + timedelta(minutes=1), until)
    }
    seed(
        owner.workspace_id,
        project,
        owner.user["id"],
        "task.created",
        created_at=since - timedelta(seconds=1),
    )
    seed(
        owner.workspace_id,
        project,
        owner.user["id"],
        "task.created",
        created_at=until + timedelta(seconds=1),
    )

    response = tm(owner, since, until)
    assert response.status_code == 200, response.text
    data = response.json()
    assert {uuid.UUID(item["id"]) for item in data["items"]} == inside
    assert data["has_more"] is False and data["next_cursor"] is None
    assert response.headers["cache-control"] == "private, no-store"
    for item in data["items"]:
        parsed = datetime.fromisoformat(item["created_at"])
        assert parsed.tzinfo is not None and parsed.utcoffset() == timedelta(0)
        assert item["project_id"] == project
        assert item["label"] == "新建任务"
        assert item["object_route"].endswith("#tasks")
        assert "nan" not in item["created_at"].lower()


def test_emitted_event_types_get_chinese_labels(owner: Account):
    project = owner.new_project()["id"]
    since = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
    until = since + timedelta(hours=1)
    expected = {
        "submission.create": "登记投稿",
        "submission.update": "修改投稿",
        "submission.delete": "删除投稿",
        "meeting.cancelled": "取消组会",
    }
    for offset, event_type in enumerate(expected):
        seed(
            owner.workspace_id,
            project,
            owner.user["id"],
            event_type,
            object_type=event_type.split(".", 1)[0],
            created_at=since + timedelta(minutes=offset),
        )

    data = tm(owner, since, until).json()
    labels = {item["event_type"]: item["label"] for item in data["items"]}
    assert labels == expected


def test_empty_range_returns_no_items(owner: Account):
    project = owner.new_project()["id"]
    seed(
        owner.workspace_id,
        project,
        owner.user["id"],
        "task.created",
        created_at=datetime(2025, 1, 1, tzinfo=UTC),
    )
    data = tm(owner, datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)).json()
    assert data["items"] == []
    assert data["has_more"] is False and data["next_cursor"] is None


# --- Filters ---------------------------------------------------------------------------------


def test_kind_prefix_project_and_actor_filters(owner: Account):
    project = owner.new_project()["id"]
    other_project = owner.new_project("Other")["id"]
    viewer = add_member(owner, "viewer")
    at = datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
    paper = seed(
        owner.workspace_id,
        project,
        owner.user["id"],
        "paper.imported",
        object_type="paper",
        created_at=at,
    )
    note = seed(
        owner.workspace_id,
        project,
        viewer.user["id"],
        "note.created",
        object_type="note",
        created_at=at + timedelta(minutes=1),
    )
    task = seed(
        owner.workspace_id,
        project,
        viewer.user["id"],
        "task.created",
        object_type="task",
        created_at=at + timedelta(minutes=2),
    )
    elsewhere = seed(
        owner.workspace_id,
        other_project,
        owner.user["id"],
        "task.created",
        object_type="task",
        created_at=at + timedelta(minutes=3),
    )
    since, until = at - timedelta(hours=1), at + timedelta(hours=1)

    only_paper = tm(owner, since, until, kind="paper").json()["items"]
    assert [uuid.UUID(item["id"]) for item in only_paper] == [paper]

    only_tasks = tm(owner, since, until, kind="task").json()["items"]
    assert {uuid.UUID(item["id"]) for item in only_tasks} == {task, elsewhere}

    by_actor = tm(owner, since, until, actor_id=viewer.user["id"]).json()["items"]
    assert {uuid.UUID(item["id"]) for item in by_actor} == {note, task}

    by_project = tm(owner, since, until, project_id=project).json()["items"]
    assert {uuid.UUID(item["id"]) for item in by_project} == {paper, note, task}


# --- Pagination stability --------------------------------------------------------------------


def test_cursor_pagination_is_stable_with_equal_timestamps(owner: Account):
    project = owner.new_project()["id"]
    at = datetime(2026, 6, 1, 8, 30, tzinfo=UTC)
    expected = {
        seed(owner.workspace_id, project, owner.user["id"], "task.created", created_at=at)
        for _ in range(7)
    }

    seen: list[str] = []
    cursor = None
    for _ in range(10):
        response = tm(
            owner,
            at - timedelta(hours=1),
            at + timedelta(hours=1),
            limit=2,
            cursor=cursor,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert len(data["items"]) <= 2
        seen.extend(item["id"] for item in data["items"])
        if not data["has_more"]:
            assert data["next_cursor"] is None
            break
        cursor = data["next_cursor"]
        assert cursor

    assert len(seen) == 7 and len(set(seen)) == 7
    assert {uuid.UUID(item) for item in seen} == expected


def test_invalid_cursor_is_rejected(owner: Account):
    project = owner.new_project()["id"]
    now = datetime.now(UTC)
    seed(owner.workspace_id, project, owner.user["id"], "task.created", created_at=now)
    response = tm(owner, now - timedelta(hours=1), now + timedelta(hours=1), cursor="not-a-cursor")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_cursor"


# --- Scope and archived history --------------------------------------------------------------


def test_cross_workspace_isolation_and_foreign_project_are_hidden(
    owner: Account, outsider: Account
):
    project = owner.new_project()["id"]
    now = datetime.now(UTC)
    secret = seed(owner.workspace_id, project, owner.user["id"], "task.created", created_at=now)
    foreign_project = outsider.new_project("Foreign")["id"]
    seed(
        outsider.workspace_id,
        foreign_project,
        outsider.user["id"],
        "task.created",
        created_at=now,
    )

    own = tm(outsider, now - timedelta(hours=1), now + timedelta(hours=1))
    assert own.status_code == 200, own.text
    assert secret not in {uuid.UUID(item["id"]) for item in own.json()["items"]}

    foreign = tm(
        owner,
        now - timedelta(hours=1),
        now + timedelta(hours=1),
        project_id=foreign_project,
    )
    assert foreign.status_code == 404

    denied = outsider.client.get(
        f"/api/v1/workspaces/{owner.workspace_id}/time-machine",
        params={
            "since": (now - timedelta(hours=1)).isoformat(),
            "until": (now + timedelta(hours=1)).isoformat(),
        },
    )
    assert denied.status_code == 404


def test_archived_project_stays_in_history_but_is_read_only(owner: Account):
    project = owner.new_project()["id"]
    seed(owner.workspace_id, project, owner.user["id"], "task.created")
    archived(owner, project)
    now = datetime.now(UTC)
    response = tm(owner, now - timedelta(hours=1), now + timedelta(hours=1))
    assert response.status_code == 200, response.text
    item = next(item for item in response.json()["items"] if item["project_id"] == project)
    assert item["project_archived"] is True
    assert item["object_route"].startswith(f"/projects/{project}")
    # The time machine has no write path at all.
    assert (
        owner.client.post(
            f"/api/v1/workspaces/{owner.workspace_id}/time-machine",
            params={
                "since": (now - timedelta(hours=1)).isoformat(),
                "until": (now + timedelta(hours=1)).isoformat(),
            },
        ).status_code
        == 405
    )


# --- Invalid input ---------------------------------------------------------------------------


def test_invalid_ranges_and_params_are_422(owner: Account):
    now = datetime.now(UTC)
    cases = [
        (
            {"since": now.isoformat(), "until": (now - timedelta(seconds=1)).isoformat()},
            "invalid_time_range",
        ),
        (
            {"since": now.isoformat(), "until": (now + timedelta(days=367)).isoformat()},
            "time_range_too_large",
        ),
        ({"since": "2026-01-01T00:00:00", "until": now.isoformat()}, "invalid_time_range"),
    ]
    for query, code in cases:
        response = owner.client.get(
            f"/api/v1/workspaces/{owner.workspace_id}/time-machine", params=query
        )
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == code

    base = {"since": (now - timedelta(hours=1)).isoformat(), "until": now.isoformat()}
    for extra in ({"kind": "Paper!"}, {"limit": 0}, {"limit": 201}, {"project_id": "x"}):
        response = owner.client.get(
            f"/api/v1/workspaces/{owner.workspace_id}/time-machine", params=base | extra
        )
        assert response.status_code == 422, (extra, response.text)

    missing = owner.client.get(
        f"/api/v1/workspaces/{owner.workspace_id}/time-machine",
        params={"since": base["since"]},
    )
    assert missing.status_code == 422


# --- Snapshots from recorded versions --------------------------------------------------------


def test_snapshot_reports_paper_version_and_milestone_at_the_event(owner: Account):
    project = owner.new_project()["id"]
    paper = owner.upload(project, text_pdf("time machine")).json()
    version = paper["current_version"]
    milestone = owner.client.post(
        f"/api/v1/projects/{project}/milestones",
        json={"title": "First proof", "criteria": "numbers reproduce"},
    )
    assert milestone.status_code == 201, milestone.text
    milestone_id = milestone.json()["id"]

    events = project_events(owner, project)
    imported = next(e for e in events if e["event_type"] == "paper.imported")
    now = datetime.now(UTC)
    listed = tm(
        owner,
        now - timedelta(hours=1),
        now + timedelta(hours=1),
        kind="paper",
        project_id=project,
    ).json()["items"]
    imported_row = next(item for item in listed if item["id"] == imported["id"])
    assert imported_row["object_route"] == f"/projects/{project}/papers/{paper['id']}"
    published = next(
        e
        for e in events
        if e["event_type"] == "milestone.created" and e["object_id"] == milestone_id
    )

    paper_snapshot = snapshot(owner, event_id=imported["id"])
    assert paper_snapshot.status_code == 200, paper_snapshot.text
    body = paper_snapshot.json()
    assert body["event_id"] == imported["id"]
    assert body["unavailable"] == []
    item = body["items"][0]
    assert item["version"] == 1
    assert item["version_key"] == version["id"]
    assert item["details"]["sha256"] == version["sha256"]
    assert item["object_route"] == f"/projects/{project}/papers/{paper['id']}"

    milestone_snapshot = snapshot(owner, event_id=published["id"]).json()
    assert milestone_snapshot["unavailable"] == []
    revision = milestone_snapshot["items"][0]
    assert revision["version"] == 1 and revision["state"] == "planned"
    assert "v1" in revision["label"]
    assert datetime.fromisoformat(revision["recorded_at"]).utcoffset() == timedelta(0)


def test_snapshot_reports_task_state_and_keeps_older_events_immutable(owner: Account):
    project = owner.new_project()["id"]
    task = owner.client.post(f"/api/v1/projects/{project}/tasks", json={"title": "No history"})
    assert task.status_code == 201, task.text
    created_task = task.json()
    updated = owner.client.patch(
        f"/api/v1/projects/{project}/tasks/{created_task['id']}",
        json={"expected_version": created_task["version"], "status": "doing"},
    )
    assert updated.status_code == 200, updated.text
    events = project_events(owner, project)
    created = next(e for e in events if e["event_type"] == "task.created")
    changed = next(e for e in events if e["event_type"] == "task.updated")

    body = snapshot(owner, event_id=created["id"]).json()
    assert body["unavailable"] == []
    item = body["items"][0]
    assert item["label"] == "任务当时状态" and item["version"] == 1
    assert item["details"]["title"] == "No history"
    assert item["details"]["status"] == "todo"

    newer = snapshot(owner, event_id=changed["id"]).json()["items"][0]
    assert newer["version"] == 2 and newer["details"]["status"] == "doing"
    # The created event still returns the old state, not today's row.
    assert snapshot(owner, event_id=created["id"]).json()["items"][0]["details"]["status"] == "todo"

    before = snapshot(owner, event_id=created["id"], at=datetime.now(UTC).isoformat())
    assert before.status_code == 422
    unknown = snapshot(owner, event_id=str(uuid.uuid4()))
    assert unknown.status_code == 404


def test_snapshot_object_mode_checks_workspace_and_time(owner: Account, outsider: Account):
    project = owner.new_project()["id"]
    paper = owner.upload(project, text_pdf("object mode")).json()
    version = paper["current_version"]
    now = datetime.now(UTC)
    before = snapshot(
        owner,
        object_type="paper",
        object_id=paper["id"],
        at=(now - timedelta(days=2)).isoformat(),
    )
    assert before.status_code == 200, before.text
    assert before.json()["unavailable"][0]["reason"] == "no_recorded_version"

    after = snapshot(
        owner,
        object_type="paper_version",
        object_id=version["id"],
        at=(now + timedelta(hours=1)).isoformat(),
    )
    assert after.status_code == 200, after.text
    assert after.json()["items"][0]["version"] == 1

    foreign = snapshot(
        outsider,
        object_type="paper",
        object_id=paper["id"],
        at=(now + timedelta(hours=1)).isoformat(),
    )
    assert foreign.status_code == 404

    no_snapshot = snapshot(
        owner,
        object_type="task",
        object_id=str(uuid.uuid4()),
        at=(now + timedelta(hours=1)).isoformat(),
    )
    assert no_snapshot.status_code == 200, no_snapshot.text
    assert no_snapshot.json()["unavailable"][0]["reason"] == "snapshot_not_recorded"

    unsupported = snapshot(
        owner,
        object_type="glossary_term",
        object_id=str(uuid.uuid4()),
        at=(now + timedelta(hours=1)).isoformat(),
    )
    assert unsupported.status_code == 422
    assert unsupported.json()["error"]["code"] == "unsupported_snapshot_object"


def test_snapshot_keeps_meeting_state_after_update_and_delete(owner: Account):
    project = owner.new_project()["id"]
    created = owner.client.post(
        f"/api/v1/projects/{project}/meetings",
        json={"title": "Original title", "starts_at": "2030-01-01T09:00:00Z", "location": "Room A"},
    )
    assert created.status_code == 201, created.text
    meeting = created.json()
    updated = owner.client.patch(
        f"/api/v1/projects/{project}/meetings/{meeting['id']}",
        json={"expected_version": 1, "title": "Renamed title", "location": "Room B"},
    )
    assert updated.status_code == 200, updated.text
    events = project_events(owner, project)
    event_id = {
        event["event_type"]: event["id"]
        for event in events
        if event["event_type"] in {"meeting.created", "meeting.updated"}
    }
    original = snapshot(owner, event_id=event_id["meeting.created"]).json()["items"][0]
    assert original["label"] == "组会当时版本" and original["version"] == 1
    assert original["details"]["title"] == "Original title"
    assert original["details"]["location"] == "Room A"

    renamed = snapshot(owner, event_id=event_id["meeting.updated"]).json()["items"][0]
    assert renamed["version"] == 2 and renamed["details"]["title"] == "Renamed title"

    assert (
        owner.client.delete(f"/api/v1/projects/{project}/meetings/{meeting['id']}").status_code
        == 204
    )
    deleted_event = next(
        event
        for event in project_events(owner, project)
        if event["event_type"] == "meeting.deleted"
    )
    deleted = snapshot(owner, event_id=deleted_event["id"]).json()["items"][0]
    assert deleted["details"]["title"] == "Renamed title"
    # Deleting the row does not rewrite the earlier snapshots.
    again = snapshot(owner, event_id=event_id["meeting.created"]).json()["items"][0]
    assert again["details"]["title"] == "Original title" and again["version"] == 1
