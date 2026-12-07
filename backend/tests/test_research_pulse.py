"""HOME-13 Research Pulse (specs/research-pulse.md). Real PostgreSQL and the fake model.

The deterministic rules are tested at their documented boundaries; the explanation endpoint is
tested with the local fake model only, so no paid API is ever reached.
"""

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import message_reply
from tests.pdf_samples import text_pdf


def url(account: Account) -> str:
    return f"/api/v1/workspaces/{account.workspace_id}/research-pulse"


def explain_url(account: Account) -> str:
    return f"{url(account)}/explain"


def pulse(account: Account) -> dict:
    response = account.client.get(url(account))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def day(offset: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=offset)).isoformat()


def when(**delta) -> str:
    return (datetime.now(UTC) + timedelta(**delta)).isoformat()


def task(account: Account, project_id: str, title: str, **fields) -> dict:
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


def submission(account: Account, project_id: str, venue: str, **delta) -> dict:
    response = account.client.post(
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


def run(account: Account, project_id: str, title: str, outcome: str, **fields) -> dict:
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
            **fields,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def upload(account: Account, project_id: str, marker: str) -> dict:
    response = account.upload(project_id, text_pdf(marker))
    assert response.status_code == 202, response.text
    return response.json()


def mark_read(account: Account, project_id: str, paper: dict) -> dict:
    version = paper["current_version"]["id"]
    response = account.client.put(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}/versions/{version}/reading",
        json={"read": True},
    )
    assert response.status_code == 200, response.text
    return response.json()


