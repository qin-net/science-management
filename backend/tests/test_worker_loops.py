"""Loop, SMTP, lease and drain branches for the auxiliary workers."""

import sys
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from researchos import (
    analysis_worker,
    knowledge_worker,
    notification_triggers,
    notification_worker,
    notifications,
)
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.errors import ApiError
from researchos.models import (
    AgentExecution,
    AnalysisCheckpoint,
    ModelCall,
    NotificationOutbox,
    PaperIndex,
    User,
    utcnow,
)
from researchos.worker import Worker
from tests.pdf_samples import text_pdf
from tests.test_literature_analysis import project_base, start

# --------------------------------------------------------------------------------------
# analysis_worker


def test_analysis_main_survives_worker_errors(monkeypatch):
    monkeypatch.setattr(analysis_worker, "configure_logging", lambda _level: None)
    attempts = iter(
        [True, OperationalError("stmt", {}, Exception("db")), ValueError("boom"), False]
    )
    monkeypatch.setattr(analysis_worker, "run_once", lambda: next(attempts))
    radar_results = iter([True, True, True, False])
    monkeypatch.setattr(analysis_worker.radar_schedule, "run_once", lambda: next(radar_results))

    def stop(_seconds):
        raise SystemExit

    monkeypatch.setattr(analysis_worker.time, "sleep", stop)
    with pytest.raises(SystemExit):
        analysis_worker.main()


def test_analysis_main_survives_radar_errors(monkeypatch):
    monkeypatch.setattr(analysis_worker, "configure_logging", lambda _level: None)
    run_results = iter([True, True, False])
    monkeypatch.setattr(analysis_worker, "run_once", lambda: next(run_results))

    events: list[str] = []

    def radar():
        events.append("radar")
        if len(events) == 1:
            raise OperationalError("stmt", {}, Exception("db"))
        if len(events) == 2:
            raise ValueError("radar")
        return False

    monkeypatch.setattr(analysis_worker.radar_schedule, "run_once", radar)

    def stop(_seconds):
        raise SystemExit

    monkeypatch.setattr(analysis_worker.time, "sleep", stop)
    with pytest.raises(SystemExit):
        analysis_worker.main()


def test_analysis_worker_ignores_non_terminal_errors(owner, monkeypatch):
    _, base = project_base(owner)
    start(owner, base, automatic=True)

    def conflict(*_args, **_kwargs):
        raise ApiError(409, "conflict", "try again")

    monkeypatch.setattr(analysis_worker.analysis, "advance", conflict)
    assert analysis_worker.run_once() is False


def test_analysis_worker_fails_inactive_actors_and_releases_reservations(owner):
    pid, base = project_base(owner)
    path = start(owner, base, automatic=True)
    ident = uuid.UUID(path.rsplit("/", 1)[-1])
    with session_factory()() as db:
        point = db.get_one(AnalysisCheckpoint, ident)
        user = db.get_one(User, uuid.UUID(owner.user["id"]))
        call = ModelCall(
            workspace_id=uuid.UUID(owner.workspace_id),
            project_id=uuid.UUID(pid),
            user_id=user.id,
            kind="ask",
            model="fake",
            status="started",
        )
        db.add(call)
        db.flush()
        point.call_id = call.id
        point.deadline = utcnow() - timedelta(seconds=1)
        point.external_status = None
        point.external_deadline = None
        user.is_active = False
        db.commit()
        call_id = call.id

    assert analysis_worker.run_once() is True
    with session_factory()() as db:
        run = db.get_one(AgentExecution, ident)
        point = db.get_one(AnalysisCheckpoint, ident)
        call = db.get_one(ModelCall, call_id)
        assert run.status == "failed" and point.reason == "forbidden"
        assert call.status == "failed" and call.error_class == "outcome_unknown"


def test_analysis_worker_skips_stale_steps_and_live_reservations(owner, monkeypatch):
    _, base = project_base(owner)
    start(owner, base, automatic=True)

    def forbidden(*_args, **_kwargs):
        raise ApiError(403, "forbidden", "no")

    monkeypatch.setattr(analysis_worker.analysis, "advance", forbidden)

    stale = SimpleNamespace(status="queued")
    monkeypatch.setattr(
        analysis_worker.analysis,
        "lock_run",
        lambda *_a, **_k: (stale, SimpleNamespace(step=99, deadline=None, external_deadline=None)),
    )
    assert analysis_worker.run_once() is False

    live = SimpleNamespace(
        step=0,
        deadline=utcnow() + timedelta(minutes=5),
        external_deadline=None,
    )
    monkeypatch.setattr(analysis_worker.analysis, "lock_run", lambda *_a, **_k: (stale, live))
    assert analysis_worker.run_once() is False


