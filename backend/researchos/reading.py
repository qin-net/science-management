"""Personal PDF reading marks, backed by immutable events outside shared project activity."""

import uuid
from datetime import UTC, timedelta

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from researchos import events
from researchos.models import Paper, PaperVersion, ResearchEvent, utcnow
from researchos.schemas import ReadingCoverage, VersionReadingState

MARKED = "reader.marked_read"
CLEARED = "reader.mark_removed"


def _personal_events(
    workspace_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[ColumnElement[bool], ...]:
    return (
        ResearchEvent.workspace_id == workspace_id,
        ResearchEvent.actor_id == user_id,
        ResearchEvent.project_id.is_(None),
        ResearchEvent.object_type == "paper_version",
        ResearchEvent.event_type.in_((MARKED, CLEARED)),
    )


def _latest(db: Session, version: PaperVersion, user_id: uuid.UUID) -> ResearchEvent | None:
    return db.scalar(
        select(ResearchEvent)
        .where(
            *_personal_events(version.workspace_id, user_id), ResearchEvent.object_id == version.id
        )
        .order_by(ResearchEvent.created_at.desc(), ResearchEvent.id.desc())
        .limit(1)
    )


def _state(version_id: uuid.UUID, event: ResearchEvent | None) -> VersionReadingState:
    read_at = (
        event.created_at.astimezone(UTC)
        if event is not None and event.event_type == MARKED
        else None
    )
    return VersionReadingState(version_id=version_id, read=read_at is not None, read_at=read_at)


def get_state(db: Session, version: PaperVersion, user_id: uuid.UUID) -> VersionReadingState:
    return _state(version.id, _latest(db, version, user_id))


def set_state(
    db: Session, version: PaperVersion, user_id: uuid.UUID, read: bool
) -> VersionReadingState:
    """Change the mark only if needed. The caller holds the paper row lock."""
    previous = _latest(db, version, user_id)
    current = _state(version.id, previous)
    if current.read == read:
        return current
    now = utcnow()
    if previous is not None and now <= previous.created_at:
        now = previous.created_at + timedelta(microseconds=1)
    event = events.record(
        db,
        workspace_id=version.workspace_id,
        # The PDF version establishes project scope. Null keeps personal marks off public feeds.
        project_id=None,
        actor_id=user_id,
        event_type=MARKED if read else CLEARED,
        object_type="paper_version",
        object_id=version.id,
    )
    event.created_at = now
    return _state(version.id, event)


def read_versions(
    db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> set[uuid.UUID]:
    """Current personal reading state as version ids, for topic coverage grouping."""
    latest = (
        select(ResearchEvent.object_id, ResearchEvent.event_type)
        .ext(distinct_on(ResearchEvent.object_id))
        .where(*_personal_events(workspace_id, user_id))
        .order_by(ResearchEvent.object_id, ResearchEvent.created_at.desc(), ResearchEvent.id.desc())
        .subquery()
    )
    return set(
        db.scalars(select(latest.c.object_id).where(latest.c.event_type == MARKED))
    )


def coverage_by_project(
    db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> dict[uuid.UUID, ReadingCoverage]:
    """One grouped projection, with only the most recent personal state on each current PDF."""
    latest = (
        select(ResearchEvent.object_id, ResearchEvent.event_type)
        .ext(distinct_on(ResearchEvent.object_id))
        .where(*_personal_events(workspace_id, user_id))
        .order_by(ResearchEvent.object_id, ResearchEvent.created_at.desc(), ResearchEvent.id.desc())
        .subquery()
    )
    rows = db.execute(
        select(Paper.project_id, func.count(), func.count().filter(latest.c.event_type == MARKED))
        .outerjoin(latest, latest.c.object_id == Paper.current_version_id)
        .where(Paper.workspace_id == workspace_id, Paper.current_version_id.is_not(None))
        .group_by(Paper.project_id)
    )
    return {
        project_id: ReadingCoverage(current_versions=current_versions, read_versions=read_versions)
        for project_id, current_versions, read_versions in rows
    }
