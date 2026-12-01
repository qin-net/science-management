"""S020: real PDF + PostgreSQL, local fake billing/model boundary."""

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import pytest
from sqlalchemy import select

from researchos import analysis_worker, model
from researchos.db import get_engine, session_factory
from researchos.models import AnalysisCheckpoint, ModelCall, PaperBlock, utcnow
from researchos.worker import Worker
from tests.conftest import add_member
from tests.fake_model import message_reply
from tests.fake_upstream import Reply, default_crossref
from tests.pdf_samples import text_pdf


def project_base(owner, *, with_sources=True):
    pid = owner.new_project()["id"]
    if with_sources:
        assert owner.upload(pid, text_pdf("alpha baseline", pages=8)).status_code == 202
        assert owner.upload(pid, text_pdf("beta second finding")).status_code == 202
        assert Worker().run_once() and Worker().run_once()
    return pid, f"/api/v1/projects/{pid}/agent-executions"


def start(owner, base, budget=2, *, automatic=False, **extra):
    res = owner.client.post(
        f"{base}/analysis",
        json={"question": "alpha baseline", "step_budget": budget, "automatic": automatic, **extra},
    )
    assert res.status_code == 201, res.text
    assert res.json()["analysis"]["step"] == 0
    return f"{base}/{res.json()['execution']['id']}"


def advance(owner, path, step):
    res = owner.client.post(f"{path}/advance", json={"expected_step": step})
    assert res.status_code == 200, res.text
    return res.json()


def reply(action, *, query="", claims=None):
    return message_reply(
        text=json.dumps({"action": action, "query": query, "claims": claims or []})
    )


def test_agent_searches_again_after_reconnect_and_publishes_real_citations(
    owner, outsider, model_api
):
    pid, base = project_base(owner)
    foreign = owner.new_project()["id"]
    assert owner.upload(foreign, text_pdf("beta foreign-private-marker")).status_code == 202
    assert Worker().run_once()
    model_api.queue_reply(reply("search", query="beta"))
    model_api.queue_reply(reply("report", claims=[{"text": "Second finding.", "sources": [9]}]))
    path = start(owner, base)
    viewer = add_member(owner, "viewer")
    member = add_member(owner, "member")
    assert viewer.client.post(f"{base}/analysis", json={"question": "alpha"}).status_code == 403
    assert viewer.client.post(f"{path}/advance", json={"expected_step": 0}).status_code == 403
    assert member.client.post(f"{path}/cancel").status_code == 403
    assert outsider.client.get(path).status_code == 404
    assert not model_api.calls
    ready = advance(owner, path, 0)
    assert ready["analysis"]["phase"] == "ready"
    assert ready["analysis"]["events"][-1]["kind"] == "search_requested"
    assert "beta second finding" not in str(model_api.calls[0].body["messages"])
    get_engine().dispose()
    assert viewer.client.get(path).json()["analysis"]["step"] == 1
    assert owner.client.post(f"{path}/advance", json={"expected_step": 0}).status_code == 409
    done = advance(owner, path, 1)
    assert done["execution"]["status"] == "succeeded"
    assert done["analysis"]["reason"] == "report_published"
    assert len(model_api.calls) == 2
    received = model_api.calls[1].body["messages"][0]["content"]
    assert "beta second finding" in received and "foreign-private-marker" not in received
    assert "<search_allowed>false</search_allowed>" in received
    detail = viewer.client.get(path).json()
    (evidence,) = detail["evidence"]
    assert evidence["status"] == "current" and evidence["page_no"] == 1
    assert evidence["paper_id"] in {
        p["id"] for p in owner.client.get(f"/api/v1/projects/{pid}/papers").json()["items"]
    }
    (artifact,) = detail["artifacts"]
    body = viewer.client.get(f"{path}/artifacts/{artifact['id']}/file").text
    assert "Second finding. [9]" in body and evidence["id"] in body
    with session_factory()() as db:
        point = db.get_one(AnalysisCheckpoint, uuid.UUID(done["execution"]["id"]))
        assert point.question is None and point.query is None and point.call_id is None
        calls = list(db.scalars(select(ModelCall)))
        assert len(calls) == 2 and {call.status for call in calls} == {"succeeded"}


