"""S020: real PDF + PostgreSQL, local fake billing/model boundary."""

import json
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import pytest
from sqlalchemy import select

from researchos import analysis_worker, literature_analysis, model
from researchos.db import get_engine, session_factory
from researchos.models import (
    AnalysisCheckpoint,
    ModelCall,
    PaperBlock,
    ResearchEvidence,
    utcnow,
)
from researchos.worker import Worker
from tests.conftest import add_member
from tests.fake_model import ModelReply, message_reply
from tests.fake_upstream import Reply, default_crossref
from tests.pdf_samples import text_pdf


def project_base(owner, *, with_sources=True):
    pid = owner.new_project()["id"]
    if with_sources:
        assert owner.upload(pid, text_pdf("alpha baseline", pages=8)).status_code == 202
        assert owner.upload(pid, text_pdf("beta second finding")).status_code == 202
        assert Worker().run_once() and Worker().run_once()
    return pid, f"/api/v1/projects/{pid}/agent-executions"


def paper_blocks(owner, project_id, paper_id=None):
    """The first (or named) paper's current-parse blocks, in the API's sequence order."""
    papers = owner.client.get(f"/api/v1/projects/{project_id}/papers").json()["items"]
    paper = next(item for item in papers if paper_id is None or item["id"] == paper_id)
    version = paper["current_version"]["id"]
    response = owner.client.get(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}/versions/{version}/blocks"
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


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


# --- AUDIT-02 hardening: bounded context, citation grounding, failure accounting ----------------


def test_long_context_is_bounded_and_truncation_is_visible(owner, model_api, monkeypatch):
    monkeypatch.setattr(literature_analysis, "EXCERPT", 6)
    pid = owner.new_project()["id"]
    assert owner.upload(pid, text_pdf("alpha baseline", pages=20)).status_code == 202
    assert Worker().run_once()
    base = f"/api/v1/projects/{pid}/agent-executions"
    path = start(owner, base)
    model_api.queue_reply(reply("report", claims=[{"text": "Alpha.", "sources": [1]}]))

    done = advance(owner, path, 0)
    assert done["execution"]["status"] == "succeeded"
    bounded = [event for event in done["analysis"]["events"] if event["kind"] == "context_bounded"]
    assert len(bounded) == 1
    event = bounded[0]
    assert event["node"] == "search_local"
    assert event["selected"] == 8
    assert event["more_available"] is True
    assert event["excerpt_truncated"] == 8
    assert event["excerpt_limit"] == 6

    # Neither batch nor excerpt truncation is silent: the prompt carries the cut marker.
    content = model_api.calls[0].body["messages"][0]["content"]
    excerpts = re.findall(r'<source n="\d+">(.*?)</source>', content, re.DOTALL)
    assert len(excerpts) == 8
    assert all(len(excerpt) <= 7 and excerpt.endswith("…") for excerpt in excerpts)
    # The numbered evidence stays inside the project's current parse.
    papers = owner.client.get(f"/api/v1/projects/{pid}/papers").json()["items"]
    assert owner.client.get(path).json()["evidence"][0]["paper_id"] in {
        paper["id"] for paper in papers
    }


def test_identical_runs_select_the_same_sources_in_the_same_order(owner, model_api):
    pid = owner.new_project()["id"]
    assert owner.upload(pid, text_pdf("deterministic marker", pages=20)).status_code == 202
    assert Worker().run_once()
    base = f"/api/v1/projects/{pid}/agent-executions"
    first = start(owner, base)
    second = start(owner, base)
    model_api.queue_reply(reply("report", claims=[{"text": "Same.", "sources": [1]}]))
    model_api.queue_reply(reply("report", claims=[{"text": "Same.", "sources": [1]}]))
    advance(owner, first, 0)
    advance(owner, second, 0)

    def excerpts(index):
        content = model_api.calls[index].body["messages"][0]["content"]
        return re.findall(r'<source n="\d+">(.*?)</source>', content, re.DOTALL)

    assert excerpts(0) == excerpts(1)
    assert len(excerpts(0)) == 8


