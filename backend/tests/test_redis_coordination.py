"""Redis coordination paths, exercised through redis-py against fakeredis.

See specs/redis-coordination.md.

PostgreSQL is still the authority: these tests assert both the Redis primitive and the
database job state, and the fallback suite (REDIS_URL empty) is covered by the existing
worker/notification/collaboration tests.
"""

import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from researchos import notification_triggers, notifications, redis_client
from researchos.api.health import run_checks
from researchos.api.write_collab import _bounded
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.errors import ApiError
from researchos.main import app
from researchos.models import Job
from researchos.notification_worker import InAppAdapter, OutboxWorker
from researchos.ratelimit import RateLimiter
from researchos.redis_lease import get_lease
from researchos.worker import Worker
from tests.pdf_samples import text_pdf

PREFERENCE_CACHE_KEY = "notification-preferences"


@pytest.fixture
def fake_redis(settings, monkeypatch):
    """A Lua-capable fake Redis server shared by every component in the test."""
    fakeredis = pytest.importorskip("fakeredis")
    server = fakeredis.FakeServer()
    client = fakeredis.FakeRedis(server=server, decode_responses=True)

    monkeypatch.setattr(redis_client, "build_client", lambda url: client)
    redis_client.reset_client()
    settings.set(
        redis_url="redis://127.0.0.1:6379/0",
        redis_prefix="test",
        redis_lock_ttl_seconds=60,
        redis_rate_limit_requests=120,
        redis_rate_limit_window_seconds=60.0,
        redis_cache_ttl_seconds=60,
    )
    yield client
    redis_client.reset_client()
    client.flushall()


def queued_paper(owner) -> dict:
    project = owner.new_project()
    response = owner.upload(project["id"], text_pdf("Redis coordination"))
    assert response.status_code == 202, response.text
    return response.json()


def load_job(job_id: str) -> Job:
    with session_factory()() as db:
        return db.get(Job, uuid.UUID(job_id))


