"""Read-only progress adjustment suggestions (PROJ-07, specs/project-goal-planning.md B1-B8).

Real PostgreSQL, no mocks and no model. Every change is applied by an explicit PATCH in the
test, exactly as the UI does, so the suite proves the proposals use the existing APIs.
"""

from datetime import UTC, datetime, timedelta

from tests.conftest import Account, add_member, sign_up
from tests.test_overview import archive, overview


def today():
    return datetime.now(UTC).date()


def day(offset: int) -> str:
    return (today() + timedelta(days=offset)).isoformat()


def endpoint(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/adjustment-suggestions"


def adjustments(account: Account, project_id: str) -> dict:
    response = account.client.get(endpoint(project_id))
    assert response.status_code == 200, response.text
    return response.json()


def task(account: Account, project_id: str, title: str = "task", **fields) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/tasks", json={"title": title, **fields}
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


def milestone(account: Account, project_id: str, title: str, due: str | None) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/milestones",
        json={"title": title, "criteria": "A verifiable criterion.", "due_date": due},
    )
    assert response.status_code == 201, response.text
    return response.json()


def transition(account: Account, project_id: str, item: dict, action: str, **fields) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/milestones/{item['id']}/transition",
        json={"expected_version": item["version"], "action": action, **fields},
    )
    assert response.status_code == 200, response.text
    return response.json()