def test_report_drops_fabricated_quotes_wrong_pages_and_duplicate_citations(owner, model_api):
    pid = owner.new_project()["id"]
    assert owner.upload(pid, text_pdf("unique finding text", pages=4)).status_code == 202
    assert Worker().run_once()
    blocks = paper_blocks(owner, pid)
    assert len(blocks) >= 3
    base = f"/api/v1/projects/{pid}/agent-executions"
    path = start(owner, base)
    valid = blocks[0]
    model_api.queue_reply(
        reply(
            "report",
            claims=[
                {
                    "text": "The first finding.",
                    "sources": [1, 1],
                    "quote": valid["text"],
                    "page": valid["page_no"],
                },
                {
                    "text": "Fabricated.",
                    "sources": [2],
                    "quote": "this sentence appears nowhere in the paper",
                },
                {
                    "text": "Wrong page.",
                    "sources": [3],
                    "quote": blocks[2]["text"],
                    "page": 999,
                },
            ],
        )
    )

    done = advance(owner, path, 0)
    assert done["execution"]["status"] == "succeeded"
    assert done["analysis"]["reason"] == "report_published"
    filtered = [
        event for event in done["analysis"]["events"] if event["kind"] == "citations_filtered"
    ]
    assert len(filtered) == 1
    assert filtered[0]["node"] == "draft"
    assert filtered[0]["dropped_quotes"] == 1
    assert filtered[0]["dropped_pages"] == 1
    assert filtered[0]["dropped_claims"] == 2
    assert filtered[0]["duplicate_sources"] == 1

    detail = owner.client.get(path).json()
    (evidence,) = detail["evidence"]
    assert evidence["block_id"] == valid["id"]
    (artifact,) = detail["artifacts"]
    report = owner.client.get(f"{path}/artifacts/{artifact['id']}/file").text
    assert "The first finding. [1]" in report
    assert "Fabricated." not in report and "Wrong page." not in report


def test_report_with_only_fabricated_citations_fails_without_artifact(owner, model_api):
    pid = owner.new_project()["id"]
    assert owner.upload(pid, text_pdf("evidence only", pages=2)).status_code == 202
    assert Worker().run_once()
    base = f"/api/v1/projects/{pid}/agent-executions"
    path = start(owner, base)
    model_api.queue_reply(
        reply(
            "report",
            claims=[
                {
                    "text": "Invented.",
                    "sources": [1],
                    "quote": "absent from the block",
                }
            ],
        )
    )

    done = advance(owner, path, 0)
    assert done["execution"]["status"] == "failed"
    assert done["analysis"]["reason"] == "invalid_citations_or_decision"
    detail = owner.client.get(path).json()
    assert detail["evidence"] == detail["artifacts"] == []
    filtered = [
        event for event in detail["analysis"]["events"] if event["kind"] == "citations_filtered"
    ]
    assert len(filtered) == 1
    assert filtered[0]["dropped_quotes"] == 1
    assert filtered[0]["dropped_claims"] == 1
    assert len(model_api.calls) == 1


@pytest.mark.parametrize(
    ("queued", "reason", "error_class"),
    [
        (message_reply(text="", stop_reason="end_turn"), "model_bad_output", "bad_output"),
        (ModelReply(drop=True), "model_unavailable", "connection"),
        (ModelReply(529, {"type": "error"}), "model_busy", "http_529"),
    ],
)
def test_model_gateway_failure_fails_once_without_artifact_or_retry(
    owner, model_api, queued, reason, error_class
):
    _, base = project_base(owner)
    path = start(owner, base)
    model_api.queue_reply(queued)

    failed = advance(owner, path, 0)
    assert failed["execution"]["status"] == "failed"
    assert failed["analysis"]["reason"] == reason
    detail = owner.client.get(path).json()
    assert detail["evidence"] == detail["artifacts"] == []
    assert len(model_api.calls) == 1

    # A repeated request for a terminal run is idempotent: no second paid turn.
    assert advance(owner, path, 1)["execution"]["status"] == "failed"
    assert len(model_api.calls) == 1
    with session_factory()() as db:
        (call,) = list(db.scalars(select(ModelCall)))
    assert call.status == "failed" and call.error_class == error_class


def test_two_runs_for_the_same_paper_keep_evidence_isolated(owner, model_api):
    _, base = project_base(owner)
    first = start(owner, base)
    second = start(owner, base)
    model_api.queue_reply(reply("report", claims=[{"text": "Alpha.", "sources": [1]}]))
    model_api.queue_reply(reply("report", claims=[{"text": "Alpha.", "sources": [1]}]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(advance, owner, path, 0) for path in (first, second)]
        results = [future.result(timeout=20) for future in futures]
    assert {result["execution"]["status"] for result in results} == {"succeeded"}

    (left,), (right,) = (owner.client.get(path).json()["evidence"] for path in (first, second))
    assert left["id"] != right["id"]
    assert left["block_id"] == right["block_id"]
    with session_factory()() as db:
        rows = list(db.scalars(select(ResearchEvidence)))
    assert len(rows) == 2
    assert len({row.execution_id for row in rows}) == 2


def test_archived_project_rejects_advance_before_charging(owner, model_api):
    pid, base = project_base(owner)
    path = start(owner, base)
    archived = owner.client.patch(
        f"/api/v1/projects/{pid}", json={"expected_version": 1, "status": "archived"}
    )
    assert archived.status_code == 200, archived.text

    refused = owner.client.post(f"{path}/advance", json={"expected_step": 0})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "project_archived"
    assert not model_api.calls
