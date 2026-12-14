"""HOME-12: a transparent research capability profile (specs/research-capability-profile.md).

Real PostgreSQL and real API calls, no mocks. Every assertion is about stored data, never a
fabricated score.
"""

import json
from datetime import UTC, datetime, timedelta

from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import text_pdf

KEYS = ["reading", "notes", "writing", "tasks", "experiments", "collaboration"]


def profile(account: Account) -> dict:
    response = account.client.get(
        f"/api/v1/workspaces/{account.workspace_id}/capability-profile"
    )
    assert response.status_code == 200, response.text
    return response.json()


def dims(data: dict) -> dict[str, dict]:
    return {item["key"]: item for item in data["dimensions"]}


def upload(account: Account, project_id: str, count: int) -> list[dict]:
    papers = []
    for index in range(count):
        response = account.upload(project_id, text_pdf(f"paper {index}"))
        assert response.status_code == 202, response.text
        papers.append(response.json())
    return papers


def mark_read(account: Account, project_id: str, paper: dict) -> None:
    version = paper["current_version"]["id"]
    response = account.client.put(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}/versions/{version}/reading",
        json={"read": True},
    )
    assert response.status_code == 200, response.text


def add_note(account: Account, project_id: str, **fields) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/notes", json={"body": "note", **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_task(account: Account, project_id: str, assignee_id: str, **fields) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "task", "assignee_id": assignee_id, **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


def move(account: Account, project_id: str, item: dict, **fields) -> dict:
    response = account.client.patch(
        f"/api/v1/projects/{project_id}/tasks/{item['id']}",
        json={"expected_version": item["version"], **fields},
    )
    assert response.status_code == 200, response.text
    return response.json()


def add_meeting(account: Account, project_id: str) -> dict:
    starts_at = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    response = account.client.post(
        f"/api/v1/projects/{project_id}/meetings",
        json={"title": "Weekly", "starts_at": starts_at},
    )
    assert response.status_code == 201, response.text
    return response.json()


