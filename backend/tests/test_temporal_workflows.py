"""Real Temporal workflow/activity execution with the SDK's offline test environment.

``WorkflowEnvironment.start_time_skipping()`` starts the bundled local test server; no cloud
namespace or ``TEMPORAL_HOST`` is needed. The activities touch the real test PostgreSQL and
call the same idempotent functions as the in-process fallback, so the assertions are about
database effects, not about a mocked workflow. An integration test additionally runs against
a disposable local Temporal dev server when ``TEST_TEMPORAL_HOST`` is set.
"""

import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from researchos import notification_worker, temporal_worker
from researchos.db import session_factory
from researchos.models import NotificationOutbox
from researchos.temporal_workflows import (
    NotificationWorkflow,
    NotificationWorkflowInput,
    deliver_notifications,
    scan_notifications,
)
from tests.conftest import Account

TEST_TEMPORAL_HOST = os.environ.get("TEST_TEMPORAL_HOST", "")


def _activity_worker(client, task_queue: str):
    from concurrent.futures import ThreadPoolExecutor

    from temporalio.worker import Worker

    # The activities are synchronous and blocking; the SDK requires an executor for them,
    # and production uses the same bounded pool (specs/temporal-workflows.md 3.3).
    return Worker(
        client,
        task_queue=task_queue,
        workflows=[NotificationWorkflow],
        activities=[scan_notifications, deliver_notifications],
        activity_executor=ThreadPoolExecutor(max_workers=4),
    )


def _due_task(owner: Account) -> dict:
    project = owner.new_project("Temporal notifications")
    due = datetime.now(UTC).date() + timedelta(days=1)
    task = owner.client.post(
        f"/api/v1/projects/{project['id']}/tasks",
        json={
            "title": "提交实验报告",
            "assignee_id": owner.user["id"],
            "due_date": due.isoformat(),
        },
    )
    assert task.status_code == 201, task.text
    return task.json()


def _run_idempotent_cycles() -> object:
    async def run():
        from temporalio.testing import WorkflowEnvironment

        async with await WorkflowEnvironment.start_time_skipping() as env:
            queue = f"notifications-{uuid.uuid4().hex[:8]}"
            worker = _activity_worker(env.client, queue)
            async with worker:
                handle = await env.client.start_workflow(
                    NotificationWorkflow.run,
                    NotificationWorkflowInput(max_cycles=2, interval_seconds=0, scan=True),
                    id=f"wf-{uuid.uuid4().hex[:8]}",
                    task_queue=queue,
                )
                return await handle.result()

    return asyncio.run(run())


def test_workflow_runs_real_activities_and_is_idempotent(owner):
    task = _due_task(owner)
    result = _run_idempotent_cycles()

    assert result.cycles == 2
    # Cycle 1 scans the due task; cycle 2's scan is deduped by the existing outbox key.
    assert result.scanned == 1
    assert result.delivered["sent"] == 1
    with session_factory()() as db:
        rows = list(
            db.scalars(
                select(NotificationOutbox).where(
                    NotificationOutbox.object_id == uuid.UUID(task["id"])
                )
            )
        )
        assert len(rows) == 1
        assert rows[0].status == "sent"
        assert rows[0].event_type == "task_deadline"


def test_workflow_cancellation_stops_the_durable_loop(owner):
    _due_task(owner)

    async def run():
        from temporalio.testing import WorkflowEnvironment

        async with await WorkflowEnvironment.start_time_skipping() as env:
            queue = f"notifications-{uuid.uuid4().hex[:8]}"
            worker = _activity_worker(env.client, queue)
            async with worker:
                handle = await env.client.start_workflow(
                    NotificationWorkflow.run,
                    NotificationWorkflowInput(
                        max_cycles=None, interval_seconds=3600, scan=True
                    ),
                    id=f"wf-{uuid.uuid4().hex[:8]}",
                    task_queue=queue,
                )
                # Let at least one real cycle finish, then cancel the durable loop instead of
                # interrupting an activity's database connection.
                for _ in range(200):
                    if await handle.query(NotificationWorkflow.cycles) >= 1:
                        break
                    await asyncio.sleep(0.02)
                await handle.cancel()
                return await handle.result()

    result = asyncio.run(run())
    assert result.cancelled is True
    assert result.cycles >= 1


def test_worker_entrypoint_and_fallback_selection(monkeypatch, settings):
    # Entrypoints import cleanly even when Temporal is not configured.
    assert temporal_worker.temporal_configured() is False

    calls = {"temporal": 0, "loop": 0}
    monkeypatch.setattr(temporal_worker, "main", lambda: calls.__setitem__("temporal", 1))
    monkeypatch.setattr(
        notification_worker.OutboxWorker,
        "run_forever",
        lambda self: calls.__setitem__("loop", 1),
    )

    settings.set(temporal_enabled=True, temporal_host="localhost:7233")
    notification_worker.main()
    assert calls == {"temporal": 1, "loop": 0}

    calls.update(temporal=0, loop=0)
    settings.set(temporal_enabled=False)
    notification_worker.main()
    assert calls == {"temporal": 0, "loop": 1}


@pytest.mark.skipif(
    not TEST_TEMPORAL_HOST,
    reason="set TEST_TEMPORAL_HOST to run against a disposable local Temporal dev server",
)
def test_workflow_against_local_temporal_server(owner):
    task = _due_task(owner)

    async def run():
        from temporalio.client import Client

        client = await Client.connect(TEST_TEMPORAL_HOST)
        queue = f"researchos-it-{uuid.uuid4().hex[:8]}"
        worker = _activity_worker(client, queue)
        async with worker:
            handle = await client.start_workflow(
                NotificationWorkflow.run,
                NotificationWorkflowInput(max_cycles=1, interval_seconds=0),
                id=f"researchos-it-{uuid.uuid4().hex[:8]}",
                task_queue=queue,
            )
            return await handle.result()

    result = asyncio.run(run())
    assert result.cycles == 1 and result.scanned == 1
    with session_factory()() as db:
        row = db.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.object_id == uuid.UUID(task["id"])
            )
        )
        assert row is not None


def test_activities_are_synchronous_for_the_bounded_executor():
    # specs/temporal-workflows.md 3.3: blocking activities run on the worker's fixed pool.
    import inspect

    assert not inspect.iscoroutinefunction(scan_notifications)
    assert not inspect.iscoroutinefunction(deliver_notifications)


def test_client_cli_defaults_to_the_durable_instance():
    # specs/temporal-workflows.md: the no-argument command is the durable single instance.
    from researchos.temporal_client import build_parser

    parser = build_parser()
    assert parser.parse_args([]).max_cycles is None
    assert parser.parse_args(["--once"]).max_cycles is None
    assert parser.parse_args(["--max-cycles", "3"]).max_cycles == 3
