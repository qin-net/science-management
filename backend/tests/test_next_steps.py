"""HOME-09 rule-derived next steps (specs/home-next-steps.md, S1-S12). Real PostgreSQL."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import text_pdf
from tests.test_overview import archive, day, move, task


def url(account: Account) -> str:
    return f"/api/v1/workspaces/{account.workspace_id}/next-steps"


def steps(account: Account) -> dict:
    response = account.client.get(url(account))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def by_title(data: dict, title: str) -> list[dict]:
    return [item for item in data["items"] if item["title"] == title]


def only(data: dict, title: str) -> dict:
    matches = by_title(data, title)
    assert len(matches) == 1, data["items"]
    return matches[0]


def milestone(owner: Account, project_id: str, title: str, due: str | None) -> dict:
    response = owner.client.post(
        f"/api/v1/projects/{project_id}/milestones",
        json={"title": title, "criteria": "Two signed runs match.", "due_date": due},
    )
    assert response.status_code == 201, response.text
    return response.json()


def accept(owner: Account, project_id: str, item: dict) -> dict:
    response = owner.client.post(
        f"/api/v1/projects/{project_id}/milestones/{item['id']}/transition",
        json={"expected_version": item["version"], "action": "accept", "verification": "Reviewed."},
    )
    assert response.status_code == 200, response.text
    return response.json()


def when(**delta) -> str:
    return (datetime.now(UTC) + timedelta(**delta)).isoformat()


def submission(owner: Account, project_id: str, venue: str, **delta) -> dict:
    response = owner.client.post(
        f"/api/v1/projects/{project_id}/submissions",
        json={
            "venue": venue,
            "deadline_at": when(**delta),
            "timezone": "Asia/Shanghai",
            "date_source": "https://example.org/cfp",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def manuscript(owner: Account, project_id: str, **fields) -> dict:
    base = f"/api/v1/projects/{project_id}/research-questions"
    question = owner.client.post(base, json={"question": "What can we write?"})
    assert question.status_code == 201, question.text
    path = f"{base}/{question.json()['id']}/manuscript"
    body = {"title": "Methods and results", "expected_version": 0, **fields}
    response = owner.client.put(path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def upload(owner: Account, project_id: str) -> dict:
    response = owner.upload(project_id, text_pdf())
    assert response.status_code == 202, response.text
    return response.json()


# --- S1, S12: privacy, the empty case and no model call ---------------------------------------


def test_s1_viewers_read_strangers_do_not_and_an_empty_workspace_is_explicit(
    owner: Account, model_api
):
    data = steps(owner)
    assert data["items"] == []
    assert data["today"] == day(0)
    assert datetime.fromisoformat(data["generated_at"]).utcoffset() == timedelta(0)
    assert model_api.calls == []

    viewer = add_member(owner, "viewer")
    assert steps(viewer)["items"] == []
    assert sign_up().client.get(url(owner)).status_code == 404
    assert model_api.calls == []


# --- S2: overdue and due-soon use the overview date rule -------------------------------------


def test_s2_overdue_and_due_soon_follow_the_overview_boundary(owner: Account):
    project = owner.new_project("Dates")["id"]
    overdue = task(owner, project, "late", due_date=day(-1))
    due_today = task(owner, project, "today", due_date=day(0))
    edge = task(owner, project, "edge", due_date=day(3))
    task(owner, project, "far", due_date=day(4))
    done = task(owner, project, "done", due_date=day(-5))
    move(owner, project, done, status="done")
    cancelled = task(owner, project, "cancelled", due_date=day(-2))
    move(owner, project, cancelled, status="cancelled")
    task(owner, project, "undated")

    data = steps(owner)
    late = only(data, "late")
    assert late["kind"] == "task" and late["priority"] == "high"
    assert late["signals"] == ["task.overdue"]
    assert late["due_date"] == day(-1)
    assert "已逾期 1 天" in late["rationale"]
    assert late["link"] == f"/projects/{project}"
    assert late["evidence"][0] == {
        "kind": "task",
        "id": overdue["id"],
        "name": "late",
        "status": "todo",
    }

    assert only(data, "today")["signals"] == ["task.due_soon"]
    assert only(data, "today")["priority"] == "medium"
    assert only(data, "edge")["signals"] == ["task.due_soon"]
    for absent in ("far", "done", "cancelled", "undated"):
        assert by_title(data, absent) == []


# --- S3: blocked counts only unfinished prerequisites ----------------------------------------


def test_s3_blocked_counts_only_unfinished_prerequisites(owner: Account):
    project = owner.new_project("Dependencies")["id"]
    todo = task(owner, project, "collect")
    task(owner, project, "analyse", dependency_ids=[todo["id"]])
    blocked = only(steps(owner), "analyse")
    assert blocked["priority"] == "high"
    assert blocked["signals"] == ["task.blocked"]
    assert blocked["due_date"] is None
    assert [ref["kind"] for ref in blocked["evidence"]] == ["task", "prerequisite"]
    assert blocked["evidence"][1]["id"] == todo["id"]
    assert blocked["evidence"][1]["status"] == "todo"
    assert "collect" in blocked["rationale"]

    finished = task(owner, project, "finished")
    move(owner, project, finished, status="done")
    task(owner, project, "after", dependency_ids=[finished["id"]])
    assert by_title(steps(owner), "after") == []

    # A cancelled prerequisite is still not done, matching the overview's waiting count.
    cancelled = task(owner, project, "cancelled prereq")
    move(owner, project, cancelled, status="cancelled")
    task(owner, project, "waits on cancelled", dependency_ids=[cancelled["id"]])
    assert only(steps(owner), "waits on cancelled")["signals"] == ["task.blocked"]


# --- S4: several signals on one object become one suggestion ---------------------------------


def test_s4_one_task_with_overdue_and_blocked_is_deduplicated(owner: Account):
    project = owner.new_project("Dedup")["id"]
    prerequisite = task(owner, project, "prepare")
    task(
        owner,
        project,
        "overdue and blocked",
        due_date=day(-2),
        dependency_ids=[prerequisite["id"]],
    )
    data = steps(owner)
    found = only(data, "overdue and blocked")
    assert found["signals"] == ["task.overdue", "task.blocked"]
    assert found["priority"] == "high"
    assert len(by_title(data, "overdue and blocked")) == 1


# --- S5: milestone due rules -----------------------------------------------------------------


def test_s5_milestone_due_dates_only_include_planned_near_revisions(owner: Account):
    project = owner.new_project("Milestones")["id"]
    milestone(owner, project, "late gate", day(-1))
    milestone(owner, project, "near gate", day(10))
    milestone(owner, project, "far gate", day(15))
    archived = milestone(owner, project, "accepted gate", day(-3))
    accept(owner, project, archived)

    data = steps(owner)
    late = only(data, "late gate")
    assert late["kind"] == "milestone" and late["priority"] == "high"
    assert late["signals"] == ["milestone.overdue"]
    assert late["due_date"] == day(-1)
    assert late["link"] == f"/projects/{project}#milestones"
    near = only(data, "near gate")
    assert near["signals"] == ["milestone.upcoming"] and near["priority"] == "medium"
    assert by_title(data, "far gate") == []
    assert by_title(data, "accepted gate") == []

    old = owner.new_project("Archived milestones")["id"]
    milestone(owner, old, "archived project gate", day(-1))
    archive(owner, old)
    assert by_title(steps(owner), "archived project gate") == []


# --- S6: submission deadlines ----------------------------------------------------------------


def test_s6_the_nearest_future_submission_per_active_project_is_ranked(owner: Account):
    soon = owner.new_project("Soon")["id"]
    medium = owner.new_project("Medium")["id"]
    later = owner.new_project("Later")["id"]
    old = owner.new_project("Old")["id"]
    outsider = sign_up()
    foreign = outsider.new_project()["id"]

    nearest = submission(owner, soon, "NeurIPS", days=5)
    submission(owner, soon, "ICML", days=40)
    submission(owner, medium, "ACL", days=20)
    submission(owner, later, "CVPR", days=40)
    submission(owner, later, "Past", days=-1)
    submission(owner, old, "Archived venue", days=2)
    archive(owner, old)
    submission(outsider, foreign, "Foreign venue", days=1)

    data = steps(owner)
    first = next(item for item in data["items"] if item["kind"] == "submission")
    assert first["title"] == "NeurIPS" and first["priority"] == "high"
    assert first["signals"] == ["submission.nearest"]
    assert datetime.fromisoformat(first["deadline_at"]) == datetime.fromisoformat(
        nearest["deadline_at"]
    )
    assert datetime.fromisoformat(first["deadline_at"]).utcoffset() == timedelta(0)
    assert first["link"] == f"/projects/{soon}"
    assert only(data, "ACL")["priority"] == "medium"
    assert only(data, "CVPR")["priority"] == "low"
    assert by_title(data, "ICML") == []
    assert by_title(data, "Past") == []
    assert by_title(data, "Archived venue") == []
    assert by_title(data, "Foreign venue") == []


# --- S7: writing progress rules --------------------------------------------------------------


def test_s7_unconfirmed_chapters_and_missing_progress_are_reported(owner: Account):
    writing = owner.new_project("Writing")["id"]
    manuscript(
        owner,
        writing,
        draft="Draft",
        chapters=[
            {"title": "Methods", "status": "confirmed"},
            {"title": "Results", "status": "planned"},
        ],
    )
    outline = owner.new_project("Outline only")["id"]
    manuscript(owner, outline, outline="Only an outline")
    unknown = owner.new_project("Unknown version")["id"]
    saved = manuscript(owner, unknown, draft="Draft")
    with get_engine().begin() as conn:
        conn.execute(
            text("UPDATE manuscripts SET latest_version = 9 WHERE id = :id"),
            {"id": saved["manuscript_id"]},
        )
    old = owner.new_project("Archived writing")["id"]
    manuscript(
        owner,
        old,
        draft="Draft",
        chapters=[{"title": "Methods", "status": "planned"}],
    )
    archive(owner, old)

    data = steps(owner)
    unconfirmed = only(data, "Writing：写作进度待推进")
    assert unconfirmed["kind"] == "writing"
    assert unconfirmed["priority"] == "medium"
    assert unconfirmed["signals"] == ["writing.unconfirmed_chapters"]
    assert "1 / 2" in unconfirmed["rationale"]
    assert unconfirmed["link"] == f"/projects/{writing}#project-questions"

    outline_item = only(data, "Outline only：写作进度待推进")
    assert outline_item["signals"] == ["writing.outline_only"]

    unknown_item = only(data, "Unknown version：写作进度待推进")
    assert unknown_item["signals"] == ["writing.unknown_version"]
    assert unknown_item["priority"] == "low"

    assert by_title(data, "Archived writing：写作进度待推进") == []


# --- S8: reading gaps are personal and disappear when resolved -------------------------------


def test_s8_reading_gaps_are_personal_and_clear_when_resolved(owner: Account):
    project = owner.new_project("Reading")["id"]
    paper = upload(owner, project)
    data = steps(owner)
    gap = only(data, "Reading：文献待读或待解析")
    assert gap["kind"] == "reading" and gap["priority"] == "medium"
    assert gap["signals"] == ["reading.unread", "reading.unparsed"]
    assert gap["link"] == f"/projects/{project}#project-papers"
    assert gap["evidence"][0]["kind"] == "project"

    assert Worker().run_once()
    unread = only(steps(owner), "Reading：文献待读或待解析")
    assert unread["signals"] == ["reading.unread"] and unread["priority"] == "low"

    mark = (
        f"/api/v1/projects/{project}/papers/{paper['id']}"
        f"/versions/{paper['current_version']['id']}/reading"
    )
    assert owner.client.put(mark, json={"read": True}).status_code == 200
    assert by_title(steps(owner), "Reading：文献待读或待解析") == []

    # Reading marks are private: a viewer still sees their own unread current PDF.
    viewer = add_member(owner, "viewer")
    assert only(steps(viewer), "Reading：文献待读或待解析")["signals"] == ["reading.unread"]

    old = owner.new_project("Archived reading")["id"]
    upload(owner, old)
    archive(owner, old)
    assert by_title(steps(owner), "Archived reading：文献待读或待解析") == []


# --- S9: caps and deterministic order --------------------------------------------------------


def test_s9_kind_caps_and_order_are_deterministic(owner: Account):
    project = owner.new_project("Caps")["id"]
    for offset in range(1, 8):
        task(owner, project, f"late {offset}", due_date=day(-offset))

    first = steps(owner)
    tasks = [item for item in first["items"] if item["kind"] == "task"]
    assert len(tasks) == 5
    assert [item["due_date"] for item in tasks] == [day(-offset) for offset in range(7, 2, -1)]
    assert all(item["priority"] == "high" for item in tasks)
    assert first["items"] == steps(owner)["items"]


# --- S10: cross-workspace isolation ----------------------------------------------------------


def test_s10_other_workspaces_never_appear(owner: Account, outsider: Account):
    mine = owner.new_project("Mine")["id"]
    theirs = outsider.new_project("Theirs")["id"]
    task(owner, mine, "owner overdue", due_date=day(-1))
    task(outsider, theirs, "foreign overdue", due_date=day(-1))

    assert [item["title"] for item in steps(owner)["items"]] == ["owner overdue"]
    assert [item["title"] for item in steps(outsider)["items"]] == ["foreign overdue"]
    assert outsider.client.get(url(owner)).status_code == 404


# --- S11: archived projects are not actionable -----------------------------------------------


def test_s11_archived_projects_are_excluded_from_every_rule(owner: Account):
    live = owner.new_project("Live")["id"]
    old = owner.new_project("Old")["id"]
    task(owner, old, "old overdue", due_date=day(-1))
    prerequisite = task(owner, old, "old prerequisite")
    task(owner, old, "old blocked", dependency_ids=[prerequisite["id"]])
    milestone(owner, old, "old milestone", day(-1))
    submission(owner, old, "Old venue", days=1)
    archive(owner, old)

    assert steps(owner)["items"] == []
    task(owner, live, "live overdue", due_date=day(-1))
    titles = [item["title"] for item in steps(owner)["items"]]
    assert titles == ["live overdue"]
