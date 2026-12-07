"""The single notification service (AUDIT-08, specs/notifications.md).

Callers describe an event once and pass recipients. This module owns dedupe, preferences,
quiet hours, permission checks and revocation; delivery (including retries) belongs to
``researchos.notification_worker``. Nothing here sends mail or talks to another platform.
"""

import uuid
from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import CursorResult, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from researchos import redis_cache
from researchos.models import (
    NOTIFICATION_EVENT_TYPES,
    ExperimentRun,
    Meeting,
    MeetingOccurrence,
    NotificationOutbox,
    NotificationPreference,
    Project,
    SubmissionDeadline,
    Task,
    User,
    WeeklyReportVersion,
    Workspace,
    WorkspaceMember,
    utcnow,
)

INAPP = "inapp"
EMAIL = "email"
MAX_TITLE = 200
MAX_BODY = 1000
MAX_KEY = 220
SUPPRESSED_TITLE = ""
SUPPRESSED_BODY = ""
PREFERENCE_CACHE = "notification-preferences"

_PREFERENCE_DEFAULTS: dict[str, bool | int | str | list[str] | datetime | None] = {
    "inapp_enabled": True,
    "email_enabled": False,
    "quiet_start_minute": None,
    "quiet_end_minute": None,
    "timezone": "UTC",
    "event_opt_outs": [],
}


class NotificationError(ValueError):
    """A caller built an event that cannot be stored safely."""


def has_control_char(value: str) -> bool:
    """True for C0 controls and DEL, the characters N10 rejects everywhere.

    Newlines and tabs are control characters too: notification text is one line by contract,
    and keeping the rule uniform avoids a second, weaker check for the dedupe key.
    """
    return any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)


def clean_text(value: str, limit: int, *, required: bool = False) -> str:
    """Reject control characters and cap length so no binary text reaches the outbox."""
    value = value.strip()
    if has_control_char(value):
        raise NotificationError("notification text contains a forbidden control character")
    if required and not value:
        raise NotificationError("notification title is empty")
    if len(value) > limit:
        raise NotificationError(f"notification text is longer than {limit} characters")
    return value


def flatten(value: str) -> str:
    """One line without control characters.

    Producers interpolate user text (task and meeting titles) into notification copy; that
    text must not make ``notify`` raise or reach the outbox with embedded controls (N10).
    """
    cleaned = "".join(
        " " if ord(char) < 0x20 or ord(char) == 0x7F else char for char in value
    )
    return " ".join(cleaned.split())


def clip(value: str, limit: int) -> str:
    value = flatten(value)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _cacheable(values: dict) -> dict:
    updated_at = values.get("updated_at")
    return {**values, "updated_at": updated_at.isoformat() if updated_at else None}


def _restore(values: dict) -> dict:
    updated_at = values.get("updated_at")
    if isinstance(updated_at, str):
        values = {**values, "updated_at": datetime.fromisoformat(updated_at)}
    return values


def invalidate_preferences(user_id: uuid.UUID) -> None:
    """Remove the cached preference view after a successful write."""
    redis_cache.delete(PREFERENCE_CACHE, str(user_id))


def preference_values(db: Session, user_id: uuid.UUID, *, cached: bool = False) -> dict:
    """Read preferences. ``cached`` is only for the user-facing GET path.

    Delivery always reads the database so a queued notification cannot act on preferences
    that were changed after it was written.
    """
    if cached:
        stored = redis_cache.get_json(PREFERENCE_CACHE, str(user_id))
        if stored is not None:
            return _restore(stored)
    row = db.get(NotificationPreference, user_id)
    if row is None:
        values = dict(
            _PREFERENCE_DEFAULTS,
            event_opt_outs=[],
            unsubscribed=False,
            updated_at=None,
        )
    else:
        values = {
            "inapp_enabled": row.inapp_enabled,
            "email_enabled": row.email_enabled,
            "quiet_start_minute": row.quiet_start_minute,
            "quiet_end_minute": row.quiet_end_minute,
            "timezone": row.timezone,
            "event_opt_outs": list(row.event_opt_outs or []),
            "unsubscribed": row.unsubscribed_at is not None,
            "updated_at": row.updated_at,
        }
    if cached:
        redis_cache.set_json(PREFERENCE_CACHE, str(user_id), _cacheable(values))
    return values