def dataset_input(account: Account, project_id: str, name: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/experiment-input-versions",
        json={
            "kind": "dataset",
            "name": name,
            "version": "v1",
            "source": "https://example.org/dataset",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def manuscript(
    account: Account,
    project_id: str,
    title: str,
    *,
    draft: str = "A stored draft.",
    outline: str = "",
) -> dict:
    question = account.client.post(
        f"/api/v1/projects/{project_id}/research-questions",
        json={"question": "What is the next submission?"},
    )
    assert question.status_code == 201, question.text
    response = account.client.put(
        f"/api/v1/projects/{project_id}/research-questions/"
        f"{question.json()['id']}/manuscript",
        json={
            "title": title,
            "outline": outline,
            "draft": draft,
            "expected_version": 0,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    response = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert response.status_code == 200, response.text


def age_project(project_id: str, days: int) -> None:
    """Move a project and its events back in time, without going through the API."""
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE projects SET "
                "created_at = now() - make_interval(days => :d), "
                "updated_at = now() - make_interval(days => :d) "
                "WHERE id = :id"
            ),
            {"d": days, "id": project_id},
        )
        conn.execute(
            text(
                "UPDATE research_events SET created_at = now() - make_interval(days => :d) "
                "WHERE project_id = :id"
            ),
            {"d": days, "id": project_id},
        )


def age_row(table: str, row_id: str, days: int) -> None:
    with get_engine().begin() as conn:
        conn.execute(
            text(
                f"UPDATE {table} SET created_at = now() - make_interval(days => :d) "
                "WHERE id = :id"
            ),
            {"d": days, "id": row_id},
        )


def only(data: dict, rule_id: str, project_id: str | None = None) -> dict:
    matches = [
        item
        for item in data["items"]
        if item["rule_id"] == rule_id
        and (project_id is None or item["project_id"] == project_id)
    ]
    assert len(matches) == 1, data["items"]
    return matches[0]


def absent(data: dict, rule_id: str, project_id: str | None = None) -> None:
    matches = [
        item
        for item in data["items"]
        if item["rule_id"] == rule_id
        and (project_id is None or item["project_id"] == project_id)
    ]
    assert matches == [], data["items"]


def explain(account: Account, item_id: str):
    return account.client.post(explain_url(account), json={"item_id": item_id})


# --- R1: explicit empty states, UTC instants, and no model on the facts path ------------------


def test_r1_empty_states_are_explicit_and_no_model_is_called(owner: Account, model_api):
    empty = pulse(owner)
    assert empty["items"] == []
    assert empty["empty_reason"] == "no_active_projects"
    assert empty["cap"] == 12 and empty["truncated"] is False
    assert datetime.fromisoformat(empty["generated_at"]).utcoffset() == timedelta(0)
    assert empty["today"] == datetime.now(UTC).date().isoformat()
    assert model_api.calls == []

    owner.new_project("Idle")
    quiet = pulse(owner)
    assert quiet["items"] == []
    assert quiet["empty_reason"] == "no_signals"
    assert model_api.calls == []

    # Feedback has no server endpoint, so repeated reads are the same computed facts.
    first = pulse(owner)
    second = pulse(owner)
    assert first["items"] == second["items"]
    assert "feedback" not in first


# --- R2: repeated experiment failures use the documented window and threshold -----------------


def test_r2_repeated_failures_need_two_runs_inside_the_fourteen_day_window(owner: Account):
    hot = owner.new_project("Hot lab")["id"]
    first = run(owner, hot, "first failure", "failed")
    second = run(owner, hot, "second failure", "failed")
    hit = only(pulse(owner), "repeated_experiment_failures", hot)
    assert hit["severity"] == "warning"
    assert hit["count"] == 2
    assert hit["window_days"] == 14 and hit["threshold"] == 2
    assert hit["facts"]["failed_runs"] == 2
    assert datetime.fromisoformat(hit["facts"]["latest_failed_at"]).utcoffset() == timedelta(0)
    assert {ref["id"] for ref in hit["evidence"]} == {first["id"], second["id"]}
    assert len(hit["evidence"]) == 2

    cold = owner.new_project("Cold lab")["id"]
    old_one = run(owner, cold, "old one", "failed")
    old_two = run(owner, cold, "old two", "failed")
    age_row("experiment_runs", old_one["id"], 15)
    age_row("experiment_runs", old_two["id"], 15)
    absent(pulse(owner), "repeated_experiment_failures", cold)

    mixed = owner.new_project("Mixed lab")["id"]
    old = run(owner, mixed, "outside window", "failed")
    age_row("experiment_runs", old["id"], 15)
    run(owner, mixed, "inside window", "failed")
    absent(pulse(owner), "repeated_experiment_failures", mixed)


# --- R3: task overdue boundary -----------------------------------------------------------------


def test_r3_only_open_tasks_due_before_today_are_overdue(owner: Account):
    project = owner.new_project("Dates")["id"]
    late = task(owner, project, "late", due_date=day(-1))
    task(owner, project, "due today", due_date=day(0))
    done = task(owner, project, "done late", due_date=day(-1))
    move(owner, project, done, status="done")
    cancelled = task(owner, project, "cancelled late", due_date=day(-1))
    move(owner, project, cancelled, status="cancelled")

    hit = only(pulse(owner), "overdue_tasks", project)
    assert hit["severity"] == "warning"
    assert hit["count"] == 1
    assert [ref["id"] for ref in hit["evidence"]] == [late["id"]]
    assert hit["facts"]["earliest_due_date"] == day(-1)


# --- R4: milestone overdue boundary and current version only -----------------------------------


def test_r4_only_current_planned_milestones_due_before_today_are_overdue(owner: Account):
    project = owner.new_project("Gates")["id"]
    late = milestone(owner, project, "late gate", day(-1))
    milestone(owner, project, "today gate", day(0))
    accepted = milestone(owner, project, "accepted late", day(-1))
    transition(owner, project, accepted, "accept", verification="Checked the evidence.")
    archived = milestone(owner, project, "archived late", day(-1))
    transition(owner, project, archived, "archive")

    # A new current revision with a future date must not inherit the overdue v1.
    revised = milestone(owner, project, "revised gate", day(-1))
    revised = transition(owner, project, revised, "accept", verification="First pass.")
    revised = transition(owner, project, revised, "reopen")
    response = owner.client.patch(
        f"/api/v1/projects/{project}/milestones/{revised['id']}",
        json={"expected_version": revised["version"], "due_date": day(10)},
    )
    assert response.status_code == 200, response.text

    hit = only(pulse(owner), "overdue_milestones", project)
    assert hit["count"] == 1
    assert [ref["id"] for ref in hit["evidence"]] == [late["id"]]
    assert hit["facts"]["earliest_due_date"] == day(-1)


# --- R5: approaching submission deadline window -------------------------------------------------


def test_r5_submission_deadlines_include_fourteen_days_but_not_fifteen(owner: Account):
    project = owner.new_project("Venues")["id"]
    submission(owner, project, "already past", days=-1)
    soon = submission(owner, project, "within window", days=14)
    submission(owner, project, "outside window", days=15)

    hit = only(pulse(owner), "submission_due_soon", project)
    assert hit["count"] == 1
    assert hit["window_days"] == 14
    assert hit["facts"]["days_left"] == 14
    assert [ref["id"] for ref in hit["evidence"]] == [soon["id"]]
    assert datetime.fromisoformat(hit["facts"]["earliest_deadline_at"]).utcoffset() == timedelta(0)


# --- R6: workload spike threshold and window ----------------------------------------------------


def test_r6_workload_spike_needs_five_recent_open_tasks(owner: Account):
    project = owner.new_project("Busy")["id"]
    created = [task(owner, project, f"new {index}") for index in range(4)]
    absent(pulse(owner), "workload_spike", project)
    created.append(task(owner, project, "fifth"))
    hit = only(pulse(owner), "workload_spike", project)
    assert hit["severity"] == "info"
    assert hit["count"] == 5
    assert hit["window_days"] == 7 and hit["threshold"] == 5
    assert {ref["id"] for ref in hit["evidence"]} == {row["id"] for row in created}

    for row in created:
        age_row("tasks", row["id"], 8)
    absent(pulse(owner), "workload_spike", project)


# --- R7: stalled project window, recent work, and archived exclusion ----------------------------


def test_r7_stalled_projects_use_the_latest_real_activity(owner: Account):
    stalled = owner.new_project("Stalled")["id"]
    age_project(stalled, 15)
    hit = only(pulse(owner), "stalled_project", stalled)
    assert hit["severity"] == "warning"
    assert hit["count"] == 1
    assert hit["facts"]["days_since_activity"] >= 14
    assert hit["facts"]["window_days"] == 14
    assert [ref["kind"] for ref in hit["evidence"]] == ["project"]

    young = owner.new_project("Young")["id"]
    age_project(young, 13)
    absent(pulse(owner), "stalled_project", young)

    active = owner.new_project("Recent run")["id"]
    age_project(active, 20)
    run(owner, active, "fresh run", "completed")
    absent(pulse(owner), "stalled_project", active)

    archived = owner.new_project("Archived stall")["id"]
    age_project(archived, 20)
    archive(owner, archived)
    absent(pulse(owner), "stalled_project", archived)


# --- R8: archived projects never contribute pulse items ----------------------------------------


def test_r8_archived_projects_are_excluded_like_the_overview(owner: Account):
    current = owner.new_project("Current")["id"]
    task(owner, current, "current overdue", due_date=day(-1))
    old = owner.new_project("Old")["id"]
    task(owner, old, "old overdue", due_date=day(-1))
    run(owner, old, "old failure", "failed")
    run(owner, old, "old failure two", "failed")
    archive(owner, old)

    data = pulse(owner)
    assert data["items"]
    assert all(item["project_id"] == current for item in data["items"])
    absent(data, "overdue_tasks", old)
    absent(data, "repeated_experiment_failures", old)


# --- R9: deterministic order, evidence cap and total cap ---------------------------------------


def test_r9_items_are_ordered_capped_and_evidence_is_bounded(owner: Account):
    project = owner.new_project("Everything")["id"]
    for index in range(7):
        task(owner, project, f"late {index}", due_date=day(-1))
    milestone(owner, project, "late gate", day(-1))
    run(owner, project, "failure one", "failed")
    run(owner, project, "failure two", "failed")
    submission(owner, project, "near venue", days=3)

    stalled = owner.new_project("Stalled only")["id"]
    age_project(stalled, 20)

    data = pulse(owner)
    assert [item["rule_id"] for item in data["items"]] == [
        "overdue_milestones",
        "overdue_tasks",
        "repeated_experiment_failures",
        "stalled_project",
        "submission_due_soon",
        "workload_spike",
    ]
    assert [item["severity"] for item in data["items"]] == [
        "warning",
        "warning",
        "warning",
        "warning",
        "warning",
        "info",
    ]
    assert only(data, "overdue_tasks", project)["count"] == 7
    assert len(only(data, "overdue_tasks", project)["evidence"]) == 5
    assert only(data, "workload_spike", project)["count"] == 7
    assert len(only(data, "workload_spike", project)["evidence"]) == 5


def test_r9b_the_total_cap_is_twelve_and_truncation_is_explicit():
    capped_owner = sign_up()
    for index in range(13):
        extra = capped_owner.new_project(f"Cap {index:02d}")["id"]
        task(capped_owner, extra, "one late", due_date=day(-1))
    capped = pulse(capped_owner)
    assert capped["cap"] == 12 and capped["truncated"] is True
    assert len(capped["items"]) == 12
    assert [item["project_name"] for item in capped["items"]] == [
        f"Cap {index:02d}" for index in range(12)
    ]


# --- R10: permissions, workspace isolation and private titles ---------------------------------


def test_r10_viewers_read_strangers_do_not_and_titles_do_not_leak(owner: Account):
    project = owner.new_project("Private pulse")["id"]
    task(owner, project, "SECRET-ALPHA", due_date=day(-1))
    viewer = add_member(owner, "viewer")
    outsider = sign_up()
    theirs = outsider.new_project("Elsewhere")["id"]
    task(outsider, theirs, "SECRET-BETA", due_date=day(-1))

    owner_data = pulse(owner)
    viewer_data = pulse(viewer)
    assert owner_data["items"] == viewer_data["items"]
    assert outsider.client.get(url(owner)).status_code == 404
    assert owner.client.get(url(outsider)).status_code == 404

    body = json.dumps(owner_data, ensure_ascii=False)
    assert "SECRET-ALPHA" in body
    assert "SECRET-BETA" not in body
    assert "NaN" not in body and "Infinity" not in body


# --- R11: explanation fallback without a configured model -------------------------------------


def test_r11_explanation_falls_back_without_a_model(owner: Account, model_api, settings):
    project = owner.new_project("Explain")["id"]
    task(owner, project, "late task", due_date=day(-1))
    hit = only(pulse(owner), "overdue_tasks", project)

    settings.set(anthropic_api_key="")
    response = explain(owner, hit["id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "fallback"
    assert body["why_fallback"] == "model_not_configured"
    assert body["explanation"].startswith(hit["message_zh"])
    assert model_api.calls == []

    assert explain(owner, "overdue_tasks:00000000-0000-0000-0000-000000000000").status_code == 404
    outsider = sign_up()
    assert explain(outsider, hit["id"]).status_code == 404


# --- R12: model explanation is grounded and rejected when it invents numbers -------------------


def test_r12_model_explanations_must_stay_inside_the_computed_facts(owner: Account, model_api):
    project = owner.new_project("Grounded explain")["id"]
    task(owner, project, "late task", due_date=day(-1))
    hit = only(pulse(owner), "overdue_tasks", project)

    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {"explanation": "任务期限已过，可能与近期安排有关，仍需人工核实。"},
                ensure_ascii=False,
            )
        )
    )
    response = explain(owner, hit["id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "model" and body["model"] == "claude-sonnet-5-5"
    assert body["explanation"] == "任务期限已过，可能与近期安排有关，仍需人工核实。"
    assert len(model_api.calls) == 1
    sent = model_api.calls[0].body
    assert "可能与" in sent["system"] and "不得新增数字" in sent["system"]
    content = sent["messages"][0]["content"]
    assert "<facts>" in content and "Grounded explain" in content and "late task" in content

    model_api.queue_reply(
        message_reply(text=json.dumps({"explanation": "约有 87 次失败与学习率有关。"}))
    )
    invalid = explain(owner, hit["id"]).json()
    assert invalid["source"] == "fallback"
    assert invalid["why_fallback"] == "invalid_output"
    assert "87" not in invalid["explanation"]

    model_api.queue_reply(
        message_reply(text=json.dumps({"explanation": "概率很高，原因是学习率。"}))
    )
    banned = explain(owner, hit["id"]).json()
    assert banned["source"] == "fallback"
    assert banned["why_fallback"] == "invalid_output"
    assert "概率" not in banned["explanation"]


# --- HOME-13 opportunities: deterministic, evidence-backed and separate from risks ------------


def age_reads(project_id: str, days: int) -> None:
    """Move personal reading events for one project's versions outside the window."""
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE research_events SET created_at = now() - make_interval(days => :d) "
                "WHERE project_id IS NULL "
                "AND event_type IN ('reader.marked_read','reader.mark_removed') "
                "AND object_id IN (SELECT id FROM paper_versions WHERE project_id = :id)"
            ),
            {"d": days, "id": project_id},
        )


def test_home13_reading_momentum_needs_three_recent_personal_marks(owner: Account):
    project = owner.new_project("Reading pace")["id"]
    papers = [upload(owner, project, f"paper {index}") for index in range(3)]
    for paper in papers[:2]:
        mark_read(owner, project, paper)
    absent(pulse(owner), "reading_momentum", project)

    mark_read(owner, project, papers[2])
    hit = only(pulse(owner), "reading_momentum", project)
    assert hit["kind"] == "opportunity"
    assert hit["severity"] == "info"
    assert hit["count"] == 3
    assert hit["window_days"] == 7 and hit["threshold"] == 3
    assert {ref["id"] for ref in hit["evidence"]} == {
        paper["current_version"]["id"] for paper in papers
    }
    assert all(ref["kind"] == "paper_version" for ref in hit["evidence"])

    # The window is fixed: the same marks moved outside seven days no longer fire.
    old = owner.new_project("Old reading")["id"]
    old_papers = [upload(owner, old, f"old {index}") for index in range(3)]
    for paper in old_papers:
        mark_read(owner, old, paper)
    age_reads(old, 8)
    absent(pulse(owner), "reading_momentum", old)

    # Marks are personal: a viewer without marks does not inherit the owner's opportunity.
    viewer = add_member(owner, "viewer")
    absent(pulse(viewer), "reading_momentum", project)
    assert sign_up().client.get(url(owner)).status_code == 404

    # Archived projects contribute neither risks nor opportunities.
    archive(owner, project)
    absent(pulse(owner), "reading_momentum", project)


def test_home13_reading_momentum_ignores_superseded_version_marks(owner: Account):
    project = owner.new_project("Versioned reading")["id"]
    papers = [upload(owner, project, f"versioned {index}") for index in range(3)]
    for paper in papers:
        mark_read(owner, project, paper)
    only(pulse(owner), "reading_momentum", project)

    # A new PDF becomes current; the mark left on v1 is historical and must stop counting.
    response = owner.client.post(
        f"/api/v1/projects/{project}/papers/{papers[0]['id']}/versions",
        params={"filename": "replacement.pdf"},
        content=text_pdf("versioned 0 replacement"),
        headers={"Content-Type": "application/pdf"},
    )
    assert response.status_code == 202, response.text
    assert response.json()["current_version"]["id"] != papers[0]["current_version"]["id"]
    absent(pulse(owner), "reading_momentum", project)


def test_home13_manuscript_submission_window_is_an_opportunity(owner: Account):
    project = owner.new_project("Writing")["id"]
    submission(owner, project, "in window", days=20)
    absent(pulse(owner), "manuscript_submission_window", project)

    manuscript(owner, project, "First draft")
    hit = only(pulse(owner), "manuscript_submission_window", project)
    assert hit["kind"] == "opportunity"
    assert hit["severity"] == "info"
    assert hit["count"] == 1
    assert hit["window_days"] == 30
    assert hit["facts"]["manuscripts"] == 1
    assert hit["facts"]["due_submissions"] == 1
    assert hit["facts"]["days_left"] == 20
    assert [ref["kind"] for ref in hit["evidence"]] == ["submission", "manuscript"]

    # An outline-only manuscript is not a draft, so it is not a submission opportunity.
    outline_only = owner.new_project("Outline only")["id"]
    manuscript(
        owner,
        outline_only,
        "Outline",
        draft="",
        outline="1. Introduction\n2. Methods",
    )
    submission(owner, outline_only, "in window", days=20)
    absent(pulse(owner), "manuscript_submission_window", outline_only)

    # A manuscript without a near deadline is not an opportunity.
    later = owner.new_project("Later venue")["id"]
    manuscript(owner, later, "Draft")
    submission(owner, later, "outside window", days=40)
    absent(pulse(owner), "manuscript_submission_window", later)

    # Archived projects are excluded.
    archived = owner.new_project("Archived writing")["id"]
    manuscript(owner, archived, "Draft")
    submission(owner, archived, "in window", days=20)
    archive(owner, archived)
    absent(pulse(owner), "manuscript_submission_window", archived)


def test_home13_reusable_dataset_needs_two_recent_runs(owner: Account):
    project = owner.new_project("Dataset reuse")["id"]
    dataset = dataset_input(owner, project, "benchmark")
    first = run(owner, project, "run one", "completed", dataset_input_id=dataset["id"])
    absent(pulse(owner), "reusable_dataset", project)

    second = run(owner, project, "run two", "failed", dataset_input_id=dataset["id"])
    hit = only(pulse(owner), "reusable_dataset", project)
    assert hit["kind"] == "opportunity"
    assert hit["severity"] == "info"
    assert hit["count"] == 1
    assert hit["window_days"] == 30 and hit["threshold"] == 2
    assert hit["facts"]["reusable_datasets"] == 1
    assert hit["evidence"][0]["kind"] == "experiment_input"
    assert hit["evidence"][0]["id"] == dataset["id"]

    # Both runs must stay inside the fixed window.
    age_row("experiment_runs", first["id"], 31)
    age_row("experiment_runs", second["id"], 31)
    absent(pulse(owner), "reusable_dataset", project)

    archived = owner.new_project("Archived dataset")["id"]
    old_dataset = dataset_input(owner, archived, "old benchmark")
    run(owner, archived, "a", "completed", dataset_input_id=old_dataset["id"])
    run(owner, archived, "b", "completed", dataset_input_id=old_dataset["id"])
    archive(owner, archived)
    absent(pulse(owner), "reusable_dataset", archived)


def test_home13_opportunities_sort_after_risks_and_explain_falls_back(
    owner: Account, model_api, settings
):
    project = owner.new_project("Mixed signals")["id"]
    task(owner, project, "late", due_date=day(-1))
    for index in range(3):
        mark_read(owner, project, upload(owner, project, f"read {index}"))

    data = pulse(owner)
    kinds = [item["kind"] for item in data["items"]]
    assert "risk" in kinds and "opportunity" in kinds
    last_risk = max(index for index, kind in enumerate(kinds) if kind == "risk")
    first_opportunity = min(index for index, kind in enumerate(kinds) if kind == "opportunity")
    assert first_opportunity > last_risk
    assert only(data, "overdue_tasks", project)["kind"] == "risk"

    opportunity = only(data, "reading_momentum", project)
    settings.set(anthropic_api_key="")
    body = explain(owner, opportunity["id"]).json()
    assert body["source"] == "fallback"
    assert body["why_fallback"] == "model_not_configured"
    assert body["explanation"].startswith(opportunity["message_zh"])
    assert model_api.calls == []
