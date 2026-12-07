"""Manually maintained submission deadlines (specs/submission-deadline.md, HOME-11)."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import Project, SubmissionDeadline, User
from researchos.schemas import (
    SubmissionDeadlineCreate,
    SubmissionDeadlineOut,
    SubmissionDeadlinePatch,
    SubmissionDeadlinesPage,
)
from researchos.security import ROLE_RANK, current_user, require_project

router = APIRouter(prefix="/projects/{project_id}/submissions", tags=["submissions"])

LIST_LIMIT = 200
FIELDS = ("venue", "deadline_at", "timezone", "date_source", "verified_at")


def _writable(db: Session, user: User, project_id: uuid.UUID) -> tuple[Project, str]:
    project, role = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project, role


def _load(
    db: Session, project_id: uuid.UUID, submission_id: uuid.UUID, *, lock: bool = False
) -> SubmissionDeadline:
    query = select(SubmissionDeadline).where(
        SubmissionDeadline.id == submission_id,
        SubmissionDeadline.project_id == project_id,
    )
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise not_found("submission deadline")
    return item


def _render(
    project: Project, role: str, items: list[SubmissionDeadline], now: datetime
) -> list[SubmissionDeadlineOut]:
    writable = project.status == "active" and ROLE_RANK[role] >= ROLE_RANK["member"]
    return [
        SubmissionDeadlineOut(
            id=item.id,
            project_id=item.project_id,
            venue=item.venue,
            # Instants leave the API in UTC; the display zone is a separate field.
            deadline_at=item.deadline_at.astimezone(UTC),
            timezone=item.timezone,
            date_source=item.date_source,
            verified_at=item.verified_at.astimezone(UTC) if item.verified_at else None,
            seconds_until=max(0, int((item.deadline_at - now).total_seconds())),
            past=item.deadline_at < now,
            created_by=item.created_by,
            version=item.version,
            editable=writable,
            deletable=writable,
            created_at=item.created_at.astimezone(UTC),
            updated_at=item.updated_at.astimezone(UTC),
        )
        for item in items
    ]


def _snapshot(item: SubmissionDeadline) -> dict:
    return {
        "venue": item.venue,
        "deadline_at": item.deadline_at.astimezone(UTC).isoformat(),
        "timezone": item.timezone,
        "date_source": item.date_source,
        "verified_at": item.verified_at.astimezone(UTC).isoformat() if item.verified_at else None,
        "version": item.version,
    }


def _event(
    db: Session,
    kind: str,
    project: Project,
    item: SubmissionDeadline,
    user: User,
    payload: dict | None = None,
) -> None:
    # Field names only: never the venue or the date-source text. The full state is kept in
    # the snapshot column for the time machine.
    events.record(
        db,
        event_type=f"submission.{kind}",
        object_type="submission",
        object_id=item.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload=payload or {},
        snapshot=_snapshot(item),
    )


@router.get("", response_model=SubmissionDeadlinesPage)
def list_submissions(
    project_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=LIST_LIMIT, ge=1, le=LIST_LIMIT),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SubmissionDeadlinesPage:
    project, role = require_project(db, user, project_id, "viewer")
    total = (
        db.scalar(
            select(func.count())
            .select_from(SubmissionDeadline)
            .where(SubmissionDeadline.project_id == project.id)
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(SubmissionDeadline)
            .where(SubmissionDeadline.project_id == project.id)
            .order_by(
                SubmissionDeadline.deadline_at.desc(),
                SubmissionDeadline.created_at.desc(),
                SubmissionDeadline.id,
            )
            .offset(offset)
            .limit(limit)
        )
    )
    now = datetime.now(UTC)
    return SubmissionDeadlinesPage(items=_render(project, role, rows, now), total=total)


@router.post("", response_model=SubmissionDeadlineOut, status_code=201)
def create_submission(
    project_id: uuid.UUID,
    payload: SubmissionDeadlineCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SubmissionDeadlineOut:
    project, role = _writable(db, user, project_id)
    item = SubmissionDeadline(
        workspace_id=project.workspace_id,
        project_id=project.id,
        venue=payload.venue,
        deadline_at=payload.deadline_at,
        timezone=payload.timezone,
        date_source=payload.date_source,
        verified_at=payload.verified_at,
        created_by=user.id,
        version=1,
    )
    db.add(item)
    db.flush()
    sent = [name for name in FIELDS if name in payload.model_fields_set]
    _event(db, "create", project, item, user, {"changed": sent})
    db.commit()
    db.refresh(item)
    return _render(project, role, [item], datetime.now(UTC))[0]


@router.patch("/{submission_id}", response_model=SubmissionDeadlineOut)
def update_submission(
    project_id: uuid.UUID,
    submission_id: uuid.UUID,
    payload: SubmissionDeadlinePatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SubmissionDeadlineOut:
    project, role = _writable(db, user, project_id)
    item = _load(db, project_id, submission_id, lock=True)
    if item.version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the submission deadline changed since it was loaded",
            {"current_version": item.version},
        )
    values = payload.model_dump(exclude_unset=True)
    changed = []
    for name in FIELDS:
        if name in values and getattr(item, name) != values[name]:
            setattr(item, name, values[name])
            changed.append(name)
    now = datetime.now(UTC)
    if not changed:
        return _render(project, role, [item], now)[0]
    item.version += 1
    _event(db, "update", project, item, user, {"changed": changed})
    db.commit()
    db.refresh(item)
    return _render(project, role, [item], datetime.now(UTC))[0]


@router.delete("/{submission_id}", status_code=204)
def delete_submission(
    project_id: uuid.UUID,
    submission_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    project, _ = _writable(db, user, project_id)
    item = _load(db, project_id, submission_id, lock=True)
    _event(db, "delete", project, item, user)
    db.delete(item)
    db.commit()
