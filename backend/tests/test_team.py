"""Team hub, team daily report and collaboration recommendations (specs/team-hub.md).

Real PostgreSQL and real HTTP; no model or network. Events are inserted directly only where a
test needs a controlled timestamp or object id.
"""

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import event as sql_event
from sqlalchemy import update

from researchos.db import get_engine, session_factory
from researchos.models import (
    Decision,
    DeliveryArchive,
    ExperimentArtifact,
    ExperimentInputVersion,
    ExperimentRun,
    LiteratureMatrixCell,
    Manuscript,
    ManuscriptVersion,
    MatrixDimension,
    Meeting,
    Paper,
    ProjectMemory,
    ResearchEvent,
    ResearchQuestion,
    SubmissionDeadline,
    User,
    UserMemory,
    WeeklyReportVersion,
)
from tests.conftest import Account, add_member

DAY = date(2026, 11, 15)
AT = datetime(2026, 11, 15, 10, 30, tzinfo=UTC)


# --- shared helpers --------------------------------------------------------------------------


def hub(account: Account, workspace_id: str | None = None, **params):
    return account.client.get(
        f"/api/v1/workspaces/{workspace_id or account.workspace_id}/team-hub", params=params
    )


def report(account: Account, workspace_id: str | None = None, **params):
    return account.client.get(
        f"/api/v1/workspaces/{workspace_id or account.workspace_id}/team-daily-report",
        params=params,
    )


def recommendations(account: Account, workspace_id: str | None = None, **params):
    return account.client.get(
        f"/api/v1/workspaces/{workspace_id or account.workspace_id}"
        "/collaboration-recommendations",
        params=params,
    )


def add_event(
    account: Account,
    project_id: str | None,
    *,
    at: datetime = AT,
    event_type: str = "task.created",
    object_type: str = "task",
    object_id: uuid.UUID | None = None,
    actor_id: str | None = None,
    payload: dict | None = None,
) -> str:
    ident = uuid.uuid4()
    with session_factory()() as db:
        db.add(
            ResearchEvent(
                id=ident,
                workspace_id=uuid.UUID(account.workspace_id),
                project_id=uuid.UUID(project_id) if project_id else None,
                actor_id=uuid.UUID(actor_id) if actor_id else None,
                event_type=event_type,
                object_type=object_type,
                object_id=object_id or uuid.uuid4(),
                payload=payload or {},
                created_at=at,
            )
        )
        db.commit()
    return str(ident)


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    response = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert response.status_code == 200, response.text


def add_paper(account: Account, project_id: str, title: str, created_by: str) -> str:
    ident = uuid.uuid4()
    with session_factory()() as db:
        db.add(
            Paper(
                id=ident,
                workspace_id=uuid.UUID(account.workspace_id),
                project_id=uuid.UUID(project_id),
                title=title,
                created_by=uuid.UUID(created_by),
            )
        )
        db.commit()
    return str(ident)


def add_cell(paper_id: str, dimension: str, text: str, *, dimension_id: str | None = None):
    with session_factory()() as db:
        db.add(
            LiteratureMatrixCell(
                paper_id=uuid.UUID(paper_id),
                dimension=dimension,
                dimension_id=uuid.UUID(dimension_id) if dimension_id else None,
                text=text,
                version=1,
            )
        )
        db.commit()


def add_dimension(account: Account, project_id: str, name: str, created_by: str) -> str:
    ident = uuid.uuid4()
    with session_factory()() as db:
        db.add(
            MatrixDimension(
                id=ident,
                workspace_id=uuid.UUID(account.workspace_id),
                project_id=uuid.UUID(project_id),
                name=name,
                normalized_name=name.casefold(),
                position=0,
                version=1,
                created_by=uuid.UUID(created_by),
            )
        )
        db.commit()
    return str(ident)


def add_meeting(
    account: Account,
    project_id: str,
    title: str,
    starts_at: datetime,
    *,
    cancelled_at: datetime | None = None,
) -> str:
    ident = uuid.uuid4()
    with session_factory()() as db:
        db.add(
            Meeting(
                id=ident,
                workspace_id=uuid.UUID(account.workspace_id),
                project_id=uuid.UUID(project_id),
                title=title,
                starts_at=starts_at,
                duration_minutes=60,
                cancelled_at=cancelled_at,
                created_by=uuid.UUID(account.user["id"]),
                version=1,
            )
        )
        db.commit()
    return str(ident)


def add_submission(
    account: Account, project_id: str, venue: str, deadline_at: datetime
) -> str:
    ident = uuid.uuid4()
    with session_factory()() as db:
        db.add(
            SubmissionDeadline(
                id=ident,
                workspace_id=uuid.UUID(account.workspace_id),
                project_id=uuid.UUID(project_id),
                venue=venue,
                deadline_at=deadline_at,
                timezone="Asia/Shanghai",
                date_source="https://example.org/cfp",
                created_by=uuid.UUID(account.user["id"]),
            )
        )
        db.commit()
    return str(ident)