# --------------------------------------------------------------------------------------
# notification_worker


class FakeSMTP:
    instances: list["FakeSMTP"] = []
    fail = False

    def __init__(self, host, port, timeout=10):
        self.host, self.port, self.timeout = host, port, timeout
        self.started_tls = False
        self.login_args = None
        self.message = None
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def starttls(self):
        self.started_tls = True

    def login(self, username, password):
        self.login_args = (username, password)

    def send_message(self, message):
        if FakeSMTP.fail:
            raise OSError("smtp down")
        self.message = message


def test_send_email_without_and_with_smtp(monkeypatch, settings):
    settings.set(smtp_host="")
    assert notification_worker.send_email(get_settings(), "a@example.com", "s", "b") is False

    FakeSMTP.instances.clear()
    FakeSMTP.fail = False
    monkeypatch.setattr(notification_worker.smtplib, "SMTP", FakeSMTP)
    settings.set(
        smtp_host="smtp.example.com",
        smtp_port=2525,
        smtp_username="user",
        smtp_password=SecretStr("secret"),
        smtp_from="",
        smtp_starttls=True,
    )
    assert notification_worker.send_email(get_settings(), "a@example.com", "subject", "body")
    sent = FakeSMTP.instances[-1]
    assert sent.started_tls and sent.login_args == ("user", "secret")
    assert sent.message["To"] == "a@example.com"

    FakeSMTP.fail = True
    with pytest.raises(notification_worker.DeliveryError, match="OSError"):
        notification_worker.send_email(get_settings(), "a@example.com", "s", "b")


def test_smtp_adapter_and_builder_choose_the_configured_channel(owner, monkeypatch, settings):
    settings.set(smtp_host="smtp.example.com", smtp_from="ResearchOS <r@example.com>")
    adapter = notification_worker.SmtpEmailAdapter(get_settings())
    assert adapter.sender.startswith("ResearchOS")
    assert isinstance(notification_worker.build_adapters(get_settings())["email"], type(adapter))

    custom = notification_worker.FakeEmailAdapter()
    assert notification_worker.build_adapters(get_settings(), custom)["email"] is custom

    with session_factory()() as db:
        row = SimpleNamespace(recipient_id=uuid.uuid4(), title="t", body="b")
        with pytest.raises(notification_worker.DeliveryError, match="recipient email"):
            adapter.deliver(db, row)

    sent = []
    monkeypatch.setattr(
        notification_worker,
        "send_email",
        lambda _s, to, subject, body: sent.append((to, subject, body)) or True,
    )
    with session_factory()() as db:
        user = db.scalars(select(User)).first()
        email = user.email
        row = SimpleNamespace(recipient_id=user.id, title=None, body=None)
        adapter.deliver(db, row)
    assert sent and sent[0][0] == email


def _outbox(user_id: uuid.UUID, channel: str = "inapp", key: str = "k") -> NotificationOutbox:
    return NotificationOutbox(
        recipient_id=user_id,
        channel=channel,
        event_type="test",
        object_type="project",
        object_id=None,
        dedupe_key=key,
        status="pending",
        attempts=0,
        object_version=1,
    )


def test_deliver_batch_handles_delay_suppression_and_missing_channels(owner, monkeypatch):
    uid = uuid.UUID(owner.user["id"])
    with session_factory()() as db:
        db.add_all([_outbox(uid, key="delay"), _outbox(uid, key="gone")])
        db.commit()
        rows = {row.dedupe_key: row.id for row in db.scalars(select(NotificationOutbox))}

    retry_at = utcnow() + timedelta(minutes=10)
    actions = {"delay": ("delay", retry_at), "gone": ("deliver", None)}

    def evaluate(_db, row, _now):
        return actions[row.dedupe_key]

    monkeypatch.setattr(notifications, "evaluate_delivery", evaluate)
    with session_factory()() as db:
        counts = notification_worker.deliver_batch(db, adapters={}, now=utcnow())
        db.commit()
        assert counts["delayed"] == 1 and counts["suppressed"] == 1
        delayed = db.get_one(NotificationOutbox, rows["delay"])
        assert delayed.status == "pending" and delayed.retry_at == retry_at
        assert db.get_one(NotificationOutbox, rows["gone"]).status == "suppressed"


