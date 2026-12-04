"""EXTRA-09: read-only academic digital twin (specs/extra-twin.md).

Real PostgreSQL and real API calls, no mocks. Every assertion is about recorded rows or a
deterministic formula; no assertion expects a judgement or a model output.
"""

import json
import uuid
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from researchos.db import get_engine, session_factory
from researchos.models import (
    ExperimentRun,
    ManuscriptVersion,
    Meeting,
    Note,
    Paper,
    PaperVersion,
    ResearchEvent,
    Task,
)
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import text_pdf
from tests.test_ask import calls_in_db

SOURCE_KEYS = ["papers", "notes", "experiments", "tasks", "manuscripts", "meetings"]
EVIDENCE_MODELS = {
    "paper_version": PaperVersion,
    "paper": Paper,
    "note": Note,
    "experiment_run": ExperimentRun,
    "task": Task,
    "manuscript_version": ManuscriptVersion,
    "meeting": Meeting,
    "research_event": ResearchEvent,
}


def get_twin(account: Account, project_id: str | None = None):
    path = (
        f"/api/v1/projects/{project_id}/digital-twin"
        if project_id
        else f"/api/v1/workspaces/{account.workspace_id}/digital-twin"
    )
    return account.client.get(path)


def twin(account: Account, project_id: str | None = None) -> dict:
    response = get_twin(account, project_id)
    assert response.status_code == 200, response.text
    return response.json()


def sources(data: dict) -> dict[str, dict]:
    return {item["key"]: item for item in data["activity"]["sources"]}


def upload(account: Account, project_id: str, count: int) -> list[dict]:
    papers = []
    for index in range(count):
        response = account.upload(project_id, text_pdf(f"twin paper {index}"))
        assert response.status_code == 202, response.text
        papers.append(response.json())
    return papers