def add_manuscript(account: Account, project_id: str, title: str, created_by: str) -> str:
    with session_factory()() as db:
        question = ResearchQuestion(
            project_id=uuid.UUID(project_id),
            created_by=uuid.UUID(created_by),
            question="How does it work?",
            scope="",
            status="open",
            paper_ids=[],
            version=1,
        )
        db.add(question)
        db.flush()
        manuscript = Manuscript(question_id=question.id, latest_version=1)
        db.add(manuscript)
        db.flush()
        version = ManuscriptVersion(
            manuscript_id=manuscript.id,
            version_no=1,
            created_by=uuid.UUID(created_by),
            content={"title": title},
        )
        db.add(version)
        db.commit()
        return str(version.id)


def add_weekly_report(
    account: Account,
    project_id: str,
    *,
    problems: str = "",
    discussion: str = "",
    with_delivery: bool = False,
) -> str:
    with session_factory()() as db:
        row = WeeklyReportVersion(
            project_id=uuid.UUID(project_id),
            start_date=date(2026, 11, 9),
            end_date=date(2026, 11, 15),
            timezone="Asia/Shanghai",
            version=1,
            created_by=uuid.UUID(account.user["id"]),
            content={
                "sources": [],
                "counts": {},
                "truncated": False,
                "sections": {
                    "results": "",
                    "problems": problems,
                    "next_steps": "",
                    "discussion": discussion,
                },
            },
        )
        db.add(row)
        db.flush()
        if with_delivery:
            db.add(
                DeliveryArchive(
                    report_id=row.id,
                    created_by=uuid.UUID(account.user["id"]),
                    sha256="a" * 64,
                    size_bytes=1024,
                    content=b"zip-bytes",
                )
            )
        db.commit()
        return str(row.id)


def add_resources(account: Account, project_id: str) -> None:
    with session_factory()() as db:
        dataset = ExperimentInputVersion(
            project_id=uuid.UUID(project_id),
            created_by=uuid.UUID(account.user["id"]),
            kind="dataset",
            name="Benchmark",
            version="v1",
            source="https://example.org/data",
        )
        environment = ExperimentInputVersion(
            project_id=uuid.UUID(project_id),
            created_by=uuid.UUID(account.user["id"]),
            kind="environment",
            name="PyTorch",
            version="2.6",
            source="requirements.txt",
        )
        db.add_all([dataset, environment])
        db.flush()
        run = ExperimentRun(
            project_id=uuid.UUID(project_id),
            created_by=uuid.UUID(account.user["id"]),
            dataset_input_id=dataset.id,
            environment_input_id=environment.id,
            record={"title": "run"},
        )
        db.add(run)
        db.flush()
        db.add(
            ExperimentArtifact(
                run_id=run.id,
                created_by=uuid.UUID(account.user["id"]),
                filename="result.csv",
                sha256="b" * 64,
                size_bytes=12,
                content=b"a,b\n1,2\n",
            )
        )
        db.commit()


def count_statements(call):
    statements: list[str] = []

    def record(_conn, _cursor, statement, _params, _context, _executemany):
        statements.append(statement)

    engine = get_engine()
    sql_event.listen(engine, "before_cursor_execute", record)
    try:
        result = call()
    finally:
        sql_event.remove(engine, "before_cursor_execute", record)
    return len(statements), result


# --- TEAM-04: hub -----------------------------------------------------------------------------


def test_t4_1_roles_and_private_headers(owner: Account, outsider: Account):
    owner.new_project("Alpha")
    viewer = add_member(owner, "viewer")

    for account in (owner, viewer):
        response = hub(account, owner.workspace_id)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
    assert hub(outsider, owner.workspace_id).status_code == 404


