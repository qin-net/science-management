"""Time-based notification triggers: upcoming meetings and task deadlines.

Recurring meetings are read from the already-materialized ``meeting_occurrences`` rows, so
this module reuses the recurrence and reschedule logic instead of re-deriving slots. One-off
meetings have no occurrence rows by design, so they are read from ``meetings.starts_at``.
The worker calls ``scan`` before each delivery cycle; repeated scans are safe because
``notify`` dedupes.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import String, cast, literal, select
from sqlalchemy.orm import Session

from researchos import notifications
from researchos.models import (
    OPEN_TASK_STATUSES,
    Meeting,
    MeetingOccurrence,
    NotificationOutbox,
    Task,
)

SCAN_LIMIT = 500


def _meeting_time(meeting: Meeting, starts_at: datetime) -> str:
    try:
        zone = ZoneInfo(meeting.timezone) if meeting.timezone else ZoneInfo("UTC")
    except (ValueError, ZoneInfoNotFoundError):
        zone = ZoneInfo("UTC")
    return starts_at.astimezone(zone).strftime("%Y-%m-%d %H:%M %Z")


def _remind(
    db: Session, meeting: Meeting, starts: datetime, dedupe_key: str, now: datetime,
) -> int:
    return notifications.notify(
        db,
        recipients=notifications.project_recipients(db, meeting.project_id),
        event_type="meeting_reminder",
        object_type="meeting",
        object_id=meeting.id,
        object_version=meeting.version,
        dedupe_key=dedupe_key,
        title=f"组会提醒：{notifications.clip(meeting.title, 180)}",
        body=(
            f"组会「{notifications.clip(meeting.title, 300)}」将于 "
            f"{_meeting_time(meeting, starts)} 开始。"
        ),
        workspace_id=meeting.workspace_id,
        project_id=meeting.project_id,
        now=now,
    )


def scan_meeting_reminders(
    db: Session, now: datetime, *, lead_seconds: int
) -> int:
    if lead_seconds <= 0:
        return 0
    horizon = now + timedelta(seconds=lead_seconds)
    rows = db.execute(
        select(MeetingOccurrence, Meeting)
        .join(Meeting, Meeting.id == MeetingOccurrence.meeting_id)
        .where(
            MeetingOccurrence.state == "scheduled",
            MeetingOccurrence.starts_at > now,
            MeetingOccurrence.starts_at <= horizon,
            Meeting.cancelled_at.is_(None),
        )
        .order_by(MeetingOccurrence.starts_at, MeetingOccurrence.id)
    ).all()
    inserted = 0
    for occurrence, meeting in rows:
        starts = occurrence.starts_at.astimezone(UTC)
        inserted += _remind(
            db,
            meeting,
            starts,
            f"meeting:{meeting.id}:occurrence:{occurrence.id}:{starts.isoformat()}",
            now,
        )
    # A one-off meeting is scheduled directly on the meeting row and never materialized.
    # Use the same reminder window and a stable start-based key so rescans still dedupe.
    one_off = db.scalars(
        select(Meeting)
        .where(
            Meeting.cancelled_at.is_(None),
            Meeting.repeat_weeks.is_(None),
            Meeting.starts_at > now,
            Meeting.starts_at <= horizon,
        )
        .order_by(Meeting.starts_at, Meeting.id)
    )
    for meeting in one_off:
        starts = meeting.starts_at.astimezone(UTC)
        inserted += _remind(
            db,
            meeting,
            starts,
            f"meeting:{meeting.id}:starts:{starts.isoformat()}",
            now,
        )
    return inserted


def scan_task_deadlines(
    db: Session, now: datetime, *, due_days: int
) -> int:
    today = now.astimezone(UTC).date()
    horizon = today + timedelta(days=max(0, due_days))
    # The outbox dedupe key is deterministic, so skip rows that already have their notification.
    # The limit then applies to *unnotified* work: later scans continue past the first 500
    # instead of re-reading the same oldest rows and starving the rest of the backlog.
    dedupe_key = (
        literal("task:")
        + cast(Task.id, String)
        + literal(":deadline:")
        + cast(Task.assignee_id, String)
        + literal(":")
        + cast(Task.due_date, String)
    )
    already_notified = (
        select(NotificationOutbox.id)
        .where(
            NotificationOutbox.recipient_id == Task.assignee_id,
            NotificationOutbox.dedupe_key == dedupe_key,
        )
        .exists()
    )
    tasks = db.scalars(
        select(Task)
        .where(
            Task.status.in_(OPEN_TASK_STATUSES),
            Task.assignee_id.is_not(None),
            Task.due_date.is_not(None),
            Task.due_date <= horizon,
            ~already_notified,
        )
        .order_by(Task.due_date, Task.id)
        .limit(SCAN_LIMIT)
    )
    inserted = 0
    for task in tasks:
        if task.assignee_id is None or task.due_date is None:
            continue
        overdue = task.due_date < today
        event_type = "task_overdue" if overdue else "task_deadline"
        label = "已逾期" if overdue else "即将到期"
        inserted += notifications.notify(
            db,
            recipients=[task.assignee_id],
            event_type=event_type,
            object_type="task",
            object_id=task.id,
            object_version=task.version,
            dedupe_key=(
                f"task:{task.id}:deadline:{task.assignee_id}:{task.due_date.isoformat()}"
            ),
            title=f"任务{label}：{notifications.clip(task.title, 180)}",
            body=(
                f"任务「{notifications.clip(task.title, 400)}」的期限是 "
                f"{task.due_date.isoformat()}，当前状态为 {task.status}。"
            ),
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            now=now,
        )
    return inserted


def scan(
    db: Session,
    now: datetime,
    *,
    meeting_lead_seconds: int,
    task_due_days: int,
) -> int:
    return scan_meeting_reminders(
        db, now, lead_seconds=meeting_lead_seconds
    ) + scan_task_deadlines(db, now, due_days=task_due_days)