def submission(account: Account, project_id: str, venue: str, days: int) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/submissions",
        json={
            "venue": venue,
            "deadline_at": (datetime.now(UTC) + timedelta(days=days)).isoformat(),
            "timezone": "UTC",
            "date_source": "e2e",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def change_fields(change: dict) -> dict:
    return {
        key: value
        for key, value in change.items()
        if key not in ("object_type", "object_id", "expected_version") and value is not None
    }


def apply(account: Account, project_id: str, change: dict):
    fields = change_fields(change)
    if change["object_type"] == "milestone":
        return account.client.patch(
            f"/api/v1/projects/{project_id}/milestones/{change['object_id']}",
            json={"expected_version": change["expected_version"], **fields},
        )
    return account.client.patch(
        f"/api/v1/projects/{project_id}/tasks/{change['object_id']}",
        json={"expected_version": change["expected_version"], **fields},
    )


def by_kind(data: dict, kind: str) -> list[dict]:
    return [item for item in data["suggestions"] if item["kind"] == kind]


# --- B1: an empty project has explicit progress and an explicit empty state -------------------


def test_b1_empty_project_has_explicit_progress_and_no_suggestions(owner: Account):
    project = owner.new_project()["id"]
    data = adjustments(owner, project)

    assert data["project_id"] == project and data["project_status"] == "active"
    assert data["read_only"] is False
    assert data["today"] == today().isoformat()
    assert datetime.fromisoformat(data["generated_at"]).tzinfo is not None
    assert data["progress"] == {
        "completed_tasks": 0,
        "eligible_tasks": 0,
        "percent": None,
        "waiting_tasks": 0,
        "overdue_tasks": 0,
        "milestones": {"accepted": 0, "planned": 0, "overdue": 0},
        "empty_reason": "no_tasks",
    }
    assert data["suggestions"] == [] and data["suggestions_empty_reason"] == "no_suggestions"
    assert "NaN" not in str(data)


# --- B2: an overdue milestone is rescheduled; today is the boundary --------------------------


def test_b2_overdue_milestone_boundary_and_apply(owner: Account):
    project = owner.new_project()["id"]
    late = milestone(owner, project, "late milestone", day(-1))
    milestone(owner, project, "due today", day(0))
    data = adjustments(owner, project)

    hits = by_kind(data, "overdue_milestone")
    assert len(hits) == 1
    hit = hits[0]
    assert hit["severity"] == "warning"
    assert hit["change"]["object_type"] == "milestone"
    assert hit["change"]["object_id"] == late["id"]
    assert hit["change"]["due_date"] == day(7)
    assert hit["evidence"][0]["id"] == late["id"]
    assert hit["evidence"][0]["due_date"] == day(-1)

    applied = apply(owner, project, hit["change"])
    assert applied.status_code == 200, applied.text
    assert applied.json()["due_date"] == day(7)
    assert by_kind(adjustments(owner, project), "overdue_milestone") == []


# --- B3: an overdue task is rescheduled; today is the boundary ------------------------------


def test_b3_overdue_task_boundary_and_apply(owner: Account):
    project = owner.new_project()["id"]
    late = task(owner, project, "late task", due_date=day(-1))
    task(owner, project, "due today", due_date=day(0))

    hits = by_kind(adjustments(owner, project), "overdue_task")
    assert len(hits) == 1 and hits[0]["change"]["object_id"] == late["id"]
    assert hits[0]["change"]["due_date"] == day(3)

    applied = apply(owner, project, hits[0]["change"])
    assert applied.status_code == 200, applied.text
    assert applied.json()["due_date"] == day(3)


# --- B4: a blocked prerequisite is on the critical path -------------------------------------


def test_b4_blocked_prerequisite_on_critical_path(owner: Account):
    project = owner.new_project()["id"]
    blocked = task(owner, project, "blocked baseline", status="blocked", blocked_reason="no data")
    dependent = task(owner, project, "depends on baseline", dependency_ids=[blocked["id"]])
    task(owner, project, "isolated blocked", status="blocked", blocked_reason="waiting")
    done = task(owner, project, "done baseline")
    done = move(owner, project, done, status="done")
    task(owner, project, "after done", dependency_ids=[done["id"]])

    hits = by_kind(adjustments(owner, project), "critical_path_task")
    assert len(hits) == 1
    hit = hits[0]
    assert hit["severity"] == "critical"
    assert hit["change"]["object_id"] == blocked["id"]
    assert hit["change"]["status"] == "doing"
    evidence_ids = {item["id"] for item in hit["evidence"]}
    assert blocked["id"] in evidence_ids and dependent["id"] in evidence_ids

    applied = apply(owner, project, hit["change"])
    assert applied.status_code == 200, applied.text
    updated = applied.json()
    assert updated["status"] == "doing" and updated["blocked_reason"] is None


# --- B5: workload rebalancing only starts at five open tasks and uses real members -----------


def test_b5_workload_rebalance_threshold_and_real_member(owner: Account):
    member = add_member(owner, "member")
    project = owner.new_project()["id"]
    made = [
        task(owner, project, f"heavy {index}", assignee_id=owner.user["id"])
        for index in range(5)
    ]
    # Four open tasks do not cross the threshold.
    below = owner.new_project("below")["id"]
    for index in range(4):
        task(owner, below, f"light {index}", assignee_id=owner.user["id"])
    assert by_kind(adjustments(owner, below), "workload_imbalance") == []

    data = adjustments(owner, project)
    hits = by_kind(data, "workload_imbalance")
    assert len(hits) == 1
    hit = hits[0]
    assert hit["severity"] == "info"
    assert hit["change"]["assignee_id"] == member.user["id"]
    assert hit["change"]["object_id"] in {item["id"] for item in made}
    users = [item for item in hit["evidence"] if item["object_type"] == "user"]
    assert {item["id"] for item in users} == {owner.user["id"], member.user["id"]}
    assert {item["count"] for item in users} == {5, 0}

    applied = apply(owner, project, hit["change"])
    assert applied.status_code == 200, applied.text
    assert applied.json()["assignee_id"] == member.user["id"]


# --- B6: tasks planned after the submission target are flagged as slipping -------------------


def test_b6_slipping_target_uses_the_submission_deadline(owner: Account):
    project = owner.new_project()["id"]
    submission(owner, project, "目标会议", 10)
    late = task(owner, project, "late writing", due_date=day(20))
    data = adjustments(owner, project)

    hits = by_kind(data, "slipping_target")
    assert len(hits) == 1
    hit = hits[0]
    assert hit["change"]["object_id"] == late["id"]
    assert hit["change"]["due_date"] == day(10)
    assert any(item["object_type"] == "submission" for item in hit["evidence"])

    applied = apply(owner, project, hit["change"])
    assert applied.status_code == 200, applied.text
    assert applied.json()["due_date"] == day(10)

    on_time = owner.new_project("on time")["id"]
    submission(owner, on_time, "目标会议", 10)
    task(owner, on_time, "early writing", due_date=day(5))
    assert by_kind(adjustments(owner, on_time), "slipping_target") == []


# --- B7: archived projects stay readable but cannot be changed; outsiders get 404 -----------


def test_b7_archived_is_read_only_and_outsiders_get_404(owner: Account):
    project = owner.new_project()["id"]
    late = milestone(owner, project, "late milestone", day(-1))
    task(owner, project, "late task", due_date=day(-1))
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    archive(owner, project)

    seen = {name: adjustments(who, project) for name, who in
            (("owner", owner), ("member", member), ("viewer", viewer))}
    assert all(item["read_only"] is True for item in seen.values())
    assert all(item["project_status"] == "archived" for item in seen.values())
    assert seen["owner"]["suggestions"] == seen["viewer"]["suggestions"]
    hit = by_kind(seen["owner"], "overdue_milestone")[0]
    assert hit["change"]["object_id"] == late["id"]

    refused = apply(owner, project, hit["change"])
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "project_archived"

    outsider = sign_up()
    assert outsider.client.get(endpoint(project)).status_code == 404


# --- B8: progress reuses the overview definitions -------------------------------------------


def test_b8_progress_matches_the_overview_semantics(owner: Account):
    project = owner.new_project()["id"]
    prerequisite = task(owner, project, "prerequisite")
    task(owner, project, "waiting", dependency_ids=[prerequisite["id"]])
    task(owner, project, "late", due_date=day(-1))
    task(owner, project, "blocked", status="blocked", blocked_reason="waiting")
    done = task(owner, project, "done")
    move(owner, project, done, status="done")
    cancelled = task(owner, project, "cancelled")
    move(owner, project, cancelled, status="cancelled")
    milestone(owner, project, "planned late", day(-1))
    accepted = milestone(owner, project, "accepted", None)
    transition(owner, project, accepted, "accept", verification="Reviewed the result.")
    archived = milestone(owner, project, "archived", None)
    transition(owner, project, archived, "archive")

    data = adjustments(owner, project)
    card = next(
        item for item in overview(owner)["projects"] if item["id"] == project
    )
    progress = data["progress"]
    assert progress["completed_tasks"] == card["progress"]["completed_tasks"]
    assert progress["eligible_tasks"] == card["progress"]["eligible_tasks"]
    assert progress["percent"] == card["progress"]["percent"] == 20
    assert progress["waiting_tasks"] == card["progress"]["waiting_tasks"] == 1
    assert progress["overdue_tasks"] == card["progress"]["overdue_tasks"] == 1
    assert progress["milestones"] == card["progress"]["milestones"]
    assert progress["empty_reason"] is None

    all_cancelled = owner.new_project("cancelled")["id"]
    first = task(owner, all_cancelled, "one")
    move(owner, all_cancelled, first, status="cancelled")
    second = task(owner, all_cancelled, "two")
    move(owner, all_cancelled, second, status="cancelled")
    empty = adjustments(owner, all_cancelled)
    assert empty["progress"]["percent"] is None
    assert empty["progress"]["empty_reason"] == "all_cancelled"


# --- B9: suggestions are ordered by severity then rule and stay bounded ----------------------


def test_b9_suggestions_are_ordered_bounded_and_do_not_leak(owner: Account):
    project = owner.new_project()["id"]
    outsider = sign_up()
    secret = outsider.new_project("SECRET")["id"]
    outsider.client.post(f"/api/v1/projects/{secret}/tasks", json={"title": "SECRET-TASK"})

    blocked = task(owner, project, "blocked", status="blocked", blocked_reason="waiting")
    task(owner, project, "dependent", dependency_ids=[blocked["id"]])
    for index in range(12):
        task(owner, project, f"late {index}", due_date=day(-2))
    milestone(owner, project, "late milestone", day(-1))

    data = adjustments(owner, project)
    severities = [item["severity"] for item in data["suggestions"]]
    assert severities == sorted(
        severities, key=lambda item: {"critical": 0, "warning": 1, "info": 2}[item]
    )
    assert data["suggestions"][0]["kind"] == "critical_path_task"
    assert len(data["suggestions"]) <= data["suggestion_limit"] == 20
    # Twelve overdue tasks are capped per category, not by the evidence limit.
    assert len(by_kind(data, "overdue_task")) == 10
    assert "SECRET-TASK" not in str(data)
    assert all("NaN" not in str(item) for item in data["suggestions"])

    # Each suggestion carries a bounded evidence list.
    assert all(len(item["evidence"]) <= data["evidence_limit"] + 1 for item in data["suggestions"])
