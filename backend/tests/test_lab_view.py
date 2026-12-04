"""TEAM-01 dedicated lab view: workspace members, project status, shared resources and load.

Only stored PostgreSQL rows and the local API are used; no model or network request is made.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from researchos.db import session_factory
from researchos.models import (
    ExperimentFlowRun,
    ExperimentFlowVersion,
    ExperimentInputVersion,
    Paper,
    Task,
    User,
)
from tests.conftest import Account, add_member


def lab_view(account: Account, workspace_id: str | None = None, **params):
    return account.client.get(
        f"/api/v1/workspaces/{workspace_id or account.workspace_id}/lab-view", params=params
    )


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    response = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert response.status_code == 200, response.text


def add_task(
    account: Account,
    project_id: str,
    assignee_id: str,
    *,
    status: str = "todo",
    title: str = "Open task",
) -> None:
    with session_factory()() as db:
        db.add(
            Task(
                workspace_id=uuid.UUID(account.workspace_id),
                project_id=uuid.UUID(project_id),
                title=title,
                status=status,
                assignee_id=uuid.UUID(assignee_id),
                created_by=uuid.UUID(account.user["id"]),
                completed_at=datetime.now(UTC) if status == "done" else None,
            )
        )
        db.commit()


def add_flow_run(account: Account, project_id: str, created_by: str, status: str) -> None:
    with session_factory()() as db:
        version = ExperimentFlowVersion(
            project_id=uuid.UUID(project_id),
            created_by=uuid.UUID(created_by),
            version=1,
            title="Synthetic flow",
            checksum="a" * 64,
            node_count=1,
            edge_count=0,
        )
        db.add(version)
        db.flush()
        db.add(
            ExperimentFlowRun(
                project_id=uuid.UUID(project_id),
                flow_version_id=version.id,
                created_by=uuid.UUID(created_by),
                mode="manual",
                status=status,
                attempt=1,
                max_attempts=1,
                budget_seconds=60,
                runner_status="available",
                runner_code="local",
                compiled_job={},
                loop={},
            )
        )
        db.commit()


def add_shared_rows(account: Account, project_id: str) -> None:
    with session_factory()() as db:
        db.add(
            Paper(
                workspace_id=uuid.UUID(account.workspace_id),
                project_id=uuid.UUID(project_id),
                title="Synthetic lab paper",
                created_by=uuid.UUID(account.user["id"]),
            )
        )
        db.add(
            ExperimentInputVersion(
                project_id=uuid.UUID(project_id),
                created_by=uuid.UUID(account.user["id"]),
                kind="dataset",
                name="Benchmark",
                version="v1",
                source="https://example.org/data",
            )
        )
        db.commit()


def test_lab_view_is_visible_to_members_and_hidden_from_outsiders(owner, outsider):
    owner.new_project("Alpha")
    viewer = add_member(owner, "viewer")

    for account in (owner, viewer):
        response = lab_view(account, owner.workspace_id)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        assert response.json()["workspace"]["name"]

    hidden = lab_view(outsider, owner.workspace_id)
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "not_found"


def test_lab_view_empty_workspace_is_explicit(owner):
    data = lab_view(owner).json()
    assert data["summary"] == {
        "members": 1,
        "active_members": 1,
        "external_members": 0,
        "expired_members": 0,
        "projects": 0,
        "active_projects": 0,
        "archived_projects": 0,
        "open_tasks": 0,
        "open_experiments": 0,
    }
    assert data["projects"] == {
        "total": 0,
        "active": 0,
        "archived": 0,
        "items": [],
        "truncated": False,
    }
    assert data["shared_resources"] == {
        "papers": 0,
        "datasets": 0,
        "environments": 0,
        "artifacts": 0,
        "manuscripts": 0,
        "meetings": 0,
    }
    assert data["recent_activity"] == []
    assert [member["research_role"] for member in data["members"]] == ["owner"]


def test_lab_view_counts_projects_and_marks_archived_projects_read_only(owner):
    active = owner.new_project("Active lab")["id"]
    archived = owner.new_project("Archived lab")["id"]
    archive(owner, archived)

    data = lab_view(owner).json()
    assert data["summary"]["projects"] == 2
    assert data["summary"]["active_projects"] == 1
    assert data["summary"]["archived_projects"] == 1
    assert data["projects"]["total"] == 2
    assert {item["id"]: item["read_only"] for item in data["projects"]["items"]} == {
        active: False,
        archived: True,
    }


def test_lab_view_counts_shared_resources_and_member_load(owner):
    active = owner.new_project("Active")["id"]
    archived = owner.new_project("Archived")["id"]
    archive(owner, archived)
    member = add_member(owner, "member")
    add_shared_rows(owner, active)
    add_task(owner, active, member.user["id"])
    add_task(owner, active, member.user["id"], status="doing", title="Second task")
    add_task(owner, active, member.user["id"], status="done", title="Finished task")
    add_task(owner, archived, member.user["id"], title="Archived task")
    add_flow_run(owner, active, member.user["id"], "running")
    add_flow_run(owner, archived, member.user["id"], "queued")

    data = lab_view(owner).json()
    resources = data["shared_resources"]
    assert resources["papers"] == 1
    assert resources["datasets"] == 1
    assert resources["environments"] == 0

    members = {(item["user_id"]): item for item in data["members"]}
    assert members[member.user["id"]]["open_tasks"] == 2
    assert members[member.user["id"]]["open_experiments"] == 1
    assert data["summary"]["open_tasks"] == 2
    assert data["summary"]["open_experiments"] == 1
    assert any(item["project_id"] == active for item in data["recent_activity"])


def test_lab_view_order_and_payload_are_deterministic(owner):
    first = add_member(owner, "member")
    second = add_member(owner, "member")
    with session_factory()() as db:
        for account, name in ((first, "Zeta"), (second, "alpha")):
            user = db.scalar(select(User).where(User.id == uuid.UUID(account.user["id"])))
            user.display_name = name
        db.commit()
    owner.new_project("Alpha")
    owner.new_project("Beta")

    one = lab_view(owner).json()
    two = lab_view(owner).json()
    assert one.pop("generated_at")
    assert two.pop("generated_at")
    assert one == two
    assert [item["display_name"] for item in one["members"]] == ["alpha", "Tester", "Zeta"]
    assert one["recent_activity"]
    assert isinstance(one["recent_activity"][0]["created_at"], str)
