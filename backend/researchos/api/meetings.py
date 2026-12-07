"""Group meetings of a project (specs/010-p0-meetings.md)."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import events, notifications
from researchos.calendar_export import (
    CalendarEvent,
    CalendarImportError,
    parse_calendar,
    render_calendar,
)
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.meeting_occurrences import (
    RULE_FIELDS,
    local_start,
    meeting_zone,
    reconcile_occurrences,
    recurring_starts,
    upcoming_occurrences,
)
from researchos.models import Meeting, MeetingOccurrence, Project, User
from researchos.schemas import (
    MeetingCancel,
    MeetingCreate,
    MeetingOccurrenceOut,
    MeetingOccurrencePatch,
    MeetingOut,
    MeetingPatch,
    MeetingsPage,
)
from researchos.security import ROLE_RANK, current_user, require_project

router = APIRouter(prefix="/projects/{project_id}", tags=["meetings"])

LIST_LIMIT = 200


def _utc(value: datetime) -> datetime:
    """Instants leave the API in UTC; naive rows are treated as already UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class IcsImportRequest(BaseModel):
    ics: str = Field(min_length=1, max_length=1_000_000)


class IcsImportResult(BaseModel):
    created: int
    skipped: int
    warnings: list[str]
    items: list[MeetingOut]