def test_t4_2_hub_aggregates_existing_objects_with_links(owner: Account):
    active = owner.new_project("Alpha")["id"]
    archived = owner.new_project("Old lab")["id"]
    archive(owner, archived)

    now = datetime.now(UTC)
    upcoming = add_meeting(owner, active, "Next group meeting", now + timedelta(days=1))
    recent = add_meeting(owner, active, "Last group meeting", now - timedelta(days=1))
    add_meeting(
        owner,
        active,
        "Cancelled meeting",
        now + timedelta(days=2),
        cancelled_at=now,
    )
    add_manuscript(owner, active, "Draft paper", owner.user["id"])
    add_submission(owner, active, "NeurIPS 2027", AT + timedelta(days=30))
    add_weekly_report(
        owner,
        active,
        problems="The baseline is missing.",
        discussion="Should we add an ablation?",
        with_delivery=True,
    )
    add_resources(owner, active)

    data = hub(owner, limit=10).json()
    assert data["project_filter"] == "all"
    assert data["projects"]["total"] == 2
    assert data["projects"]["active"] == 1
    assert data["projects"]["archived"] == 1
    assert {item["id"] for item in data["projects"]["items"]} == {active, archived}
    assert next(item for item in data["projects"]["items"] if item["id"] == archived)[
        "read_only"
    ] is True
    assert all(item["href"] == f"/projects/{item['id']}" for item in data["projects"]["items"])

    meeting_ids = {item["meeting_id"] for item in data["meetings"]["upcoming"]}
    assert meeting_ids == {upcoming}
    assert recent in {item["meeting_id"] for item in data["meetings"]["recent"]}
    assert "Cancelled meeting" not in {
        item["title"]
        for item in data["meetings"]["upcoming"] + data["meetings"]["recent"]
    }
    assert all(
        item["href"] == f"/projects/{active}#project-meetings"
        for item in data["meetings"]["upcoming"]
    )

    assert [item["title"] for item in data["outcomes"]["manuscripts"]] == ["Draft paper"]
    assert [item["title"] for item in data["outcomes"]["deliveries"]] == ["组会成果包"]
    assert [item["title"] for item in data["outcomes"]["submissions"]] == ["NeurIPS 2027"]
    assert data["outcomes"]["manuscripts"][0]["href"].endswith("#project-questions")

    assert data["resources"]["datasets"] == 1
    assert data["resources"]["environments"] == 1
    assert data["resources"]["artifacts"] == 1
    assert data["resources"]["items"][0]["project_id"] == active
    assert data["resources"]["items"][0]["href"].endswith("#project-experiments")

    labels = {item["label"] for item in data["feedback"]["items"]}
    assert labels == {"问题", "待讨论事项"}
    assert any("baseline" in item["text"] for item in data["feedback"]["items"])
    assert all(item["href"].endswith("#project-reports") for item in data["feedback"]["items"])
    assert data["privacy_note"]


def test_t4_8_feedback_truncates_to_exactly_280_characters(owner: Account):
    project = owner.new_project("Long feedback")["id"]
    add_weekly_report(owner, project, problems="问题" * 200)

    data = hub(owner).json()
    item = next(entry for entry in data["feedback"]["items"] if entry["kind"] == "problem")
    assert item["text_truncated"] is True
    assert len(item["text"]) == 280
    assert item["text"].endswith("…")


def test_t4_3_project_status_filter_applies_to_every_section(owner: Account):
    active = owner.new_project("Active")["id"]
    archived = owner.new_project("Old")["id"]
    archive(owner, archived)
    now = datetime.now(UTC)
    for project, name in ((active, "Active meeting"), (archived, "Old meeting")):
        add_meeting(owner, project, name, now + timedelta(days=1))
        add_submission(owner, project, f"{name} venue", AT + timedelta(days=10))
        add_resources(owner, project)
        add_weekly_report(owner, project, problems=f"{name} problem")

    for status, wanted in (
        ("active", {active}),
        ("archived", {archived}),
        ("all", {active, archived}),
    ):
        data = hub(owner, project_status=status, limit=20).json()
        assert {item["id"] for item in data["projects"]["items"]} == wanted
        assert {item["project_id"] for item in data["meetings"]["upcoming"]} == wanted
        assert {item["project_id"] for item in data["outcomes"]["submissions"]} == wanted
        assert {item["project_id"] for item in data["resources"]["items"]} == wanted
        assert {item["project_id"] for item in data["feedback"]["items"]} == wanted
    archived_data = hub(owner, project_status="archived").json()
    assert all(item["read_only"] for item in archived_data["projects"]["items"])


def test_t4_4_lists_are_capped_and_flag_truncation(owner: Account):
    projects = [owner.new_project(f"Project {index}")["id"] for index in range(3)]
    now = datetime.now(UTC)
    for index, project in enumerate(projects):
        add_meeting(owner, project, f"Meeting {index}", now + timedelta(days=1 + index))
        add_submission(owner, project, f"Venue {index}", AT + timedelta(days=10 + index))
        add_manuscript(owner, project, f"Paper {index}", owner.user["id"])
        add_weekly_report(owner, project, problems=f"Problem {index}")

    data = hub(owner, limit=2).json()
    assert len(data["projects"]["items"]) == 2 and data["projects"]["truncated"] is True
    assert len(data["meetings"]["upcoming"]) == 2
    assert data["meetings"]["truncated_upcoming"] is True
    assert len(data["outcomes"]["manuscripts"]) == 2
    assert data["outcomes"]["truncated_manuscripts"] is True
    assert len(data["feedback"]["items"]) == 2
    assert data["feedback"]["truncated"] is True

    small = hub(owner, limit=50).json()
    assert small["projects"]["truncated"] is False
    assert small["feedback"]["truncated"] is False


