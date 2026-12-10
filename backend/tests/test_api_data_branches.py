"""Deterministic HTTP branches for the time machine and shared-literature APIs.

Every case drives the real endpoints through ``owner.client`` and seeds only the rows a
branch needs.  Missing-history paths are reached through an ``event_id`` (non-strict
snapshots); object-mode snapshots are strict by construction.
"""

import base64
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from researchos.db import get_engine
from researchos.models import ResearchEvent
from tests.conftest import Account
from tests.pdf_samples import text_pdf

API = "/api/v1"
TM = f"{API}/workspaces/{{workspace_id}}/time-machine"
SNAPSHOT = f"{TM}/snapshot"
SHARED = f"{API}/workspaces/{{workspace_id}}/shared-literature"


def tm(account: Account, since: datetime, until: datetime, **params):
    query = {"since": since.isoformat(), "until": until.isoformat(), **params}
    return account.client.get(TM.format(workspace_id=account.workspace_id), params=query)


def snapshot(account: Account, **params):
    return account.client.get(
        SNAPSHOT.format(workspace_id=account.workspace_id), params=params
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
    snapshot: dict | None = None,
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
                snapshot=snapshot,
                created_at=created_at or datetime.now(UTC),
            )
        )
        db.commit()
    return ident


def shared(account: Account) -> str:
    return SHARED.format(workspace_id=account.workspace_id)


def make_view(account: Account, name: str, description: str = "") -> dict:
    response = account.client.post(
        shared(account), json={"name": name, "description": description}
    )
    assert response.status_code == 201, response.text
    return response.json()


def import_pdf(account: Account, project_id: str, marker: str = "paper") -> dict:
    response = account.upload(project_id, text_pdf(marker))
    assert response.status_code == 202, response.text
    return response.json()


