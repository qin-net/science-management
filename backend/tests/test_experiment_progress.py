"""HOME-05: workspace experiment progress across active projects (specs/experiment-progress.md)."""

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from researchos.db import get_engine
from tests.conftest import Account, add_member


def url(account: Account) -> str:
    return f"/api/v1/workspaces/{account.workspace_id}/experiment-progress"


def progress(account: Account) -> dict:
    response = account.client.get(url(account))
    assert response.status_code == 200, response.text
    return response.json()


def record(
    account: Account,
    project_id: str,
    title: str,
    outcome: str = "completed",
    *,
    result: str = "recorded outside ResearchOS",
    metrics: list[dict] | None = None,
) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs",
        json={
            "title": title,
            "commit": "a" * 40,
            "dataset_version": "v1",
            "environment": "CPU",
            "seed": 0,
            "parameters": "",
            "result": result,
            "outcome": outcome,
            "metrics": metrics or [],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def set_run_time(run_id: str, moment: datetime) -> None:
    with get_engine().begin() as conn:
        conn.execute(
            text("UPDATE experiment_runs SET created_at = :t WHERE id = :id"),
            {"t": moment, "id": run_id},
        )


def set_metrics(run_id: str, metrics: list[dict]) -> None:
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE experiment_runs SET record = jsonb_set(record, '{metrics}', "
                "CAST(:m AS jsonb)) WHERE id = :id"
            ),
            {"m": json.dumps(metrics), "id": run_id},
        )


def archive(account: Account, project: dict) -> None:
    current = account.client.get(f"/api/v1/projects/{project['id']}").json()
    done = account.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert done.status_code == 200, done.text


def card(body: dict, project_id: str) -> dict:
    return next(item for item in body["projects"] if item["id"] == project_id)


def utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    assert parsed.utcoffset() == timedelta(0)
    return parsed


# --- Empty state, permissions and isolation -----------------------------------------------


def test_empty_workspace_has_explicit_zeros_and_is_private(owner: Account, outsider: Account):
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    assert outsider.client.get(url(owner)).status_code == 404
    assert viewer.client.get(url(owner)).status_code == 200
    assert member.client.get(url(owner)).status_code == 200

    response = owner.client.get(url(owner))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["totals"] == {
        "active_projects": 0,
        "projects_with_runs": 0,
        "runs": 0,
        "completed": 0,
        "failed": 0,
    }
    assert body["projects"] == [] and body["failures"] == []
    assert body["projects_truncated"] is False and body["failures_truncated"] is False
    # The run schema stores completed/failed only; a running bucket is not invented.
    assert body["running_supported"] is False
    assert body["recorded_statuses"] == ["completed", "failed"]
    assert body["recent_failure_days"] == 7
    assert utc(body["generated_at"]) <= datetime.now(UTC)
    assert utc(body["recent_failure_since"]).time() == datetime.min.time()


def test_other_workspaces_never_leak_in(owner: Account, outsider: Account):
    theirs = outsider.new_project("Theirs")["id"]
    record(outsider, theirs, "SECRET-RUN", outcome="failed", result="SECRET-RESULT")
    mine = owner.new_project("Mine")["id"]

    body = progress(owner)
    assert [item["id"] for item in body["projects"]] == [mine]
    assert body["totals"]["runs"] == 0 and body["failures"] == []
    assert "SECRET" not in str(body) and "Theirs" not in str(body)


# --- Counts, latest run, latest metrics and deterministic order --------------------------


