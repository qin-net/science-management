"""At-most-once daily dispatch for explicitly enabled literature Radar scopes."""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from researchos.config import get_settings
from researchos.db import session_factory
from researchos.errors import ApiError
from researchos.literature import service
from researchos.models import Project, RadarSubscription, RadarWatch, User, WorkspaceMember, utcnow
from researchos.radar_snapshots import persist_snapshot
from researchos.security import require_writable_project

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=10)


def next_slot(zone: str, minute_of_day: int, now: datetime) -> datetime:
    local = now.astimezone(ZoneInfo(zone))
    target = local.replace(
        hour=minute_of_day // 60, minute=minute_of_day % 60, second=0, microsecond=0
    )
    if target <= local:
        target += timedelta(days=1)
    return target.astimezone(UTC)


def configure(
    db: Session,
    watch_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    enabled: bool,
    timezone: str,
    minute_of_day: int,
) -> RadarSubscription | None:
    row = db.get(RadarSubscription, watch_id, with_for_update=True)
    if row is None:
        if not enabled:
            return None
        row = RadarSubscription(
            watch_id=watch_id, actor_id=actor_id, timezone=timezone, minute_of_day=minute_of_day,
            next_run_at=next_slot(timezone, minute_of_day, utcnow()),
        )
        db.add(row)
    elif (
        (row.next_run_at is not None) != enabled
        or row.timezone != timezone
        or row.minute_of_day != minute_of_day
        or (enabled and row.actor_id != actor_id)
    ):
        row.generation += 1
        row.actor_id = actor_id
        row.timezone = timezone
        row.minute_of_day = minute_of_day
        row.next_run_at = next_slot(timezone, minute_of_day, utcnow()) if enabled else None
        row.lease_until = None
        if row.last_state == "running":
            row.last_state = "skipped"
    db.commit()
    return row


def subscription_view(row: RadarSubscription | None) -> dict | None:
    if row is None:
        return None
    return {
        "enabled": row.next_run_at is not None,
        "timezone": row.timezone,
        "minute_of_day": row.minute_of_day,
        "next_run_at": row.next_run_at.astimezone(UTC) if row.next_run_at is not None else None,
        "last_scheduled_at": (
            row.last_scheduled_at.astimezone(UTC) if row.last_scheduled_at is not None else None
        ),
        "last_state": row.last_state,
    }


@dataclass(frozen=True)
class Claim:
    watch_id: uuid.UUID
    project_id: uuid.UUID
    actor_id: uuid.UUID
    generation: int
    slot: datetime
    scope_key: str
    scope: dict


def _authorized(db: Session, actor_id: uuid.UUID, project_id: uuid.UUID) -> bool:
    actor = db.get(User, actor_id, populate_existing=True)
    if actor is None or not actor.is_active:
        return False
    try:
        require_writable_project(db, actor, project_id)
    except ApiError:
        return False
    return True


def _disable(row: RadarSubscription) -> None:
    row.next_run_at = None
    row.generation += 1
    row.last_state = "skipped"
    row.lease_until = None


def _claim(db: Session, now: datetime) -> tuple[bool, Claim | None]:
    candidate = db.execute(
        select(RadarSubscription, RadarWatch)
        .join(RadarWatch, RadarWatch.id == RadarSubscription.watch_id)
        .where(or_(
            RadarSubscription.lease_until <= now,
            and_(RadarSubscription.next_run_at <= now, RadarSubscription.lease_until.is_(None)),
        ))
        .order_by(RadarSubscription.next_run_at, RadarSubscription.watch_id)
        .limit(1)
        .with_for_update(of=RadarSubscription, skip_locked=True)
    ).one_or_none()
    if candidate is None:
        return False, None
    row, watch = candidate
    if row.lease_until is not None and row.lease_until <= now:
        row.lease_until = None
        row.last_state = "outcome_unknown"
        db.commit()
        return True, None
    if row.next_run_at is None or row.lease_until is not None:
        return False, None
    if not _authorized(db, row.actor_id, watch.project_id):
        _disable(row)
        db.commit()
        return True, None
    claim = Claim(
        watch.id, watch.project_id, row.actor_id, row.generation, row.next_run_at,
        watch.scope_key, watch.scope,
    )
    row.last_scheduled_at = claim.slot
    row.next_run_at = next_slot(row.timezone, row.minute_of_day, now)
    row.lease_until = now + LEASE
    row.last_state = "running"
    db.commit()
    return True, claim


def _claimed(row: RadarSubscription | None, claim: Claim) -> bool:
    return (
        row is not None
        and row.next_run_at is not None
        and row.generation == claim.generation
        and row.last_scheduled_at == claim.slot
        and row.lease_until is not None
        and row.lease_until > utcnow()
    )


def _finish(claim: Claim, state: str, report: dict | None = None) -> None:
    with session_factory()() as db:
        project = db.get(Project, claim.project_id, with_for_update=True)
        row = db.get(RadarSubscription, claim.watch_id, with_for_update=True)
        if project is None or row is None or not _claimed(row, claim):
            return
        # Serialize publication against account deactivation and membership removal or downgrade.
        permitted = db.scalar(
            select(User.id)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(
                User.id == claim.actor_id,
                User.is_active.is_(True),
                WorkspaceMember.workspace_id == project.workspace_id,
                WorkspaceMember.role.in_(("owner", "admin", "member")),
            )
            .with_for_update(read=True, of=(User, WorkspaceMember))
        )
        if project.status != "active" or permitted is None:
            _disable(row)
        else:
            if report is not None:
                snapshot = persist_snapshot(
                    db, claim.project_id, claim.actor_id, claim.scope, claim.scope_key, report,
                    schedule={"at": claim.slot.isoformat()},
                )
                state = "complete" if snapshot.complete else "incomplete"
            row.last_state = state
            row.lease_until = None
        db.commit()


def _dispatch(claim: Claim) -> None:
    settings = get_settings()
    try:
        with session_factory()() as db:
            if not _claimed(db.get(RadarSubscription, claim.watch_id), claim):
                return
            if not _authorized(db, claim.actor_id, claim.project_id):
                db.rollback()
                _finish(claim, "skipped")
                return
            service.charge_user(
                db, claim.actor_id, claim.scope["sources"], settings.search_user_per_minute
            )
            # Quota charging commits. Recheck the current scope before any external request.
            if not _claimed(db.get(RadarSubscription, claim.watch_id), claim):
                return
            if not _authorized(db, claim.actor_id, claim.project_id):
                db.rollback()
                _finish(claim, "skipped")
                return
            db.rollback()
            report = service.search(db, settings, claim.project_id, claim.scope)
    except ApiError as error:
        _finish(claim, "rate_limited" if error.code == "search_rate_limited" else "failed")
    except Exception as error:
        log.warning("scheduled Radar capture failed: %s", type(error).__name__)
        _finish(claim, "failed")
    else:
        _finish(claim, "complete", report)


def run_once() -> bool:
    with session_factory()() as db:
        worked, claim = _claim(db, utcnow())
    if claim is not None:
        _dispatch(claim)
    return worked