def test_agent_honors_budget_rejects_unseen_sources_and_never_calls_without_sources(
    owner, model_api
):
    _, empty = project_base(owner, with_sources=False)
    path = start(owner, empty)
    assert advance(owner, path, 0)["analysis"]["reason"] == "no_readable_papers"
    assert not model_api.calls
    _, base = project_base(owner)
    path = start(owner, base, budget=1)
    model_api.queue_reply(reply("search", query="beta"))
    assert advance(owner, path, 0)["analysis"]["reason"] == "step_limit"
    assert advance(owner, path, 1)["execution"]["status"] == "failed"
    assert len(model_api.calls) == 1
    path = start(owner, base)
    model_api.queue_reply(reply("report", claims=[{"text": "Not supported", "sources": [99]}]))
    assert advance(owner, path, 0)["analysis"]["reason"] == "invalid_citations_or_decision"
    detail = owner.client.get(path).json()
    assert detail["evidence"] == detail["artifacts"] == []


def test_cancel_inflight_blocks_output_and_competing_advance(owner, model_api):
    _, base = project_base(owner)
    path = start(owner, base)
    arrived, release = Event(), Event()

    def responder(_):
        arrived.set()
        assert release.wait(10)
        return reply("report", claims=[{"text": "Late result", "sources": [1]}])

    model_api.responder = responder
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(advance, owner, path, 0)
        try:
            assert arrived.wait(10)
            assert owner.client.get(path).json()["analysis"]["phase"] == "in_flight"
            conflict = owner.client.post(f"{path}/advance", json={"expected_step": 0})
            assert conflict.status_code == 409
            assert conflict.json()["error"]["code"] == "analysis_in_progress"
            assert owner.client.post(f"{path}/cancel").json()["execution"]["status"] == "cancelled"
        finally:
            release.set()
        assert future.result(timeout=10)["execution"]["status"] == "cancelled"
    state = owner.client.get(path).json()
    assert state["artifacts"] == state["evidence"] == []
    assert len(model_api.calls) == 1