def test_counts_latest_run_and_latest_stored_metrics(owner: Account):
    alpha = owner.new_project("Alpha")["id"]
    beta = owner.new_project("Beta")["id"]
    now = datetime.now(UTC)

    oldest = record(
        owner,
        alpha,
        "Baseline metric",
        metrics=[{"name": "Accuracy", "unit": "%", "value": 80}],
    )
    failed = record(owner, alpha, "Broken baseline", outcome="failed", result="diverged")
    beta_run = record(owner, beta, "Beta trial", metrics=[])
    set_run_time(oldest["id"], now - timedelta(hours=3))
    set_run_time(failed["id"], now - timedelta(hours=1))
    set_run_time(beta_run["id"], now - timedelta(hours=2))

    body = progress(owner)
    assert body["totals"] == {
        "active_projects": 2,
        "projects_with_runs": 2,
        "runs": 3,
        "completed": 2,
        "failed": 1,
    }
    # Newest recorded run first, then the next project.
    assert [item["name"] for item in body["projects"]] == ["Alpha", "Beta"]
    alpha_card = card(body, alpha)
    assert alpha_card["runs"] == 2 and alpha_card["completed"] == 1 and alpha_card["failed"] == 1
    assert alpha_card["latest_run"]["id"] == failed["id"]
    assert alpha_card["latest_run"]["outcome"] == "failed"
    # The latest run with stored metrics wins over a newer run that recorded none.
    assert alpha_card["latest_metrics"]["run_id"] == oldest["id"]
    assert alpha_card["latest_metrics"]["outcome"] == "completed"
    assert alpha_card["latest_metrics"]["metrics"] == [
        {"name": "Accuracy", "unit": "%", "value": 80.0}
    ]
    assert card(body, beta)["latest_metrics"] is None
    assert utc(alpha_card["latest_run"]["created_at"]).utcoffset() == timedelta(0)

    assert [item["id"] for item in body["failures"]] == [failed["id"]]
    assert body["failures"][0]["project_name"] == "Alpha"
    assert body["failures"][0]["result"] == "diverged"
    utc(body["failures"][0]["created_at"])

    # Repeated reads of the same data return the same order and evidence.
    again = progress(owner)
    assert again["projects"] == body["projects"]
    assert again["failures"] == body["failures"]


def test_missing_or_unusable_metrics_never_become_nan(owner: Account):
    project = owner.new_project("No metrics")["id"]
    run = record(owner, project, "No metric run", metrics=[])
    body = progress(owner)
    assert card(body, project)["latest_metrics"] is None
    assert "NaN" not in str(body)

    # A legacy/corrupt record must not smuggle a string, bool or null into the response.
    set_metrics(
        run["id"],
        [
            {"name": "Accuracy", "unit": "%", "value": 0.75},
            {"name": "Broken string", "unit": "", "value": "NaN"},
            {"name": "Broken bool", "unit": "", "value": True},
            {"name": "Broken null", "unit": "", "value": None},
        ],
    )
    body = progress(owner)
    assert card(body, project)["latest_metrics"]["metrics"] == [
        {"name": "Accuracy", "unit": "%", "value": 0.75}
    ]
    assert "NaN" not in str(body)


# --- Recent-failure window, archived projects and caps ------------------------------------


def test_recent_failure_window_is_inclusive_from_utc_midnight_six_days_back(owner: Account):
    project = owner.new_project("Failures")["id"]
    before = record(owner, project, "Before window", outcome="failed")
    at_boundary = record(owner, project, "At boundary", outcome="failed")
    just_now = record(owner, project, "Just now", outcome="failed")
    completed = record(owner, project, "Not a failure", outcome="completed")

    body = progress(owner)
    since = utc(body["recent_failure_since"])
    set_run_time(before["id"], since - timedelta(seconds=1))
    set_run_time(at_boundary["id"], since)
    set_run_time(just_now["id"], datetime.now(UTC) - timedelta(seconds=1))
    set_run_time(completed["id"], since)

    body = progress(owner)
    assert body["recent_failure_days"] == 7
    assert [item["id"] for item in body["failures"]] == [just_now["id"], at_boundary["id"]]
    assert card(body, project)["recent_failures"] == 2


def test_archived_projects_are_not_monitored(owner: Account):
    live = owner.new_project("Live")["id"]
    retired = owner.new_project("Retired")
    record(owner, live, "Live run", outcome="completed")
    stale = record(owner, retired["id"], "Stale failure", outcome="failed")
    archive(owner, retired)

    body = progress(owner)
    assert body["totals"]["active_projects"] == 1
    assert body["totals"]["projects_with_runs"] == 1
    assert body["totals"]["runs"] == 1 and body["totals"]["failed"] == 0
    assert [item["name"] for item in body["projects"]] == ["Live"]
    assert all(item["project_id"] != retired["id"] for item in body["failures"])
    assert stale["id"] not in str(body) and "Retired" not in str(body)