def make_manuscript(account: Account, project_id: str) -> tuple[uuid.UUID, uuid.UUID]:
    qbase = f"{API}/projects/{project_id}/research-questions"
    question = account.client.post(qbase, json={"question": "How does it work?"})
    assert question.status_code == 201, question.text
    question_id = question.json()["id"]
    saved = account.client.put(
        f"{qbase}/{question_id}/manuscript",
        json={"title": "Draft", "outline": "Outline", "expected_version": 0},
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    return uuid.UUID(body["manuscript_id"]), uuid.UUID(body["id"])


# --- Time machine: event routes and cursor decoding ------------------------------------------


def test_list_routes_cover_object_types(owner: Account):
    project = owner.new_project()["id"]
    at = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    milestone_id = uuid.uuid4()
    ids = {
        "milestone": seed(
            owner.workspace_id,
            project,
            owner.user["id"],
            "milestone.updated",
            object_type="milestone",
            object_id=milestone_id,
            payload={"version": 2},
            created_at=at,
        ),
        "glossary": seed(
            owner.workspace_id,
            project,
            owner.user["id"],
            "glossary.updated",
            object_type="glossary_term",
            created_at=at + timedelta(minutes=1),
        ),
        "manuscript": seed(
            owner.workspace_id,
            project,
            owner.user["id"],
            "manuscript.updated",
            object_type="manuscript",
            created_at=at + timedelta(minutes=2),
        ),
        "project": seed(
            owner.workspace_id,
            project,
            owner.user["id"],
            "project.updated",
            object_type="project",
            created_at=at + timedelta(minutes=3),
        ),
        "workspace": seed(
            owner.workspace_id,
            project,
            owner.user["id"],
            "workspace.created",
            object_type="workspace",
            created_at=at + timedelta(minutes=4),
        ),
        "other": seed(
            owner.workspace_id,
            project,
            owner.user["id"],
            "dataset.created",
            object_type="dataset",
            created_at=at + timedelta(minutes=5),
        ),
    }

    response = tm(owner, at - timedelta(hours=1), at + timedelta(hours=1))
    assert response.status_code == 200, response.text
    routes = {uuid.UUID(item["id"]): item["object_route"] for item in response.json()["items"]}
    base = f"/projects/{project}"
    assert routes[ids["milestone"]] == (
        f"{base}?milestone={milestone_id}&milestone_version=2#milestones"
    )
    assert routes[ids["glossary"]] == f"{base}#glossary"
    assert routes[ids["manuscript"]] == f"{base}#project-questions"
    assert routes[ids["project"]] == base
    assert routes[ids["workspace"]] == "/"
    assert routes[ids["other"]] == base


def test_naive_cursor_is_rejected(owner: Account):
    at = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    raw = f"{at.replace(tzinfo=None).isoformat()}|{uuid.uuid4()}"
    cursor = base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")

    response = tm(owner, at - timedelta(hours=1), at + timedelta(hours=1), cursor=cursor)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_cursor"


# --- Time machine: version rows in object mode -----------------------------------------------


def test_paper_version_snapshot_before_creation(owner: Account):
    project = owner.new_project()["id"]
    paper = import_pdf(owner, project, "snapshot object")
    version_id = paper["current_version"]["id"]
    now = datetime.now(UTC)
    past = (now - timedelta(days=1)).isoformat()

    early = snapshot(
        owner, object_type="paper_version", object_id=version_id, at=past
    )
    assert early.status_code == 200, early.text
    assert early.json()["items"] == []
    assert early.json()["unavailable"][0]["reason"] == "not_recorded_yet"

    no_version = snapshot(
        owner, object_type="paper", object_id=paper["id"], at=past
    )
    assert no_version.status_code == 200, no_version.text
    assert no_version.json()["unavailable"][0]["reason"] == "no_recorded_version"


def test_milestone_and_manuscript_snapshot_history(owner: Account):
    project = owner.new_project()["id"]
    milestone = owner.client.post(
        f"{API}/projects/{project}/milestones",
        json={"title": "Proof", "criteria": "numbers reproduce"},
    )
    assert milestone.status_code == 201, milestone.text
    milestone_id = milestone.json()["id"]
    manuscript_id, version_id = make_manuscript(owner, project)
    now = datetime.now(UTC)
    past = (now - timedelta(days=1)).isoformat()
    future = (now + timedelta(hours=1)).isoformat()

    milestone_early = snapshot(
        owner, object_type="milestone", object_id=milestone_id, at=past
    )
    assert milestone_early.status_code == 200, milestone_early.text
    assert milestone_early.json()["unavailable"][0]["reason"] == "no_recorded_version"

    manuscript_early = snapshot(
        owner, object_type="manuscript", object_id=str(manuscript_id), at=past
    )
    assert manuscript_early.status_code == 200, manuscript_early.text
    assert manuscript_early.json()["unavailable"][0]["reason"] == "no_recorded_version"

    version_early = snapshot(
        owner, object_type="manuscript_version", object_id=str(version_id), at=past
    )
    assert version_early.status_code == 200, version_early.text
    assert version_early.json()["unavailable"][0]["reason"] == "not_recorded_yet"

    current = snapshot(
        owner, object_type="manuscript", object_id=str(manuscript_id), at=future
    )
    assert current.status_code == 200, current.text
    item = current.json()["items"][0]
    assert item["version"] == 1
    assert item["version_key"] == str(version_id)
    assert item["object_route"] == f"/projects/{project}#project-questions"


# --- Time machine: event-mode (non-strict) snapshots -----------------------------------------


def test_event_snapshot_reports_deleted_objects(owner: Account):
    project = owner.new_project()["id"]
    cases = {
        "paper": "paper.imported",
        "paper_version": "paper.metadata_updated",
        "milestone": "milestone.updated",
        "manuscript": "manuscript.updated",
        "manuscript_version": "manuscript.updated",
    }
    events = {
        object_type: seed(
            owner.workspace_id,
            project,
            owner.user["id"],
            event_type,
            object_type=object_type,
        )
        for object_type, event_type in cases.items()
    }

    for object_type, event_id in events.items():
        response = snapshot(owner, event_id=str(event_id))
        assert response.status_code == 200, (object_type, response.text)
        body = response.json()
        assert body["items"] == []
        assert body["unavailable"][0]["reason"] == "object_deleted"
        assert body["unavailable"][0]["object_type"] == object_type


def test_event_snapshot_reports_foreign_objects_as_deleted(
    owner: Account, outsider: Account
):
    project = owner.new_project()["id"]
    foreign_project = outsider.new_project("Foreign")["id"]
    foreign_milestone = outsider.client.post(
        f"{API}/projects/{foreign_project}/milestones",
        json={"title": "Foreign", "criteria": "none"},
    )
    assert foreign_milestone.status_code == 201, foreign_milestone.text
    foreign_manuscript, _ = make_manuscript(outsider, foreign_project)

    milestone_event = seed(
        owner.workspace_id,
        project,
        owner.user["id"],
        "milestone.updated",
        object_type="milestone",
        object_id=uuid.UUID(foreign_milestone.json()["id"]),
    )
    manuscript_event = seed(
        owner.workspace_id,
        project,
        owner.user["id"],
        "manuscript.updated",
        object_type="manuscript",
        object_id=foreign_manuscript,
    )

    for event_id in (milestone_event, manuscript_event):
        response = snapshot(owner, event_id=str(event_id))
        assert response.status_code == 200, response.text
        assert response.json()["unavailable"][0]["reason"] == "object_deleted"


def test_event_snapshot_snapshot_column_and_unsupported_target(owner: Account):
    project = owner.new_project()["id"]
    without_snapshot = seed(
        owner.workspace_id,
        project,
        owner.user["id"],
        "task.created",
        object_type="task",
    )
    unavailable = snapshot(owner, event_id=str(without_snapshot))
    assert unavailable.status_code == 200, unavailable.text
    assert unavailable.json()["items"] == []
    assert unavailable.json()["unavailable"][0]["reason"] == "snapshot_not_recorded"

    without_version = seed(
        owner.workspace_id,
        project,
        owner.user["id"],
        "task.updated",
        object_type="task",
        payload={"title": "State"},
        snapshot={"title": "State"},
    )
    recorded = snapshot(owner, event_id=str(without_version))
    assert recorded.status_code == 200, recorded.text
    item = recorded.json()["items"][0]
    assert item["version"] == 1
    assert item["details"] == {"title": "State"}
    assert item["label"] == "任务当时状态"

    glossary = seed(
        owner.workspace_id,
        project,
        owner.user["id"],
        "glossary.updated",
        object_type="glossary_term",
        payload={"name": "term"},
    )
    unsupported = snapshot(owner, event_id=str(glossary))
    assert unsupported.status_code == 200, unsupported.text
    assert unsupported.json()["items"] == []
    assert (
        unsupported.json()["unavailable"][0]["reason"]
        == "version_history_not_recorded"
    )


def test_snapshot_requires_object_arguments(owner: Account):
    response = snapshot(owner)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_snapshot_request"

    partial = snapshot(owner, object_type="paper")
    assert partial.status_code == 422, partial.text
    assert partial.json()["error"]["code"] == "invalid_snapshot_request"


# --- Shared literature: views ----------------------------------------------------------------


def test_list_views_reports_item_counts(owner: Account):
    empty = owner.client.get(shared(owner))
    assert empty.status_code == 200, empty.text
    assert empty.json() == []
    assert empty.headers["cache-control"] == "private, no-store"

    project = owner.new_project()["id"]
    paper = import_pdf(owner, project, "shared list")
    view = make_view(owner, "Reading list")
    added = owner.client.post(
        f"{shared(owner)}/{view['id']}/items", json={"paper_id": paper["id"]}
    )
    assert added.status_code == 201, added.text

    rows = owner.client.get(shared(owner)).json()
    assert [(row["name"], row["item_count"]) for row in rows] == [("Reading list", 1)]


def test_update_view_fields_version_and_conflict(owner: Account):
    view = make_view(owner, "Original", "first")

    missing = owner.client.patch(
        f"{shared(owner)}/{uuid.uuid4()}", json={"expected_version": 1}
    )
    assert missing.status_code == 404, missing.text

    updated = owner.client.patch(
        f"{shared(owner)}/{view['id']}",
        json={"expected_version": 1, "name": "Renamed", "description": "second"},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["name"] == "Renamed"
    assert body["description"] == "second"
    assert body["version"] == 2

    conflict = owner.client.patch(
        f"{shared(owner)}/{view['id']}",
        json={"expected_version": 1, "description": "stale"},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == "version_conflict"
    assert conflict.json()["error"]["details"]["current_version"] == 2


def test_update_view_duplicate_name_is_conflict(owner: Account):
    make_view(owner, "Taken")
    second = make_view(owner, "Other")

    response = owner.client.patch(
        f"{shared(owner)}/{second['id']}",
        json={"expected_version": 1, "name": "Taken"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "shared_list_exists"


def test_delete_view_and_unknown_list(owner: Account):
    view = make_view(owner, "To delete")

    removed = owner.client.delete(f"{shared(owner)}/{view['id']}")
    assert removed.status_code == 204, removed.text
    assert owner.client.get(f"{shared(owner)}/{view['id']}").status_code == 404
    assert owner.client.delete(f"{shared(owner)}/{view['id']}").status_code == 404

    unknown = uuid.uuid4()
    assert owner.client.get(f"{shared(owner)}/{unknown}").status_code == 404
    assert (
        owner.client.post(
            f"{shared(owner)}/{unknown}/items", json={"paper_id": str(uuid.uuid4())}
        ).status_code
        == 404
    )


# --- Shared literature: items and search -----------------------------------------------------


def test_search_rejects_blank_query(owner: Account):
    view = make_view(owner, "Searchable")

    response = owner.client.get(
        f"{shared(owner)}/{view['id']}/search", params={"q": "   "}
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"


def test_add_item_duplicate_and_remove_item(owner: Account):
    project = owner.new_project()["id"]
    paper = import_pdf(owner, project, "shared item")
    view = make_view(owner, "Items")
    item_url = f"{shared(owner)}/{view['id']}/items"

    added = owner.client.post(item_url, json={"paper_id": paper["id"]})
    assert added.status_code == 201, added.text
    assert added.json()["paper_id"] == paper["id"]

    duplicate = owner.client.post(item_url, json={"paper_id": paper["id"]})
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["code"] == "already_shared"

    page = owner.client.get(f"{shared(owner)}/{view['id']}").json()
    assert page["total"] == 1

    removed = owner.client.delete(f"{item_url}/{paper['id']}")
    assert removed.status_code == 204, removed.text
    assert owner.client.get(f"{shared(owner)}/{view['id']}").json()["total"] == 0

    again = owner.client.delete(f"{item_url}/{paper['id']}")
    assert again.status_code == 404, again.text
    assert again.json()["error"]["code"] == "not_found"