def test_unknown_paid_turn_expires_without_resend(owner, model_api, monkeypatch):
    _, base = project_base(owner)
    path = start(owner, base)
    original = model.call
    model_api.queue_reply(reply("report", claims=[{"text": "Lost result", "sources": [1]}]))

    def lost_process(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("simulated loss after the upstream response")

    with monkeypatch.context() as patch:
        patch.setattr(model, "call", lost_process)
        assert owner.client.post(f"{path}/advance", json={"expected_step": 0}).status_code == 500
    with session_factory()() as db:
        point = db.get_one(AnalysisCheckpoint, uuid.UUID(path.rsplit("/", 1)[-1]))
        assert point.call_id is not None and point.step == 1
        point.deadline = utcnow() - timedelta(seconds=1)
        db.commit()
    assert advance(owner, path, 1)["analysis"]["reason"] == "model_outcome_unknown"
    assert len(model_api.calls) == 1
    assert owner.client.get(path).json()["artifacts"] == []
    with session_factory()() as db:
        (call,) = list(db.scalars(select(ModelCall)))
        assert call.status == "failed" and call.error_class == "outcome_unknown"


def test_model_quota_is_shared_and_rejected_turn_rolls_back(owner, model_api, settings):
    _, base = project_base(owner)
    settings.set(model_user_per_minute=1)
    first = start(owner, base)
    model_api.queue_reply(reply("insufficient"))
    assert advance(owner, first, 0)["analysis"]["reason"] == "insufficient_evidence"
    second = start(owner, base)
    refused = owner.client.post(f"{second}/advance", json={"expected_step": 0})
    assert refused.status_code == 429
    checkpoint = owner.client.get(second).json()
    assert checkpoint["execution"]["status"] == "queued"
    assert checkpoint["analysis"]["step"] == 0
    assert len(model_api.calls) == 1


def test_replaced_source_prevents_resuming_with_mixed_versions(owner, model_api):
    pid, base = project_base(owner)
    model_api.queue_reply(reply("search", query="beta"))
    path = start(owner, base)
    assert advance(owner, path, 0)["analysis"]["phase"] == "ready"
    papers_path = f"/api/v1/projects/{pid}/papers"
    papers = owner.client.get(papers_path).json()["items"]
    # Replacing a source must not silently swap in new material.
    with session_factory()() as db:
        point = db.get_one(AnalysisCheckpoint, uuid.UUID(path.rsplit("/", 1)[-1]))
        first = db.get_one(PaperBlock, uuid.UUID(point.block_ids[0]))
        paper = next(p for p in papers if p["current_version"]["id"] == str(first.paper_version_id))
    assert (
        owner.client.post(
            f"{papers_path}/{paper['id']}/versions",
            content=text_pdf("new version"),
            params={"filename": "replacement.pdf"},
            headers={"Content-Type": "application/pdf"},
        ).status_code
        == 202
    )
    assert advance(owner, path, 1)["analysis"]["reason"] == "source_changed"
    assert len(model_api.calls) == 1


def test_automatic_worker_resumes_and_does_not_touch_manual_runs(owner, model_api):
    _, base = project_base(owner)
    manual = start(owner, base)
    automatic = start(owner, base, automatic=True)
    assert len(owner.client.get(f"{base}?automatic=true").json()) == 1
    res = owner.client.post(f"{automatic}/advance", json={"expected_step": 0})
    assert res.status_code == 409 and res.json()["error"]["code"] == "analysis_mode_conflict"
    model_api.queue_reply(reply("search", query="beta"))
    model_api.queue_reply(reply("report", claims=[{"text": "Beta finding", "sources": [9]}]))
    assert analysis_worker.run_once()
    assert owner.client.get(automatic).json()["analysis"]["step"] == 1
    get_engine().dispose()
    assert analysis_worker.run_once() and not analysis_worker.run_once()
    assert len(model_api.calls) == 2
    result = owner.client.get(automatic).json()
    assert result["execution"]["status"] == "succeeded"
    assert result["analysis"]["reason"] == "report_published" and result["artifacts"]
    assert owner.client.get(manual).json()["analysis"]["step"] == 0


def test_automatic_worker_concurrency_cancellation_and_configuration(owner, model_api, settings):
    _, base = project_base(owner)
    automatic = start(owner, base, automatic=True)
    arrived, release = Event(), Event()

    def responder(_):
        arrived.set()
        assert release.wait(10)
        return reply("report", claims=[{"text": "Do not publish", "sources": [1]}])

    model_api.responder = responder
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(analysis_worker.run_once)
        try:
            assert arrived.wait(10)
            assert not analysis_worker.run_once()
            assert (
                owner.client.post(f"{automatic}/cancel").json()["execution"]["status"]
                == "cancelled"
            )
        finally:
            release.set()
        assert worker.result(timeout=10)
    assert not owner.client.get(automatic).json()["artifacts"]
    assert len(model_api.calls) == 1
    settings.set(anthropic_api_key="")
    missing_config = start(owner, base, automatic=True)
    assert analysis_worker.run_once() and not analysis_worker.run_once()
    assert owner.client.get(missing_config).json()["analysis"]["reason"] == "model_not_configured"
    assert len(model_api.calls) == 1


def test_worker_stops_archived_project_without_sending(owner, model_api):
    pid, base = project_base(owner)
    automatic = start(owner, base, automatic=True)
    result = owner.client.patch(
        f"/api/v1/projects/{pid}", json={"expected_version": 1, "status": "archived"}
    )
    assert result.status_code == 200
    assert analysis_worker.run_once()
    assert owner.client.get(automatic).json()["analysis"]["reason"] == "project_archived"
    assert not model_api.calls


def test_two_tools_use_only_public_keywords_and_keep_pdf_evidence(owner, model_api, upstream):
    _, base = project_base(owner)
    model_api.queue_reply(reply("search", query="beta"))
    model_api.queue_reply(reply("external_search"))
    model_api.queue_reply(reply("report", claims=[{"text": "PDF finding.", "sources": [9]}]))
    path = start(owner, base, budget=3, public_keywords=" public wave mechanics ")
    assert advance(owner, path, 0)["execution"]["status"] == "running"
    assert not upstream.seen["crossref"]
    out = advance(owner, path, 1)["analysis"]
    assert out["external_status"] == "results"
    assert out["external_leads"] and set(out["external_leads"][0]) == {
        "source",
        "title",
        "doi",
        "year",
    }
    assert len(upstream.seen["crossref"]) == 1
    request = upstream.seen["crossref"][0]
    assert request.query["query.bibliographic"] == ["public wave mechanics"]
    assert request.query["rows"] == ["5"]
    assert all(secret not in request.request_line for secret in ("alpha", "beta", "finding"))
    assert advance(owner, path, 2)["execution"]["status"] == "succeeded"
    for call in model_api.calls:
        assert "public wave mechanics" not in json.dumps(call.body)
        assert out["external_leads"][0]["title"] not in json.dumps(call.body)
    detail = owner.client.get(path).json()
    assert len(detail["evidence"]) == len(detail["artifacts"]) == 1
    assert detail["analysis"]["external_leads"] == out["external_leads"]
    artifact = detail["artifacts"][0]["id"]
    report = owner.client.get(f"{path}/artifacts/{artifact}/file").text
    assert "PDF finding. [9]" in report
    assert out["external_leads"][0]["title"] not in report


def test_public_search_is_opt_in_and_model_cannot_supply_keywords(owner, model_api, upstream):
    _, base = project_base(owner)
    for payload in ("   ", "abc\x00def", "x" * 121):
        assert (
            owner.client.post(
                f"{base}/analysis", json={"question": "question", "public_keywords": payload}
            ).status_code
            == 422
        )
    model_api.queue_reply(reply("external_search"))
    local = start(owner, base)
    assert advance(owner, local, 0)["analysis"]["reason"] == "invalid_external_decision"
    model_api.queue_reply(reply("external_search", query="private query override"))
    opted_in = start(owner, base, public_keywords="public keywords")
    assert advance(owner, opted_in, 0)["analysis"]["reason"] == "invalid_external_decision"
    assert not upstream.seen["crossref"]


def test_public_only_results_are_never_pdf_evidence(owner, model_api, upstream):
    _, base = project_base(owner, with_sources=False)
    model_api.queue_reply(reply("external_search"))
    path = start(owner, base, budget=1, public_keywords="finding new studies", automatic=True)
    assert analysis_worker.run_once()
    assert not analysis_worker.run_once()
    detail = owner.client.get(path).json()
    assert detail["analysis"]["reason"] == "insufficient_evidence"
    assert detail["analysis"]["external_leads"]
    assert not detail["evidence"] and not detail["artifacts"]
    assert len(upstream.seen["crossref"]) == len(model_api.calls) == 1


def test_public_failure_never_retries_and_does_not_block_pdf_report(owner, model_api, upstream):
    _, base = project_base(owner)
    upstream.handlers["crossref"] = lambda _: Reply(status=503)
    model_api.queue_reply(reply("external_search"))
    model_api.queue_reply(reply("report", claims=[{"text": "PDF finding.", "sources": [1]}]))
    path = start(owner, base, public_keywords="failure fallback fixture")
    assert advance(owner, path, 0)["analysis"]["external_status"] == "unavailable"
    assert advance(owner, path, 1)["execution"]["status"] == "succeeded"
    assert len(upstream.seen["crossref"]) == 1


def test_cancel_and_concurrent_worker_fence_pending_public_request(owner, model_api, upstream):
    _, base = project_base(owner, with_sources=False)
    entered = Event()
    release = Event()

    def held(request):
        entered.set()
        assert release.wait(5)
        return default_crossref(request)

    upstream.handlers["crossref"] = held
    model_api.queue_reply(reply("external_search"))
    path = start(owner, base, public_keywords="public cancellation fixture", automatic=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(analysis_worker.run_once)
        try:
            assert entered.wait(5)
            pending = owner.client.get(path).json()["analysis"]
            assert pending["external_in_flight"] and pending["external_status"] == "pending"
            assert not analysis_worker.run_once()
            assert owner.client.post(f"{path}/cancel").status_code == 200
        finally:
            release.set()
        assert future.result(timeout=5)
    detail = owner.client.get(path).json()
    assert detail["execution"]["status"] == "cancelled"
    assert detail["analysis"]["external_status"] == "cancelled"
    assert not detail["analysis"]["external_leads"]
    assert len(upstream.seen["crossref"]) == 1


def test_recovery_does_not_resend_expired_public_request(owner, model_api, upstream):
    _, base = project_base(owner, with_sources=False)
    path = start(owner, base, public_keywords="never send this again", automatic=True)
    ident = uuid.UUID(path.rsplit("/", 1)[1])
    with session_factory()() as db:
        point = db.get_one(AnalysisCheckpoint, ident)
        point.step = 1
        point.public_keywords = None
        point.external_status = "pending"
        point.external_deadline = utcnow() - timedelta(seconds=1)
        db.commit()
    assert analysis_worker.run_once()
    assert not analysis_worker.run_once()
    assert owner.client.get(path).json()["analysis"]["external_status"] == "outcome_unknown"
    assert not upstream.seen["crossref"] and not model_api.calls


@pytest.mark.parametrize("change", ["archive", "expire"])
def test_late_public_reply_is_discarded_after_archive_or_expiry(owner, model_api, upstream, change):
    pid, base = project_base(owner, with_sources=False)
    entered, release = Event(), Event()

    def held(request):
        entered.set()
        assert release.wait(5)
        return default_crossref(request)

    upstream.handlers["crossref"] = held
    model_api.queue_reply(reply("external_search"))
    path = start(owner, base, public_keywords="public late reply fixture", automatic=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(analysis_worker.run_once)
        try:
            assert entered.wait(5)
            if change == "archive":
                assert (
                    owner.client.patch(
                        f"/api/v1/projects/{pid}",
                        json={"expected_version": 1, "status": "archived"},
                    ).status_code
                    == 200
                )
            else:
                with session_factory()() as db:
                    point = db.get_one(AnalysisCheckpoint, uuid.UUID(path.rsplit("/", 1)[1]))
                    point.external_deadline = utcnow() - timedelta(seconds=1)
                    db.commit()
                assert analysis_worker.run_once()
        finally:
            release.set()
        assert future.result(timeout=5)
    detail = owner.client.get(path).json()
    assert detail["analysis"]["reason"] == (
        "access_changed" if change == "archive" else "insufficient_evidence"
    )
    assert detail["analysis"]["external_status"] == "outcome_unknown"
    assert not detail["analysis"]["external_leads"]
    assert len(upstream.seen["crossref"]) == 1


def test_public_search_uses_shared_search_quota(owner, model_api, upstream, settings):
    from researchos.literature import service

    _, base = project_base(owner, with_sources=False)
    settings.set(search_user_per_minute=1)
    with session_factory()() as db:
        service.charge_user(db, uuid.UUID(owner.user["id"]), ["arxiv"], 1)
    model_api.queue_reply(reply("external_search"))
    path = start(owner, base, public_keywords="quota fixture")
    status = advance(owner, path, 0)
    assert status["analysis"]["external_status"] == "search_rate_limited"
    assert status["analysis"]["reason"] == "insufficient_evidence"
    assert not upstream.seen["crossref"]