def test_project_and_failure_lists_are_capped_with_explicit_flags(owner: Account):
    base = datetime.now(UTC)
    projects = []
    for index in range(11):
        project_id = owner.new_project(f"Project {index:02d}")["id"]
        run = record(owner, project_id, f"Failed run {index:02d}", outcome="failed")
        set_run_time(run["id"], base - timedelta(minutes=index))
        projects.append(project_id)

    body = progress(owner)
    assert body["totals"]["active_projects"] == 11
    assert body["totals"]["runs"] == 11 and body["totals"]["failed"] == 11
    assert body["projects_truncated"] is True and len(body["projects"]) == 10
    assert body["failures_truncated"] is True and len(body["failures"]) == 5
    # The newest run is first, so project 0 leads and project 10 is cut.
    assert body["projects"][0]["id"] == projects[0]
    assert all(item["id"] != projects[10] for item in body["projects"])
    assert body["failures"][0]["title"] == "Failed run 00"
    # All ten shown projects still see their own totals.
    assert {item["recent_failures"] for item in body["projects"]} == {1}


def test_pending_reruns_are_not_progress(owner: Account):
    alpha = owner.new_project("Alpha")["id"]
    beta = owner.new_project("Beta")["id"]

    inputs = f"/api/v1/projects/{beta}/experiment-input-versions"
    dataset = owner.client.post(
        inputs, json={"kind": "dataset", "name": "Bench", "version": "v1"}
    ).json()
    environment = owner.client.post(
        inputs, json={"kind": "environment", "name": "CPU", "version": "v1"}
    ).json()
    original = owner.client.post(
        f"/api/v1/projects/{beta}/experiment-runs",
        json={
            "title": "Beta done",
            "commit": "b" * 40,
            "seed": 0,
            "parameters": "",
            "result": "observed",
            "outcome": "completed",
            "metrics": [{"name": "Accuracy", "unit": "%", "value": 81}],
            "dataset_input_id": dataset["id"],
            "environment_input_id": environment["id"],
        },
    )
    assert original.status_code == 201, original.text
    original = original.json()
    record(owner, alpha, "Alpha done")

    baseline = progress(owner)
    assert baseline["totals"]["runs"] == 2

    rerun = owner.client.post(
        f"/api/v1/projects/{beta}/experiment-runs/{original['id']}/reproduce",
        params={"rerun": "true"},
    )
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["rerun"]["performed"] is True
    pending_id = rerun.json()["rerun"]["run_id"]

    body = progress(owner)
    # A pending rerun is not an observation: counts, projects, totals and latest rows are
    # exactly what they were before it existed.
    assert {key: value for key, value in body.items() if key != "generated_at"} == {
        key: value for key, value in baseline.items() if key != "generated_at"
    }
    beta_card = card(body, beta)
    assert beta_card["latest_run"]["id"] == original["id"]
    assert beta_card["latest_run"]["outcome"] == "completed"
    assert beta_card["latest_metrics"]["run_id"] == original["id"]
    assert pending_id not in str(body)


def test_viewers_see_the_same_aggregate_as_the_owner(owner: Account):
    project = owner.new_project("Shared")["id"]
    record(owner, project, "Shared run", metrics=[{"name": "Loss", "unit": "", "value": 1}])
    viewer = add_member(owner, "viewer")
    owner_view, viewer_view = progress(owner), progress(viewer)
    assert {k: v for k, v in owner_view.items() if k != "generated_at"} == {
        k: v for k, v in viewer_view.items() if k != "generated_at"
    }
    # IDs and timestamps are serialized, not objects.
    assert uuid.UUID(viewer_view["projects"][0]["id"]) == uuid.UUID(project)
    utc(viewer_view["projects"][0]["latest_run"]["created_at"])