def test_outbox_scan_uses_the_lease_and_always_releases(monkeypatch):
    scanned = []
    monkeypatch.setattr(
        notification_triggers, "scan", lambda _db, _now, **_k: scanned.append("scan")
    )

    class Lease:
        def __init__(self):
            self.token = "token"
            self.fail_acquire = False
            self.fail_release = False

        def acquire(self, *_):
            if self.fail_acquire:
                raise RuntimeError("redis")
            return self.token

        def release(self, *_):
            if self.fail_release:
                raise RuntimeError("redis")

    worker = notification_worker.OutboxWorker(get_settings(), adapters={})
    lease = Lease()
    worker.lease = lease
    worker._next_scan = 0

    with session_factory()() as db:
        worker._scan_triggers(db, utcnow())
        assert scanned == ["scan"]
        worker._next_scan = 0
        lease.fail_acquire = True
        worker._scan_triggers(db, utcnow())
        assert scanned == ["scan", "scan"]
        worker._next_scan = 0
        lease.fail_acquire = False
        lease.token = None
        worker._scan_triggers(db, utcnow())
        assert scanned == ["scan", "scan"]
        worker._next_scan = 0
        lease.token = "token"
        lease.fail_release = True
        worker._scan_triggers(db, utcnow())
        assert scanned == ["scan", "scan", "scan"]


def test_outbox_run_forever_and_main_routes(monkeypatch, settings):
    worker = notification_worker.OutboxWorker(get_settings(), adapters={})
    handled = []
    monkeypatch.setattr(notification_worker.signal, "signal", lambda *a: handled.append(a))
    monkeypatch.setattr(notification_worker.time, "sleep", lambda _s: None)
    calls = {"n": 0}

    def run_once():
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("stmt", {}, Exception("db"))
        worker.stopping = True
        return 0

    monkeypatch.setattr(worker, "run_once", run_once)
    worker.run_forever()
    assert len(handled) == 2

    monkeypatch.setattr(notification_worker, "configure_logging", lambda _level: None)
    settings.set(temporal_enabled=True, temporal_host="temporal:7233")
    from researchos import temporal_worker

    monkeypatch.setattr(temporal_worker, "main", lambda: handled.append("temporal"))
    notification_worker.main()
    assert handled[-1] == "temporal"

    settings.set(temporal_enabled=False, temporal_host="")
    monkeypatch.setattr(
        notification_worker,
        "OutboxWorker",
        lambda _settings: SimpleNamespace(
            run_forever=lambda: handled.append("inproc")
        ),
    )
    notification_worker.main()
    assert handled[-1] == "inproc"


# --------------------------------------------------------------------------------------
# knowledge_worker


def _parsed_project(owner) -> str:
    project = owner.new_project()["id"]
    assert owner.upload(project, text_pdf("indexed passage")).status_code == 202
    assert Worker().run_once()
    return project


def test_knowledge_index_marks_oversized_documents(owner, monkeypatch):
    _parsed_project(owner)

    def too_large(*_args):
        raise knowledge_worker.IndexTooLarge

    monkeypatch.setattr(knowledge_worker, "_build", too_large)
    with session_factory()() as db:
        assert knowledge_worker.index_one(db, "unused") is True
        state = db.scalars(select(PaperIndex)).first()
        assert state is not None and state.status == "too_large"


def test_knowledge_index_bounds_the_number_of_chunks(owner, monkeypatch):
    _parsed_project(owner)
    import researchos.knowledge as knowledge

    monkeypatch.setattr(knowledge, "passages", lambda *_a: iter([(0, 1, "x")]))
    monkeypatch.setattr(knowledge_worker, "MAX_CHUNKS", 0)
    with session_factory()() as db:
        assert knowledge_worker.index_one(db, "unused") is True
        assert db.scalars(select(PaperIndex)).first().status == "too_large"


def test_knowledge_main_requires_a_model_and_drains(monkeypatch, settings):
    monkeypatch.setattr(knowledge_worker, "configure_logging", lambda _level: None)
    monkeypatch.setattr(sys, "argv", ["knowledge_worker"])
    settings.set(private_embedding_model_dir="")
    with pytest.raises(SystemExit, match="PRIVATE_EMBEDDING_MODEL_DIR"):
        knowledge_worker.main()

    settings.set(private_embedding_model_dir="/models")
    calls = []
    monkeypatch.setattr(
        knowledge_worker, "index_one", lambda _db, _dir: calls.append(1) or False
    )
    monkeypatch.setattr(sys, "argv", ["knowledge_worker", "--drain"])
    knowledge_worker.main()
    assert calls


def test_knowledge_main_drain_raises_on_database_failure(monkeypatch, settings):
    monkeypatch.setattr(knowledge_worker, "configure_logging", lambda _level: None)
    monkeypatch.setattr(sys, "argv", ["knowledge_worker", "--drain"])
    settings.set(private_embedding_model_dir="/models")

    def failing(*_args):
        raise IntegrityError("stmt", {}, Exception("fk"))

    monkeypatch.setattr(knowledge_worker, "index_one", failing)
    with pytest.raises(SystemExit):
        knowledge_worker.main()
