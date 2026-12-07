"""Workspaces and their members. Membership is the permission boundary in P0 (D-008).

TEAM-02 adds a research role, explicit capabilities and an optional UTC expiry on top of
the legacy owner/admin/member/viewer rank. The legacy rank still guards owner changes;
capabilities guard object access. Backfilled defaults keep the old behavior unchanged.
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Response
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos import events, team_roles
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import User, Workspace, WorkspaceMember
from researchos.schemas import MemberIn, MemberOut, RoleIn, WorkspaceIn, WorkspaceOut
from researchos.security import current_user, require_workspace

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

PRIVATE = "private, no-store"


def _capabilities(member: WorkspaceMember) -> list[str]:
    return team_roles.ordered(member.capabilities)


def _member_out(member: WorkspaceMember, user: User) -> MemberOut:
    return MemberOut(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=member.role,
        research_role=member.research_role,
        capabilities=_capabilities(member),
        expires_at=member.expires_at,
    )


def _lock_owners(db: Session, workspace_id: uuid.UUID) -> list[WorkspaceMember]:
    """Serialize owner changes, so two owners cannot demote each other at the same time."""
    return list(
        db.scalars(
            select(WorkspaceMember)
            .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == "owner")
            .with_for_update()
        )
    )


def _load_member(db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID) -> WorkspaceMember:
    member = db.get(WorkspaceMember, (workspace_id, user_id), with_for_update=True)
    if member is None:
        raise not_found("member")
    return member


def _management_actor(
    db: Session, user: User, workspace_id: uuid.UUID
) -> WorkspaceMember:
    """Return the actor if they may administer this workspace or its students.

    Owners/admins use the legacy rank (preserving TEAM-01). Advisors may manage students
    only, and only when they still hold the manage capability.
    """
    actor = db.get(WorkspaceMember, (workspace_id, user.id))
    if actor is None:
        raise not_found("workspace")
    if team_roles.is_expired(actor):
        raise ApiError(
            403,
            "membership_expired",
            "this external collaboration has expired; ask an owner to extend it",
        )
    if "manage" not in set(actor.capabilities or ()):
        raise ApiError(403, "forbidden", "this action needs the manage capability")
    if actor.role not in {"owner", "admin"} and actor.research_role != "advisor":
        raise ApiError(403, "forbidden", "only an owner, admin or advisor can manage members")
    return actor


def _guard_target(actor: WorkspaceMember, target: WorkspaceMember) -> None:
    if actor.role in {"owner", "admin"}:
        return
    if actor.research_role != "advisor" or target.research_role != "student":
        raise ApiError(403, "forbidden", "advisors may only manage students")
    if actor.user_id == target.user_id:
        raise ApiError(403, "forbidden", "advisors cannot change their own membership")


def _guard_owner_change(
    db: Session, actor_role: str, member: WorkspaceMember, new_role: str | None
) -> None:
    if (member.role == "owner" or new_role == "owner") and actor_role != "owner":
        raise ApiError(403, "forbidden", "only an owner can grant or remove the owner role")
    if member.role == "owner" and new_role != "owner":
        owners = _lock_owners(db, member.workspace_id)
        if len(owners) == 1:
            raise ApiError(409, "last_owner", "a workspace must keep at least one owner")


def _assignment(
    actor: WorkspaceMember,
    *,
    research_role: str,
    legacy_hint: str | None,
    capabilities: list[str] | None,
    expires_at: datetime | None,
) -> tuple[str, str, list[str], datetime | None]:
    """Validate a research-role assignment and return (research_role, legacy, caps, expiry)."""
    try:
        caps = team_roles.normalize_capabilities(capabilities, research_role)
    except ValueError as error:
        raise ApiError(422, "invalid_capabilities", str(error)) from error

    allowed_legacy = team_roles.ALLOWED_LEGACY_ROLES[research_role]
    if legacy_hint is not None and legacy_hint not in allowed_legacy:
        raise ApiError(
            422,
            "invalid_role_combination",
            f"{research_role} cannot use the legacy role {legacy_hint}",
        )

    privileged = actor.role in {"owner", "admin"}
    if not privileged:
        if research_role != "student":
            raise ApiError(403, "forbidden", "advisors may only assign the student role")
        if set(caps) - {"view", "edit", "run"}:
            raise ApiError(
                403, "forbidden", "advisors may only grant view, edit and run"
            )
        if expires_at is not None:
            raise ApiError(403, "forbidden", "advisors cannot set an expiry")
    elif actor.role == "admin" and research_role == "owner":
        raise ApiError(403, "forbidden", "only an owner can grant the owner role")

    if team_roles.external_requires_expiry(research_role, expires_at):
        raise ApiError(
            422, "expiry_required", "an external collaborator needs an expiry time"
        )

    legacy = team_roles.derive_legacy_role(research_role, caps)
    return research_role, legacy, caps, expires_at


def _research_from_legacy(role: str) -> str:
    return team_roles.LEGACY_TO_RESEARCH[role]


def _record(db: Session, event_type: str, workspace_id, target, actor, payload) -> None:
    events.record(
        db,
        event_type=event_type,
        object_type="workspace_member",
        object_id=target,
        workspace_id=workspace_id,
        project_id=None,
        actor_id=actor,
        payload=payload,
    )


def _assignment_payload(member: WorkspaceMember) -> dict:
    return {
        "role": member.role,
        "research_role": member.research_role,
        "capabilities": _capabilities(member),
        "expires_at": member.expires_at.isoformat() if member.expires_at else None,
    }


@router.get("", response_model=list[WorkspaceOut])
def list_workspaces(
    user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[WorkspaceOut]:
    rows = db.execute(
        select(
            Workspace,
            WorkspaceMember.role,
            WorkspaceMember.research_role,
            WorkspaceMember.capabilities,
            WorkspaceMember.expires_at,
        )
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(
            WorkspaceMember.user_id == user.id,
            or_(
                WorkspaceMember.expires_at.is_(None),
                WorkspaceMember.expires_at > datetime.now(UTC),
            ),
        )
        .order_by(Workspace.created_at)
    )
    return [
        WorkspaceOut(
            id=workspace.id,
            name=workspace.name,
            role=role,
            research_role=research_role,
            capabilities=team_roles.ordered(capabilities),
            expires_at=expires_at,
        )
        for workspace, role, research_role, capabilities, expires_at in rows
    ]


@router.post("", status_code=201, response_model=WorkspaceOut)
def create_workspace(
    payload: WorkspaceIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> WorkspaceOut:
    workspace = Workspace(name=payload.name.strip(), created_by=user.id)
    db.add(workspace)
    db.flush()
    db.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=user.id,
            role="owner",
            research_role="owner",
            capabilities=list(team_roles.CAPABILITIES),
        )
    )
    events.record(
        db,
        event_type="workspace.created",
        object_type="workspace",
        object_id=workspace.id,
        workspace_id=workspace.id,
        project_id=None,
        actor_id=user.id,
    )
    db.commit()
    return WorkspaceOut(
        id=workspace.id,
        name=workspace.name,
        role="owner",
        research_role="owner",
        capabilities=list(team_roles.CAPABILITIES),
        expires_at=None,
    )


@router.get("/{workspace_id}/members", response_model=list[MemberOut])
def list_members(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[MemberOut]:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    rows = db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.created_at)
    )
    return [_member_out(member, member_user) for member, member_user in rows]


@router.post("/{workspace_id}/members", status_code=201, response_model=MemberOut)
def add_member(
    workspace_id: uuid.UUID,
    payload: MemberIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MemberOut:
    actor = _management_actor(db, user, workspace_id)
    legacy_hint = payload.role
    if payload.research_role is not None:
        research_role = payload.research_role
    else:
        assert legacy_hint is not None  # MemberIn requires one of the two
        research_role = _research_from_legacy(legacy_hint)
    capabilities = payload.capabilities
    if capabilities is None and payload.research_role is None and legacy_hint is not None:
        capabilities = list(team_roles.LEGACY_CAPABILITIES[legacy_hint])
    research_role, legacy, capabilities, expires_at = _assignment(
        actor,
        research_role=research_role,
        legacy_hint=legacy_hint,
        capabilities=capabilities,
        expires_at=payload.expires_at,
    )

    target = db.scalar(select(User).where(User.email == payload.email.lower()))
    if target is None:
        raise ApiError(404, "user_not_found", "no registered user has this email")
    member = WorkspaceMember(
        workspace_id=workspace_id,
        user_id=target.id,
        role=legacy,
        research_role=research_role,
        capabilities=capabilities,
        expires_at=expires_at,
    )
    db.add(member)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "already_member", "this user is already a member") from exc
    _record(
        db,
        "member.added",
        workspace_id,
        target.id,
        user.id,
        {
            "role": legacy,
            "research_role": research_role,
            "capabilities": capabilities,
            "expires_at": expires_at.isoformat() if expires_at else None,
        },
    )
    db.commit()
    return _member_out(member, target)


@router.patch("/{workspace_id}/members/{user_id}", response_model=MemberOut)
def change_role(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: RoleIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MemberOut:
    actor = _management_actor(db, user, workspace_id)
    member = _load_member(db, workspace_id, user_id)
    _guard_target(actor, member)

    legacy_hint = payload.role
    if payload.research_role is not None:
        research_role = payload.research_role
        capabilities = payload.capabilities
    elif legacy_hint is not None:
        research_role = _research_from_legacy(legacy_hint)
        capabilities = (
            payload.capabilities
            if payload.capabilities is not None
            else list(team_roles.LEGACY_CAPABILITIES[legacy_hint])
        )
    else:
        research_role = member.research_role
        capabilities = payload.capabilities

    explicit_expiry = "expires_at" in payload.model_fields_set
    if explicit_expiry:
        expires_at = payload.expires_at
    elif member.research_role == "external" and research_role != "external":
        # Leaving the external role clears the implicit expiry, whether the caller named the
        # new role with `research_role` or the legacy `role` field.
        expires_at = None
    else:
        expires_at = member.expires_at

    research_role, legacy, capabilities, expires_at = _assignment(
        actor,
        research_role=research_role,
        legacy_hint=legacy_hint,
        capabilities=capabilities,
        expires_at=expires_at,
    )
    _guard_owner_change(db, actor.role, member, legacy)

    previous = _assignment_payload(member)
    member.role = legacy
    member.research_role = research_role
    member.capabilities = capabilities
    member.expires_at = expires_at
    _record(
        db,
        "member.role_changed",
        workspace_id,
        user_id,
        user.id,
        {
            "from": previous,
            "to": _assignment_payload(member),
        },
    )
    db.commit()
    return _member_out(member, db.get_one(User, user_id))


@router.delete("/{workspace_id}/members/{user_id}", status_code=204)
def remove_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    actor = _management_actor(db, user, workspace_id)
    member = _load_member(db, workspace_id, user_id)
    _guard_target(actor, member)
    _guard_owner_change(db, actor.role, member, None)
    payload = _assignment_payload(member)
    db.delete(member)
    _record(db, "member.removed", workspace_id, user_id, user.id, payload)
    db.commit()