def test_t4_5_empty_workspace(owner: Account):
    data = hub(owner).json()
    assert data["projects"]["total"] == 0
    assert data["projects"]["items"] == []
    assert data["meetings"]["upcoming"] == [] and data["meetings"]["recent"] == []
    assert data["outcomes"]["manuscripts"] == []
    assert data["resources"]["items"] == []
    assert data["feedback"]["items"] == []
    assert data["projects"]["truncated"] is False


def test_t4_6_third_party_and_private_text_is_not_copied(owner: Account):
    project = owner.new_project("Secret lab")["id"]
    with session_factory()() as db:
        db.add(
            ProjectMemory(
                workspace_id=uuid.UUID(owner.workspace_id),
                project_id=uuid.UUID(project),
                kind="constraint",
                title="Private memory title",
                body="SECRET_PROJECT_MEMORY",
                created_by=uuid.UUID(owner.user["id"]),
                updated_by=uuid.UUID(owner.user["id"]),
            )
        )
        db.commit()
    response = hub(owner)
    assert "SECRET_PROJECT_MEMORY" not in response.text
    assert "content" not in response.text


def test_t4_7_query_count_does_not_grow_with_projects(owner: Account):
    owner.new_project("One")["id"]
    first, response = count_statements(lambda: hub(owner))
    assert response.status_code == 200
    now = datetime.now(UTC)
    for index in range(8):
        project = owner.new_project(f"Many {index}")["id"]
        add_meeting(owner, project, f"Meeting {index}", now + timedelta(days=1))
        add_resources(owner, project)
    second, response = count_statements(lambda: hub(owner, limit=50))
    assert response.status_code == 200
    assert second <= first + 1


# --- TEAM-05: daily report --------------------------------------------------------------------


def test_t5_1_only_readable_shared_activity_is_reported(owner: Account, outsider: Account):
    project = owner.new_project("Alpha")["id"]
    member = add_member(owner, "member")
    viewer = add_member(owner, "viewer")
    shared = add_event(owner, project, actor_id=member.user["id"])
    personal = add_event(
        owner,
        None,
        event_type="reader.marked_read",
        object_type="paper_version",
        actor_id=member.user["id"],
    )
    private_type = add_event(
        owner,
        project,
        event_type="memory.create",
        object_type="user_memory",
        actor_id=member.user["id"],
    )
    foreign_project = outsider.new_project("Foreign")["id"]
    foreign = add_event(outsider, foreign_project, actor_id=outsider.user["id"])

    for account in (owner, viewer):
        response = report(account, start=DAY.isoformat(), end=DAY.isoformat(), timezone="UTC")
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        ids = {item["event_id"] for item in response.json()["items"]}
        assert ids == {shared}
        assert personal not in ids and private_type not in ids and foreign not in ids
    assert (
        report(outsider, owner.workspace_id, start=DAY.isoformat(), timezone="UTC").status_code
        == 404
    )


def test_t5_9_labels_are_chinese_and_unlisted_types_get_a_generic_label(owner: Account):
    project = owner.new_project("Labels")["id"]
    expected = {
        "meeting.cancelled": "取消组会",
        "meeting.imported": "导入组会",
        "meeting.consent_granted": "记录组会同意",
        "meeting.consent_revoked": "撤销组会同意",
        "meeting.recording_started": "开始录音",
        "meeting.recording_stopped": "停止录音",
        "meeting.speaker_named": "命名发言人",
        "meeting.speaker_unnamed": "恢复匿名发言人",
        "meeting.minutes_drafted": "保存会议纪要草稿",
        "meeting.minutes_finalized": "定稿会议纪要",
        "glossary.imported": "导入术语",
        "experiment_run.rerun": "重新运行实验",
        "project.update_proposed": "提交项目更新提议",
        "project.update_applied": "应用项目更新",
        "project.update_confirmed": "确认项目更新",
        "project.update_rejected": "拒绝项目更新",
        "project.update_policy_changed": "修改项目更新策略",
    }
    object_types = {"glossary.imported": "glossary_term", "experiment_run.rerun": "experiment_run"}
    ids: dict[str, str] = {}
    for event_type in expected:
        ids[event_type] = add_event(
            owner,
            project,
            event_type=event_type,
            object_type=object_types.get(event_type, event_type.split(".", 1)[0]),
        )
    # A known prefix with an unlisted verb and a completely unknown prefix both stay Chinese.
    known_prefix = add_event(
        owner, project, event_type="task.reopened", object_type="task"
    )
    unknown_prefix = add_event(
        owner, project, event_type="mystery.thing", object_type="task"
    )

    data = report(
        owner, start=DAY.isoformat(), end=DAY.isoformat(), timezone="UTC"
    ).json()
    labels = {item["event_id"]: item["label"] for item in data["items"]}
    for event_type, label in expected.items():
        assert labels[ids[event_type]] == label
    assert labels[known_prefix] == "任务更新"
    assert labels[unknown_prefix] == "活动更新"
    # No raw event type leaks through, and every label starts with a Chinese character.
    assert all("." not in label and not label[0].isascii() for label in labels.values())


