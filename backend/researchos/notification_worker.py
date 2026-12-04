"""PostgreSQL outbox worker for in-app and optional email notifications (AUDIT-08).

Run with ``python -m researchos.notification_worker``. In the default in-process mode the
worker scans time-based triggers, then delivers a bounded batch. When ``TEMPORAL_ENABLED`` is
true and ``TEMPORAL_HOST`` is set, ``main`` hands the same cycle to the durable Temporal worker
(researchos.temporal_worker) instead. Retries update the same row, so a failed attempt can never
create a second in-app notification. Tests use ``FakeEmailAdapter``; SMTP is only constructed
when ``SMTP_HOST`` is configured.
"""

import logging
import signal
import smtplib
import time
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Protocol

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from researchos import notification_triggers, notifications, redis_client
from researchos.config import Settings, get_settings
from researchos.db import session_factory
from researchos.logs import configure_logging
from researchos.models import NotificationOutbox, User, utcnow
from researchos.redis_lease import get_lease

log = logging.getLogger("researchos.notification_worker")


class DeliveryError(Exception):
    """A channel could not deliver; the outbox row is retried with backoff."""


class ChannelAdapter(Protocol):
    name: str

    def deliver(self, db: Session, row: NotificationOutbox) -> None: ...


class InAppAdapter:
    """In-app delivery is making the row visible; the row itself is the inbox record."""

    name = "inapp"

    def deliver(self, db: Session, row: NotificationOutbox) -> None:
        return None


class FakeEmailAdapter:
    """A deterministic channel for tests and local demos. It never opens a network socket."""

    name = "email"

    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.delivered: list[str] = []
        self.attempts = 0

    def deliver(self, db: Session, row: NotificationOutbox) -> None:
        self.attempts += 1
        if self.failures:
            self.failures -= 1
            raise DeliveryError("fake email channel unavailable")
        if row.dedupe_key not in self.delivered:
            self.delivered.append(row.dedupe_key)