def _writable_project(db: Session, user: User, project_id: uuid.UUID) -> tuple[Project, str]:
    project, role = require_project(db, user, project_id, "member")
    db.refresh(project, with_for_update=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project, role


def _load(db: Session, project_id: uuid.UUID, meeting_id: uuid.UUID, lock: bool = False) -> Meeting:
    query = select(Meeting).where(Meeting.id == meeting_id, Meeting.project_id == project_id)
    meeting = db.scalar(query.with_for_update() if lock else query)
    if meeting is None:
        raise not_found("meeting")
    return meeting


def _expected(meeting: Meeting, version: int) -> None:
    if meeting.version != version:
        raise ApiError(
            409,
            "version_conflict",
            "the meeting changed since it was loaded",
            {"current_version": meeting.version},
        )


def _active(meeting: Meeting) -> None:
    if meeting.cancelled_at is not None:
        raise ApiError(409, "meeting_cancelled", "the meeting has been cancelled")


def _render(
    db: Session, meetings: list[Meeting], user: User, project: Project, role: str
) -> list[MeetingOut]:
    names: dict[uuid.UUID, str] = {}
    if meetings:
        names = dict(
            db.execute(
                select(User.id, User.display_name).where(
                    User.id.in_({m.created_by for m in meetings})
                )
            ).all()
        )
    now = datetime.now(UTC)
    upcoming = upcoming_occurrences(
        db,
        [m.id for m in meetings if m.repeat_weeks is not None and m.cancelled_at is None],
        now,
    )
    writable = project.status == "active" and ROLE_RANK[role] >= ROLE_RANK["member"]
    manager = ROLE_RANK[role] >= ROLE_RANK["admin"]
    return [
        MeetingOut(
            id=m.id,
            title=m.title,
            # Instants leave the API in UTC; display zones belong to the browser.
            starts_at=_utc(m.starts_at),
            location=m.location,
            timezone=m.timezone,
            repeat_weeks=m.repeat_weeks,
            repeat_until=m.repeat_until,
            duration_minutes=m.duration_minutes,
            cancelled_at=_utc(m.cancelled_at) if m.cancelled_at else None,
            occurrences=[
                MeetingOccurrenceOut(
                    id=item.id,
                    original_starts_at=_utc(item.original_starts_at),
                    starts_at=_utc(item.starts_at),
                    ends_at=_utc(item.starts_at + timedelta(minutes=m.duration_minutes))
                    if m.duration_minutes is not None
                    else None,
                )
                for item in upcoming.get(m.id, [])
            ],
            past=not upcoming.get(m.id) if m.repeat_weeks is not None else m.starts_at < now,
            created_by=m.created_by,
            created_by_name=names.get(m.created_by, ""),
            version=m.version,
            editable=writable,
            deletable=writable and (m.created_by == user.id or manager),
            created_at=_utc(m.created_at),
            updated_at=_utc(m.updated_at),
        )
        for m in meetings
    ]


def _snapshot(meeting: Meeting) -> dict:
    return {
        "title": meeting.title,
        "starts_at": _utc(meeting.starts_at).isoformat(),
        "location": meeting.location,
        "timezone": meeting.timezone,
        "repeat_weeks": meeting.repeat_weeks,
        "repeat_until": meeting.repeat_until.isoformat() if meeting.repeat_until else None,
        "duration_minutes": meeting.duration_minutes,
        "cancelled_at": (_utc(meeting.cancelled_at).isoformat() if meeting.cancelled_at else None),
        "version": meeting.version,
    }


def _event(db: Session, kind: str, project: Project, meeting: Meeting, user: User, payload=None):
    # Field names only: no title, place or time, as with the other activity events. The full
    # state is kept in the snapshot column for the time machine.
    events.record(
        db,
        event_type=f"meeting.{kind}",
        object_type="meeting",
        object_id=meeting.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload=payload or {},
        snapshot=_snapshot(meeting),
    )


@router.get("/meetings", response_model=MeetingsPage)
def list_meetings(
    project_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=LIST_LIMIT, ge=1, le=LIST_LIMIT),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MeetingsPage:
    project, role = require_project(db, user, project_id, "viewer")
    total = (
        db.scalar(
            select(func.count())
            .select_from(Meeting)
            .where(Meeting.project_id == project.id)
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(Meeting)
            .where(Meeting.project_id == project.id)
            .order_by(Meeting.starts_at, Meeting.created_at, Meeting.id)
            .offset(offset)
            .limit(limit)
        )
    )
    return MeetingsPage(items=_render(db, rows, user, project, role), total=total)


@router.get("/meetings/calendar.ics")
def export_calendar(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Future meetings as RFC 5545 text (specs/meeting-calendar-export.md). Read-only."""
    project, _ = require_project(db, user, project_id, "viewer")
    now = datetime.now(UTC)
    events: list[CalendarEvent] = []
    singles = db.scalars(
        select(Meeting).where(
            Meeting.project_id == project.id,
            Meeting.cancelled_at.is_(None),
            Meeting.repeat_weeks.is_(None),
            Meeting.starts_at >= now,
        )
    )
    events.extend(
        CalendarEvent(
            uid=meeting.id,
            title=meeting.title,
            location=meeting.location,
            starts_at=meeting.starts_at,
            duration_minutes=meeting.duration_minutes,
        )
        for meeting in singles
    )
    rows = db.execute(
        select(Meeting, MeetingOccurrence)
        .join(MeetingOccurrence, MeetingOccurrence.meeting_id == Meeting.id)
        .where(
            Meeting.project_id == project.id,
            Meeting.cancelled_at.is_(None),
            Meeting.repeat_weeks.is_not(None),
            MeetingOccurrence.state == "scheduled",
            MeetingOccurrence.starts_at >= now,
        )
    ).all()
    events.extend(
        CalendarEvent(
            uid=occurrence.id,
            title=meeting.title,
            location=meeting.location,
            starts_at=occurrence.starts_at,
            duration_minutes=meeting.duration_minutes,
        )
        for meeting, occurrence in rows
    )
    return Response(
        content=render_calendar(events, now).encode("utf-8"),
        media_type="text/calendar; charset=utf-8",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": 'attachment; filename="meetings.ics"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/meetings/import-ics", response_model=IcsImportResult)
def import_calendar(
    project_id: uuid.UUID,
    payload: IcsImportRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> IcsImportResult:
    """Import one-off UTC VEVENTs as ordinary meetings.

    Recurrence is rejected rather than flattened: losing RRULE semantics silently would change
    the schedule. Duplicate title + start pairs are skipped so re-importing is safe.
    """
    project, role = _writable_project(db, user, project_id)
    try:
        parsed = parse_calendar(payload.ics)
    except CalendarImportError as exc:
        raise ApiError(422, "invalid_calendar", str(exc)) from exc
    created: list[Meeting] = []
    skipped = 0
    seen: set[tuple[str, datetime]] = set()
    for item in parsed:
        # Dedupe by the contract's title + start pair, both against the database (including a
        # cancelled meeting that still occupies that slot) and within this one file.
        key = (item.title, _utc(item.starts_at))
        if key in seen:
            skipped += 1
            continue
        seen.add(key)
        existing = db.scalar(
            select(Meeting.id).where(
                Meeting.project_id == project.id,
                Meeting.title == item.title,
                Meeting.starts_at == item.starts_at,
                Meeting.repeat_weeks.is_(None),
            )
        )
        if existing is not None:
            skipped += 1
            continue
        meeting = Meeting(
            workspace_id=project.workspace_id,
            project_id=project.id,
            title=item.title,
            starts_at=item.starts_at,
            location=item.location,
            timezone="UTC",
            duration_minutes=item.duration_minutes,
            created_by=user.id,
            version=1,
        )
        db.add(meeting)
        db.flush()
        _event(db, "imported", project, meeting, user)
        created.append(meeting)
    db.commit()
    for meeting in created:
        db.refresh(meeting)
    warnings = []
    if skipped:
        warnings.append(f"跳过 {skipped} 个与现有组会标题和开始时间相同的条目")
    return IcsImportResult(
        created=len(created),
        skipped=skipped,
        warnings=warnings,
        items=_render(db, created, user, project, role),
    )


@router.post("/meetings", response_model=MeetingOut, status_code=201)
def create_meeting(
    project_id: uuid.UUID,
    payload: MeetingCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MeetingOut:
    project, role = _writable_project(db, user, project_id)
    zone = meeting_zone(payload.timezone)
    starts = local_start(payload.starts_local, zone) if payload.starts_local else payload.starts_at
    assert starts is not None  # MeetingCreate requires one of the two timestamp forms.
    slots = recurring_starts(starts, zone, payload.repeat_weeks, payload.repeat_until)
    meeting = Meeting(
        workspace_id=project.workspace_id,
        project_id=project.id,
        title=payload.title,
        starts_at=starts,
        location=payload.location,
        timezone=payload.timezone,
        repeat_weeks=payload.repeat_weeks,
        repeat_until=payload.repeat_until,
        duration_minutes=payload.duration_minutes,
        created_by=user.id,
        version=1,
    )
    db.add(meeting)
    db.flush()
    reconcile_occurrences(db, meeting, slots, datetime.now(UTC), initial=True)
    _event(db, "created", project, meeting, user)
    db.commit()
    db.refresh(meeting)
    return _render(db, [meeting], user, project, role)[0]


@router.patch("/meetings/{meeting_id}", response_model=MeetingOut)
def update_meeting(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: MeetingPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MeetingOut:
    project, role = _writable_project(db, user, project_id)
    meeting = _load(db, project_id, meeting_id, lock=True)
    _expected(meeting, payload.expected_version)
    _active(meeting)
    sent = payload.model_fields_set
    timezone = payload.timezone if "timezone" in sent else meeting.timezone
    zone = meeting_zone(timezone)
    values = payload.model_dump(
        include={
            "title",
            "starts_at",
            "location",
            "timezone",
            "repeat_weeks",
            "repeat_until",
            "duration_minutes",
        },
        exclude_unset=True,
    )
    if payload.starts_local is not None:
        values["starts_at"] = local_start(payload.starts_local, zone)
    changed = []
    for name, value in values.items():
        if getattr(meeting, name) != value:
            setattr(meeting, name, value)
            changed.append(name)
    if not changed:
        return _render(db, [meeting], user, project, role)[0]
    if RULE_FIELDS.intersection(changed):
        slots = recurring_starts(
            meeting.starts_at,
            zone,
            meeting.repeat_weeks,
            meeting.repeat_until,
        )
        reconcile_occurrences(db, meeting, slots, datetime.now(UTC))
        # A moved series invalidates reminders queued for the old schedule.
        notifications.revoke_pending_events(
            db,
            object_type="meeting",
            object_id=meeting.id,
            event_types=("meeting_reminder",),
        )
    meeting.version += 1
    _event(db, "updated", project, meeting, user, {"changed": changed})
    db.commit()
    db.refresh(meeting)
    return _render(db, [meeting], user, project, role)[0]


@router.post("/meetings/{meeting_id}/cancel", response_model=MeetingOut)
def cancel_meeting(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: MeetingCancel,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MeetingOut:
    project, role = _writable_project(db, user, project_id)
    meeting = _load(db, project_id, meeting_id, lock=True)
    _expected(meeting, payload.expected_version)
    if meeting.cancelled_at is None:
        notifications.revoke_all_pending(db, object_type="meeting", object_id=meeting.id)
        meeting.cancelled_at = datetime.now(UTC)
        meeting.version += 1
        _event(db, "cancelled", project, meeting, user)
        db.commit()
    return _render(db, [meeting], user, project, role)[0]


@router.patch("/meetings/{meeting_id}/occurrences/{occurrence_id}", response_model=MeetingOut)
def change_occurrence(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    occurrence_id: uuid.UUID,
    payload: MeetingOccurrencePatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MeetingOut:
    project, role = _writable_project(db, user, project_id)
    meeting = _load(db, project_id, meeting_id, lock=True)
    _expected(meeting, payload.expected_version)
    _active(meeting)
    occurrence = db.scalar(
        select(MeetingOccurrence).where(
            MeetingOccurrence.id == occurrence_id,
            MeetingOccurrence.meeting_id == meeting.id,
        )
    )
    if occurrence is None:
        raise not_found("meeting occurrence")
    now = datetime.now(UTC)
    if (
        meeting.repeat_weeks is None
        or occurrence.state != "scheduled"
        or occurrence.starts_at < now
    ):
        raise ApiError(
            409,
            "meeting_occurrence_inactive",
            "only upcoming occurrences can be changed",
        )
    if payload.action == "cancel":
        occurrence.state = "cancelled"
    else:
        assert payload.starts_local is not None  # MeetingOccurrencePatch validates the move.
        starts = local_start(payload.starts_local, meeting_zone(meeting.timezone))
        if starts <= now:
            raise ApiError(422, "meeting_invalid_time", "move the occurrence to a future time")
        if starts == occurrence.starts_at:
            return _render(db, [meeting], user, project, role)[0]
        conflict = db.scalar(
            select(MeetingOccurrence.id).where(
                MeetingOccurrence.meeting_id == meeting.id,
                MeetingOccurrence.state == "scheduled",
                MeetingOccurrence.starts_at == starts,
            )
        )
        if conflict is not None:
            raise ApiError(
                409,
                "meeting_occurrence_collision",
                "another occurrence already uses that time",
            )
        occurrence.starts_at = starts
    notifications.revoke_all_pending(db, object_type="meeting", object_id=meeting.id)
    meeting.version += 1
    _event(db, "updated", project, meeting, user, {"changed": [f"occurrence_{payload.action}"]})
    db.commit()
    return _render(db, [meeting], user, project, role)[0]


@router.delete("/meetings/{meeting_id}", status_code=204)
def delete_meeting(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    project, role = _writable_project(db, user, project_id)
    meeting = _load(db, project_id, meeting_id, lock=True)
    if meeting.created_by != user.id and ROLE_RANK[role] < ROLE_RANK["admin"]:
        raise ApiError(403, "forbidden", "only the creator or an admin can delete a meeting")
    notifications.revoke_all_pending(db, object_type="meeting", object_id=meeting.id)
    _event(db, "deleted", project, meeting, user)
    db.delete(meeting)
    db.commit()