def test_t5_2_window_boundaries_follow_the_display_timezone(owner: Account):
    project = owner.new_project("Boundaries")["id"]
    before_shanghai = add_event(
        owner, project, at=datetime(2026, 11, 14, 15, 59, 59, 999999, tzinfo=UTC)
    )
    start_shanghai = add_event(owner, project, at=datetime(2026, 11, 14, 16, 0, tzinfo=UTC))
    inside_shanghai = add_event(owner, project, at=datetime(2026, 11, 15, 15, 59, 59, tzinfo=UTC))
    end_shanghai = add_event(owner, project, at=datetime(2026, 11, 15, 16, 0, tzinfo=UTC))
    start_utc = add_event(owner, project, at=datetime(2026, 11, 15, 0, 0, tzinfo=UTC))

    shanghai = report(
        owner, start=DAY.isoformat(), end=DAY.isoformat(), timezone="Asia/Shanghai"
    ).json()
    assert {item["event_id"] for item in shanghai["items"]} == {
        start_shanghai,
        start_utc,
        inside_shanghai,
    }
    utc = report(owner, start=DAY.isoformat(), end=DAY.isoformat(), timezone="UTC").json()
    assert {item["event_id"] for item in utc["items"]} == {
        start_utc,
        inside_shanghai,
        end_shanghai,
    }
    assert before_shanghai not in {item["event_id"] for item in shanghai["items"]}
    assert end_shanghai not in {item["event_id"] for item in shanghai["items"]}

    too_long = report(
        owner, start="2026-11-01", end="2026-12-15", timezone="UTC"
    )
    assert (
        too_long.status_code == 422
        and too_long.json()["error"]["code"] == "invalid_report_window"
    )
    assert (
        report(owner, start="2026-11-15", end="2026-11-14", timezone="UTC").status_code == 422
    )
    assert report(owner, start="1969-12-31", timezone="UTC").status_code == 422


def test_t5_3_groups_totals_sources_and_unknown_actor(owner: Account):
    first = owner.new_project("First")["id"]
    second = owner.new_project("Second")["id"]
    member = add_member(owner, "member")
    task = owner.client.post(
        f"/api/v1/projects/{first}/tasks", json={"title": "Write methods"}
    ).json()
    own = add_event(
        owner,
        first,
        event_type="task.created",
        object_type="task",
        object_id=uuid.UUID(task["id"]),
        actor_id=owner.user["id"],
    )
    peer = add_event(owner, first, at=AT + timedelta(minutes=1), actor_id=member.user["id"])
    add_event(owner, second, at=AT + timedelta(minutes=2), actor_id=member.user["id"])
    unknown = add_event(owner, second, at=AT + timedelta(minutes=3), actor_id=None)

    data = report(
        owner, start=DAY.isoformat(), end=DAY.isoformat(), timezone="UTC"
    ).json()
    assert data["status"] == "ok"
    assert data["totals"]["events"] == 4
    assert data["totals"]["members"] == 3
    assert data["totals"]["projects"] == 2
    assert data["totals"]["days"] == 1
    assert data["totals"]["truncated"] is False

    by_member = {group["actor_id"]: group for group in data["by_member"]}
    assert by_member[owner.user["id"]]["event_count"] == 1
    assert by_member[member.user["id"]]["event_count"] == 2
    unknown_group = next(group for group in data["by_member"] if group["actor_id"] is None)
    assert unknown_group["actor_name"] == "未知成员"
    assert set(unknown_group["event_ids"]) == {unknown}

    by_project = {group["project_id"]: group for group in data["by_project"]}
    assert by_project[first]["event_count"] == 2
    assert set(by_project[first]["event_ids"]) == {own, peer}
    assert by_project[second]["event_count"] == 2

    first_item = next(item for item in data["items"] if item["event_id"] == own)
    assert first_item["title"] == "Write methods"
    assert first_item["href"] == f"/projects/{first}"
    created = datetime.fromisoformat(first_item["created_at"].replace("Z", "+00:00"))
    assert created.utcoffset() == timedelta(0)
    assert data["items"][0]["event_id"] == own
    assert data["privacy_note"]


