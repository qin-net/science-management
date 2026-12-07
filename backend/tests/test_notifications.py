"""Notification outbox, dedupe and permissions (AUDIT-08, specs/notifications.md).

Real PostgreSQL, fake channel adapters only. No SMTP is constructed and nothing leaves the
process, even when the email channel is enabled.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, func, select

from researchos import notification_triggers, notifications
from researchos.db import session_factory
from researchos.models import (
    NotificationOutbox,
    NotificationPreference,
    Task,
    WorkspaceMember,
)
from researchos.notification_worker import (
    FakeEmailAdapter,
    InAppAdapter,
    deliver_batch,
)
from tests.conftest import Account, add_member


def user_id(account: Account) -> uuid.UUID:
    return uuid.UUID(account.user["id"])


def workspace_id(account: Account) -> uuid.UUID:
    return uuid.UUID(account.workspace_id)


def adapters(email: FakeEmailAdapter | None = None):
    return {"inapp": InAppAdapter(), "email": email or FakeEmailAdapter()}


def save_prefs(db, uid: uuid.UUID, **overrides) -> None:
    values = {
        "inapp_enabled": True,
        "email_enabled": False,
        "quiet_start_minute": None,
        "quiet_end_minute": None,
        "timezone": "UTC",
        "event_opt_outs": [],
        "unsubscribed": False,
    }
    values.update(overrides)
    notifications.save_preferences(db, uid, values)


def seed(
    db,
    account: Account,
    *,
    dedupe: str = "event-1",
    event_type: str = "daily_report",
    title: str = "科研日报已生成",
    body: str = "今天的研究日报已生成。",
):
    return notifications.notify(
        db,
        recipients=[user_id(account)],
        event_type=event_type,
        object_type="workspace",
        object_id=workspace_id(account),
        object_version=1,
        dedupe_key=dedupe,
        title=title,
        body=body,
        workspace_id=workspace_id(account),
    )


def rows_for(account: Account):
    with session_factory()() as db:
        return list(
            db.scalars(
                select(NotificationOutbox)
                .where(NotificationOutbox.recipient_id == user_id(account))
                .order_by(NotificationOutbox.created_at, NotificationOutbox.id)
            )
        )


def deliver(
    *,
    now: datetime | None = None,
    email: FakeEmailAdapter | None = None,
    max_attempts=3,
    retry_base_seconds: float = 0,
):
    with session_factory()() as db:
        counts = deliver_batch(
            db,
            adapters=adapters(email),
            now=now,
            limit=50,
            max_attempts=max_attempts,
            retry_base_seconds=retry_base_seconds,
        )
        db.commit()
    return counts


def test_n1_repeated_events_and_retries_never_duplicate_in_app_rows(owner: Account):
    with session_factory()() as db:
        assert seed(db, owner) == 1
        assert seed(db, owner) == 0  # same recipient and dedupe key
        db.commit()
    assert len(rows_for(owner)) == 1

    deliver()
    with session_factory()() as db:
        first = db.scalar(select(NotificationOutbox))
        assert first is not None
        first_id = first.id
        assert first.status == "sent"
        assert seed(db, owner) == 0  # delivered, but still no second row
        db.commit()
    assert [row.id for row in rows_for(owner)] == [first_id]


def test_n2_failed_delivery_retries_the_same_row_with_backoff(owner: Account):
    now = datetime.now(UTC)
    with session_factory()() as db:
        save_prefs(db, user_id(owner), inapp_enabled=False, email_enabled=True)
        seed(db, owner, dedupe="retry")
        db.commit()
    failing = FakeEmailAdapter(failures=1)
    first = deliver(now=now, email=failing, retry_base_seconds=60)
    assert first["failed"] == 1
    with session_factory()() as db:
        row = db.scalar(
            select(NotificationOutbox).where(NotificationOutbox.channel == "email")
        )
        assert row is not None
        assert row.status == "failed" and row.attempts == 1
        assert row.retry_at is not None and row.retry_at > now
        row_id, retry_at = row.id, row.retry_at
        assert seed(db, owner, dedupe="retry") == 0
        db.commit()

    second = deliver(now=retry_at + timedelta(seconds=1), email=failing)
    assert second["sent"] == 1
    with session_factory()() as db:
        row = db.get(NotificationOutbox, row_id)
        assert row is not None
        assert row.status == "sent" and row.attempts == 1
        assert row.retry_at is None
        email_rows = list(
            db.scalars(
                select(NotificationOutbox).where(NotificationOutbox.channel == "email")
            )
        )
        assert len(email_rows) == 1
    assert failing.delivered == ["retry::email"]


def test_n3_permission_loss_suppresses_and_strips_content(owner: Account):
    member = add_member(owner, "viewer")
    with session_factory()() as db:
        seed(db, member, dedupe="private", title="机密项目动态", body="受限制的正文")
        db.commit()
    with session_factory()() as db:
        db.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.user_id == user_id(member),
                WorkspaceMember.workspace_id == workspace_id(owner),
            )
        )
        db.commit()

    counts = deliver()
    assert counts["suppressed"] == 1
    with session_factory()() as db:
        row = db.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.recipient_id == user_id(member)
            )
        )
        assert row is not None
        assert row.status == "suppressed"
        assert row.title == "" and row.body == ""
        assert row.last_error == "recipient_lost_access"


def test_n4_deadline_change_revokes_the_old_revision_and_rescans(owner: Account):
    project = owner.new_project()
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
    body = task.json()
    now = datetime.now(UTC)
    with session_factory()() as db:
        notification_triggers.scan_task_deadlines(db, now, due_days=2)
        db.commit()
        old = db.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.object_id == uuid.UUID(body["id"])
            )
        )
        assert old is not None and old.status == "pending" and old.object_version == 1
        old_id = old.id

    new_due = due + timedelta(days=1)
    changed = owner.client.patch(
        f"/api/v1/projects/{project['id']}/tasks/{body['id']}",
        json={"expected_version": body["version"], "due_date": new_due.isoformat()},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["due_date"] == new_due.isoformat()

    with session_factory()() as db:
        old = db.get(NotificationOutbox, old_id)
        assert old is not None and old.status == "suppressed"
        assert old.title == "" and old.body == ""
        notification_triggers.scan_task_deadlines(db, now, due_days=2)
        db.commit()
        rows = list(
            db.scalars(
                select(NotificationOutbox)
                .where(NotificationOutbox.object_id == uuid.UUID(body["id"]))
                .order_by(NotificationOutbox.created_at)
            )
        )
        assert len(rows) == 2
        assert rows[0].status == "suppressed"
        assert rows[1].status == "pending"
        assert new_due.isoformat() in rows[1].dedupe_key


def test_n4b_task_scan_reaches_backlog_beyond_one_page(owner: Account):
    """A 500-row page must not starve the rest of the backlog on every later scan."""

    project = owner.new_project()
    ws, pid, uid = (
        uuid.UUID(owner.workspace_id),
        uuid.UUID(project["id"]),
        uuid.UUID(owner.user["id"]),
    )
    due = datetime.now(UTC).date() + timedelta(days=1)
    total = notification_triggers.SCAN_LIMIT + 1
    with session_factory()() as db:
        db.add_all(
            [
                Task(
                    workspace_id=ws,
                    project_id=pid,
                    created_by=uid,
                    title=f"backlog {index}",
                    description="",
                    status="todo",
                    priority="normal",
                    version=1,
                    assignee_id=uid,
                    due_date=due,
                )
                for index in range(total)
            ]
        )
        db.commit()
        now = datetime.now(UTC)
        assert notification_triggers.scan_task_deadlines(db, now, due_days=2) == (
            notification_triggers.SCAN_LIMIT
        )
        db.commit()
        # The second scan skips rows already in the outbox and reaches the last one.
        assert notification_triggers.scan_task_deadlines(db, now, due_days=2) == 1
        db.commit()
        stored = db.scalar(
            select(func.count())
            .select_from(NotificationOutbox)
            .where(
                NotificationOutbox.recipient_id == uid,
                NotificationOutbox.project_id == pid,
                NotificationOutbox.event_type == "task_deadline",
            )
        )
        assert stored == total


def test_n5_quiet_hours_delay_delivery_until_the_local_window_ends(owner: Account):
    now = datetime.now(UTC)
    minute = now.astimezone(ZoneInfo("UTC")).hour * 60 + now.minute
    with session_factory()() as db:
        save_prefs(
            db,
            user_id(owner),
            quiet_start_minute=(minute - 5) % 1440,
            quiet_end_minute=(minute + 5) % 1440,
            timezone="UTC",
        )
        seed(db, owner, dedupe="quiet")
        db.commit()

    # The row is queued with a future retry_at, so this cycle does not deliver it.
    assert deliver(now=now)["sent"] == 0
    with session_factory()() as db:
        row = db.scalar(select(NotificationOutbox))
        assert row is not None
        assert row.status == "pending"
        assert row.retry_at is not None and row.retry_at > now
        retry_at = row.retry_at

    assert owner.client.get("/api/v1/notifications").json()["items"] == []
    assert deliver(now=retry_at + timedelta(seconds=1))["sent"] == 1
    page = owner.client.get("/api/v1/notifications").json()
    assert [item["title"] for item in page["items"]] == ["科研日报已生成"]


def test_n6_unsubscribe_suppresses_new_and_pending_rows(owner: Account):
    with session_factory()() as db:
        seed(db, owner, dedupe="before-unsubscribe")
        db.commit()
    with session_factory()() as db:
        save_prefs(db, user_id(owner), unsubscribed=True)
        db.commit()
    assert deliver()["suppressed"] == 1
    with session_factory()() as db:
        assert seed(db, owner, dedupe="after-unsubscribe") == 1
        db.commit()
        rows = list(db.scalars(select(NotificationOutbox)))
        assert {row.status for row in rows} == {"suppressed"}
        assert all(row.title == "" and row.body == "" for row in rows)


def test_n7_mark_read_and_read_all_are_per_user_and_private(owner: Account, outsider: Account):
    with session_factory()() as db:
        seed(db, owner, dedupe="one", title="第一条")
        seed(db, owner, dedupe="two", title="第二条")
        db.commit()
    deliver()

    listed = owner.client.get("/api/v1/notifications?unread=true")
    assert listed.status_code == 200
    assert listed.headers["cache-control"] == "private, no-store"
    page = listed.json()
    assert page["unread_count"] == 2 and len(page["items"]) == 2
    first = page["items"][0]
    assert outsider.client.get("/api/v1/notifications").json()["items"] == []
    assert (
        outsider.client.post(f"/api/v1/notifications/{first['id']}/read").status_code == 404
    )

    read = owner.client.post(f"/api/v1/notifications/{first['id']}/read")
    assert read.status_code == 200
    assert read.json()["status"] == "read" and read.json()["read_at"] is not None
    assert owner.client.get("/api/v1/notifications?unread=true").json()["unread_count"] == 1

    all_read = owner.client.post("/api/v1/notifications/read-all")
    assert all_read.status_code == 200 and all_read.json()["updated"] == 1
    assert owner.client.get("/api/v1/notifications?unread=true").json()["items"] == []


def test_n8_pagination_utc_and_preferences_headers(owner: Account):
    with session_factory()() as db:
        for index in range(3):
            seed(db, owner, dedupe=f"page-{index}", title=f"通知 {index}")
        db.commit()
    deliver()

    first = owner.client.get("/api/v1/notifications?limit=2&offset=0")
    assert first.headers["cache-control"] == "private, no-store"
    assert first.json()["has_more"] is True
    assert len(first.json()["items"]) == 2 and first.json()["unread_count"] == 3
    second = owner.client.get("/api/v1/notifications?limit=2&offset=2")
    assert second.json()["has_more"] is False
    assert len(second.json()["items"]) == 1
    assert {
        *[item["id"] for item in first.json()["items"]],
        *[item["id"] for item in second.json()["items"]],
    } == {item["id"] for item in owner.client.get("/api/v1/notifications?limit=10").json()["items"]}
    for item in first.json()["items"] + second.json()["items"]:
        assert datetime.fromisoformat(item["created_at"]).utcoffset() == timedelta(0)

    prefs = owner.client.get("/api/v1/notifications/preferences")
    assert prefs.status_code == 200
    assert prefs.headers["cache-control"] == "private, no-store"
    assert prefs.json()["inapp_enabled"] is True
    assert prefs.json()["timezone"] == "UTC"


def test_n9_preferences_round_trip_and_validation(owner: Account):
    payload = {
        "inapp_enabled": True,
        "email_enabled": True,
        "quiet_start_minute": 1320,
        "quiet_end_minute": 420,
        "timezone": "Asia/Shanghai",
        "event_opt_outs": ["meeting_reminder", "daily_report"],
        "unsubscribed": False,
    }
    saved = owner.client.put("/api/v1/notifications/preferences", json=payload)
    assert saved.status_code == 200, saved.text
    assert saved.json() | {"updated_at": None} == payload | {"updated_at": None}
    prefs = owner.client.get("/api/v1/notifications/preferences").json()
    assert prefs["quiet_start_minute"] == 1320

    for bad in (
        {**payload, "timezone": "Mars/Olympus"},
        {**payload, "quiet_start_minute": None},
        {**payload, "quiet_start_minute": 600, "quiet_end_minute": 600},
        {**payload, "event_opt_outs": ["not_an_event"]},
    ):
        assert owner.client.put("/api/v1/notifications/preferences", json=bad).status_code == 422


def test_n10_payload_bounds_and_event_type_are_enforced(owner: Account):
    with session_factory()() as db:
        common = dict(
            recipients=[user_id(owner)],
            event_type="daily_report",
            object_type="workspace",
            object_id=workspace_id(owner),
            object_version=1,
            dedupe_key="bounds",
            workspace_id=workspace_id(owner),
        )
        for kwargs in (
            {"title": "x" * 201, "body": ""},
            {"title": "ok", "body": "y" * 1001},
            {"title": "ok", "body": "bad\x00"},
            {"title": "ok", "body": "bad\x01"},
            {"title": "ok", "body": "bad\x7f"},
            {"title": "bad\x1b", "body": ""},
            {"title": "ok", "body": "", "dedupe_key": "k" * 221},
            {"title": "ok", "body": "", "dedupe_key": "bad\rkey"},
            {"title": "ok", "body": "", "dedupe_key": "bad\x7fkey"},
            {"title": "ok", "body": "", "event_type": "unknown_event"},
        ):
            with pytest.raises(notifications.NotificationError):
                notifications.notify(db, **{**common, **kwargs})


def test_n11_lost_access_marks_delivered_content_unavailable(owner: Account):
    member = add_member(owner, "viewer")
    with session_factory()() as db:
        seed(db, member, dedupe="visible", title="可见标题", body="可见正文")
        db.commit()
    deliver()
    assert member.client.get("/api/v1/notifications").json()["items"][0]["content_available"]

    with session_factory()() as db:
        db.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.user_id == user_id(member),
                WorkspaceMember.workspace_id == workspace_id(owner),
            )
        )
        db.commit()
    item = member.client.get("/api/v1/notifications").json()["items"][0]
    assert item["content_available"] is False
    assert item["title"] == "内容不可用" and item["body"] == ""


def test_n12_email_channel_is_fake_and_optional(owner: Account):
    with session_factory()() as db:
        save_prefs(db, user_id(owner), email_enabled=True)
        seed(db, owner, dedupe="mail")
        db.commit()
    fake = FakeEmailAdapter()
    counts = deliver(email=fake)
    assert counts["sent"] == 2  # in-app plus the fake email adapter
    assert fake.delivered == ["mail::email"]
    with session_factory()() as db:
        channels = {
            row.channel: row.status for row in db.scalars(select(NotificationOutbox))
        }
        assert channels == {"inapp": "sent", "email": "sent"}
        pref = db.get(NotificationPreference, user_id(owner))
        assert pref is not None and pref.email_enabled is True


def test_n13_meeting_reminder_reuses_materialized_occurrences(owner: Account):
    project = owner.new_project()
    starts = datetime.now(UTC) + timedelta(minutes=30)
    meeting = owner.client.post(
        f"/api/v1/projects/{project['id']}/meetings",
        json={"title": "每周组会", "starts_at": starts.isoformat()},
    )
    assert meeting.status_code == 201, meeting.text
    now = datetime.now(UTC)
    with session_factory()() as db:
        notification_triggers.scan_meeting_reminders(
            db, now, lead_seconds=3600
        )
        db.commit()
        row = db.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.event_type == "meeting_reminder"
            )
        )
        assert row is not None
        assert row.status == "pending"
        assert row.object_id == uuid.UUID(meeting.json()["id"])
        key = row.dedupe_key
        # A second scan is deduped, whether or not the worker already delivered.
        notification_triggers.scan_meeting_reminders(db, now, lead_seconds=3600)
        db.commit()
        assert (
            db.scalar(
                select(NotificationOutbox).where(
                    NotificationOutbox.event_type == "meeting_reminder"
                )
            ).dedupe_key
            == key
        )
        assert len(list(db.scalars(select(NotificationOutbox)))) == 1


def test_n14_assignment_and_experiment_triggers_notify_other_members(owner: Account):
    project = owner.new_project()
    member = add_member(owner, "member")
    task = owner.client.post(
        f"/api/v1/projects/{project['id']}/tasks",
        json={
            "title": "复现实验",
            "assignee_id": member.user["id"],
            "due_date": date.today().isoformat(),
        },
    )
    assert task.status_code == 201, task.text
    run = member.client.post(
        f"/api/v1/projects/{project['id']}/experiment-runs",
        json={
            "title": "Baseline",
            "commit": "A" * 40,
            "dataset_version": "v1",
            "environment": "Python",
            "seed": 0,
            "result": "failed",
            "outcome": "failed",
        },
    )
    assert run.status_code == 201, run.text

    with session_factory()() as db:
        assignment = db.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.recipient_id == user_id(member),
                NotificationOutbox.event_type == "task_assignment",
            )
        )
        experiment = db.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.recipient_id == user_id(owner),
                NotificationOutbox.event_type == "experiment_failed",
            )
        )
        assert assignment is not None and assignment.status == "pending"
        assert experiment is not None and experiment.status == "pending"
        assert "复现实验" in assignment.title
        assert "Baseline" in experiment.title


def test_notification_copy_is_flattened_before_validation():
    """Producer-side text must not crash notify or smuggle controls into the outbox (N10)."""
    assert notifications.flatten("组会\n提醒\t\x01请\x7f准时") == "组会 提醒 请 准时"
    assert notifications.clip("a\nb" + "c" * 30, 10) == "a bcccccc…"
    assert notifications.clip("  plain title  ", 50) == "plain title"
