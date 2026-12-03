"""Project analytics and risk rules (specs/project-analytics.md section 4, A1-A9).

Real PostgreSQL, no mocks. The suite never starts a worker or a model.
"""

from datetime import UTC, datetime, timedelta

from tests.conftest import Account, add_member, sign_up


def endpoint(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/analytics"


def analytics(account: Account, project_id: str) -> dict:
    response = account.client.get(endpoint(project_id))
    assert response.status_code == 200, response.text
    return response.json()


def day(offset: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=offset)).isoformat()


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


def make_planned(account: Account, project_id: str, title: str, due: str | None) -> dict:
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


def make_submission(account: Account, project_id: str, venue: str, **delta) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/submissions",
        json={
            "venue": venue,
            "deadline_at": (datetime.now(UTC) + timedelta(**delta)).isoformat(),
            "timezone": "Asia/Shanghai",
            "date_source": "https://example.org/cfp",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_run(account: Account, project_id: str, title: str, outcome: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs",
        json={
            "title": title,
            "commit": "a" * 40,
            "dataset_version": "v1",
            "environment": "Python 3.12",
            "seed": 0,
            "parameters": "batch=4",
            "result": "Recorded from the external run.",
            "outcome": outcome,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    response = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert response.status_code == 200, response.text


def rule(data: dict, rule_id: str) -> dict | None:
    return next((item for item in data["risks"] if item["id"] == rule_id), None)


# --- A1: an empty project says so, without NaN or invented numbers -----------------------------


def test_a1_empty_project_has_explicit_zeros(owner: Account):
    project = owner.new_project()["id"]
    data = analytics(owner, project)

    assert data["project_id"] == project and data["project_status"] == "active"
    assert data["read_only"] is False
    generated = datetime.fromisoformat(data["generated_at"])
    assert generated.tzinfo is not None
    assert data["today"] == datetime.now(UTC).date().isoformat()

    assert data["tasks"] == {
        "todo": 0,
        "doing": 0,
        "blocked": 0,
        "done": 0,
        "cancelled": 0,
        "open": 0,
        "overdue": 0,
        "blocked_count": 0,
        "waiting_prerequisite": 0,
        "cancelled_prerequisite": 0,
        "completed_tasks": 0,
        "eligible_tasks": 0,
        "percent": None,
        "empty_reason": "no_tasks",
    }
    assert data["milestones"] == {
        "planned": 0,
        "accepted": 0,
        "archived": 0,
        "overdue": 0,
        "empty_reason": "no_milestones",
    }
    assert data["submission"] == {"upcoming": None, "empty_reason": "no_upcoming_submission"}
    assert data["experiments"] == {
        "completed": 0,
        "failed": 0,
        "total": 0,
        "window": "all_recorded",
        "example_limit": 5,
        "latest": [],
        "empty_reason": "no_runs",
    }
    assert data["risks"] == [] and data["risks_empty_reason"] == "no_risks"


# --- A2: yesterday is overdue, today is not ---------------------------------------------------


def test_a2_overdue_boundary_uses_the_utc_date(owner: Account):
    project = owner.new_project()["id"]
    late = task(owner, project, "late", due_date=day(-1))
    task(owner, project, "today", due_date=day(0))
    done = task(owner, project, "done late", due_date=day(-1))
    move(owner, project, done, status="done")

    data = analytics(owner, project)
    assert data["tasks"]["overdue"] == 1
    assert data["tasks"]["done"] == 1
    hit = rule(data, "overdue_tasks")
    assert hit is not None and hit["count"] == 1
    assert [example["id"] for example in hit["examples"]] == [late["id"]]
    assert hit["examples"][0]["name"] == "late"


# --- A3: a cancelled prerequisite is still unsatisfied ----------------------------------------


def test_a3_cancelled_prerequisites_are_still_waiting(owner: Account):
    project = owner.new_project()["id"]
    done = task(owner, project, "done prerequisite")
    done = move(owner, project, done, status="done")
    cancelled = task(owner, project, "cancelled prerequisite")
    cancelled = move(owner, project, cancelled, status="cancelled")

    satisfied = task(owner, project, "after done", dependency_ids=[done["id"]])
    blocked_by_cancel = task(
        owner, project, "after cancelled", dependency_ids=[cancelled["id"]]
    )
    mixed = task(
        owner,
        project,
        "after both",
        dependency_ids=[done["id"], cancelled["id"]],
    )

    data = analytics(owner, project)
    # `mixed` still has one unfinished (cancelled) prerequisite, like the overview.
    assert data["tasks"]["waiting_prerequisite"] == 2
    assert data["tasks"]["cancelled_prerequisite"] == 2
    hit = rule(data, "waiting_on_cancelled_prerequisite")
    assert hit is not None and hit["severity"] == "critical" and hit["count"] == 2
    assert {example["id"] for example in hit["examples"]} == {
        blocked_by_cancel["id"],
        mixed["id"],
    }
    assert satisfied["id"] not in {example["id"] for example in hit["examples"]}


# --- A4: only the current milestone version counts --------------------------------------------


def test_a4_milestones_use_only_the_current_version(owner: Account):
    project = owner.new_project()["id"]
    late = make_planned(owner, project, "late milestone", day(-1))
    make_planned(owner, project, "due today", day(0))
    accepted = make_planned(owner, project, "accepted milestone", day(-1))
    accepted = transition(
        owner, project, accepted, "accept", verification="Checked the evidence."
    )
    archived = make_planned(owner, project, "archived milestone", None)
    transition(owner, project, archived, "archive")

    # Accept, reopen, then move the due date: the historical overdue v1 must not count.
    revived = make_planned(owner, project, "revived milestone", day(-1))
    revived = transition(owner, project, revived, "accept", verification="First pass.")
    revived = transition(owner, project, revived, "reopen")
    response = owner.client.patch(
        f"/api/v1/projects/{project}/milestones/{revived['id']}",
        json={"expected_version": revived["version"], "due_date": day(10)},
    )
    assert response.status_code == 200, response.text

    data = analytics(owner, project)
    assert data["milestones"] == {
        "planned": 3,
        "accepted": 1,
        "archived": 1,
        "overdue": 1,
        "empty_reason": None,
    }
    hit = rule(data, "milestone_overdue")
    assert hit is not None and hit["count"] == 1
    assert [example["id"] for example in hit["examples"]] == [late["id"]]
    assert accepted["state"] == "accepted"


# --- A5: archived projects stay readable; outsiders never see them ----------------------------


def test_a5_archived_projects_are_readable_and_outsiders_get_404(owner: Account):
    project = owner.new_project()["id"]
    task(owner, project, "still counted", due_date=day(-1))
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    archive(owner, project)

    seen = {name: analytics(who, project) for name, who in
            (("owner", owner), ("member", member), ("viewer", viewer))}
    assert seen["owner"]["project_status"] == "archived"
    assert seen["owner"]["read_only"] is True
    assert seen["owner"]["tasks"] == seen["member"]["tasks"] == seen["viewer"]["tasks"]
    assert seen["owner"]["risks"] == seen["viewer"]["risks"]

    outsider = sign_up()
    assert outsider.client.get(endpoint(project)).status_code == 404
    # A project id from another workspace looks the same as an absent one.
    other = outsider.new_project()["id"]
    assert owner.client.get(endpoint(other)).status_code == 404


# --- A6: the next submission and the 14-day rule ---------------------------------------------


def test_a6_submission_days_left_and_due_soon_window(owner: Account):
    project = owner.new_project()["id"]
    make_submission(owner, project, "already past", days=-1)
    soon = make_submission(owner, project, "within two weeks", days=7)
    later = make_submission(owner, project, "later", days=20)

    data = analytics(owner, project)
    upcoming = data["submission"]["upcoming"]
    assert upcoming["id"] == soon["id"] and upcoming["venue"] == "within two weeks"
    assert upcoming["days_left"] == 7
    assert data["submission"]["empty_reason"] is None

    hit = rule(data, "submission_due_soon")
    assert hit is not None and hit["count"] == 1
    assert [example["id"] for example in hit["examples"]] == [soon["id"]]
    assert later["id"] not in {example["id"] for example in hit["examples"]}


# --- A7: experiment counts and example limits --------------------------------------------------


def test_a7_experiment_counts_and_examples(owner: Account):
    project = owner.new_project()["id"]
    for index in range(2):
        make_run(owner, project, f"completed {index}", "completed")
    for index in range(7):
        make_run(owner, project, f"failed {index}", "failed")

    data = analytics(owner, project)
    experiments = data["experiments"]
    assert experiments["completed"] == 2
    assert experiments["failed"] == 7
    assert experiments["total"] == 9
    assert experiments["window"] == "all_recorded"
    assert experiments["example_limit"] == 5
    assert len(experiments["latest"]) == 5

    hit = rule(data, "experiment_failures")
    assert hit is not None and hit["count"] == 7
    assert len(hit["examples"]) == 5
    assert all(example["name"].startswith("failed ") for example in hit["examples"])


# --- A8: no title crosses a workspace boundary ------------------------------------------------


def test_a8_private_titles_never_leak_across_workspaces(owner: Account, outsider: Account):
    mine = owner.new_project()["id"]
    task(owner, mine, "SECRET-ALPHA", due_date=day(-1))
    make_planned(owner, mine, "SECRET-MILESTONE", day(-1))
    theirs = outsider.new_project()["id"]
    task(outsider, theirs, "SECRET-BETA")

    assert outsider.client.get(endpoint(mine)).status_code == 404
    assert owner.client.get(endpoint(theirs)).status_code == 404
    body = str(analytics(owner, mine))
    assert "SECRET-ALPHA" in body and "SECRET-MILESTONE" in body
    assert "SECRET-BETA" not in body


# --- A9: risk order is severity, then id -------------------------------------------------------


def test_a9_risks_are_ordered_and_the_cancelled_project_is_info(owner: Account):
    project = owner.new_project()["id"]
    cancelled = task(owner, project, "cancelled prerequisite")
    cancelled = move(owner, project, cancelled, status="cancelled")
    task(owner, project, "open task", due_date=day(-1))
    task(owner, project, "blocked task", status="blocked", blocked_reason="Needs access")
    task(owner, project, "waits on cancelled", dependency_ids=[cancelled["id"]])
    make_planned(owner, project, "late milestone", day(-1))
    make_submission(owner, project, "due soon", days=3)
    make_run(owner, project, "failed run", "failed")

    data = analytics(owner, project)
    assert [item["id"] for item in data["risks"]] == [
        "waiting_on_cancelled_prerequisite",
        "blocked_tasks",
        "experiment_failures",
        "milestone_overdue",
        "overdue_tasks",
        "submission_due_soon",
    ]
    assert [item["severity"] for item in data["risks"]] == [
        "critical",
        "warning",
        "warning",
        "warning",
        "warning",
        "warning",
    ]
    assert data["risks_empty_reason"] is None

    only_cancelled = owner.new_project("Only cancelled")["id"]
    first = task(owner, only_cancelled, "one")
    move(owner, only_cancelled, first, status="cancelled")
    second = task(owner, only_cancelled, "two")
    move(owner, only_cancelled, second, status="cancelled")
    data = analytics(owner, only_cancelled)
    assert data["tasks"]["empty_reason"] == "all_cancelled"
    assert [item["id"] for item in data["risks"]] == ["all_tasks_cancelled"]
    assert data["risks"][0]["severity"] == "info"
    assert data["risks"][0]["count"] == 2