def expire_database_lease(job_id: str) -> None:
    with session_factory()() as db:
        db.execute(
            update(Job)
            .where(Job.id == uuid.UUID(job_id))
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        db.commit()


# --- lease primitive -------------------------------------------------------------------


def test_lease_is_exclusive_and_compare_and_delete_is_token_safe(fake_redis):
    lease = get_lease(get_settings())
    assert lease is not None
    first = lease.acquire("job", "exclusive", ttl_seconds=30)
    assert first
    assert lease.acquire("job", "exclusive", ttl_seconds=30) is None

    # A stale worker cannot delete or extend the current owner's lease.
    assert lease.release("job", "exclusive", "wrong-token") is False
    assert lease.renew("job", "exclusive", "wrong-token", ttl_seconds=30) is False
    assert fake_redis.exists("test:lock:job:exclusive") == 1

    assert lease.release("job", "exclusive", first) is True
    assert fake_redis.exists("test:lock:job:exclusive") == 0
    # The compare-and-delete script removes only the matching token, so a successor wins.
    successor = lease.acquire("job", "exclusive", ttl_seconds=30)
    assert successor


def test_lease_ttl_expires_and_renew_extends(fake_redis):
    lease = get_lease(get_settings())
    assert lease.acquire("job", "short", ttl_seconds=0.2)
    time.sleep(0.35)
    replacement = lease.acquire("job", "short", ttl_seconds=0.2)
    assert replacement

    assert lease.renew("job", "short", replacement, ttl_seconds=1.0) is True
    time.sleep(0.35)
    assert lease.acquire("job", "short", ttl_seconds=1.0) is None
    assert lease.release("job", "short", replacement) is True


def test_lease_does_not_use_redis_when_url_is_empty(settings):
    settings.set(redis_url="")
    assert redis_client.get_client() is None
    assert get_lease(get_settings()) is None
    worker = Worker()
    assert worker.lease is None


# --- parsing worker --------------------------------------------------------------------


def test_worker_does_not_double_claim_while_redis_lease_is_alive(owner, fake_redis):
    paper = queued_paper(owner)
    job_id = paper["parse_job"]["id"]

    first_worker = Worker()
    first = first_worker.claim()
    assert first is not None and first.lock_token
    assert fake_redis.exists(f"test:lock:job:{job_id}") == 1
    expire_database_lease(job_id)

    # The database now offers the row as expired, but the Redis owner is still alive.
    second_worker = Worker()
    assert second_worker.claim() is None
    still_owned = load_job(job_id)
    assert still_owned.status == "running"
    assert still_owned.attempts == 1
    assert still_owned.lease_owner == first_worker.worker_id

    # Releasing the lease lets the second worker take over with a fresh attempt.
    first_worker._release(first)
    assert fake_redis.exists(f"test:lock:job:{job_id}") == 0
    second = second_worker.claim()
    assert second is not None
    assert load_job(job_id).attempts == 1
    assert load_job(job_id).lease_owner == second_worker.worker_id


def test_worker_crash_safe_ttl_allows_recovery(owner, fake_redis, settings):
    settings.set(redis_lock_ttl_seconds=0.2)
    paper = queued_paper(owner)
    job_id = paper["parse_job"]["id"]

    crashed = Worker()
    claim = crashed.claim()
    assert claim is not None and claim.lock_token
    # No clean release: the process is gone and both leases expire.
    expire_database_lease(job_id)
    time.sleep(0.35)

    replacement = Worker().claim()
    assert replacement is not None
    assert replacement.attempt == claim.attempt + 1
    recovered = load_job(job_id)
    assert recovered.status == "running" and recovered.attempts == 2


def test_worker_success_releases_lease_and_keeps_postgres_correct(owner, fake_redis):
    paper = queued_paper(owner)
    job_id = paper["parse_job"]["id"]
    worker = Worker()
    assert worker.run_once() is True

    job = load_job(job_id)
    assert job.status == "succeeded"
    assert job.attempts == 1
    assert job.lease_owner is None and job.lease_expires_at is None
    assert fake_redis.exists(f"test:lock:job:{job_id}") == 0


def test_worker_falls_back_to_database_without_redis(owner, settings):
    settings.set(redis_url="")
    paper = queued_paper(owner)
    worker = Worker()
    claim = worker.claim()
    assert claim is not None and claim.lock_token is None
    worker._release(claim)
    assert load_job(paper["parse_job"]["id"]).status == "queued"


# --- notification worker ----------------------------------------------------------------


def test_notification_scan_uses_a_singleton_lease(fake_redis, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(notification_triggers, "scan", lambda *a, **k: calls.append(1))
    lease = get_lease(get_settings())
    assert lease is not None
    other = lease.acquire("notification", "scan", ttl_seconds=30)
    assert other

    worker = OutboxWorker(settings=get_settings(), adapters={"inapp": InAppAdapter()})
    worker.run_once()
    assert calls == []  # another worker owns the scan

    assert lease.release("notification", "scan", other) is True
    worker._next_scan = 0.0
    worker.run_once()
    assert calls == [1]


def test_notification_scan_runs_when_redis_is_disabled(settings, monkeypatch):
    settings.set(redis_url="")
    calls: list[int] = []
    monkeypatch.setattr(notification_triggers, "scan", lambda *a, **k: calls.append(1))
    worker = OutboxWorker(settings=get_settings(), adapters={"inapp": InAppAdapter()})
    worker.run_once()
    assert calls == [1]


# --- rate limiting ----------------------------------------------------------------------


def test_redis_rate_limit_counts_and_isolates_users_and_actions(fake_redis):
    limiter = RateLimiter()
    user = uuid.uuid4()
    other = uuid.uuid4()
    assert limiter.allow(user, "snapshot", 2, 60)
    assert limiter.allow(user, "snapshot", 2, 60)
    assert limiter.allow(user, "snapshot", 2, 60) is False
    assert limiter.allow(user, "comment", 2, 60) is True
    assert limiter.allow(other, "snapshot", 2, 60) is True


def test_redis_rate_limit_window_expires(fake_redis):
    limiter = RateLimiter()
    user = uuid.uuid4()
    assert limiter.allow(user, "snapshot", 1, 0.2)
    assert limiter.allow(user, "snapshot", 1, 0.2) is False
    time.sleep(0.35)
    assert limiter.allow(user, "snapshot", 1, 0.2)


def test_rate_limit_falls_back_in_process_without_redis(settings):
    settings.set(redis_url="")
    limiter = RateLimiter()
    user = uuid.uuid4()
    assert limiter.allow(user, "snapshot", 1, 60)
    assert limiter.allow(user, "snapshot", 1, 60) is False


def test_rate_limit_429_contract_is_unchanged(fake_redis):
    user = uuid.uuid4()
    _bounded(user, "snapshot", limit=1, window=60)
    with pytest.raises(ApiError) as error:
        _bounded(user, "snapshot", limit=1, window=60)
    assert error.value.status == 429
    assert error.value.code == "collab_rate_limited"
    assert error.value.message == "too many collaboration writes; retry later"


# --- preference cache -------------------------------------------------------------------


PREFERENCES = {
    "inapp_enabled": True,
    "email_enabled": True,
    "quiet_start_minute": 1320,
    "quiet_end_minute": 420,
    "timezone": "Asia/Shanghai",
    "event_opt_outs": ["meeting_reminder"],
    "unsubscribed": False,
}


def test_preference_cache_is_invalidated_by_put(owner, fake_redis):
    user_id = uuid.UUID(owner.user["id"])
    first = owner.client.get("/api/v1/notifications/preferences").json()
    assert first["email_enabled"] is False
    cache_key = f"test:cache:{PREFERENCE_CACHE_KEY}:{user_id}"
    assert fake_redis.exists(cache_key) == 1

    # A write that bypasses the API leaves the cached view in place ...
    with session_factory()() as db:
        notifications.save_preferences(db, user_id, {**PREFERENCES, "email_enabled": True})
        db.commit()
    stale = owner.client.get("/api/v1/notifications/preferences").json()
    assert stale["email_enabled"] is False

    # ... while the real PUT path invalidates explicitly and the next GET is fresh.
    saved = owner.client.put("/api/v1/notifications/preferences", json=PREFERENCES)
    assert saved.status_code == 200
    assert saved.json()["email_enabled"] is True
    assert fake_redis.exists(cache_key) == 0  # the write invalidated the old entry
    assert owner.client.get("/api/v1/notifications/preferences").json()["email_enabled"] is True
    assert fake_redis.exists(cache_key) == 1  # the next read repopulates it


def test_preference_cache_is_ttl_bounded(owner, fake_redis, settings):
    settings.set(redis_cache_ttl_seconds=1)
    user_id = uuid.UUID(owner.user["id"])
    assert owner.client.get("/api/v1/notifications/preferences").json()["email_enabled"] is False
    with session_factory()() as db:
        notifications.save_preferences(db, user_id, {**PREFERENCES, "email_enabled": True})
        db.commit()
    time.sleep(1.15)
    fresh = owner.client.get("/api/v1/notifications/preferences").json()
    assert fresh["email_enabled"] is True


def test_delivery_path_never_reads_the_cached_preferences(owner, fake_redis):
    user_id = uuid.UUID(owner.user["id"])
    assert owner.client.get("/api/v1/notifications/preferences").json()["inapp_enabled"] is True

    with session_factory()() as db:
        notifications.save_preferences(db, user_id, {**PREFERENCES, "inapp_enabled": False})
        db.commit()
        # The worker-facing helper defaults to cached=False even after a cached API GET.
        fresh = notifications.preference_values(db, user_id)
        assert fresh["inapp_enabled"] is False


# --- health and log safety --------------------------------------------------------------


def test_health_reports_disabled_redis_and_stays_ready(settings):
    settings.set(redis_url="")
    Worker().beat()
    response = TestClient(app).get("/health/ready")
    assert response.status_code == 200
    assert response.json()["checks"]["redis"] == {"status": "disabled"}


def test_health_reports_redis_ok(fake_redis):
    Worker().beat()
    response = TestClient(app).get("/health/ready")
    assert response.status_code == 200
    assert response.json()["checks"]["redis"] == {"status": "ok"}


def test_health_failure_does_not_leak_credentials(settings, monkeypatch):
    def broken(url):
        raise ConnectionError("refused")

    monkeypatch.setattr(redis_client, "build_client", broken)
    redis_client.reset_client()
    settings.set(redis_url="redis://user:hunter2@127.0.0.1:6399/0")
    checks = run_checks()
    assert checks["redis"]["status"] == "failed"
    assert checks["redis"]["detail"] == "unreachable (ConnectionError)"
    assert "hunter2" not in str(checks)
    assert "127.0.0.1" not in str(checks)
    redis_client.reset_client()
