"""Temporal worker entrypoint for the durable notification workflow (specs/temporal-workflows.md).

Run with ``python -m researchos.temporal_worker``. The worker connects to ``TEMPORAL_HOST`` in
``TEMPORAL_NAMESPACE`` and polls ``TEMPORAL_TASK_QUEUE``. Sync activities run in a small thread
pool because they use the blocking PostgreSQL session factory.

If the optional ``temporal`` extra is not installed or ``TEMPORAL_ENABLED`` is false,
``notification_worker.main`` keeps using the in-process bounded loop instead.
"""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

from researchos.config import Settings, get_settings

log = logging.getLogger("researchos.temporal_worker")

TASK_QUEUE = "researchos-notifications"


def temporal_configured(settings: Settings | None = None) -> bool:
    settings = settings or get_settings()
    return bool(settings.temporal_enabled and settings.temporal_host.strip())


async def run_worker(settings: Settings | None = None) -> None:
    from temporalio.client import Client
    from temporalio.worker import Worker

    from researchos.temporal_workflows import (
        NotificationWorkflow,
        deliver_notifications,
        scan_notifications,
    )

    settings = settings or get_settings()
    client = await Client.connect(
        settings.temporal_host.strip(), namespace=settings.temporal_namespace
    )
    # The activities use blocking PostgreSQL sessions; a small fixed pool bounds them
    # exactly as documented (specs/temporal-workflows.md 3.3) instead of asyncio's default.
    executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="researchos-activity")
    try:
        async with Worker(
            client,
            task_queue=settings.temporal_task_queue or TASK_QUEUE,
            workflows=[NotificationWorkflow],
            activities=[scan_notifications, deliver_notifications],
            activity_executor=executor,
        ):
            log.info(
                "temporal notification worker polling %s/%s",
                settings.temporal_namespace,
                settings.temporal_task_queue,
            )
            await _wait_forever()
    finally:
        executor.shutdown(wait=True)


async def _wait_forever() -> None:
    await asyncio.Event().wait()


def main() -> None:
    from researchos.logs import configure_logging

    settings = get_settings()
    configure_logging(settings.log_level)
    if not temporal_configured(settings):
        raise SystemExit(
            "Temporal is not configured: set TEMPORAL_ENABLED=true and TEMPORAL_HOST"
        )
    try:
        asyncio.run(run_worker(settings))
    except KeyboardInterrupt:
        log.info("temporal notification worker stopped")


if __name__ == "__main__":
    main()
