"""Materialize finite wall-clock schedules and find each meeting's effective next occurrence."""

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Uuid, func, literal, select, union_all
from sqlalchemy.orm import Session

from researchos.errors import ApiError
from researchos.models import Meeting, MeetingOccurrence

RULE_FIELDS = frozenset({"starts_at", "timezone", "repeat_weeks", "repeat_until"})


def meeting_zone(name: str | None) -> ZoneInfo | None:
    if name is None:
        return None
    try:
        if name in {"localtime", "posixrules"} or name.startswith(("posix/", "right/")):
            raise ValueError("not an IANA time zone")
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ApiError(422, "meeting_invalid_timezone", "choose a valid IANA time zone") from error


def _wall_time(local: datetime, zone: ZoneInfo) -> datetime | None:
    # Fold 0 denotes the earlier instant at a backwards clock transition. A
    # nonexistent local time does not survive the round trip through UTC.
    instant = local.replace(tzinfo=zone, fold=0).astimezone(UTC)
    return instant if instant.astimezone(zone).replace(tzinfo=None) == local else None


def local_start(local: datetime, zone: ZoneInfo | None) -> datetime:
    if zone is None:
        raise ApiError(422, "meeting_invalid_timezone", "local times require an IANA time zone")
    instant = _wall_time(local, zone)
    if instant is None:
        raise ApiError(422, "meeting_nonexistent_time", "the local clock skips this time")
    if not 2000 <= instant.year <= 2100:
        raise ApiError(422, "meeting_invalid_time", "the UTC year must be between 2000 and 2100")
    return instant


def recurring_starts(
    anchor: datetime, zone: ZoneInfo | None, weeks: int | None, until: date | None,
) -> list[datetime]:
    if weeks is None and until is None:
        return []
    if zone is None or weeks not in (1, 2) or until is None:
        raise ApiError(
            422, "meeting_invalid_recurrence", "weekly schedules require a zone and end date",
        )
    local = anchor.astimezone(zone).replace(tzinfo=None)
    if not 0 <= (until - local.date()).days <= 366 or until.year > 2100:
        raise ApiError(422, "meeting_invalid_recurrence", "the end date must be within 366 days")
    slots = [anchor]
    interval = timedelta(weeks=weeks)
    local += interval
    while local.date() <= until:
        instant = _wall_time(local, zone)
        if instant is not None and instant.year <= 2100:
            slots.append(instant)
        local += interval
    return slots


def reconcile_occurrences(
    db: Session, meeting: Meeting, slots: list[datetime], now: datetime, *, initial: bool = False,
) -> None:
    existing = [] if initial else list(db.scalars(select(MeetingOccurrence).where(
        MeetingOccurrence.meeting_id == meeting.id, MeetingOccurrence.state != "replaced",
    )))
    by_original = {item.original_starts_at: item for item in existing}
    unchanged = set(slots)
    for item in existing:
        if item.starts_at >= now and item.original_starts_at not in unchanged:
            item.state = "replaced"
    occupied = {item.starts_at for item in existing if item.state == "scheduled"}
    new = [slot for slot in slots if slot not in by_original and (initial or slot >= now)]
    if occupied.intersection(new):
        raise ApiError(
            409, "meeting_occurrence_collision", "a moved occurrence already uses that time",
        )
    db.flush()
    db.add_all(MeetingOccurrence(
        meeting_id=meeting.id, original_starts_at=slot, starts_at=slot, state="scheduled",
    ) for slot in new)


def upcoming_occurrences(
    db: Session, meeting_ids: list[uuid.UUID], now: datetime,
) -> dict[uuid.UUID, list[MeetingOccurrence]]:
    if not meeting_ids:
        return {}
    columns = MeetingOccurrence
    ranked = select(columns.id, func.row_number().over(
        partition_by=columns.meeting_id, order_by=(columns.starts_at, columns.id),
    ).label("position")).where(
        columns.meeting_id.in_(meeting_ids), columns.state == "scheduled", columns.starts_at >= now,
    ).subquery()
    rows = db.scalars(select(columns).join(ranked, ranked.c.id == columns.id)
        .where(ranked.c.position <= 6).order_by(columns.starts_at, columns.id))
    results: dict[uuid.UUID, list[MeetingOccurrence]] = defaultdict(list)
    for row in rows:
        results[row.meeting_id].append(row)
    return results


def next_workspace_meeting(
    db: Session, workspace_id: uuid.UUID, projects: set[uuid.UUID], now: datetime,
) -> tuple[Meeting, datetime, uuid.UUID | None] | None:
    if not projects:
        return None
    scope = (
        Meeting.workspace_id == workspace_id, Meeting.project_id.in_(projects),
        Meeting.cancelled_at.is_(None),
    )
    single = select(
        Meeting.id.label("meeting_id"), Meeting.starts_at.label("starts_at"),
        literal(None, type_=Uuid()).label("occurrence_id"),
    ).where(*scope, Meeting.repeat_weeks.is_(None), Meeting.starts_at >= now)
    recurring = select(
        Meeting.id.label("meeting_id"), MeetingOccurrence.starts_at, MeetingOccurrence.id,
    ).join(MeetingOccurrence, MeetingOccurrence.meeting_id == Meeting.id).where(
        *scope, Meeting.repeat_weeks.is_not(None), MeetingOccurrence.state == "scheduled",
        MeetingOccurrence.starts_at >= now,
    )
    candidates = union_all(single, recurring).subquery()
    row = db.execute(select(Meeting, candidates.c.starts_at, candidates.c.occurrence_id)
        .join(candidates, candidates.c.meeting_id == Meeting.id)
        .order_by(candidates.c.starts_at, Meeting.created_at, Meeting.id).limit(1)).first()
    return (row[0], row[1], row[2]) if row else None
