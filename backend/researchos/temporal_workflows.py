"""Durable notification workflow (specs/temporal-workflows.md).

This replaces the in-process ``OutboxWorker`` scan/deliver cycle when Temporal is enabled. The
workflow itself only orchestrates; both activities call the same idempotent PostgreSQL
functions used by the fallback loop:

* ``scan_notifications`` -> ``notification_triggers.scan`` (dedupe-key based)
* ``deliver_notifications`` -> ``notification_worker.deliver_batch`` (row-in-place retry)

The workflow has a bounded run mode (``max_cycles`` for tests/one-shot) and an unbounded
durable mode. ``stop`` is a signal; Temporal cancellation is also handled. No model call,
network request or artifact write happens here.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy

RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=5,
)
ACTIVITY_TIMEOUT = timedelta(seconds=60)


@dataclass
class NotificationWorkflowInput:
    # None means run until the stop signal or cancellation (durable mode).
    max_cycles: int | None = None
    interval_seconds: float = 60.0
    scan: bool = True


@dataclass
class NotificationCycleResult:
    cycles: int = 0
    scanned: int = 0
    delivered: dict[str, int] = field(
        default_factory=lambda: {"sent": 0, "failed": 0, "suppressed": 0, "delayed": 0}
    )
    stopped: bool = False
    cancelled: bool = False


def _merge(target: dict[str, int], counts: dict[str, int]) -> None:
    for key, value in counts.items():
        target[key] = target.get(key, 0) + int(value)


def _scan_sync() -> int:
    """Blocking body, run in a worker thread so cancellation cannot interrupt psycopg."""
    from researchos import notification_triggers
    from researchos.config import get_settings
    from researchos.db import session_factory
    from researchos.models import utcnow

    settings = get_settings()
    with session_factory()() as db:
        inserted = notification_triggers.scan(
            db,
            utcnow(),
            meeting_lead_seconds=settings.notification_meeting_lead_seconds,
            task_due_days=settings.notification_task_due_days,
        )
        db.commit()
    return inserted


def _deliver_sync() -> dict[str, int]:
    """Blocking body: one bounded delivery batch, safe to retry in place."""
    from researchos.config import get_settings
    from researchos.db import session_factory
    from researchos.models import utcnow
    from researchos.notification_worker import build_adapters, deliver_batch

    settings = get_settings()
    with session_factory()() as db:
        counts = deliver_batch(
            db,
            adapters=build_adapters(settings),
            now=utcnow(),
            limit=settings.notification_batch_size,
            max_attempts=settings.notification_max_attempts,
            retry_base_seconds=settings.notification_retry_base_seconds,
        )
        db.commit()
    return counts


@activity.defn(name="researchos.notification_scan")
async def scan_notifications() -> int:
    """Async activity so workflow cancellation never interrupts a live DB connection."""
    return await asyncio.to_thread(_scan_sync)


@activity.defn(name="researchos.notification_deliver")
async def deliver_notifications() -> dict[str, int]:
    return await asyncio.to_thread(_deliver_sync)


@workflow.defn(name="ResearchOSNotificationCycle")
class NotificationWorkflow:
    """A durable scan/deliver cycle with a task-queue, timeouts, retry and cancellation."""

    def __init__(self) -> None:
        self._stop_requested = False
        self._cycles = 0

    @workflow.run
    async def run(self, payload: NotificationWorkflowInput) -> NotificationCycleResult:
        result = NotificationCycleResult()
        try:
            while not self._stop_requested:
                if payload.scan:
                    result.scanned += await workflow.execute_activity(
                        scan_notifications,
                        start_to_close_timeout=ACTIVITY_TIMEOUT,
                        retry_policy=RETRY_POLICY,
                    )
                counts = await workflow.execute_activity(
                    deliver_notifications,
                    start_to_close_timeout=ACTIVITY_TIMEOUT,
                    retry_policy=RETRY_POLICY,
                )
                _merge(result.delivered, counts)
                result.cycles += 1
                self._cycles = result.cycles
                if payload.max_cycles is not None and result.cycles >= payload.max_cycles:
                    break
                if payload.interval_seconds <= 0:
                    continue
                try:
                    await workflow.wait_condition(
                        lambda: self._stop_requested, timeout=payload.interval_seconds
                    )
                except TimeoutError:
                    continue
        except asyncio.CancelledError:
            # Cancellation is expected during a durable sleep or an activity await. Return the
            # counts gathered so far instead of failing the workflow.
            result.cancelled = True
        result.stopped = self._stop_requested
        return result

    @workflow.signal
    def stop(self) -> None:
        self._stop_requested = True

    @workflow.query
    def has_stopped(self) -> bool:
        return self._stop_requested

    @workflow.query
    def cycles(self) -> int:
        return self._cycles
