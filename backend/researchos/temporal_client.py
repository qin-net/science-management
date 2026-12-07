"""Client starter for the durable notification workflow (specs/temporal-workflows.md).

Examples::

    python -m researchos.temporal_client --max-cycles 1 --wait
    python -m researchos.temporal_client            # durable single instance, returns immediately

A stable workflow id plus ``USE_EXISTING`` means repeated starts do not create parallel
schedulers. Use the ``--workflow-id`` flag to run an isolated one-shot cycle.
"""

import argparse
import asyncio
import json
import logging

from researchos.config import Settings, get_settings
from researchos.temporal_workflows import NotificationWorkflow, NotificationWorkflowInput

log = logging.getLogger("researchos.temporal_client")

DEFAULT_WORKFLOW_ID = "researchos-notifications"


async def _client(settings: Settings):
    from temporalio.client import Client

    return await Client.connect(
        settings.temporal_host.strip(), namespace=settings.temporal_namespace
    )


async def start_notification_workflow(
    settings: Settings | None = None,
    *,
    max_cycles: int | None = None,
    interval_seconds: float | None = None,
    scan: bool = True,
    workflow_id: str | None = None,
    wait: bool = False,
):
    from temporalio.common import WorkflowIDConflictPolicy

    settings = settings or get_settings()
    if not settings.temporal_enabled or not settings.temporal_host.strip():
        raise RuntimeError(
            "Temporal is not configured: set TEMPORAL_ENABLED=true and TEMPORAL_HOST"
        )
    client = await _client(settings)
    payload = NotificationWorkflowInput(
        max_cycles=max_cycles,
        interval_seconds=(
            settings.notification_scan_seconds if interval_seconds is None else interval_seconds
        ),
        scan=scan,
    )
    handle = await client.start_workflow(
        NotificationWorkflow.run,
        payload,
        id=workflow_id or DEFAULT_WORKFLOW_ID,
        task_queue=settings.temporal_task_queue,
        id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
    )
    if wait:
        result = await handle.result()
        return handle, result
    return handle, None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Start the ResearchOS notification workflow")
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=None,
        help="stop after N cycles; the default (no flag) is the durable instance",
    )
    parser.add_argument(
        "--once", action="store_true", help="one scan/deliver cycle (same as --max-cycles 1)"
    )
    parser.add_argument("--interval", type=float, default=None, help="seconds between cycles")
    parser.add_argument("--no-scan", action="store_true", help="deliver only, do not scan")
    parser.add_argument("--workflow-id", default=None)
    parser.add_argument("--wait", action="store_true", help="wait for the workflow result")
    return parser


def main(argv: list[str] | None = None) -> None:
    from researchos.logs import configure_logging

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.once and args.max_cycles is not None:
        parser.error("--once cannot be combined with --max-cycles")

    settings = get_settings()
    configure_logging(settings.log_level)
    handle, result = asyncio.run(
        start_notification_workflow(
            settings,
            max_cycles=1 if args.once else args.max_cycles,
            interval_seconds=args.interval,
            scan=not args.no_scan,
            workflow_id=args.workflow_id,
            wait=args.wait,
        )
    )
    print(
        json.dumps(
            {
                "workflow_id": handle.id,
                "run_id": handle.run_id,
                "result": None if result is None else result.__dict__,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
