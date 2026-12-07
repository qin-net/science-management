"""Notification inbox and preferences (AUDIT-08, specs/notifications.md).

Only the signed-in user's in-app rows are listed. Object access is re-checked on every read
so a notification whose project membership was revoked is shown as unavailable instead of
leaking its title or body.
"""

import uuid
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.orm import Session

from researchos import notifications
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import NotificationOutbox, User, utcnow
from researchos.schemas import (
    NotificationOut,
    NotificationPreferencesIn,
    NotificationPreferencesOut,
    NotificationReadAllOut,
    NotificationsPage,
)
from researchos.security import current_user

router = APIRouter(prefix="/notifications", tags=["notifications"])
PRIVATE = "private, no-store"
DELIVERED = ("sent", "read")


def _utc(value: datetime | None) -> datetime | None:
    return value.astimezone(UTC) if value is not None else None


def _output(db: Session, row: NotificationOutbox) -> NotificationOut:
    available = notifications.can_read_object(
        db, row.recipient_id, row.object_type, row.object_id
    )
    return NotificationOut(
        id=row.id,
        channel=cast('Literal["inapp", "email"]', row.channel),
        event_type=row.event_type,
        event_id=row.event_id,
        object_type=row.object_type,
        object_id=row.object_id,
        object_version=row.object_version,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        title=row.title if available else "内容不可用",
        body=row.body if available else "",
        status=cast('Literal["pending", "sent", "failed", "suppressed", "read"]', row.status),
        created_at=row.created_at.astimezone(UTC),
        sent_at=_utc(row.sent_at),
        retry_at=_utc(row.retry_at),
        read_at=_utc(row.read_at),
        content_available=available,
    )


@router.get("", response_model=NotificationsPage)
def list_notifications(
    response: Response,
    unread: bool = False,
    offset: int = Query(default=0, ge=0, le=2147483647),
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NotificationsPage:
    response.headers["Cache-Control"] = PRIVATE
    where = [
        NotificationOutbox.recipient_id == user.id,
        NotificationOutbox.channel == "inapp",
        NotificationOutbox.status.in_(DELIVERED),
    ]
    if unread:
        where.append(NotificationOutbox.read_at.is_(None))
    rows = list(
        db.scalars(
            select(NotificationOutbox)
            .where(*where)
            .order_by(NotificationOutbox.created_at.desc(), NotificationOutbox.id.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    )
    unread_count = (
        db.scalar(
            select(func.count())
            .select_from(NotificationOutbox)
            .where(
                NotificationOutbox.recipient_id == user.id,
                NotificationOutbox.channel == "inapp",
                NotificationOutbox.status.in_(DELIVERED),
                NotificationOutbox.read_at.is_(None),
            )
        )
        or 0
    )
    return NotificationsPage(
        items=[_output(db, row) for row in rows[:limit]],
        unread_count=int(unread_count),
        offset=offset,
        limit=limit,
        has_more=len(rows) > limit,
    )


@router.get("/preferences", response_model=NotificationPreferencesOut)
def read_preferences(
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NotificationPreferencesOut:
    response.headers["Cache-Control"] = PRIVATE
    values = notifications.preference_values(db, user.id, cached=True)
    return NotificationPreferencesOut(
        **{
            key: values[key]
            for key in (
                "inapp_enabled",
                "email_enabled",
                "quiet_start_minute",
                "quiet_end_minute",
                "timezone",
                "event_opt_outs",
                "unsubscribed",
                "updated_at",
            )
        }
    )


@router.put("/preferences", response_model=NotificationPreferencesOut)
def save_preferences(
    payload: NotificationPreferencesIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NotificationPreferencesOut:
    response.headers["Cache-Control"] = PRIVATE
    notifications.save_preferences(db, user.id, payload.model_dump())
    db.commit()
    notifications.invalidate_preferences(user.id)
    values = notifications.preference_values(db, user.id)
    return NotificationPreferencesOut(
        **{
            key: values[key]
            for key in (
                "inapp_enabled",
                "email_enabled",
                "quiet_start_minute",
                "quiet_end_minute",
                "timezone",
                "event_opt_outs",
                "unsubscribed",
                "updated_at",
            )
        }
    )


@router.post("/read-all", response_model=NotificationReadAllOut)
def mark_all_read(
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NotificationReadAllOut:
    response.headers["Cache-Control"] = PRIVATE
    now = utcnow()
    result = db.execute(
        update(NotificationOutbox)
        .where(
            NotificationOutbox.recipient_id == user.id,
            NotificationOutbox.channel == "inapp",
            NotificationOutbox.status == "sent",
        )
        .values(status="read", read_at=now)
    )
    db.commit()
    return NotificationReadAllOut(
        updated=int(cast(CursorResult[Any], result).rowcount or 0)
    )


@router.post("/{notification_id}/read", response_model=NotificationOut)
def mark_read(
    notification_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NotificationOut:
    response.headers["Cache-Control"] = PRIVATE
    row = db.scalar(
        select(NotificationOutbox).where(
            NotificationOutbox.id == notification_id,
            NotificationOutbox.recipient_id == user.id,
            NotificationOutbox.channel == "inapp",
        )
    )
    if row is None or row.status == "suppressed":
        raise ApiError(404, "notification_not_found", "notification not found")
    if row.status not in DELIVERED:
        raise ApiError(
            409,
            "notification_not_delivered",
            "notification has not been delivered yet",
        )
    if row.read_at is None:
        row.status = "read"
        row.read_at = utcnow()
        db.commit()
    return _output(db, row)
