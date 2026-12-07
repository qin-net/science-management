"""Validated project.update path (AUDIT-07, specs/project-update-tool.md U1-U10).

Real PostgreSQL. The fake model and fake literature upstream are never called by this path.
"""

import uuid
from datetime import datetime

from sqlalchemy import text

from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up

BASE = "/api/v1"


def url(project_id: str, tail: str = "") -> str:
    return f"{BASE}/projects/{project_id}{tail}"


def error_code(response) -> str:
    return response.json()["error"]["code"]


def update(account: Account, project_id: str, **body):
    return account.client.post(url(project_id, "/updates"), json=body)


def settings(account: Account, project_id: str):
    return account.client.get(url(project_id, "/update-settings"))


def policy(account: Account, project_id: str, **body):
    return account.client.put(url(project_id, "/update-policy"), json=body)


def proposals(account: Account, project_id: str, **params):
    return account.client.get(url(project_id, "/update-proposals"), params=params)


def create_proposal(account: Account, project_id: str, **body):
    return account.client.post(url(project_id, "/update-proposals"), json=body)


def confirm(account: Account, project_id: str, proposal_id: str, version: int):
    return account.client.post(
        url(project_id, f"/update-proposals/{proposal_id}/confirm"),
        json={"expected_version": version},
    )


def reject(account: Account, project_id: str, proposal_id: str, reason: str | None = None):
    return account.client.post(
        url(project_id, f"/update-proposals/{proposal_id}/reject"),
        json={"reason": reason},
    )


def project_row(account: Account, project_id: str) -> dict:
    response = account.client.get(url(project_id))
    assert response.status_code == 200, response.text
    return response.json()


def events(account: Account, project_id: str) -> list[dict]:
    response = account.client.get(url(project_id, "/events?limit=200"))
    assert response.status_code == 200, response.text
    return response.json()


def event_of_type(account: Account, project_id: str, event_type: str) -> dict:
    found = [item for item in events(account, project_id) if item["event_type"] == event_type]
    assert found, f"missing {event_type}"
    return found[0]


def task_count() -> int:
    with get_engine().connect() as conn:
        return conn.execute(text("SELECT count(*) FROM tasks")).scalar_one()


def run_count() -> int:
    with get_engine().connect() as conn:
        return conn.execute(text("SELECT count(*) FROM experiment_runs")).scalar_one()


# --- U1: permissions and visibility --------------------------------------------------------