def save_preferences(db: Session, user_id: uuid.UUID, values: dict) -> NotificationPreference:
    row = db.get(NotificationPreference, user_id)
    if row is None:
        row = NotificationPreference(user_id=user_id)
        db.add(row)
    row.inapp_enabled = bool(values["inapp_enabled"])
    row.email_enabled = bool(values["email_enabled"])
    row.quiet_start_minute = values["quiet_start_minute"]
    row.quiet_end_minute = values["quiet_end_minute"]
    row.timezone = values["timezone"]
    row.event_opt_outs = list(values["event_opt_outs"])
    row.unsubscribed_at = utcnow() if values["unsubscribed"] else None
    db.flush()
    return row


def next_quiet_end(
    now: datetime,
    timezone: str,
    start_minute: int | None,
    end_minute: int | None,
) -> datetime | None:
    """Return the UTC instant quiet hours end, or None when ``now`` is not quiet.

    Minutes are wall-clock minutes in the user's own zone, so the same settings behave
    correctly across DST and across users in different zones.
    """
    if start_minute is None or end_minute is None or start_minute == end_minute:
        return None
    try:
        zone = ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        zone = ZoneInfo("UTC")
    local = now.astimezone(zone)
    minute = local.hour * 60 + local.minute

    def end_after(days: int) -> datetime:
        day = local.date() + timedelta(days=days)
        wall = datetime.combine(day, time(end_minute // 60, end_minute % 60), tzinfo=zone)
        return wall.astimezone(UTC)

    if start_minute < end_minute:
        return end_after(0) if start_minute <= minute < end_minute else None
    # The window crosses local midnight.
    if minute >= start_minute:
        return end_after(1)
    if minute < end_minute:
        return end_after(0)
    return None


def _member(db: Session, user_id: uuid.UUID, workspace_id: uuid.UUID) -> bool:
    return (
        db.scalar(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.user_id == user_id,
                WorkspaceMember.workspace_id == workspace_id,
            )
        )
        is not None
    )


def _project_workspace(db: Session, project_id: uuid.UUID | None) -> uuid.UUID | None:
    if project_id is None:
        return None
    return db.scalar(select(Project.workspace_id).where(Project.id == project_id))


def can_read_object(
    db: Session, user_id: uuid.UUID, object_type: str, object_id: uuid.UUID | None
) -> bool:
    """Whether the recipient may still read the object a notification points at.

    Unknown object types are not readable: a future trigger must add an explicit branch
    instead of leaking a notification by default.
    """
    if object_id is None:
        return False
    if object_type == "workspace":
        return _member(db, user_id, object_id)
    if object_type == "project":
        project = db.get(Project, object_id)
        return project is not None and _member(db, user_id, project.workspace_id)
    if object_type == "task":
        task = db.get(Task, object_id)
        return task is not None and _member(db, user_id, task.workspace_id)
    if object_type == "meeting":
        meeting = db.get(Meeting, object_id)
        return meeting is not None and _member(db, user_id, meeting.workspace_id)
    if object_type == "meeting_occurrence":
        occurrence = db.get(MeetingOccurrence, object_id)
        meeting = db.get(Meeting, occurrence.meeting_id) if occurrence else None
        return meeting is not None and _member(db, user_id, meeting.workspace_id)
    if object_type == "experiment_run":
        run = db.get(ExperimentRun, object_id)
        workspace = _project_workspace(db, run.project_id) if run else None
        return workspace is not None and _member(db, user_id, workspace)
    if object_type == "submission_deadline":
        deadline = db.get(SubmissionDeadline, object_id)
        return deadline is not None and _member(db, user_id, deadline.workspace_id)
    if object_type == "weekly_report":
        version = db.get(WeeklyReportVersion, object_id)
        workspace = _project_workspace(db, version.project_id) if version else None
        return workspace is not None and _member(db, user_id, workspace)
    return False


def project_recipients(
    db: Session, project_id: uuid.UUID, *, exclude: uuid.UUID | None = None
) -> list[uuid.UUID]:
    workspace_id = _project_workspace(db, project_id)
    if workspace_id is None:
        return []
    return workspace_recipients(db, workspace_id, exclude=exclude)


def workspace_recipients(
    db: Session, workspace_id: uuid.UUID, *, exclude: uuid.UUID | None = None
) -> list[uuid.UUID]:
    rows = db.scalars(
        select(WorkspaceMember.user_id)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id, User.is_active.is_(True))
    )
    return [user_id for user_id in rows if user_id != exclude]


