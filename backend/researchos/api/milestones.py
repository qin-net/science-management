"""Project milestones and their immutable revisions."""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import Milestone, MilestoneVersion, Project, User
from researchos.schemas import (
    MilestoneCreate,
    MilestoneOut,
    MilestonePatch,
    MilestonesPage,
    MilestoneTransition,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/milestones", tags=["milestones"])

EDITABLE = ("title", "criteria", "due_date")
TRANSITIONS = {
    "accept": ({"planned"}, "accepted"),
    "reopen": ({"accepted"}, "planned"),
    "archive": ({"planned", "accepted"}, "archived"),
    "restore": ({"archived"}, "planned"),
}


def _render(item: Milestone, revision: MilestoneVersion) -> MilestoneOut:
    return MilestoneOut(
        id=item.id,
        project_id=item.project_id,
        version=revision.version,
        current_version=item.current_version,
        title=revision.title,
        criteria=revision.criteria,
        due_date=revision.due_date,
        state=revision.state,
        verification=revision.verification,
        updated_by=revision.updated_by,
        updated_at=revision.updated_at,
    )


def _milestone(
    db: Session, project_id: uuid.UUID, milestone_id: uuid.UUID, *, lock: bool = False,
) -> Milestone:
    query = select(Milestone).where(
        Milestone.project_id == project_id, Milestone.id == milestone_id
    )
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise not_found("milestone")
    return item


def _expected(db: Session, item: Milestone, expected: int) -> MilestoneVersion:
    if expected != item.current_version:
        raise ApiError(
            409, "version_conflict", "the milestone changed since it was loaded",
            {"current_version": item.current_version},
        )
    return db.get_one(MilestoneVersion, (item.id, item.current_version))


def _save(
    db: Session, project: Project, item: Milestone, user: User, kind: str, fields: dict,
) -> MilestoneOut:
    item.current_version += 1
    db.flush()
    revision = MilestoneVersion(
        milestone_id=item.id, version=item.current_version, updated_by=user.id, **fields
    )
    db.add(revision)
    db.flush()
    events.record(
        db, event_type=f"milestone.{kind}", object_type="milestone", object_id=item.id,
        workspace_id=project.workspace_id, project_id=project.id, actor_id=user.id,
        payload={"version": revision.version, "state": revision.state},
    )
    result = _render(item, revision)
    db.commit()
    return result


@router.get("", response_model=MilestonesPage)
def list_milestones(
    project_id: uuid.UUID,
    included: Literal["active", "all"] = "active",
    limit: int = Query(40, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MilestonesPage:
    require_project(db, user, project_id)
    query = (
        select(Milestone, MilestoneVersion)
        .join(
            MilestoneVersion,
            (MilestoneVersion.milestone_id == Milestone.id)
            & (MilestoneVersion.version == Milestone.current_version),
        )
        .where(Milestone.project_id == project_id)
    )
    if included == "active":
        query = query.where(MilestoneVersion.state != "archived")
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(MilestoneVersion.updated_at.desc(), Milestone.id).offset(offset).limit(limit)
    )
    return MilestonesPage(
        items=[_render(item, revision) for item, revision in rows], total=total,
    )


@router.get("/{milestone_id}", response_model=MilestoneOut)
def get_milestone(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    version: int | None = Query(None, ge=1),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MilestoneOut:
    require_project(db, user, project_id)
    item = _milestone(db, project_id, milestone_id)
    revision = db.get(MilestoneVersion, (item.id, version or item.current_version))
    if revision is None:
        raise not_found("milestone version")
    return _render(item, revision)


@router.post("", response_model=MilestoneOut, status_code=201)
def create_milestone(
    project_id: uuid.UUID,
    payload: MilestoneCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MilestoneOut:
    project = require_writable_project(db, user, project_id)
    item = Milestone(id=uuid.uuid4(), project_id=project.id, current_version=0)
    db.add(item)
    return _save(db, project, item, user, "created", payload.model_dump() | {"state": "planned"})


@router.patch("/{milestone_id}", response_model=MilestoneOut)
def update_milestone(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    payload: MilestonePatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MilestoneOut:
    project = require_writable_project(db, user, project_id)
    item = _milestone(db, project.id, milestone_id, lock=True)
    revision = _expected(db, item, payload.expected_version)
    if revision.state != "planned":
        raise ApiError(409, "milestone_state", "only a planned milestone can be edited")
    before = {key: getattr(revision, key) for key in EDITABLE}
    after = before | payload.model_dump(exclude={"expected_version"}, exclude_unset=True)
    if after == before:
        return _render(item, revision)
    return _save(db, project, item, user, "updated", after | {"state": "planned"})


@router.post("/{milestone_id}/transition", response_model=MilestoneOut)
def transition_milestone(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    payload: MilestoneTransition,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MilestoneOut:
    project = require_writable_project(db, user, project_id)
    item = _milestone(db, project.id, milestone_id, lock=True)
    revision = _expected(db, item, payload.expected_version)
    allowed, new_state = TRANSITIONS[payload.action]
    if revision.state not in allowed:
        raise ApiError(409, "milestone_state", "the milestone cannot make this transition")
    fields = {key: getattr(revision, key) for key in EDITABLE}
    fields.update(state=new_state, verification=payload.verification)
    return _save(db, project, item, user, payload.action, fields)