def send_email(settings: Settings, recipient: str, subject: str, body: str) -> bool:
    """Send one plain-text message through the configured SMTP server.

    Returns False when SMTP is not configured; the caller then simply does not send anything.
    Raises ``DeliveryError`` when a configured server rejects the message. This is the same
    transport used by the notification outbox, so there is one SMTP seam in the product.
    """
    host = settings.smtp_host.strip()
    if not host:
        return False
    sender = settings.smtp_from.strip() or settings.smtp_username
    message = EmailMessage()
    message["To"] = recipient
    message["From"] = sender
    message["Subject"] = subject
    message.set_content(body)
    try:
        with smtplib.SMTP(host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as error:
        raise DeliveryError(type(error).__name__) from error
    return True


class SmtpEmailAdapter:
    """Optional replaceable SMTP adapter. Constructed only when an operator configures SMTP."""

    name = "email"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.sender = settings.smtp_from.strip() or settings.smtp_username

    def deliver(self, db: Session, row: NotificationOutbox) -> None:
        user = db.get(User, row.recipient_id)
        if user is None or not user.email:
            raise DeliveryError("recipient email is missing")
        send_email(
            self.settings,
            user.email,
            row.title or "ResearchOS 通知",
            row.body or "",
        )


def build_adapters(
    settings: Settings, email_adapter: ChannelAdapter | None = None
) -> dict[str, ChannelAdapter]:
    adapters: dict[str, ChannelAdapter] = {"inapp": InAppAdapter()}
    if email_adapter is not None:
        adapters["email"] = email_adapter
    elif settings.smtp_host.strip():
        adapters["email"] = SmtpEmailAdapter(settings)
    return adapters


def _due_rows(now: datetime, limit: int):
    return (
        select(NotificationOutbox)
        .where(
            or_(
                and_(
                    NotificationOutbox.status == "pending",
                    or_(
                        NotificationOutbox.retry_at.is_(None),
                        NotificationOutbox.retry_at <= now,
                    ),
                ),
                and_(
                    NotificationOutbox.status == "failed",
                    NotificationOutbox.retry_at.is_not(None),
                    NotificationOutbox.retry_at <= now,
                ),
            )
        )
        .order_by(NotificationOutbox.created_at, NotificationOutbox.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )


def deliver_batch(
    db: Session,
    *,
    adapters: dict[str, ChannelAdapter],
    now: datetime | None = None,
    limit: int = 50,
    max_attempts: int = 5,
    retry_base_seconds: float = 30.0,
) -> dict[str, int]:
    """Deliver one bounded batch, updating rows in place. Safe to run concurrently."""
    now = (now or utcnow()).astimezone(UTC)
    counts = {"sent": 0, "failed": 0, "suppressed": 0, "delayed": 0}
    for row in db.scalars(_due_rows(now, limit)):
        action, detail = notifications.evaluate_delivery(db, row, now)
        if action == "suppress":
            notifications.suppress(row, str(detail))
            counts["suppressed"] += 1
            continue
        if action == "delay":
            row.status = "pending"
            row.retry_at = detail if isinstance(detail, datetime) else None
            counts["delayed"] += 1
            continue
        adapter = adapters.get(row.channel)
        if adapter is None:
            notifications.suppress(row, "channel_not_configured")
            counts["suppressed"] += 1
            continue
        try:
            adapter.deliver(db, row)
        except DeliveryError as error:
            row.attempts += 1
            row.last_error = str(error)[:200]
            row.status = "failed"
            if row.attempts >= max_attempts:
                row.retry_at = None
            else:
                backoff = retry_base_seconds * (2 ** (row.attempts - 1))
                row.retry_at = now + timedelta(seconds=backoff)
            counts["failed"] += 1
        else:
            row.status = "sent"
            row.sent_at = now
            row.retry_at = None
            row.last_error = None
            counts["sent"] += 1
    db.flush()
    return counts


class OutboxWorker:
    def __init__(
        self,
        settings: Settings | None = None,
        adapters: dict[str, ChannelAdapter] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.adapters = adapters or build_adapters(self.settings)
        self.stopping = False
        self._next_scan = 0.0
        # Optional singleton lease around trigger scans. Delivery stays fenced by SKIP LOCKED.
        self.lease = get_lease(self.settings)

    def _scan_triggers(self, db, now) -> None:
        if time.monotonic() < self._next_scan:
            return
        token = None
        contended = False
        if self.lease is not None:
            try:
                token = self.lease.acquire("notification", "scan")
            except Exception as error:
                log.warning("redis notification lease unavailable (%s)", type(error).__name__)
            else:
                contended = token is None
        if contended:
            return  # another worker owns this scan; it will queue the same deduped events
        try:
            notification_triggers.scan(
                db,
                now,
                meeting_lead_seconds=self.settings.notification_meeting_lead_seconds,
                task_due_days=self.settings.notification_task_due_days,
            )
            self._next_scan = time.monotonic() + self.settings.notification_scan_seconds
        finally:
            if self.lease is not None and token is not None:
                try:
                    self.lease.release("notification", "scan", token)
                except Exception as error:
                    log.warning(
                        "redis notification lease release failed (%s)", type(error).__name__
                    )

    def run_once(self) -> int:
        now = utcnow()
        with session_factory()() as db:
            self._scan_triggers(db, now)
            counts = deliver_batch(
                db,
                adapters=self.adapters,
                now=now,
                limit=self.settings.notification_batch_size,
                max_attempts=self.settings.notification_max_attempts,
                retry_base_seconds=self.settings.notification_retry_base_seconds,
            )
            db.commit()
        return sum(counts.values())

    def run_forever(self) -> None:
        def stop(*_) -> None:
            self.stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        log.info("notification worker started")
        log.info("redis coordination %s", redis_client.state(self.settings))
        try:
            while not self.stopping:
                try:
                    worked = self.run_once()
                except OperationalError as error:
                    log.error(
                        "database unavailable: %s", type(error.orig).__name__
                    )
                    worked = 0
                if not worked:
                    time.sleep(self.settings.worker_poll_seconds)
        finally:
            log.info("notification worker stopped")


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.temporal_enabled and settings.temporal_host.strip():
        # Durable mode: one Temporal workflow owns the scan/deliver cycle. The in-process
        # loop remains the fallback when either switch is unset.
        from researchos import temporal_worker

        temporal_worker.main()
        return
    OutboxWorker(settings).run_forever()


if __name__ == "__main__":
    main()