def test_u1_member_writes_viewer_reads_outsider_is_404(owner):
    project = owner.new_project()
    viewer = add_member(owner, "viewer")
    outsider = sign_up()

    assert settings(viewer, project["id"]).status_code == 200
    assert proposals(viewer, project["id"]).status_code == 200

    denied = update(
        viewer,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary="viewer cannot write",
    )
    assert denied.status_code == 403 and error_code(denied) == "forbidden"
    assert (
        create_proposal(
            viewer,
            project["id"],
            action="update_goal",
            expected_version=project["version"],
            goal="x",
        ).status_code
        == 403
    )
    assert (
        policy(
            viewer,
            project["id"],
            expected_version=project["version"],
            auto_summary=True,
            auto_tasks=True,
            require_confirmation=["goal", "sharing", "paid_experiment", "archive", "delete"],
        ).status_code
        == 403
    )

    for call in (
        settings(outsider, project["id"]),
        proposals(outsider, project["id"]),
        update(
            outsider,
            project["id"],
            action="update_summary",
            expected_version=project["version"],
            summary="x",
        ),
        policy(
            outsider,
            project["id"],
            expected_version=project["version"],
            auto_summary=False,
            auto_tasks=False,
            require_confirmation=["goal", "sharing", "paid_experiment", "archive", "delete"],
        ),
    ):
        assert call.status_code == 404 and error_code(call) == "not_found"

    member = add_member(owner, "member")
    applied = update(
        member,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary="member summary",
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["applied"] is True


# --- U2: optimistic concurrency ------------------------------------------------------------


def test_u2_stale_expected_version_is_409(owner):
    project = owner.new_project()
    first = update(
        owner,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary="one",
    )
    assert first.status_code == 200 and first.json()["project_version"] == project["version"] + 1

    stale = update(
        owner,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary="two",
    )
    assert stale.status_code == 409 and error_code(stale) == "version_conflict"
    assert stale.json()["error"]["details"]["current_version"] == project["version"] + 1
    assert settings(owner, project["id"]).json()["summary"] == "one"


# --- U3: direct summary, statistics, before/after payload ----------------------------------


def test_u3_direct_summary_and_statistics_record_bounded_before_after(owner):
    project = owner.new_project()
    created_event = event_of_type(owner, project["id"], "project.created")
    long_summary = "摘" * 600

    applied = update(
        owner,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary=long_summary,
        description="背景说明",
        source_event_id=created_event["id"],
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["applied"] is True
    assert body["changes"]["summary"]["before"] == ""
    assert len(body["changes"]["summary"]["after"]) == 500

    saved = settings(owner, project["id"])
    assert saved.status_code == 200
    assert saved.json()["summary"] == long_summary
    assert saved.json()["description"] == "背景说明"

    recorded = event_of_type(owner, project["id"], "project.update_applied")
    assert recorded["actor_id"] == owner.user["id"]
    assert recorded["payload"]["source_event_id"] == created_event["id"]
    assert recorded["payload"]["action"] == "update_summary"
    assert len(recorded["payload"]["changes"]["summary"]["after"]) == 500

    stats = update(
        owner,
        project["id"],
        action="refresh_statistics",
        expected_version=project_row(owner, project["id"])["version"],
    )
    assert stats.status_code == 200, stats.text
    counters = stats.json()["statistics"]
    assert counters["papers"] == 0
    assert set(counters["tasks"]) == {"todo", "doing", "blocked", "done", "cancelled"}


# --- U4: restricted goals become proposals and confirmation re-checks ----------------------


def test_u4_goal_proposal_confirm_rechecks_version_and_applies(owner):
    project = owner.new_project()
    proposed = update(
        owner,
        project["id"],
        action="update_goal",
        expected_version=project["version"],
        goal="新的研究目标",
        note="来源于组会决定",
    )
    assert proposed.status_code == 200, proposed.text
    body = proposed.json()
    assert body["applied"] is False
    assert body["proposal"]["status"] == "pending_confirmation"
    assert body["proposal"]["proposed_fields"]["goal"] == "新的研究目标"
    assert body["proposal"]["evidence"]["note"] == "来源于组会决定"
    assert project_row(owner, project["id"])["goal"] == ""

    # An unrelated change after proposal creation makes the old version stale.
    bumped = update(
        owner,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary="并发修改",
    )
    assert bumped.status_code == 200
    stale = confirm(owner, project["id"], body["proposal"]["id"], project["version"])
    assert stale.status_code == 409 and error_code(stale) == "version_conflict"

    current = project_row(owner, project["id"])["version"]
    applied = confirm(owner, project["id"], body["proposal"]["id"], current)
    assert applied.status_code == 200, applied.text
    confirmed = applied.json()
    assert confirmed["applied"] is True
    assert confirmed["changes"]["goal"]["after"] == "新的研究目标"
    assert project_row(owner, project["id"])["goal"] == "新的研究目标"
    assert confirmed["proposal"]["status"] == "confirmed"

    rejected_candidate = update(
        owner,
        project["id"],
        action="update_goal",
        expected_version=project_row(owner, project["id"])["version"],
        goal="不会应用的目标",
    ).json()["proposal"]
    refused = reject(owner, project["id"], rejected_candidate["id"], "暂不调整")
    assert refused.status_code == 200, refused.text
    assert refused.json()["status"] == "rejected"
    assert project_row(owner, project["id"])["goal"] == "新的研究目标"


# --- U5: paid experiment, sharing and delete are never executed ----------------------------


def test_u5_restricted_actions_are_validated_but_not_executed(owner):
    project = owner.new_project()
    before_runs = run_count()
    experiment = {
        "action": "start_paid_experiment",
        "expected_version": project["version"],
        "experiment": {
            "name": "探索性训练",
            "provider": "example-gpu",
            "budget_cents": 5000,
            "protocol": "固定随机种子",
        },
    }
    proposed = update(owner, project["id"], **experiment)
    assert proposed.status_code == 200, proposed.text
    proposal = proposed.json()["proposal"]
    assert proposal["status"] == "pending_confirmation"

    version = project_row(owner, project["id"])["version"]
    confirmed = confirm(owner, project["id"], proposal["id"], version)
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["applied"] is False
    assert body["proposal"]["status"] == "confirmed"
    assert "付费" in body["proposal"]["effect_zh"]
    assert run_count() == before_runs

    sharing = update(
        owner,
        project["id"],
        action="widen_sharing",
        expected_version=project_row(owner, project["id"])["version"],
        sharing_scope="workspace",
    ).json()["proposal"]
    sharing_done = confirm(
        owner, project["id"], sharing["id"], project_row(owner, project["id"])["version"]
    )
    assert sharing_done.status_code == 200
    assert sharing_done.json()["applied"] is False

    delete = update(
        owner,
        project["id"],
        action="delete_project",
        expected_version=project_row(owner, project["id"])["version"],
    ).json()["proposal"]
    delete_done = confirm(
        owner, project["id"], delete["id"], project_row(owner, project["id"])["version"]
    )
    assert delete_done.status_code == 200
    assert delete_done.json()["applied"] is False
    assert owner.client.get(url(project["id"])).status_code == 200


# --- U6: idempotent task creation ----------------------------------------------------------


def test_u6_tasks_are_idempotent_on_client_key(owner):
    project = owner.new_project()
    task_body = {
        "action": "create_tasks",
        "expected_version": project["version"],
        "tasks": [
            {
                "idempotency_key": "task-key-0001",
                "title": "整理实验记录",
                "priority": "high",
            },
            {
                "idempotency_key": "task-key-0002",
                "title": "补充对照实验",
            },
        ],
    }

    # Conservative default: task creation yields a proposal, not a silent write.
    proposed = update(owner, project["id"], **task_body)
    assert proposed.status_code == 200, proposed.text
    assert proposed.json()["applied"] is False
    assert task_count() == 0
    proposal = proposed.json()["proposal"]

    confirmed = confirm(
        owner, project["id"], proposal["id"], project_row(owner, project["id"])["version"]
    )
    assert confirmed.status_code == 200, confirmed.text
    created = confirmed.json()["tasks"]
    assert [item["created"] for item in created] == [True, True]
    assert task_count() == 2

    policy_response = policy(
        owner,
        project["id"],
        expected_version=project_row(owner, project["id"])["version"],
        auto_summary=True,
        auto_tasks=True,
        require_confirmation=["goal", "sharing", "paid_experiment", "archive", "delete"],
    )
    assert policy_response.status_code == 200, policy_response.text

    direct = update(
        owner,
        project["id"],
        action="create_tasks",
        expected_version=project_row(owner, project["id"])["version"],
        tasks=[{"idempotency_key": "task-key-0003", "title": "写周报"}],
    )
    assert direct.status_code == 200, direct.text
    assert direct.json()["tasks"][0]["created"] is True
    assert direct.json()["project_version"] == project["version"] + 3

    retry = update(
        owner,
        project["id"],
        action="create_tasks",
        expected_version=project_row(owner, project["id"])["version"],
        tasks=[
            {"idempotency_key": "task-key-0003", "title": "写周报"},
            {"idempotency_key": "task-key-0004", "title": "新任务"},
        ],
    )
    assert retry.status_code == 200, retry.text
    retried = retry.json()["tasks"]
    assert [item["created"] for item in retried] == [False, True]
    assert task_count() == 4


# --- U7: archived projects are read-only ---------------------------------------------------


def test_u7_archived_project_rejects_every_update_write(owner):
    project = owner.new_project()
    proposal = update(
        owner,
        project["id"],
        action="update_goal",
        expected_version=project["version"],
        goal="before archive",
    ).json()["proposal"]
    version = project_row(owner, project["id"])["version"]
    archived = owner.client.patch(
        url(project["id"]), json={"status": "archived", "expected_version": version}
    )
    assert archived.status_code == 200, archived.text

    read = settings(owner, project["id"])
    assert read.status_code == 200 and read.json()["read_only"] is True
    assert proposals(owner, project["id"]).status_code == 200

    current = project_row(owner, project["id"])["version"]
    for call in (
        update(
            owner,
            project["id"],
            action="update_summary",
            expected_version=current,
            summary="x",
        ),
        update(
            owner,
            project["id"],
            action="update_goal",
            expected_version=current,
            goal="y",
        ),
        create_proposal(
            owner,
            project["id"],
            action="update_goal",
            expected_version=current,
            goal="z",
        ),
        confirm(owner, project["id"], proposal["id"], current),
        reject(owner, project["id"], proposal["id"]),
        policy(
            owner,
            project["id"],
            expected_version=current,
            auto_summary=False,
            auto_tasks=False,
            require_confirmation=["goal", "sharing", "paid_experiment", "archive", "delete"],
        ),
    ):
        assert call.status_code == 409 and error_code(call) == "project_archived"


# --- U8: policy defaults and non-widening --------------------------------------------------


def test_u8_policy_default_is_conservative_and_cannot_drop_restricted_actions(owner):
    project = owner.new_project()
    default = settings(owner, project["id"]).json()
    assert default["policy_default"] is True
    assert default["update_policy"] == {
        "auto_summary": True,
        "auto_tasks": False,
        "require_confirmation": [
            "goal",
            "sharing",
            "paid_experiment",
            "archive",
            "delete",
        ],
    }

    missing = policy(
        owner,
        project["id"],
        expected_version=project["version"],
        auto_summary=True,
        auto_tasks=True,
        require_confirmation=["goal", "sharing", "paid_experiment"],
    )
    assert missing.status_code == 422 and error_code(missing) == "validation_error"

    unknown = owner.client.put(
        url(project["id"], "/update-policy"),
        json={
            "expected_version": project["version"],
            "auto_summary": True,
            "auto_tasks": True,
            "auto_goal": True,
            "require_confirmation": ["goal", "sharing", "paid_experiment", "archive", "delete"],
        },
    )
    assert unknown.status_code == 422 and error_code(unknown) == "validation_error"

    saved = policy(
        owner,
        project["id"],
        expected_version=project["version"],
        auto_summary=False,
        auto_tasks=True,
        require_confirmation=["delete", "archive", "paid_experiment", "sharing", "goal"],
    )
    assert saved.status_code == 200, saved.text
    stored = saved.json()
    assert stored["policy_default"] is False
    assert stored["update_policy"]["auto_tasks"] is True
    assert stored["update_policy"]["require_confirmation"] == [
        "goal",
        "sharing",
        "paid_experiment",
        "archive",
        "delete",
    ]


# --- U9: bounds, restricted content and source validation ----------------------------------


def test_u9_bounds_secrets_and_source_events_are_rejected(owner):
    project = owner.new_project()
    other = owner.new_project("Other")
    other_event = event_of_type(owner, other["id"], "project.created")

    too_long = update(
        owner,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary="x" * 2001,
    )
    assert too_long.status_code == 422 and error_code(too_long) == "validation_error"

    secret = update(
        owner,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        # Split so the repository secret scan does not flag this deliberate fixture.
        summary="token sk-ant-api03-" + "abcdefghijklmnopqrstuvwxyz",
    )
    assert secret.status_code == 422 and error_code(secret) == "restricted_content"

    foreign_source = update(
        owner,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary="x",
        source_event_id=other_event["id"],
    )
    assert foreign_source.status_code == 422
    assert error_code(foreign_source) == "invalid_source_event"

    unknown_source = update(
        owner,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary="x",
        source_event_id=str(uuid.uuid4()),
    )
    assert unknown_source.status_code == 422
    assert error_code(unknown_source) == "invalid_source_event"

    duplicate_keys = update(
        owner,
        project["id"],
        action="create_tasks",
        expected_version=project["version"],
        tasks=[
            {"idempotency_key": "same-key-0001", "title": "a"},
            {"idempotency_key": "same-key-0001", "title": "b"},
        ],
    )
    assert duplicate_keys.status_code == 422 and error_code(duplicate_keys) == "validation_error"

    mixed_action = update(
        owner,
        project["id"],
        action="update_summary",
        expected_version=project["version"],
        summary="x",
        goal="smuggled",
    )
    assert mixed_action.status_code == 422 and error_code(mixed_action) == "validation_error"


# --- U10: private headers and UTC instants -------------------------------------------------


def test_u10_responses_are_private_and_instants_are_utc(owner):
    project = owner.new_project()
    listed = proposals(owner, project["id"])
    assert listed.status_code == 200
    assert listed.headers["cache-control"] == "private, no-store"
    assert datetime.fromisoformat(listed.json()["now"]).tzinfo is not None

    read = settings(owner, project["id"])
    assert read.headers["cache-control"] == "private, no-store"

    created = update(
        owner,
        project["id"],
        action="update_goal",
        expected_version=project["version"],
        goal="带截止时间的提议",
    )
    assert created.status_code == 200
    proposal = created.json()["proposal"]
    expires = datetime.fromisoformat(proposal["expires_at"])
    starts = datetime.fromisoformat(proposal["created_at"])
    assert expires.tzinfo is not None and starts.tzinfo is not None
    assert expires > starts
    assert proposal["status"] == "pending_confirmation"

    explicit = create_proposal(
        owner,
        project["id"],
        action="widen_sharing",
        expected_version=project["version"],
        sharing_scope="project_team",
    )
    assert explicit.status_code == 201, explicit.text
    assert explicit.headers["cache-control"] == "private, no-store"
    assert explicit.json()["action"] == "widen_sharing"


def test_u_proposals_are_filtered_before_paging_with_a_true_total(owner):
    project = owner.new_project()
    pid = project["id"]
    for index in range(3):
        made = create_proposal(
            owner,
            pid,
            action="update_goal",
            expected_version=project["version"],
            goal=f"goal {index}",
        )
        assert made.status_code == 201, made.text

    everything = proposals(owner, pid, status="pending_confirmation", limit=100).json()
    assert everything["total"] == 3 and len(everything["items"]) == 3

    page = proposals(owner, pid, status="pending_confirmation", limit=1, offset=1)
    assert page.status_code == 200, page.text
    body = page.json()
    # The status filter is applied in SQL, so older pages cannot hide pending rows.
    assert body["total"] == 3 and len(body["items"]) == 1
    assert body["items"][0]["status"] == "pending_confirmation"

    assert proposals(owner, pid, status="confirmed").json()["total"] == 0
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert proposals(owner, pid, **params).status_code == 422