def test_t5_4_empty_window_is_explicit(owner: Account):
    owner.new_project("Quiet")["id"]
    response = report(
        owner, start=DAY.isoformat(), end=DAY.isoformat(), timezone="UTC"
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "empty"
    assert data["reason"] == "no_activity"
    assert data["items"] == [] and data["by_member"] == [] and data["by_project"] == []
    assert data["totals"]["events"] == 0


def test_t5_5_truncation_returns_at_most_two_hundred(owner: Account):
    project = owner.new_project("Busy")["id"]
    with session_factory()() as db:
        for index in range(205):
            db.add(
                ResearchEvent(
                    workspace_id=uuid.UUID(owner.workspace_id),
                    project_id=uuid.UUID(project),
                    actor_id=uuid.UUID(owner.user["id"]),
                    event_type="task.created",
                    object_type="task",
                    object_id=uuid.uuid4(),
                    payload={},
                    created_at=AT + timedelta(seconds=index),
                )
            )
        db.commit()
    response = report(
        owner, start=DAY.isoformat(), end=DAY.isoformat(), timezone="UTC"
    )
    data = response.json()
    assert len(data["items"]) == 200
    assert data["totals"]["truncated"] is True
    assert data["totals"]["events"] == 200
    assert "200" in data["totals"]["note"]


def test_t5_6_archived_projects_are_included_and_marked(owner: Account):
    project = owner.new_project("Archived")["id"]
    archive(owner, project)
    add_event(owner, project, event_type="note.created", object_type="note")
    data = report(
        owner, start=DAY.isoformat(), end=DAY.isoformat(), timezone="UTC"
    ).json()
    assert data["items"][0]["project_status"] == "archived"
    assert data["by_project"][0]["project_status"] == "archived"


def test_t5_7_note_bodies_never_appear(owner: Account):
    project = owner.new_project("Notes")["id"]
    note = owner.client.post(
        f"/api/v1/projects/{project}/notes", json={"body": "SECRET_NOTE_BODY"}
    ).json()
    today = datetime.now(UTC).date().isoformat()
    response = report(owner, start=today, end=today, timezone="UTC")
    data = response.json()
    item = next(item for item in data["items"] if item["object_id"] == note["id"])
    assert item["title"] is None
    assert "SECRET_NOTE_BODY" not in response.text


def test_t5_8_query_count_does_not_grow_with_events(owner: Account):
    project = owner.new_project("Many events")["id"]
    add_event(owner, project, event_type="task.created", object_type="task")
    first, response = count_statements(
        lambda: report(owner, start=DAY.isoformat(), end=DAY.isoformat(), timezone="UTC")
    )
    assert response.status_code == 200
    for index in range(40):
        add_event(
            owner,
            project,
            at=AT + timedelta(seconds=index + 1),
            event_type="task.created",
            object_type="task",
        )
    second, response = count_statements(
        lambda: report(owner, start=DAY.isoformat(), end=DAY.isoformat(), timezone="UTC")
    )
    assert response.status_code == 200
    assert second <= first + 1


# --- TEAM-06: recommendations -----------------------------------------------------------------


def setup_overlap(owner: Account, member: Account) -> tuple[str, str, str]:
    """Owner and member share a project, a paper title and a method cell."""
    shared = owner.new_project("Joint benchmark")["id"]
    owner_project = owner.new_project("Graph lab")["id"]
    owner.client.patch(
        f"/api/v1/projects/{owner_project}",
        json={
            "goal": "graph neural networks",
            "expected_version": owner.client.get(
                f"/api/v1/projects/{owner_project}"
            ).json()["version"],
        },
    )
    member_project = member.new_project("Molecule lab")["id"]
    member.client.patch(
        f"/api/v1/projects/{member_project}",
        json={
            "goal": "graph representation learning",
            "expected_version": member.client.get(
                f"/api/v1/projects/{member_project}"
            ).json()["version"],
        },
    )
    owner.client.post(
        f"/api/v1/projects/{shared}/tasks", json={"title": "Shared benchmark task"}
    )
    member.client.post(
        f"/api/v1/projects/{shared}/tasks", json={"title": "Shared member task"}
    )
    owner_paper = add_paper(
        owner, owner_project, "Graph neural networks for molecules", owner.user["id"]
    )
    member_paper = add_paper(
        member, member_project, "Graph neural networks for molecules", member.user["id"]
    )
    add_cell(owner_paper, "method", "message passing")
    add_cell(member_paper, "method", "message passing")
    return owner_project, member_project, shared


def test_t6_1_roles_and_empty_states(owner: Account, outsider: Account):
    assert recommendations(outsider, owner.workspace_id).status_code == 404
    only = recommendations(owner).json()
    assert only["status"] == "empty"
    assert only["reason"] == "no_members"
    assert only["items"] == []

    add_member(owner, "member")
    no_overlap = recommendations(owner).json()
    assert no_overlap["status"] == "empty"
    assert no_overlap["reason"] == "no_overlap"
    assert no_overlap["privacy"]["scope"] == "workspace_shared"


def test_t6_2_real_overlap_is_reported_with_reasons(owner: Account):
    member = add_member(owner, "member")
    setup_overlap(owner, member)

    response = recommendations(owner)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()
    assert data["status"] == "ok"
    candidate = next(item for item in data["items"] if item["member_id"] == member.user["id"])
    assert candidate["viewer_id"] == owner.user["id"]
    overlap = candidate["overlap"]
    assert any(project["name"] == "Joint benchmark" for project in overlap["projects"])
    assert any(topic["label"] == "graph" for topic in overlap["topics"])
    assert any(
        paper["title"] == "Graph neural networks for molecules" for paper in overlap["papers"]
    )
    assert any(method["dimension"] == "方法" for method in overlap["methods"])
    assert "方法" in overlap["dimensions"]
    assert "共同主题" in candidate["reason"]
    assert "共同文献" in candidate["reason"]
    assert "工作区内共享" in candidate["privacy_note"]


def test_t6_3_private_fields_are_never_used_or_returned(owner: Account):
    member = add_member(owner, "member")
    owner_project, _member_project, shared = setup_overlap(owner, member)

    owner.client.post(
        f"/api/v1/projects/{shared}/notes", json={"body": "SECRET_NOTE_BODY"}
    )
    member.client.post(
        f"/api/v1/projects/{shared}/notes", json={"body": "SECRET_PEER_NOTE"}
    )
    with session_factory()() as db:
        db.add(
            ProjectMemory(
                workspace_id=uuid.UUID(owner.workspace_id),
                project_id=uuid.UUID(shared),
                kind="fact",
                title="Private title",
                body="SECRET_PROJECT_MEMORY",
                created_by=uuid.UUID(owner.user["id"]),
                updated_by=uuid.UUID(owner.user["id"]),
            )
        )
        db.add(
            Decision(
                workspace_id=uuid.UUID(owner.workspace_id),
                project_id=uuid.UUID(shared),
                title="Private decision",
                decision="SECRET_DECISION_BODY",
                decided_at=AT,
                created_by=uuid.UUID(owner.user["id"]),
                updated_by=uuid.UUID(owner.user["id"]),
            )
        )
        run = ExperimentRun(
            project_id=uuid.UUID(owner_project),
            created_by=uuid.UUID(owner.user["id"]),
            record={"secret": "SECRET_EXPERIMENT_RECORD"},
        )
        db.add(run)
        db.flush()
        db.add(
            UserMemory(
                user_id=uuid.UUID(member.user["id"]),
                kind="direction",
                text="SECRET_USER_MEMORY",
                text_key="secret_user_memory",
                origin="stated",
            )
        )
        db.commit()
    response = recommendations(owner)
    assert response.status_code == 200, response.text
    assert "SECRET_NOTE_BODY" not in response.text
    assert "SECRET_PEER_NOTE" not in response.text
    assert "SECRET_PROJECT_MEMORY" not in response.text
    assert "SECRET_DECISION_BODY" not in response.text
    assert "SECRET_EXPERIMENT_RECORD" not in response.text
    assert "SECRET_USER_MEMORY" not in response.text
    assert response.json()["privacy"]["excludes"]


def test_t6_4_output_is_deterministic(owner: Account):
    member = add_member(owner, "member")
    setup_overlap(owner, member)
    first = recommendations(owner).json()
    second = recommendations(owner).json()
    first.pop("generated_at")
    second.pop("generated_at")
    assert first == second


def test_t6_5_caps_and_bounded_queries(owner: Account):
    members = [add_member(owner, "member") for _ in range(4)]
    project = owner.new_project("Shared")["id"]
    owner.client.patch(
        f"/api/v1/projects/{project}",
        json={
            "goal": "graph neural networks",
            "expected_version": owner.client.get(f"/api/v1/projects/{project}").json()["version"],
        },
    )
    owner_paper = add_paper(owner, project, "Graph systems", owner.user["id"])
    add_cell(owner_paper, "method", "message passing")
    for member in members:
        member.client.post(f"/api/v1/projects/{project}/tasks", json={"title": "task"})
        paper = add_paper(member, project, "Graph systems", member.user["id"])
        add_cell(paper, "method", "message passing")

    counted_one, response = count_statements(lambda: recommendations(owner, limit=2))
    assert response.status_code == 200
    data = response.json()
    assert len(data["items"]) == 2
    assert data["truncated"] is True

    counted_many, response = count_statements(lambda: recommendations(owner, limit=50))
    assert response.status_code == 200
    assert counted_many <= counted_one + 1
    assert len(response.json()["items"]) >= 2


def test_t6_6_archived_projects_and_custom_dimensions(owner: Account):
    member = add_member(owner, "member")
    project = owner.new_project("Archived overlap")["id"]
    member.client.post(f"/api/v1/projects/{project}/tasks", json={"title": "shared"})
    archive(owner, project)
    dimension = add_dimension(owner, project, "Benchmark", owner.user["id"])
    owner_paper = add_paper(owner, project, "Archived paper", owner.user["id"])
    member_paper = add_paper(member, project, "Archived paper", member.user["id"])
    add_cell(owner_paper, f"custom:{dimension}", "ImageNet", dimension_id=dimension)
    add_cell(member_paper, f"custom:{dimension}", "ImageNet", dimension_id=dimension)

    data = recommendations(owner).json()
    candidate = next(item for item in data["items"] if item["member_id"] == member.user["id"])
    archive_items = [item for item in candidate["overlap"]["projects"] if item["id"] == project]
    assert archive_items and archive_items[0]["status"] == "archived"
    assert "Benchmark" in candidate["overlap"]["dimensions"]
    assert any(method["dimension"] == "Benchmark" for method in candidate["overlap"]["methods"])


def test_t6_7_other_workspaces_do_not_create_overlap(owner: Account, outsider: Account):
    member = add_member(owner, "member")
    owner_project = owner.new_project("Graph lab")["id"]
    member_project = member.new_project("Graph lab two")["id"]
    add_paper(owner, owner_project, "Graph networks", owner.user["id"])
    add_paper(member, member_project, "Graph networks", member.user["id"])
    # A foreign paper with the same title must not leak into this workspace.
    foreign_project = outsider.new_project("Foreign graph")["id"]
    add_paper(outsider, foreign_project, "Graph networks", outsider.user["id"])

    data = recommendations(owner).json()
    candidate = next(item for item in data["items"] if item["member_id"] == member.user["id"])
    evidence_projects = {
        evidence["project_id"]
        for paper in candidate["overlap"]["papers"]
        for side in (paper["mine"], paper["theirs"])
        for evidence in side
    }
    assert foreign_project not in evidence_projects


def test_t6_9_score_uses_full_topic_intersection_not_the_display_cap(owner: Account):
    project = owner.new_project()["id"]
    high = add_member(owner, "member")
    low = add_member(owner, "member")
    ten = [
        "alphatopic",
        "betatopic",
        "gammatopic",
        "deltatopic",
        "epsilontopic",
        "zetatopic",
        "etatopic",
        "thetatopic",
        "iotatopic",
        "kappatopic",
    ]
    # The shared title gives each candidate exactly one paper intersection.
    add_paper(owner, project, "sharedpaper", owner.user["id"])
    add_paper(owner, project, " ".join(ten) + " ownerx", owner.user["id"])
    add_paper(high, project, "sharedpaper", high.user["id"])
    add_paper(high, project, " ".join(ten) + " highx", high.user["id"])
    add_paper(low, project, "sharedpaper", low.user["id"])
    add_paper(low, project, " ".join(ten[:7]) + " lowx", low.user["id"])

    # The low-overlap member sorts first by name, so a score tie would put it first.
    with session_factory()() as db:
        db.execute(
            update(User).where(User.id == uuid.UUID(high.user["id"])).values(display_name="Zeta")
        )
        db.execute(
            update(User).where(User.id == uuid.UUID(low.user["id"])).values(display_name="Alpha")
        )
        db.commit()

    data = recommendations(owner).json()
    candidates = {item["member_id"]: item for item in data["items"]}
    high_item, low_item = candidates[high.user["id"]], candidates[low.user["id"]]
    # 10 shared topics + the shared paper title (also one topic): 3 * 11 + 3 * 1 + 1 project.
    assert high_item["score"] == 37
    assert len(high_item["overlap"]["topics"]) == 8  # display stays capped
    # 7 shared topics + the shared paper title: 3 * 8 + 3 * 1 + 1 project.
    assert low_item["score"] == 28
    order = [item["member_id"] for item in data["items"]]
    assert order.index(high.user["id"]) < order.index(low.user["id"])


def test_t6_8_term_scan_budget_is_deterministic_and_visible():
    from researchos import collaboration

    short, truncated = collaboration.scan_terms("graph neural networks")
    assert truncated is False and "graph" in short
    assert "the" not in collaboration.terms("the graph")

    # A fixed prefix, not a sample: the budget cuts the same text every time, and the
    # caller can see that the scan did not cover the whole input.
    huge = "知识图谱" * (collaboration.MAX_TEXT_CHARS // 2)
    first, cut = collaboration.scan_terms(huge)
    second, cut_again = collaboration.scan_terms(huge)
    assert cut is True and cut_again is True
    assert first == second == collaboration.terms(huge)
    # Repeating the phrase joins the runs, so the boundary bigram 谱知 exists too.
    assert set(first) == {"图谱", "知识", "识图", "谱知"}

    # The budget applies to the normalized text before CJK bigrams are generated.
    assert collaboration.scan_terms("知识图谱", max_chars=4) == (
        ("图谱", "知识", "识图"),
        False,
    )
    # The budget really did cut the four-character input, and that is reported.
    assert collaboration.scan_terms("知识图谱", max_chars=2) == (("知识",), True)