def add_note(account: Account, project_id: str, **fields) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/notes", json={"body": "note", **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_task(account: Account, project_id: str, **fields) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "twin task", "assignee_id": account.user["id"], **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_meeting(account: Account, project_id: str) -> dict:
    starts_at = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    response = account.client.post(
        f"/api/v1/projects/{project_id}/meetings",
        json={"title": "Twin meeting", "starts_at": starts_at},
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_run(account: Account, project_id: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs",
        json={
            "title": "twin run",
            "commit": "a" * 40,
            "seed": 0,
            "result": "observed",
            "dataset_version": "d1",
            "environment": "CPU",
            "outcome": "completed",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_manuscript(account: Account, project_id: str) -> dict:
    base = f"/api/v1/projects/{project_id}/research-questions"
    question = account.client.post(
        base, json={"question": "How do the results compare?"}
    )
    assert question.status_code == 201, question.text
    response = account.client.put(
        f"{base}/{question.json()['id']}/manuscript",
        json={
            "title": "Draft",
            "draft": "Body",
            "expected_version": 0,
            "chapters": [{"title": "C1", "status": "confirmed"}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def archive(account: Account, project: dict) -> None:
    response = account.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert response.status_code == 200, response.text


def insert_papers(
    account: Account, project_id: str, items: list[tuple[str | None, int | None]]
) -> None:
    """Insert paper metadata directly so venue/year grouping is deterministic."""
    with session_factory()() as db:
        for index, (venue, year) in enumerate(items):
            db.add(
                Paper(
                    workspace_id=uuid.UUID(account.workspace_id),
                    project_id=uuid.UUID(project_id),
                    title=f"Paper {index}",
                    authors=[],
                    venue=venue,
                    year=year,
                    created_by=uuid.UUID(account.user["id"]),
                )
            )
        db.commit()


def insert_notes(
    account: Account, project_id: str, count: int, *, created_at: datetime
) -> None:
    with session_factory()() as db:
        for index in range(count):
            db.add(
                Note(
                    workspace_id=uuid.UUID(account.workspace_id),
                    project_id=uuid.UUID(project_id),
                    author_id=uuid.UUID(account.user["id"]),
                    body=f"note {index}",
                    created_at=created_at,
                )
            )
        db.commit()


def clear_events(account: Account) -> None:
    """Setup-only: the project.created event would otherwise mix into rhythm assertions."""
    with session_factory()() as db:
        db.execute(
            delete(ResearchEvent).where(
                ResearchEvent.workspace_id == uuid.UUID(account.workspace_id)
            )
        )
        db.commit()


def insert_events(
    account: Account, project_id: str, moments: list[datetime]
) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    with session_factory()() as db:
        for moment in moments:
            ident = uuid.uuid4()
            ids.append(ident)
            db.add(
                ResearchEvent(
                    id=ident,
                    workspace_id=uuid.UUID(account.workspace_id),
                    project_id=uuid.UUID(project_id),
                    actor_id=uuid.UUID(account.user["id"]),
                    event_type="task.created",
                    object_type="task",
                    object_id=uuid.uuid4(),
                    payload={},
                    created_at=moment,
                )
            )
        db.commit()
    return ids


def assert_evidence_exists(data: dict) -> None:
    """Every returned id must be a real row, and the list must respect the cap."""
    with Session(get_engine()) as db:
        for ref in data["evidence"]:
            model = EVIDENCE_MODELS[ref["kind"]]
            assert db.get(model, uuid.UUID(ref["id"])) is not None, ref
    for source in data["activity"]["sources"]:
        assert len(source["evidence_ids"]) <= data["limits"]["evidence_per_source"]
    assert len(data["rhythm"]["evidence_ids"]) <= data["limits"]["evidence_per_source"]
    for group in data["coverage"]["by_venue"] + data["coverage"]["by_year"]:
        assert len(group["evidence_ids"]) <= data["limits"]["evidence_per_source"]
    assert len(data["evidence"]) <= data["limits"]["evidence_total"]


# --- T1: permissions, headers and no model call ------------------------------------------------


def test_t1_viewers_read_members_and_strangers_do_not_and_no_model_rows(owner: Account):
    project = owner.new_project()["id"]
    add_note(owner, project)
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()
    before = len(calls_in_db())

    for account in (owner, viewer, member):
        response = get_twin(account, project)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        workspace_response = get_twin(account)
        assert workspace_response.status_code == 200
        assert workspace_response.headers["cache-control"] == "private, no-store"
        assert workspace_response.json()["researcher_id"] == account.user["id"]

    assert get_twin(outsider, project).status_code == 404
    assert (
        outsider.client.get(
            f"/api/v1/workspaces/{owner.workspace_id}/digital-twin"
        ).status_code
        == 404
    )
    payload = twin(owner)
    assert datetime.fromisoformat(payload["generated_at"]).utcoffset() == timedelta(0)
    assert datetime.fromisoformat(payload["window"]["since"]).utcoffset() == timedelta(0)
    assert len(calls_in_db()) == before


# --- T2: the empty workspace -------------------------------------------------------------------


def test_t2_empty_workspace_is_explicit_not_zero_filled(owner: Account):
    data = twin(owner)
    assert [item["key"] for item in data["activity"]["sources"]] == SOURCE_KEYS
    assert all(item["count"] == 0 for item in data["activity"]["sources"])
    assert all(item["percent"] is None for item in data["activity"]["sources"])
    assert data["activity"]["total"] == 0
    assert data["activity"]["status"] == "insufficient"
    assert data["activity"]["reason"] == "no_recorded_activity"
    assert data["coverage"]["status"] == "insufficient"
    assert data["coverage"]["reason"] == "no_papers"
    assert data["coverage"]["total_papers"] == 0
    assert data["coverage"]["by_venue"] == [] and data["coverage"]["by_year"] == []
    assert data["rhythm"]["status"] == "insufficient"
    assert data["rhythm"]["reason"] == "no_events"
    assert len(data["rhythm"]["weekday"]) == 7
    assert len(data["rhythm"]["hour"]) == 24
    assert all(bucket["percent"] is None for bucket in data["rhythm"]["weekday"])
    assert all(bucket["percent"] is None for bucket in data["rhythm"]["hour"])
    assert data["rhythm"]["peak_weekday"] is None
    assert data["rhythm"]["peak_hour"] is None
    assert data["evidence"] == []
    assert data["projects"] == {"active": 0, "archived": 0}
    body = json.dumps(data)
    assert "NaN" not in body and "Infinity" not in body and "undefined" not in body


# --- T3: activity formula, order and bounded evidence ------------------------------------------


def test_t3_activity_formula_order_and_bounded_evidence(owner: Account):
    project = owner.new_project()["id"]
    upload(owner, project, 1)
    add_note(owner, project)
    add_run(owner, project)
    add_task(owner, project)
    add_manuscript(owner, project)
    add_meeting(owner, project)

    data = twin(owner)
    assert [item["key"] for item in data["activity"]["sources"]] == SOURCE_KEYS
    counted = {key: item["count"] for key, item in sources(data).items()}
    assert counted == {key: 1 for key in SOURCE_KEYS}
    assert data["activity"]["total"] == 6
    assert data["activity"]["status"] == "ok"
    assert data["activity"]["reason"] is None
    for item in data["activity"]["sources"]:
        assert item["percent"] == 1 * 100 // 6 == 16
    assert_evidence_exists(data)
    assert data["status"] == "ok" and data["reason"] is None


def test_t3_small_activity_is_insufficient_without_percentages(owner: Account):
    project = owner.new_project()["id"]
    add_note(owner, project)

    data = twin(owner)
    assert data["activity"]["status"] == "insufficient"
    assert data["activity"]["reason"] == "insufficient_activity"
    assert data["activity"]["total"] == 1
    assert all(item["percent"] is None for item in data["activity"]["sources"])


# --- T4: coverage groups -----------------------------------------------------------------------


def test_t4_coverage_groups_are_capped_and_deterministic(owner: Account):
    project = owner.new_project()["id"]
    items: list[tuple[str | None, int | None]] = [
        ("V1", 2018),
        ("V2", 2019),
        ("V3", 2020),
        ("V4", 2021),
        ("V5", 2022),
        ("V6", 2023),
        ("V7", 2024),
        ("V8", 2025),
        (None, None),
        (None, None),
    ]
    insert_papers(owner, project, items)

    data = twin(owner)
    assert data["coverage"]["status"] == "ok"
    assert data["coverage"]["total_papers"] == 10
    assert len(data["coverage"]["by_venue"]) == data["limits"]["group_limit"] == 8
    assert len(data["coverage"]["by_year"]) == data["limits"]["group_limit"] == 8
    venue = data["coverage"]["by_venue"][0]
    year = data["coverage"]["by_year"][0]
    assert venue["key"] == "unknown" and venue["label"] == "未记录来源"
    assert venue["count"] == 2 and venue["percent"] == 20
    assert year["key"] == "unknown" and year["label"] == "未记录年份"
    assert year["count"] == 2 and year["percent"] == 20
    assert_evidence_exists(data)

    small = owner.new_project("Second")
    insert_papers(owner, small["id"], [("S1", 2025), ("S2", 2025)])
    small_data = twin(owner, small["id"])
    assert small_data["coverage"]["status"] == "insufficient"
    assert small_data["coverage"]["reason"] == "small_sample"
    assert all(
        group["percent"] is None
        for group in small_data["coverage"]["by_venue"] + small_data["coverage"]["by_year"]
    )


# --- T5: rhythm --------------------------------------------------------------------------------


def test_t5_rhythm_uses_utc_buckets_and_peaks(owner: Account):
    project = owner.new_project()["id"]
    clear_events(owner)
    now = datetime.now(UTC)
    # Monday 09:00 UTC of the previous ISO week, and Tuesday 22:00, both inside 90 days.
    monday = now.date() - timedelta(days=now.weekday() + 7)
    base = datetime.combine(monday, time(9, 0), tzinfo=UTC)
    other = base + timedelta(days=1, hours=13)
    insert_events(owner, project, [base, base, base, other, other])

    data = twin(owner)
    rhythm = data["rhythm"]
    assert rhythm["status"] == "ok"
    assert rhythm["total_events"] == 5
    assert rhythm["active_days"] == 2
    assert rhythm["active_weeks"] == 1
    assert rhythm["peak_weekday"] == rhythm["weekday"][base.weekday()]["key"]
    assert rhythm["peak_hour"] == "09"
    weekday = {bucket["key"]: bucket["count"] for bucket in rhythm["weekday"]}
    assert weekday[rhythm["weekday"][base.weekday()]["key"]] == 3
    assert weekday[rhythm["weekday"][other.weekday()]["key"]] == 2
    hours = {bucket["key"]: bucket["count"] for bucket in rhythm["hour"]}
    assert hours["09"] == 3 and hours["22"] == 2
    assert_evidence_exists(data)

    empty = owner.new_project("Empty rhythm")
    clear_events(owner)
    sparse = twin(owner, empty["id"])
    assert sparse["rhythm"]["status"] == "insufficient"
    assert sparse["rhythm"]["reason"] == "no_events"
    insert_events(owner, empty["id"], [now - timedelta(days=3)])
    sparse = twin(owner, empty["id"])
    assert sparse["rhythm"]["reason"] == "small_sample"
    assert all(bucket["percent"] is None for bucket in sparse["rhythm"]["hour"])


# --- T6: the 90-day window ---------------------------------------------------------------------


def test_t6_window_excludes_old_activity(owner: Account):
    project = owner.new_project()["id"]
    now = datetime.now(UTC)
    insert_notes(owner, project, 1, created_at=now - timedelta(days=100))
    data = twin(owner)
    assert sources(data)["notes"]["count"] == 0
    assert data["activity"]["reason"] == "no_recorded_activity"

    insert_notes(owner, project, 1, created_at=now - timedelta(days=1))
    data = twin(owner)
    assert sources(data)["notes"]["count"] == 1
    assert data["activity"]["total"] == 1
    assert data["activity"]["reason"] == "insufficient_activity"


# --- T7: archived projects stay readable -------------------------------------------------------


def test_t7_archived_projects_remain_readable(owner: Account):
    project = owner.new_project("Retired")
    add_note(owner, project["id"])
    add_task(owner, project["id"])
    add_meeting(owner, project["id"])
    archive(owner, project)

    workspace_data = twin(owner)
    counts = {key: item["count"] for key, item in sources(workspace_data).items()}
    assert counts["notes"] >= 1 and counts["tasks"] >= 1 and counts["meetings"] >= 1
    assert workspace_data["projects"]["archived"] == 1

    project_data = twin(owner, project["id"])
    assert project_data["scope"] == "project"
    assert project_data["scope_name"] == "Retired"
    assert project_data["projects"] == {"active": 0, "archived": 1}
    project_counts = {key: item["count"] for key, item in sources(project_data).items()}
    assert project_counts == counts
    assert_evidence_exists(project_data)


# --- T8: workspace isolation -------------------------------------------------------------------


def test_t8_workspace_isolation(owner: Account, outsider: Account):
    mine = owner.new_project("Mine")
    add_note(owner, mine["id"])
    theirs = outsider.new_project("Theirs")
    add_note(outsider, theirs["id"])

    assert get_twin(outsider, mine["id"]).status_code == 404
    assert outsider.client.get(
        f"/api/v1/workspaces/{owner.workspace_id}/digital-twin"
    ).status_code == 404
    assert sources(twin(owner))["notes"]["count"] == 1
    assert sources(twin(outsider))["notes"]["count"] == 1
    assert twin(owner)["researcher_id"] == owner.user["id"]


# --- T9: personal activity, shared coverage ----------------------------------------------------


def test_t9_twin_is_personal_and_coverage_is_shared(owner: Account):
    project = owner.new_project()["id"]
    upload(owner, project, 5)
    add_note(owner, project)
    add_task(owner, project)
    viewer = add_member(owner, "viewer")

    mine = twin(owner)
    theirs = twin(viewer)
    assert mine["researcher_id"] == owner.user["id"]
    assert theirs["researcher_id"] == viewer.user["id"]
    assert mine["activity"]["total"] == 7  # five paper versions + one note + one task
    assert theirs["activity"]["total"] == 0
    assert theirs["activity"]["reason"] == "no_recorded_activity"
    assert all(item["count"] == 0 for item in theirs["activity"]["sources"])
    # Papers are shared project metadata, so both see the same coverage map.
    assert theirs["coverage"]["total_papers"] == mine["coverage"]["total_papers"] == 5
    assert theirs["coverage"]["by_venue"] == mine["coverage"]["by_venue"]
    assert theirs["coverage"]["by_year"] == mine["coverage"]["by_year"]


# --- T10: project scope is a subset ------------------------------------------------------------


def test_t10_project_scope_is_a_subset(owner: Account):
    first = owner.new_project("First")
    second = owner.new_project("Second")
    add_note(owner, first["id"])
    add_task(owner, first["id"])
    add_note(owner, second["id"])
    upload(owner, second["id"], 1)

    workspace_data = twin(owner)
    first_data = twin(owner, first["id"])
    workspace_counts = {key: item["count"] for key, item in sources(workspace_data).items()}
    first_counts = {key: item["count"] for key, item in sources(first_data).items()}
    assert first_counts["notes"] == 1 and first_counts["tasks"] == 1
    assert first_counts["papers"] == 0
    assert workspace_counts["notes"] == 2
    assert workspace_counts["papers"] == 1
    assert first_data["coverage"]["total_papers"] <= workspace_data["coverage"]["total_papers"]
    assert first_data["scope_id"] == first["id"]
