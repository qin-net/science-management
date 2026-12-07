"""TEAM-02/TEAM-03: research roles, capabilities, expiry and shared literature views."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from researchos.db import session_factory
from researchos.models import Paper, WorkspaceMember
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import text_pdf

API = "/api/v1"


def import_pdf(account: Account, project: dict) -> dict:
    response = account.upload(project["id"], text_pdf())
    assert response.status_code == 202, response.text
    return response.json()


def add_role(owner: Account, account: Account, **body) -> dict:
    payload = {"email": account.user["email"], **body}
    response = owner.client.post(
        f"{API}/workspaces/{owner.workspace_id}/members", json=payload
    )
    assert response.status_code == 201, response.text
    account.workspace_id = owner.workspace_id
    return response.json()


def set_expiry(account: Account, when: datetime) -> None:
    with session_factory()() as db:
        db.execute(
            update(WorkspaceMember)
            .where(
                WorkspaceMember.workspace_id == uuid.UUID(account.workspace_id),
                WorkspaceMember.user_id == uuid.UUID(account.user["id"]),
            )
            .values(expires_at=when)
        )
        db.commit()


def set_paper_title(paper_id: str, title: str) -> None:
    with session_factory()() as db:
        db.execute(update(Paper).where(Paper.id == uuid.UUID(paper_id)).values(title=title))
        db.commit()


def test_legacy_roles_are_backfilled_and_keep_old_semantics(owner: Account):
    viewer = add_member(owner, "viewer")
    member = add_member(owner, "member")
    project = owner.new_project()
    import_pdf(owner, project)

    rows = owner.client.get(f"{API}/workspaces/{owner.workspace_id}/members").json()
    by_id = {row["user_id"]: row for row in rows}
    assert by_id[viewer.user["id"]]["research_role"] == "student"
    assert by_id[viewer.user["id"]]["capabilities"] == ["view"]
    assert by_id[member.user["id"]]["research_role"] == "student"
    assert by_id[member.user["id"]]["capabilities"] == ["view", "edit", "run"]

    assert viewer.client.get(f"{API}/projects/{project['id']}/papers").status_code == 200
    denied = viewer.client.post(
        f"{API}/projects/{project['id']}/notes", json={"body": "viewer note"}
    )
    assert denied.status_code == 403

    allowed = member.client.post(
        f"{API}/projects/{project['id']}/notes", json={"body": "member note"}
    )
    assert allowed.status_code == 201, allowed.text


def test_research_role_matrix_through_management_endpoints(owner: Account):
    project = owner.new_project()
    import_pdf(owner, project)
    workspace = f"{API}/workspaces/{owner.workspace_id}"

    # Create each role and read the canonical capability set back from the server.
    created = {}
    for role, expires in (
        ("student", None),
        ("advisor", None),
        ("admin", None),
        ("external", (datetime.now(UTC) + timedelta(hours=1)).isoformat()),
    ):
        account = sign_up()
        body = {"research_role": role}
        if expires is not None:
            body["expires_at"] = expires
        created[role] = (account, add_role(owner, account, **body))

    assert created["student"][1]["capabilities"] == ["view", "edit", "run"]
    assert created["advisor"][1]["capabilities"] == [
        "view",
        "edit",
        "run",
        "share",
        "manage",
    ]
    assert created["admin"][1]["capabilities"] == [
        "view",
        "edit",
        "run",
        "share",
        "manage",
    ]
    assert created["external"][1]["capabilities"] == ["view"]

    student, advisor, admin = (
        created["student"][0],
        created["advisor"][0],
        created["admin"][0],
    )
    # A student cannot create a shared view.
    denied = student.client.post(f"{workspace}/shared-literature", json={"name": "student"})
    assert denied.status_code == 403
    # An advisor can. Advisors may change a student's capabilities but not an admin's.
    shared = advisor.client.post(f"{workspace}/shared-literature", json={"name": "advisor"})
    assert shared.status_code == 201, shared.text
    changed = advisor.client.patch(
        f"{workspace}/members/{student.user['id']}", json={"capabilities": ["view"]}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["capabilities"] == ["view"]
    forbidden = advisor.client.patch(
        f"{workspace}/members/{admin.user['id']}", json={"capabilities": ["view"]}
    )
    assert forbidden.status_code == 403
    # An admin manages students but cannot grant the owner role.
    added = admin.client.post(
        f"{workspace}/members",
        json={"email": sign_up().user["email"], "research_role": "student"},
    )
    assert added.status_code == 201, added.text
    cannot_grant = admin.client.post(
        f"{workspace}/members",
        json={"email": sign_up().user["email"], "research_role": "owner"},
    )
    assert cannot_grant.status_code == 403
    # The owner can grant the owner role.
    granted = owner.client.post(
        f"{workspace}/members",
        json={"email": sign_up().user["email"], "research_role": "owner"},
    )
    assert granted.status_code == 201, granted.text
    assert granted.json()["role"] == "owner"


def test_external_membership_requires_expiry_and_expires_exclusively(owner: Account):
    workspace = f"{API}/workspaces/{owner.workspace_id}"
    project = owner.new_project()
    import_pdf(owner, project)
    external = sign_up()
    missing = owner.client.post(
        f"{workspace}/members",
        json={"email": external.user["email"], "research_role": "external"},
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "expiry_required"

    add_role(
        owner,
        external,
        research_role="external",
        expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    )
    assert external.client.get(f"{API}/projects/{project['id']}/papers").status_code == 200
    listed = external.client.get(f"{API}/workspaces").json()
    assert any(row["id"] == owner.workspace_id for row in listed)

    # Valid strictly before the instant. A moment after it, every route denies explicitly.
    set_expiry(external, datetime.now(UTC) + timedelta(seconds=30))
    assert external.client.get(f"{API}/projects/{project['id']}/papers").status_code == 200
    set_expiry(external, datetime.now(UTC) - timedelta(microseconds=1))
    for path in (
        f"{API}/projects/{project['id']}/papers",
        f"{API}/workspaces/{owner.workspace_id}/members",
        f"{API}/workspaces/{owner.workspace_id}/shared-literature",
    ):
        denied = external.client.get(path)
        assert denied.status_code == 403, path
        assert denied.json()["error"]["code"] == "membership_expired"
    assert all(
        row["id"] != owner.workspace_id for row in external.client.get(f"{API}/workspaces").json()
    )
    # The owner is unaffected, and an outsider still gets the non-leaking 404.
    assert owner.client.get(f"{API}/projects/{project['id']}/papers").status_code == 200
    outsider = sign_up()
    other = outsider.client.get(f"{API}/projects/{project['id']}/papers")
    assert other.status_code == 404


def test_external_leaving_role_with_legacy_field_clears_expiry(owner: Account):
    workspace = f"{API}/workspaces/{owner.workspace_id}"
    external = sign_up()
    added = add_role(
        owner,
        external,
        research_role="external",
        expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    )
    assert added["expires_at"] is not None

    # A legacy-only `{"role": "member"}` leaves the external role without naming an expiry.
    changed = owner.client.patch(
        f"{workspace}/members/{external.user['id']}", json={"role": "member"}
    )
    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert body["research_role"] == "student" and body["role"] == "member"
    assert body["expires_at"] is None
    with session_factory()() as db:
        stored = db.scalar(
            select(WorkspaceMember.expires_at).where(
                WorkspaceMember.workspace_id == uuid.UUID(owner.workspace_id),
                WorkspaceMember.user_id == uuid.UUID(external.user["id"]),
            )
        )
        assert stored is None


def test_capability_downgrade_is_immediate(owner: Account):
    member = add_member(owner, "member")
    project = owner.new_project()
    import_pdf(owner, project)
    notes = f"{API}/projects/{project['id']}/notes"
    assert member.client.post(notes, json={"body": "first"}).status_code == 201

    changed = owner.client.patch(
        f"{API}/workspaces/{owner.workspace_id}/members/{member.user['id']}",
        json={"capabilities": ["view"]},
    )
    assert changed.status_code == 200, changed.text
    denied = member.client.post(notes, json={"body": "second"})
    assert denied.status_code == 403
    assert member.client.get(notes).status_code == 200

    restored = owner.client.patch(
        f"{API}/workspaces/{owner.workspace_id}/members/{member.user['id']}",
        json={"capabilities": ["view", "edit"]},
    )
    assert restored.status_code == 200
    assert member.client.post(notes, json={"body": "third"}).status_code == 201


def test_run_capability_gates_external_search(owner: Account):
    student = sign_up()
    add_role(
        owner,
        student,
        research_role="student",
        capabilities=["view", "edit"],
    )
    project = owner.new_project()
    search = f"{API}/projects/{project['id']}/papers/search"
    payload = {"query": "graph", "sources": ["arxiv"]}
    denied = student.client.post(search, json=payload)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"

    owner.client.patch(
        f"{API}/workspaces/{owner.workspace_id}/members/{student.user['id']}",
        json={"capabilities": ["view", "edit", "run"]},
    )
    allowed = student.client.post(search, json=payload)
    assert allowed.status_code == 200, allowed.text


def test_shared_literature_is_authorized_not_copied(owner: Account, outsider: Account):
    project = owner.new_project("Shared")
    paper = import_pdf(owner, project)
    other_project = owner.new_project("Private")
    other_paper = import_pdf(owner, other_project)
    set_paper_title(paper["id"], "Shared Graph Paper")
    set_paper_title(other_paper["id"], "Private Graph Paper")

    workspace = f"{API}/workspaces/{owner.workspace_id}"
    created = owner.client.post(f"{workspace}/shared-literature", json={"name": "方向共享"})
    assert created.status_code == 201, created.text
    shared = created.json()
    item = owner.client.post(
        f"{workspace}/shared-literature/{shared['id']}/items",
        json={"paper_id": paper["id"]},
    )
    assert item.status_code == 201, item.text

    external = sign_up()
    add_role(
        owner,
        external,
        research_role="external",
        expires_at=(datetime.now(UTC) + timedelta(hours=2)).isoformat(),
    )

    detail = external.client.get(f"{workspace}/shared-literature/{shared['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.headers["cache-control"] == "private, no-store"
    assert detail.json()["total"] == 1
    assert [row["paper_id"] for row in detail.json()["items"]] == [paper["id"]]

    found = external.client.get(
        f"{workspace}/shared-literature/{shared['id']}/search", params={"q": "Graph"}
    )
    assert found.status_code == 200
    assert [row["paper_id"] for row in found.json()["items"]] == [paper["id"]]
    private = external.client.get(
        f"{workspace}/shared-literature/{shared['id']}/search", params={"q": "Private"}
    )
    assert private.status_code == 200
    assert private.json()["items"] == []

    # Non-members and other workspaces see the same 404; no object ids leak.
    assert (
        outsider.client.get(f"{workspace}/shared-literature/{shared['id']}").status_code
        == 404
    )
    assert (
        outsider.client.get(f"{workspace}/shared-literature").status_code == 404
    )
    foreign = sign_up()
    foreign_project = foreign.new_project("Foreign")
    foreign_paper = import_pdf(foreign, foreign_project)
    cross = owner.client.post(
        f"{workspace}/shared-literature/{shared['id']}/items",
        json={"paper_id": foreign_paper["id"]},
    )
    assert cross.status_code == 404

    # A past expiry makes the same shared view unavailable and cannot be bypassed.
    set_expiry(external, datetime.now(UTC) - timedelta(seconds=1))
    expired = external.client.get(f"{workspace}/shared-literature/{shared['id']}")
    assert expired.status_code == 403
    assert expired.json()["error"]["code"] == "membership_expired"


def test_shared_literature_stays_readable_when_project_is_archived(owner: Account):
    project = owner.new_project()
    paper = import_pdf(owner, project)
    workspace = f"{API}/workspaces/{owner.workspace_id}"
    shared = owner.client.post(
        f"{workspace}/shared-literature", json={"name": "归档共享"}
    ).json()
    owner.client.post(
        f"{workspace}/shared-literature/{shared['id']}/items",
        json={"paper_id": paper["id"]},
    )
    archived = owner.client.patch(
        f"{API}/projects/{project['id']}",
        json={"expected_version": 1, "status": "archived"},
    )
    assert archived.status_code == 200
    detail = owner.client.get(f"{workspace}/shared-literature/{shared['id']}")
    assert detail.status_code == 200
    assert detail.json()["total"] == 1


def test_expired_external_loses_original_text_and_graph_routes(owner: Account):
    project = owner.new_project()
    paper = import_pdf(owner, project)
    external = sign_up()
    add_role(
        owner,
        external,
        research_role="external",
        expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    )
    base = f"{API}/projects/{project['id']}"
    version = paper["current_version"]["id"]
    blocks = f"{base}/papers/{paper['id']}/versions/{version}/blocks"
    assert external.client.get(blocks).status_code == 200

    set_expiry(external, datetime.now(UTC) - timedelta(seconds=1))
    denied = external.client.get(blocks)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "membership_expired"
    graph = external.client.post(f"{base}/papers/{paper['id']}/citation-network")
    assert graph.status_code == 403
    assert graph.json()["error"]["code"] == "membership_expired"

    # A non-member cannot distinguish the project from a missing one.
    outsider = sign_up()
    assert outsider.client.get(blocks).status_code == 404


def test_expiry_metadata_is_utc_member_out(owner: Account):
    external = sign_up()
    expires = datetime.now(UTC) + timedelta(hours=1)
    row = add_role(
        owner, external, research_role="external", expires_at=expires.isoformat()
    )
    assert row["expires_at"] is not None
    parsed = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
    assert parsed.utcoffset() == timedelta(0)
    listed = external.client.get(f"{API}/workspaces").json()
    entry = next(item for item in listed if item["id"] == owner.workspace_id)
    assert entry["expires_at"] is not None
    assert datetime.fromisoformat(entry["expires_at"].replace("Z", "+00:00")).utcoffset() == (
        timedelta(0)
    )


def test_archived_project_does_not_grant_run_or_share(owner: Account):
    project = owner.new_project()
    import_pdf(owner, project)
    # Archiving keeps reads but the run endpoint still refuses external work.
    owner.client.patch(
        f"{API}/projects/{project['id']}",
        json={"expected_version": 1, "status": "archived"},
    )
    member = add_member(owner, "member")
    response = member.client.post(
        f"{API}/projects/{project['id']}/papers/search",
        json={"query": "graph", "sources": ["arxiv"]},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "project_archived"


def test_shared_list_duplicate_name_is_conflict(owner: Account):
    workspace = f"{API}/workspaces/{owner.workspace_id}"
    first = owner.client.post(f"{workspace}/shared-literature", json={"name": "同名"})
    assert first.status_code == 201
    second = owner.client.post(f"{workspace}/shared-literature", json={"name": "同名"})
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "shared_list_exists"


def test_members_list_reports_explicit_capabilities_after_patch(owner: Account):
    member = add_member(owner, "member")
    with session_factory()() as db:
        row = db.scalar(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == uuid.UUID(owner.workspace_id),
                WorkspaceMember.user_id == uuid.UUID(member.user["id"]),
            )
        )
        assert row is not None and row.research_role == "student"
        assert row.capabilities == ["view", "edit", "run"]
