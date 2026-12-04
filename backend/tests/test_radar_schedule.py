"""Daily Radar claims, scope isolation and publication against the fake public sources."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest
from sqlalchemy import text

from researchos import radar_schedule
from researchos.db import get_engine
from tests.conftest import add_member
from tests.fake_upstream import ARXIV_EMPTY, Reply

START = datetime(2026, 12, 3, 0, 30, tzinfo=UTC)
CONFIG = {
    "enabled": True,
    "timezone": "Asia/Shanghai",
    "minute_of_day": 540,
    "allow_public_search": True,
}
SCOPE = {"query": "attention", "sources": ["arxiv"], "limit": 7}


@pytest.fixture
def clock(monkeypatch):
    now = [START]
    monkeypatch.setattr(radar_schedule, "utcnow", lambda: now[0])
    return now


def track(owner):
    project = owner.new_project()
    radar = f"/api/v1/projects/{project['id']}/radar"
    watch = owner.client.post(f"{radar}/watches", json=SCOPE)
    assert watch.status_code == 200, watch.text
    return project, radar, f"{radar}/watches/{watch.json()['id']}/subscription"


def setup(actor, endpoint, **overrides):
    response = actor.client.put(endpoint, json={**CONFIG, **overrides})
    assert response.status_code == 200, response.text
    return response.json()


def subscription(owner, radar):
    return owner.client.get(f"{radar}/watches").json()[0]["subscription"]


def clear_cache():
    with get_engine().begin() as conn:
        conn.execute(text("DELETE FROM search_cache"))


def test_daily_scope_consent_and_recovery(owner, outsider, clock, upstream):
    _, radar, endpoint = track(owner)
    viewer = add_member(owner, "viewer")
    unconfirmed = owner.client.put(endpoint, json={**CONFIG, "allow_public_search": False})
    assert unconfirmed.status_code == 422
    assert viewer.client.put(endpoint, json=CONFIG).status_code == 403
    assert outsider.client.put(endpoint, json=CONFIG).status_code == 404
    assert radar_schedule.next_slot("UTC", 15, START) == datetime(2026, 12, 4, 0, 15, tzinfo=UTC)

    first = setup(owner, endpoint)
    assert datetime.fromisoformat(first["next_run_at"]) == datetime(2026, 12, 3, 1, tzinfo=UTC)
    clock[0] += timedelta(minutes=10)
    assert setup(owner, endpoint) == first
    assert subscription(viewer, radar) == first
    assert not radar_schedule.run_once() and upstream.count("arxiv") == 0

    clock[0] = datetime(2026, 12, 5, 2, tzinfo=UTC)
    assert radar_schedule.run_once()
    assert not radar_schedule.run_once()
    assert upstream.count("arxiv") == 1
    (sample,) = viewer.client.get(radar).json()
    assert sample["scope"] == {**SCOPE, "year_from": None, "year_to": None}
    assert sample["complete"] and sample["diff"] is None
    assert datetime.fromisoformat(sample["schedule"]["at"]) == datetime(2026, 12, 3, 1, tzinfo=UTC)
    state = subscription(owner, radar)
    assert state["last_state"] == "complete"
    assert datetime.fromisoformat(state["next_run_at"]) == datetime(2026, 12, 6, 1, tzinfo=UTC)
    home = f"/api/v1/workspaces/{owner.workspace_id}/radar"
    assert viewer.client.get(home).json()[0]["schedule"] == sample["schedule"]
    assert outsider.client.get(home).status_code == 404


def test_parallel_poll_and_pause_fence_a_late_response(owner, clock, upstream, monkeypatch):
    _, radar, endpoint = track(owner)
    setup(owner, endpoint)
    clock[0] = datetime(2026, 12, 3, 1, tzinfo=UTC)
    searching, finish = Event(), Event()
    real_search = radar_schedule.service.search

    def wait_for_pause(*args):
        searching.set()
        if not finish.wait(10):
            raise AssertionError("test did not release the scheduled source request")
        return real_search(*args)

    monkeypatch.setattr(radar_schedule.service, "search", wait_for_pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(radar_schedule.run_once)
        try:
            assert searching.wait(10)
            assert subscription(owner, radar)["last_state"] == "running"
            assert not pool.submit(radar_schedule.run_once).result(timeout=10)
            paused = setup(owner, endpoint, enabled=False, allow_public_search=False)
            assert paused["last_state"] == "skipped" and not paused["enabled"]
        finally:
            finish.set()
        assert first.result(timeout=10)
    assert upstream.count("arxiv") == 1
    assert owner.client.get(radar).json() == []
    assert subscription(owner, radar) == paused
    resumed = setup(owner, endpoint)
    assert resumed["enabled"] and resumed["next_run_at"] != paused["last_scheduled_at"]
    assert not radar_schedule.run_once()


@pytest.mark.parametrize("withdrawal", ["workspace", "archived", "deleted_watch"])
def test_no_network_after_subscription_access_is_withdrawn(owner, upstream, clock, withdrawal):
    project, radar, endpoint = track(owner)
    member = add_member(owner, "member")
    setup(member, endpoint)
    if withdrawal == "workspace":
        response = owner.client.delete(
            f"/api/v1/workspaces/{owner.workspace_id}/members/{member.user['id']}"
        )
        assert response.status_code == 204, response.text
    elif withdrawal == "archived":
        response = owner.client.patch(
            f"/api/v1/projects/{project['id']}",
            json={"status": "archived", "expected_version": project["version"]},
        )
        assert response.status_code == 200, response.text
    else:
        watch_url = endpoint.removesuffix("/subscription")
        assert owner.client.delete(watch_url).status_code == 204
    clock[0] = datetime(2026, 12, 3, 1, tzinfo=UTC)
    assert radar_schedule.run_once() == (withdrawal != "deleted_watch")
    assert not radar_schedule.run_once()
    if withdrawal != "deleted_watch":
        status = subscription(owner, radar)
        assert not status["enabled"] and status["last_state"] == "skipped"
    assert upstream.count("arxiv") == 0 and owner.client.get(radar).json() == []


def test_incomplete_sample_preserves_baseline_and_expired_claim_is_not_replayed(
    owner, upstream, clock, monkeypatch
):
    _, radar, endpoint = track(owner)
    manual = owner.client.post(radar, json=SCOPE)
    assert manual.status_code == 201, manual.text
    baseline = manual.json()
    setup(owner, endpoint)
    upstream.set("arxiv", Reply(503, "offline"))
    clear_cache()
    clock[0] = datetime(2026, 12, 3, 1, tzinfo=UTC)
    assert radar_schedule.run_once()
    assert subscription(owner, radar)["last_state"] == "incomplete"
    failed = owner.client.get(radar).json()[0]
    assert not failed["complete"] and failed["diff"] is None

    clear_cache()
    upstream.set("arxiv", Reply(body=ARXIV_EMPTY))
    clock[0] += timedelta(days=1)
    assert radar_schedule.run_once()
    stable = owner.client.get(radar).json()[0]
    assert stable["complete"] and stable["diff"]["baseline_id"] == baseline["id"]

    clock[0] += timedelta(days=1)
    calls = upstream.count("arxiv")
    monkeypatch.setattr(radar_schedule, "_dispatch", lambda claim: None)
    assert radar_schedule.run_once()
    clock[0] += radar_schedule.LEASE
    assert radar_schedule.run_once()
    assert subscription(owner, radar)["last_state"] == "outcome_unknown"
    assert not radar_schedule.run_once() and upstream.count("arxiv") == calls
