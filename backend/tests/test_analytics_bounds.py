"""Explicit scan bounds for project analytics and adjustment suggestions.

These tests pin the additive ``bounds`` payloads: counts come from SQL aggregates over every
row, while example lists and duplicate detection are bounded and say so. Real PostgreSQL, no
mocks and no model, like the neighbouring suites.
"""

from datetime import UTC, datetime

import researchos.api.analytics as analytics_module
from tests.conftest import Account
from tests.test_project_analytics import (
    analytics,
    day,
    rule,
    set_title,
    task,
    upload_paper,
)


def adjustments(account: Account, project_id: str) -> dict:
    response = account.client.get(
        f"/api/v1/projects/{project_id}/adjustment-suggestions"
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


# --- Analytics: bounded examples, complete counts ---------------------------------------------


def test_analytics_bounds_are_explicit_on_an_empty_project(owner: Account):
    project = owner.new_project()["id"]
    data = analytics(owner, project)

    assert data["bounds"] == {
        "tasks_scanned": 0,
        "tasks_truncated": False,
        "milestones_scanned": 0,
        "milestones_truncated": False,
        "duplicate_papers_scanned": 0,
        "duplicate_papers_truncated": False,
    }


def test_analytics_counts_every_task_but_limits_examples(owner: Account):
    project = owner.new_project("Many overdue")["id"]
    for index in range(12):
        task(owner, project, f"late {index}", due_date=day(-1))

    data = analytics(owner, project)
    assert data["tasks"]["overdue"] == 12
    assert data["bounds"]["tasks_scanned"] == 12
    assert data["bounds"]["tasks_truncated"] is False

    hit = rule(data, "overdue_tasks")
    assert hit is not None and hit["count"] == 12
    assert len(hit["examples"]) == 5


def test_duplicate_scan_reports_scanned_and_truncation(owner: Account, monkeypatch):
    project = owner.new_project("Bounded duplicates")["id"]
    title = "Deep learning for protein structure prediction"
    for marker in ("a", "b", "c"):
        set_title(owner, project, upload_paper(owner, project, marker), title)

    monkeypatch.setattr(analytics_module, "DUPLICATE_PAPER_LIMIT", 2)
    data = analytics(owner, project)
    bounds = data["bounds"]
    assert bounds["duplicate_papers_scanned"] == 2
    assert bounds["duplicate_papers_truncated"] is True

    hit = rule(data, "duplicate_research")
    assert hit is not None and hit["count"] == 1 and hit["affected_papers"] == 2


# --- Adjustment suggestions: counts complete, category reads bounded ---------------------------


def test_adjustment_bounds_report_task_scan_and_category_truncation(owner: Account):
    project = owner.new_project("Bounded suggestions")["id"]
    for index in range(12):
        task(owner, project, f"late {index}", due_date=day(-1))

    data = adjustments(owner, project)
    bounds = data["bounds"]
    assert bounds["tasks_scanned"] == 12
    assert bounds["tasks_truncated"] is False
    assert bounds["milestones_scanned"] == 0
    assert bounds["milestones_truncated"] is False
    assert bounds["dependencies_scanned"] == 0
    assert bounds["dependencies_truncated"] is False
    # The category probe sees an eleventh row, so the report says the category was capped.
    assert bounds["suggestions_truncated"] is True
    assert len(data["suggestions"]) == 10
    assert len(data["suggestions"]) <= data["suggestion_limit"] == 20
    # Counts still cover every task, including the two not turned into suggestions.
    assert data["progress"]["overdue_tasks"] == 12


def test_adjustment_bounds_count_dependencies_and_milestones(owner: Account):
    project = owner.new_project("Bounded graph")["id"]
    prerequisite = task(owner, project, "prerequisite")
    task(owner, project, "dependent", dependency_ids=[prerequisite["id"]])
    milestone(owner, project, "planned late", day(-1))
    milestone(owner, project, "due today", day(0))

    data = adjustments(owner, project)
    bounds = data["bounds"]
    assert bounds["tasks_scanned"] == 2
    assert bounds["dependencies_scanned"] == 1
    assert bounds["milestones_scanned"] == 2
    assert bounds["suggestions_truncated"] is False
    assert {item["kind"] for item in data["suggestions"]} == {"overdue_milestone"}
    assert data["progress"]["waiting_tasks"] == 1
    assert data["progress"]["milestones"]["planned"] == 2
    assert data["progress"]["milestones"]["overdue"] == 1


def test_adjustment_categories_stay_within_the_total_cap(owner: Account):
    """Twelve categories worth of rows still yield at most the documented total."""
    project = owner.new_project("Total cap")["id"]
    blocked = task(owner, project, "blocked", status="blocked", blocked_reason="waiting")
    task(owner, project, "dependent", dependency_ids=[blocked["id"]])
    for index in range(12):
        task(owner, project, f"late {index}", due_date=day(-2))
    for index in range(12):
        milestone(owner, project, f"late milestone {index}", day(-1))

    data = adjustments(owner, project)
    assert len(data["suggestions"]) <= data["suggestion_limit"] == 20
    assert data["bounds"]["suggestions_truncated"] is True
    assert data["suggestions"][0]["kind"] == "critical_path_task"
    assert not any("NaN" in str(item) for item in data["suggestions"])


def test_bounds_use_the_utc_clock(owner: Account):
    project = owner.new_project("UTC bounds")["id"]
    data = analytics(owner, project)
    adjustments_data = adjustments(owner, project)
    for payload in (data, adjustments_data):
        generated = datetime.fromisoformat(payload["generated_at"])
        assert generated.tzinfo is not None
        assert payload["today"] == datetime.now(UTC).date().isoformat()
        assert payload["bounds"]["tasks_truncated"] is False