def _values(
    *,
    recipient_id: uuid.UUID,
    channel: str,
    event_type: str,
    object_type: str,
    object_id: uuid.UUID,
    object_version: int,
    dedupe_key: str,
    title: str,
    body: str,
    workspace_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    event_id: uuid.UUID | None,
    status: str,
    retry_at: datetime | None,
    now: datetime,
) -> dict:
    return {
        "id": uuid.uuid4(),
        "recipient_id": recipient_id,
        "channel": channel,
        "event_type": event_type,
        "event_id": event_id,
        "object_type": object_type,
        "object_id": object_id,
        "object_version": object_version,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "dedupe_key": dedupe_key,
        "title": title,
        "body": body,
        "status": status,
        "attempts": 0,
        "retry_at": retry_at,
        "created_at": now,
        "last_error": None,
    }


def _insert(db: Session, values: dict) -> bool:
    statement = (
        pg_insert(NotificationOutbox)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["recipient_id", "dedupe_key"])
        .returning(NotificationOutbox.id)
    )
    return db.scalar(statement) is not None


def notify(
    db: Session,
    *,
    recipients: Iterable[uuid.UUID],
    event_type: str,
    object_type: str,
    object_id: uuid.UUID,
    object_version: int,
    dedupe_key: str,
    title: str,
    body: str,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    event_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> int:
    """Queue one event for each recipient. Returns the number of new outbox rows.

    In-app always gets a row, suppressed when the user disabled that channel, opted out of
    this event type or unsubscribed. Email only gets a row when email is enabled. Quiet hours
    delay an otherwise deliverable row; they never drop it.
    """
    if event_type not in NOTIFICATION_EVENT_TYPES:
        raise NotificationError(f"unknown notification event type: {event_type}")
    if object_version < 0:
        raise NotificationError("object_version cannot be negative")
    key = dedupe_key.strip()
    if not key or has_control_char(key) or len(key) > MAX_KEY:
        raise NotificationError(f"dedupe_key must be 1..{MAX_KEY} characters")
    title = clean_text(title, MAX_TITLE, required=True)
    body = clean_text(body, MAX_BODY)
    now = (now or utcnow()).astimezone(UTC)

    inserted = 0
    seen: set[uuid.UUID] = set()
    for recipient_id in recipients:
        if recipient_id in seen:
            continue
        seen.add(recipient_id)
        if not can_read_object(db, recipient_id, object_type, object_id):
            # The recipient cannot read the object even now; no row and no content.
            continue
        pref = preference_values(db, recipient_id)
        opted_out = pref.get("unsubscribed", False) or event_type in pref["event_opt_outs"]
        quiet_end = (
            None
            if opted_out
            else next_quiet_end(
                now,
                pref["timezone"],
                pref["quiet_start_minute"],
                pref["quiet_end_minute"],
            )
        )
        channels = [(INAPP, key, pref["inapp_enabled"])]
        if pref["email_enabled"]:
            channels.append((EMAIL, f"{key}::email", True))
        for channel, channel_key, enabled in channels:
            suppressed = opted_out or not enabled
            values = _values(
                recipient_id=recipient_id,
                channel=channel,
                event_type=event_type,
                object_type=object_type,
                object_id=object_id,
                object_version=object_version,
                dedupe_key=channel_key,
                title=SUPPRESSED_TITLE if suppressed else title,
                body=SUPPRESSED_BODY if suppressed else body,
                workspace_id=workspace_id,
                project_id=project_id,
                event_id=event_id,
                status="suppressed" if suppressed else "pending",
                retry_at=None if suppressed else quiet_end,
                now=now,
            )
            if _insert(db, values):
                inserted += 1
    return inserted


def revoke_pending_events(
    db: Session,
    *,
    object_type: str,
    object_id: uuid.UUID,
    event_types: Iterable[str] | None = None,
    object_version: int | None = None,
) -> int:
    """Suppress undelivered rows whose trigger is no longer true.

    Revocation can span older revisions: a title-only update increments the version without
    cancelling an older reminder, so cancelling by version alone would leave that row queued.
    """
    where = [
        NotificationOutbox.object_type == object_type,
        NotificationOutbox.object_id == object_id,
        NotificationOutbox.status.in_(("pending", "failed")),
    ]
    if event_types is not None:
        where.append(NotificationOutbox.event_type.in_(tuple(event_types)))
    if object_version is not None:
        where.append(NotificationOutbox.object_version == object_version)
    result = db.execute(
        update(NotificationOutbox)
        .where(*where)
        .values(
            status="suppressed",
            title=SUPPRESSED_TITLE,
            body=SUPPRESSED_BODY,
            retry_at=None,
            last_error="revoked",
        )
    )
    rowcount = cast(CursorResult[Any], result).rowcount
    return int(rowcount or 0)


def revoke_pending(
    db: Session,
    *,
    object_type: str,
    object_id: uuid.UUID,
    object_version: int,
) -> int:
    """Suppress undelivered rows for one exact object revision."""
    return revoke_pending_events(
        db,
        object_type=object_type,
        object_id=object_id,
        object_version=object_version,
    )


def revoke_all_pending(
    db: Session, *, object_type: str, object_id: uuid.UUID
) -> int:
    return revoke_pending_events(db, object_type=object_type, object_id=object_id)


def evaluate_delivery(
    db: Session, row: NotificationOutbox, now: datetime
) -> tuple[str, str | datetime | None]:
    """Re-check permission and preferences immediately before a channel sends."""
    if not can_read_object(db, row.recipient_id, row.object_type, row.object_id):
        return "suppress", "recipient_lost_access"
    pref = preference_values(db, row.recipient_id)
    if pref.get("unsubscribed", False):
        return "suppress", "unsubscribed"
    if row.event_type in pref["event_opt_outs"]:
        return "suppress", "event_opted_out"
    if row.channel == INAPP and not pref["inapp_enabled"]:
        return "suppress", "channel_disabled"
    if row.channel == EMAIL and not pref["email_enabled"]:
        return "suppress", "channel_disabled"
    quiet_end = next_quiet_end(
        now, pref["timezone"], pref["quiet_start_minute"], pref["quiet_end_minute"]
    )
    if quiet_end is not None:
        return "delay", quiet_end
    return "deliver", None


def suppress(row: NotificationOutbox, reason: str) -> None:
    row.status = "suppressed"
    row.title = SUPPRESSED_TITLE
    row.body = SUPPRESSED_BODY
    row.retry_at = None
    row.last_error = reason[:200]


# --- event helpers used by existing services -------------------------------------------------


def task_assignment(db: Session, *, task: Task, actor_id: uuid.UUID) -> int:
    if task.assignee_id is None or task.assignee_id == actor_id:
        return 0
    return notify(
        db,
        recipients=[task.assignee_id],
        event_type="task_assignment",
        object_type="task",
        object_id=task.id,
        object_version=task.version,
        dedupe_key=f"task:{task.id}:assignment:{task.assignee_id}:{task.version}",
        title=f"新任务：{clip(task.title, 180)}",
        body=f"你被分配了项目任务「{clip(task.title, 300)}」，请在任务看板查看期限和状态。",
        workspace_id=task.workspace_id,
        project_id=task.project_id,
    )


def experiment_outcome(
    db: Session, *, run: ExperimentRun, project: Project, actor_id: uuid.UUID
) -> int:
    title = str(run.record.get("title", ""))
    outcome = str(run.record.get("outcome", "completed"))
    event_type = "experiment_failed" if outcome == "failed" else "experiment_completed"
    label = "失败" if outcome == "failed" else "完成"
    return notify(
        db,
        recipients=project_recipients(db, project.id, exclude=actor_id),
        event_type=event_type,
        object_type="experiment_run",
        object_id=run.id,
        object_version=1,
        dedupe_key=f"experiment:{run.id}:{outcome}",
        title=f"实验{label}：{clip(title, 180)}",
        body=f"项目「{clip(project.name, 100)}」登记了一次实验，结果为{label}。",
        workspace_id=project.workspace_id,
        project_id=project.id,
    )


def daily_report_ready(
    db: Session, *, workspace: Workspace, day: date, actor_id: uuid.UUID
) -> int:
    return notify(
        db,
        recipients=workspace_recipients(db, workspace.id, exclude=actor_id),
        event_type="daily_report",
        object_type="workspace",
        object_id=workspace.id,
        object_version=1,
        dedupe_key=f"daily_report:{workspace.id}:{day.isoformat()}",
        title=f"科研日报已生成：{workspace.name}"[:MAX_TITLE],
        body=f"{day.isoformat()} 的研究日报已生成，可在工作区首页查看。",
        workspace_id=workspace.id,
    )
