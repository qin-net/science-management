"""Deterministic goal decomposition (PROJ-06, specs/project-goal-planning.md A1-A6).

Real PostgreSQL, no mocks and no model. The suite never persists a proposal.
"""

from datetime import UTC, datetime, timedelta

from tests.conftest import Account, add_member, sign_up
from tests.test_overview import archive

GOAL_TYPES = ("paper_submission", "thesis_chapter", "experiment_campaign")


def today():
    return datetime.now(UTC).date()


def day(offset: int) -> str:
    return (today() + timedelta(days=offset)).isoformat()


def endpoint(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/plan-proposals"


def propose(account: Account, project_id: str, **fields):
    body = {
        "goal_type": "paper_submission",
        "target_date": day(90),
        **fields,
    }
    return account.client.post(endpoint(project_id), json=body)


def proposal(account: Account, project_id: str, **fields) -> dict:
    response = propose(account, project_id, **fields)
    assert response.status_code == 200, response.text
    return response.json()


def error_code(response) -> str:
    return response.json()["error"]["code"]


def task_count(account: Account, project_id: str) -> int:
    response = account.client.get(f"/api/v1/projects/{project_id}/tasks")
    assert response.status_code == 200, response.text
    return response.json()["total"]


def milestone_count(account: Account, project_id: str) -> int:
    response = account.client.get(f"/api/v1/projects/{project_id}/milestones")
    assert response.status_code == 200, response.text
    return response.json()["total"]


# --- A1: phases are anchored to UTC today and the target date --------------------------------


def test_a1_phases_are_anchored_to_utc_today_and_target(owner: Account):
    project = owner.new_project("Alpha plan")
    data = proposal(owner, project["id"], target_date=day(90))

    assert data["kind"] == "proposal"
    assert data["project_id"] == project["id"] and data["project_name"] == "Alpha plan"
    assert data["goal_type"] == "paper_submission"
    assert data["today"] == today().isoformat()
    assert data["target_date"] == day(90)
    assert data["total_days"] == 90 and data["horizon_days"] == 365
    assert data["saturated"] is False and data["saturation_reason_zh"] is None
    assert "草案" in data["disclaimer_zh"] and "floor" in data["basis_zh"]

    phases = data["phases"]
    assert len(phases) == 4
    assert phases[0]["start_date"] == data["today"]
    assert phases[-1]["due_date"] == data["target_date"]
    for phase in phases:
        assert phase["start_date"] <= phase["due_date"]
        assert data["today"] <= phase["due_date"] <= data["target_date"]
        assert phase["rationale_zh"]
    assert [phase["due_date"] for phase in phases] == sorted(
        phase["due_date"] for phase in phases
    )

    assert len(data["milestones"]) == 4 and len(data["tasks"]) == 8
    for item in (*data["milestones"], *data["tasks"]):
        assert data["today"] <= item["due_date"] <= data["target_date"]
    assert data["milestones"][-1]["due_date"] == data["target_date"]


# --- A2: target bounds, horizon and bounded constraints --------------------------------------


def test_a2_target_must_be_future_and_within_horizon(owner: Account):
    project = owner.new_project()["id"]

    past = propose(owner, project, target_date=day(-1))
    assert past.status_code == 422 and error_code(past) == "goal_target_not_future"
    assert past.json()["error"]["details"]["today"] == today().isoformat()

    same_day = propose(owner, project, target_date=day(0))
    assert same_day.status_code == 422 and error_code(same_day) == "goal_target_not_future"

    far = propose(owner, project, target_date=day(366))
    assert far.status_code == 422 and error_code(far) == "goal_target_out_of_horizon"
    details = far.json()["error"]["details"]
    assert details["horizon_days"] == 365
    assert details["latest_target_date"] == day(365)

    assert propose(owner, project, target_date=day(365)).status_code == 200

    unknown = propose(owner, project, goal_type="not_a_goal")
    assert unknown.status_code == 422 and error_code(unknown) == "validation_error"

    too_many = propose(owner, project, constraints=[f"c{item}" for item in range(11)])
    assert too_many.status_code == 422
    too_long = propose(owner, project, constraints=["x" * 201])
    assert too_long.status_code == 422
    blank = propose(owner, project, constraints=["   "])
    assert blank.status_code == 422

    kept = proposal(owner, project, constraints=[" 仅使用公开数据 ", " 不新增标注 "])
    assert kept["constraints"] == ["仅使用公开数据", "不新增标注"]


# --- A3: the date rule is deterministic and nothing is stored --------------------------------


def test_a3_dates_are_deterministic_and_proposal_is_not_stored(owner: Account):
    project = owner.new_project()["id"]
    first = proposal(owner, project, target_date=day(100))
    second = proposal(owner, project, target_date=day(100))

    # 100 days: boundaries fall on 20, 45, 75 and 100 days from today, without rounding.
    assert [phase["due_date"] for phase in first["phases"]] == [
        day(20),
        day(45),
        day(75),
        day(100),
    ]
    assert [phase["start_date"] for phase in first["phases"]] == [
        day(0),
        day(20),
        day(45),
        day(75),
    ]
    assert first["phases"] == second["phases"]
    assert first["milestones"] == second["milestones"]
    assert first["tasks"] == second["tasks"]
    generated = datetime.fromisoformat(first["generated_at"].replace("Z", "+00:00"))
    assert generated.tzinfo is not None
    assert task_count(owner, project) == 0
    assert milestone_count(owner, project) == 0


# --- A4: a short target is labelled as saturated, still deterministic ------------------------


def test_a4_saturated_plan_is_labelled_as_a_proposal(owner: Account):
    project = owner.new_project()["id"]
    short = proposal(owner, project, target_date=day(5))
    assert short["saturated"] is True
    assert "14" in short["saturation_reason_zh"]
    assert "草案" in short["saturation_reason_zh"]
    assert short["phases"][-1]["due_date"] == day(5)
    assert [phase["due_date"] for phase in short["phases"]] == sorted(
        phase["due_date"] for phase in short["phases"]
    )

    boundary = proposal(owner, project, target_date=day(14))
    assert boundary["saturated"] is False and boundary["saturation_reason_zh"] is None


# --- A5: real project context only; viewers read; archived is rejected -----------------------


def test_a5_proposal_uses_only_real_project_context_and_permissions(owner: Account):
    project = owner.new_project("Mine ALPHA")
    outsider = sign_up()
    secret = outsider.new_project("SECRET project")["id"]
    outsider.client.post(
        f"/api/v1/projects/{secret}/tasks", json={"title": "SECRET-TASK"}
    )
    viewer = add_member(owner, "viewer")
    assert propose(viewer, project["id"]).status_code == 200
    assert propose(outsider, project["id"]).status_code == 404

    body = str(proposal(owner, project["id"]))
    assert "Mine ALPHA" in body and "SECRET" not in body

    archive(owner, project["id"])
    rejected = propose(owner, project["id"])
    assert rejected.status_code == 409 and error_code(rejected) == "project_archived"


# --- A6: every goal type has an acyclic, client-creatable template ---------------------------


def test_a6_all_goal_types_have_ordered_acyclic_dependencies(owner: Account):
    for goal_type in GOAL_TYPES:
        project = owner.new_project(goal_type)["id"]
        data = proposal(owner, project, goal_type=goal_type, target_date=day(120))
        task_ids = [item["client_id"] for item in data["tasks"]]
        milestone_ids = [item["client_id"] for item in data["milestones"]]
        assert len(task_ids) == len(set(task_ids)) >= 6
        assert len(milestone_ids) == len(set(milestone_ids)) >= 4
        seen: set[str] = set()
        for item in data["tasks"]:
            assert item["priority"] in ("low", "normal", "high")
            for dependency in item["dependency_client_ids"]:
                # A dependency always appears earlier, so a client can create tasks in order.
                assert dependency in task_ids and dependency != item["client_id"]
                assert dependency in seen
            seen.add(item["client_id"])
        assert data["saturated"] is False