def save_report(account: Account, project_id: str) -> dict:
    response = account.client.put(
        f"/api/v1/projects/{project_id}/weekly-report"
        "?start=2026-11-29&end=2026-11-29&timezone=UTC",
        json={"expected_version": 0, "results": "Checked"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def add_run(account: Account, project_id: str, outcome: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs",
        json={
            "title": f"{outcome} run",
            "commit": "a" * 40,
            "seed": 0,
            "result": "observed",
            "dataset_version": "d1",
            "environment": "CPU",
            "outcome": outcome,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def manuscript(account: Account, project_id: str, confirmed: int, planned: int) -> dict:
    base = f"/api/v1/projects/{project_id}/research-questions"
    question = account.client.post(
        base, json={"question": "How do the results compare?"}
    )
    assert question.status_code == 201, question.text
    chapters = [{"title": f"C{i}", "status": "confirmed"} for i in range(confirmed)]
    chapters += [{"title": f"P{i}", "status": "planned"} for i in range(planned)]
    response = account.client.put(
        f"{base}/{question.json()['id']}/manuscript",
        json={
            "title": "Draft",
            "draft": "Body",
            "expected_version": 0,
            "chapters": chapters,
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


def day(offset: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=offset)).isoformat()


# --- S1: permissions and caching ---------------------------------------------------------------


def test_s1_members_read_strangers_do_not_and_response_is_private(owner: Account):
    project = owner.new_project()["id"]
    upload(owner, project, 1)
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()

    response = viewer.client.get(
        f"/api/v1/workspaces/{owner.workspace_id}/capability-profile"
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    seen_viewer = response.json()
    seen_member = profile(member)
    assert [item["key"] for item in seen_viewer["dimensions"]] == KEYS
    assert seen_viewer["summary"] == seen_member["summary"]
    assert outsider.client.get(
        f"/api/v1/workspaces/{owner.workspace_id}/capability-profile"
    ).status_code == 404


# --- S2: the empty workspace -------------------------------------------------------------------


def test_s2_an_empty_workspace_is_insufficient_not_zero_filled(owner: Account):
    data = profile(owner)
    assert [item["key"] for item in data["dimensions"]] == KEYS
    expected = {
        "reading": "no_current_pdfs",
        "notes": "no_current_pdfs",
        "writing": "no_tracked_chapters",
        "tasks": "no_assigned_tasks",
        "experiments": "no_experiments",
        "collaboration": "no_active_projects",
    }
    for key, reason in expected.items():
        item = dims(data)[key]
        assert item["status"] == "insufficient"
        assert item["reason"] == reason
        assert item["percent"] is None
        assert item["numerator"] == item["denominator"] == 0
        assert item["sample_size"] == 0
        assert item["window"]["until"]
    assert data["summary"]["total"] == 6
    assert data["summary"]["measured"] == 0
    assert data["summary"]["insufficient"] == 6
    assert "不是能力评分" in data["summary"]["headline"]
    body = json.dumps(data)
    assert "NaN" not in body and "Infinity" not in body and "undefined" not in body


# --- S3: reading -------------------------------------------------------------------------------


def test_s3_reading_uses_current_versions_and_my_marks(owner: Account):
    project = owner.new_project()["id"]
    papers = upload(owner, project, 5)
    mark_read(owner, project, papers[0])
    mark_read(owner, project, papers[1])
    viewer = add_member(owner, "viewer")

    mine = dims(profile(owner))["reading"]
    assert (mine["status"], mine["percent"]) == ("ok", 40)
    assert (mine["numerator"], mine["denominator"], mine["sample_size"]) == (2, 5, 5)
    assert mine["minimum_sample"] == 5
    assert mine["window"]["basis"] == "current_versions"
    assert {e["key"]: e["count"] for e in mine["evidence"]} == {
        "read_versions": 2,
        "current_versions": 5,
    }
    # Reading marks are private: the viewer sees the same denominator but not the owner's marks.
    theirs = dims(profile(viewer))["reading"]
    assert (theirs["numerator"], theirs["denominator"], theirs["percent"]) == (0, 5, 0)


def test_s3_a_small_reading_sample_is_insufficient_not_100_percent(owner: Account):
    project = owner.new_project()["id"]
    papers = upload(owner, project, 2)
    for paper in papers:
        mark_read(owner, project, paper)
    item = dims(profile(owner))["reading"]
    assert (item["numerator"], item["denominator"]) == (2, 2)
    assert item["status"] == "insufficient"
    assert item["reason"] == "small_sample"
    assert item["percent"] is None  # 2/2 must not be shown as 100%


# --- S4: notes and annotations -----------------------------------------------------------------


def test_s4_notes_are_deduplicated_by_paper_and_count_project_notes_only_as_evidence(
    owner: Account,
):
    project = owner.new_project()["id"]
    papers = upload(owner, project, 1)
    first = papers[0]
    assert Worker().run_once() is True  # gives the first PDF blocks to annotate
    papers += upload(owner, project, 4)  # four more current PDFs, not parsed
    path = f"/api/v1/projects/{project}/papers/{first['id']}"
    version = first["current_version"]["id"]
    block = owner.client.get(f"{path}/versions/{version}/blocks").json()["items"][0]

    add_note(owner, project, paper_id=first["id"])
    add_note(owner, project, paper_id=first["id"])
    add_note(owner, project, paper_id=papers[1]["id"])
    annotation = add_note(
        owner,
        project,
        paper_id=first["id"],
        anchor={"version_id": version, "block_id": block["id"]},
    )
    assert annotation["kind"] == "annotation"
    add_note(owner, project)  # project note: activity only

    item = dims(profile(owner))["notes"]
    assert (item["numerator"], item["denominator"], item["percent"]) == (2, 5, 40)
    assert item["numerator"] <= item["denominator"]
    assert {e["key"]: e["count"] for e in item["evidence"]} == {
        "notes_authored": 5,
        "annotations_authored": 1,
    }


# --- S5: writing -------------------------------------------------------------------------------


def test_s5_writing_uses_confirmed_current_chapters(owner: Account):
    project = owner.new_project()["id"]
    manuscript(owner, project, confirmed=2, planned=1)

    item = dims(profile(owner))["writing"]
    assert (item["status"], item["percent"]) == ("ok", 66)
    assert (item["numerator"], item["denominator"]) == (2, 3)
    assert item["window"]["basis"] == "current_manuscripts"

    other = sign_up()
    second = other.new_project()["id"]
    manuscript(other, second, confirmed=2, planned=0)
    small = dims(profile(other))["writing"]
    assert (small["numerator"], small["denominator"]) == (2, 2)
    assert small["reason"] == "small_sample" and small["percent"] is None


# --- S6: tasks ---------------------------------------------------------------------------------


def test_s6_tasks_are_mine_with_overdue_evidence_and_clear_empty_reasons(owner: Account):
    project = owner.new_project()["id"]
    me = owner.user["id"]
    done = add_task(owner, project, me)
    move(owner, project, done, status="done")
    done_again = add_task(owner, project, me)
    move(owner, project, done_again, status="done")
    add_task(owner, project, me, due_date=day(5))
    add_task(owner, project, me, due_date=day(-1))
    cancelled = add_task(owner, project, me)
    move(owner, project, cancelled, status="cancelled")
    # Someone else's tasks never enter the caller's profile.
    viewer = add_member(owner, "viewer")
    add_task(owner, project, viewer.user["id"], due_date=day(-1))

    item = dims(profile(owner))["tasks"]
    assert (item["status"], item["percent"]) == ("ok", 50)
    assert (item["numerator"], item["denominator"]) == (2, 4)
    assert {e["key"]: e["count"] for e in item["evidence"]} == {
        "done_tasks": 2,
        "open_tasks": 2,
        "overdue_tasks": 1,
    }

    empty = dims(profile(viewer))["tasks"]
    # The viewer was given one open task above, so this is a small sample, not an empty one.
    assert (empty["numerator"], empty["denominator"]) == (0, 1)
    assert empty["reason"] == "small_sample" and empty["percent"] is None

    stranger = sign_up()
    no_tasks = dims(profile(stranger))["tasks"]
    assert no_tasks["reason"] == "no_assigned_tasks" and no_tasks["percent"] is None

    other = sign_up()
    theirs = other.new_project()["id"]
    only_cancelled = add_task(other, theirs, other.user["id"])
    move(other, theirs, only_cancelled, status="cancelled")
    cancelled_item = dims(profile(other))["tasks"]
    assert cancelled_item["reason"] == "all_tasks_cancelled"


def test_s6_a_small_task_sample_has_no_percentage(owner: Account):
    project = owner.new_project()["id"]
    me = owner.user["id"]
    for _ in range(2):
        item = add_task(owner, project, me)
        move(owner, project, item, status="done")
    task = dims(profile(owner))["tasks"]
    assert (task["numerator"], task["denominator"]) == (2, 2)
    assert task["reason"] == "small_sample" and task["percent"] is None


# --- S7: experiments ---------------------------------------------------------------------------


def test_s7_experiments_need_recorded_runs(owner: Account):
    project = owner.new_project()["id"]
    add_run(owner, project, "completed")
    add_run(owner, project, "completed")
    add_run(owner, project, "failed")
    viewer = add_member(owner, "viewer")

    item = dims(profile(owner))["experiments"]
    assert (item["status"], item["percent"]) == ("ok", 66)
    assert (item["numerator"], item["denominator"]) == (2, 3)
    assert {e["key"]: e["count"] for e in item["evidence"]} == {
        "completed_runs": 2,
        "failed_runs": 1,
    }
    no_runs = dims(profile(viewer))["experiments"]
    assert no_runs["reason"] == "no_experiments" and no_runs["percent"] is None

    other = sign_up()
    theirs = other.new_project()["id"]
    add_run(other, theirs, "completed")
    small = dims(profile(other))["experiments"]
    assert (small["numerator"], small["denominator"]) == (1, 1)
    assert small["reason"] == "small_sample" and small["percent"] is None


# --- S8: meetings and weekly reports -----------------------------------------------------------


def test_s8_collaboration_counts_projects_with_recorded_meetings_or_reports(owner: Account):
    first = owner.new_project("First")
    second = owner.new_project("Second")
    owner.new_project("Third")
    add_meeting(owner, first["id"])
    save_report(owner, second["id"])

    item = dims(profile(owner))["collaboration"]
    assert (item["status"], item["percent"]) == ("ok", 66)
    assert (item["numerator"], item["denominator"]) == (2, 3)
    assert {e["key"]: e["count"] for e in item["evidence"]} == {
        "meetings_created": 1,
        "weekly_reports_saved": 1,
        "active_projects": 3,
    }

    other = sign_up()
    only = other.new_project()["id"]
    add_meeting(other, only)
    small = dims(profile(other))["collaboration"]
    assert (small["numerator"], small["denominator"]) == (1, 1)
    assert small["reason"] == "small_sample" and small["percent"] is None


# --- S9: archived projects ---------------------------------------------------------------------


def test_s9_archived_projects_do_not_change_any_dimension(owner: Account):
    retired = owner.new_project("Retired")
    papers = upload(owner, retired["id"], 3)
    mark_read(owner, retired["id"], papers[0])
    add_note(owner, retired["id"], paper_id=papers[0]["id"])
    add_task(owner, retired["id"], owner.user["id"], due_date=day(-1))
    manuscript(owner, retired["id"], confirmed=2, planned=2)
    add_run(owner, retired["id"], "completed")
    add_run(owner, retired["id"], "failed")
    add_meeting(owner, retired["id"])
    save_report(owner, retired["id"])
    owner.new_project("Active but empty")
    archive(owner, retired)

    data = profile(owner)
    keys = dims(data)
    assert (keys["reading"]["numerator"], keys["reading"]["denominator"]) == (0, 0)
    assert (keys["notes"]["numerator"], keys["notes"]["denominator"]) == (0, 0)
    assert (keys["writing"]["numerator"], keys["writing"]["denominator"]) == (0, 0)
    assert (keys["tasks"]["numerator"], keys["tasks"]["denominator"]) == (0, 0)
    assert (keys["experiments"]["numerator"], keys["experiments"]["denominator"]) == (0, 0)
    assert (keys["collaboration"]["numerator"], keys["collaboration"]["denominator"]) == (0, 1)
    assert keys["reading"]["reason"] == "no_current_pdfs"
    assert keys["writing"]["reason"] == "no_tracked_chapters"
    assert keys["experiments"]["reason"] == "no_experiments"


# --- S10: percentages and the derived summary --------------------------------------------------


def test_s10_percentages_and_summary_are_derived_from_dimensions(owner: Account):
    project = owner.new_project()["id"]
    papers = upload(owner, project, 5)
    for paper in papers[:2]:
        mark_read(owner, project, paper)
    add_note(owner, project, paper_id=papers[0]["id"])
    manuscript(owner, project, confirmed=2, planned=1)
    me = owner.user["id"]
    for _ in range(2):
        item = add_task(owner, project, me)
        move(owner, project, item, status="done")
    add_task(owner, project, me)
    add_run(owner, project, "completed")
    add_run(owner, project, "failed")
    add_meeting(owner, project)

    data = profile(owner)
    for item in data["dimensions"]:
        assert item["sample_size"] == item["denominator"]
        if item["status"] == "ok":
            assert item["percent"] == item["numerator"] * 100 // item["denominator"]
        else:
            assert item["percent"] is None
    assert data["summary"]["measured"] + data["summary"]["insufficient"] == 6
    assert data["summary"]["total"] == 6
    assert data["summary"]["headline"].startswith("6 个维度中")
    assert "不是能力评分" in data["summary"]["headline"]
    assert "阅读覆盖" not in data["summary"]["headline"]
    assert data["summary"]["rule"] == (
        "概要先按维度自身状态分类，再只汇总有足够数据的维度；"
        "不使用模型，不计算综合分。"
    )
    assert "NaN" not in json.dumps(data) and "Infinity" not in json.dumps(data)
