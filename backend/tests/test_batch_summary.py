"""Project-level contribution summaries against isolated PostgreSQL and the fake model."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from sqlalchemy import text

from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member
from tests.fake_model import ModelReply, answer, message_reply
from tests.pdf_samples import text_pdf
from tests.test_ask import calls_in_db, parsed_paper, reply_with, sent_blocks
from tests.test_summary import summarize


def batch(account: Account, project_id: str, ids: list[str], **options):
    return account.client.post(
        f"/api/v1/projects/{project_id}/papers/summary",
        json={"paper_ids": ids, **options},
    )


def _reply(model_api, summary: str) -> None:
    reply_with(model_api, [{"text": summary, "block_numbers": [1]}])


def test_batch_checks_the_full_selection_before_spending_any_allowance(owner, outsider, model_api):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "local findings")
    other = owner.new_project("Other")["id"]
    foreign, _ = parsed_paper(owner, other, "foreign findings")
    viewer = add_member(owner, "viewer")

    assert batch(viewer, project, [paper]).status_code == 403
    assert batch(outsider, project, [paper]).status_code == 404
    assert batch(owner, project, [paper, foreign]).status_code == 404
    assert batch(owner, project, [paper, str(uuid.uuid4())]).status_code == 404
    for ids in ([], [paper, paper.upper()], [str(uuid.uuid4()) for _ in range(5)]):
        assert batch(owner, project, ids).status_code == 422
    assert batch(owner, project, [paper], refresh="true").status_code == 422
    assert model_api.calls == [] and calls_in_db() == []


def test_batch_keeps_four_papers_in_input_order_and_reuses_single_paper_cache(owner, model_api):
    project = owner.new_project()["id"]
    papers = [
        parsed_paper(owner, project, marker, title=marker)
        for marker in ("alpha", "beta", "gamma", "delta")
    ]
    order = (2, 0, 3, 1)
    ids = [papers[index][0] for index in order]
    for index in order:
        _reply(model_api, f"Contribution {index}")

    response = batch(owner, project, ids, language="en")
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    items = response.json()["items"]
    assert [item["paper_id"] for item in items] == ids
    assert [item["paper_title"] for item in items] == ["gamma", "alpha", "delta", "beta"]
    for turn, (item, index) in enumerate(zip(items, order, strict=True)):
        paper_id, blocks = papers[index]
        assert item["status"] == "completed" and item["cached"] is False
        assert item["generated_at"]
        (segment,) = item["answer"]["segments"]
        assert segment["text"] == f"Contribution {index}"
        (evidence,) = segment["evidence"]
        assert evidence["paper_id"] == paper_id and evidence["version_id"] == item["version_id"]
        assert evidence["block_id"] == blocks[0]["id"]
        assert [block.text for block in sent_blocks(model_api, turn)] == [
            block["text"] for block in blocks
        ]
        single = summarize(owner, project, paper_id, language="en")
        assert single.status_code == 200, single.text
        assert single.headers["X-Summary-Cache"] == "hit"
        assert single.json() == item["answer"]

    repeated = batch(owner, project, ids, language="en").json()["items"]
    assert all(item["cached"] for item in repeated)
    assert len(model_api.calls) == len(calls_in_db()) == 4

    _reply(model_api, "Refreshed gamma.")
    refreshed = batch(owner, project, [ids[0]], language="en", refresh=True).json()["items"][0]
    assert refreshed["cached"] is False
    assert refreshed["answer"]["segments"][0]["text"] == "Refreshed gamma."
    assert len(model_api.calls) == 5


def test_batch_keeps_partial_successes_and_only_retries_requested_failures(owner, model_api):
    project = owner.new_project()["id"]
    first, _ = parsed_paper(owner, project, "first paper")
    fails, _ = parsed_paper(owner, project, "transient failure")
    last, _ = parsed_paper(owner, project, "last paper")
    pending_upload = owner.upload(project, text_pdf("will be parsed later"))
    assert pending_upload.status_code == 202, pending_upload.text
    pending = pending_upload.json()["id"]
    _reply(model_api, "First answer.")
    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    _reply(model_api, "Last answer.")

    response = batch(owner, project, [first, pending, fails, last])
    assert response.status_code == 200, response.text
    one, two, three, four = response.json()["items"]
    assert [item["paper_id"] for item in (one, two, three, four)] == [first, pending, fails, last]
    assert one["status"] == four["status"] == "completed"
    assert two["status"] == three["status"] == "failed"
    assert (two["error"]["status"], two["error"]["code"]) == (422, "no_readable_papers")
    assert (three["error"]["status"], three["error"]["code"]) == (502, "model_unavailable")
    assert len(model_api.calls) == len(calls_in_db()) == 3

    assert Worker().run_once()
    _reply(model_api, "Previously unparsed answer.")
    reply_with(model_api, [], answerable=False)
    retried = batch(owner, project, [pending, fails])
    assert retried.status_code == 200, retried.text
    assert [item["paper_id"] for item in retried.json()["items"]] == [pending, fails]
    assert all(item["status"] == "completed" for item in retried.json()["items"])
    assert retried.json()["items"][1]["answer"]["answerable"] is False
    kept = batch(owner, project, [first, last]).json()["items"]
    assert all(item["cached"] for item in kept)
    assert [item["answer"] for item in kept] == [one["answer"], four["answer"]]
    assert len(model_api.calls) == len(calls_in_db()) == 5


def test_batch_budget_still_allows_later_cache_hits(owner, model_api, settings):
    project = owner.new_project()["id"]
    fresh, _ = parsed_paper(owner, project, "new")
    cached, _ = parsed_paper(owner, project, "already summarized")
    _reply(model_api, "Cached.")
    assert summarize(owner, project, cached).status_code == 200
    settings.set(model_user_per_minute=1)

    response = batch(owner, project, [fresh, cached])
    assert response.status_code == 200, response.text
    miss, hit = response.json()["items"]
    assert miss["error"]["status"] == 429
    assert miss["error"]["code"] == "model_rate_limited"
    assert miss["error"]["details"]["retry_after"] >= 1
    assert hit["status"] == "completed" and hit["cached"]
    assert len(model_api.calls) == len(calls_in_db()) == 1


def test_batch_returns_no_prior_results_if_access_is_revoked_midway(owner, model_api, settings):
    settings.set(model_timeout_seconds=20)
    project = owner.new_project()["id"]
    member = add_member(owner, "member")
    cached, _ = parsed_paper(owner, project, "initial")
    fresh, _ = parsed_paper(owner, project, "subsequent")
    _reply(model_api, "Cached contribution.")
    assert summarize(owner, project, cached).status_code == 200
    entered, resume = Event(), Event()

    def respond(_):
        entered.set()
        assert resume.wait(15)
        return message_reply(text=answer(True, [{"text": "Late result.", "block_numbers": [1]}]))

    model_api.responder = respond
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(batch, member, project, [cached, fresh])
        try:
            assert entered.wait(8)
            revoked = owner.client.delete(
                f"/api/v1/workspaces/{owner.workspace_id}/members/{member.user['id']}"
            )
            assert revoked.status_code == 204, revoked.text
        finally:
            resume.set()
        response = pending.result(timeout=10)
    assert response.status_code == 404, response.text
    assert "items" not in response.json() and "Cached contribution" not in response.text
    assert len(model_api.calls) == 2


def test_batch_is_isolated_per_paper_when_a_quote_is_fabricated(owner, model_api):
    project = owner.new_project()["id"]
    bad, _ = parsed_paper(owner, project, "paper with a bad quote", title="Bad")
    good, good_blocks = parsed_paper(owner, project, "paper with a good quote", title="Good")
    good_quote = good_blocks[0]["text"].strip()[:12].rstrip()
    reply_with(
        model_api, [{"text": "Bad contribution.", "block_numbers": [1], "quote": "fabricated"}]
    )
    reply_with(
        model_api,
        [{"text": "Good contribution.", "block_numbers": [1], "quote": good_quote}],
    )

    response = batch(owner, project, [bad, good])
    assert response.status_code == 200, response.text
    bad_item, good_item = response.json()["items"]
    assert bad_item["status"] == good_item["status"] == "completed"
    assert bad_item["answer"]["dropped_quotes"] == 1
    assert bad_item["answer"]["segments"][0]["quote"] is None
    assert good_item["answer"]["dropped_quotes"] == 0
    assert good_item["answer"]["segments"][0]["quote"] == good_quote

    with get_engine().begin() as db:
        payloads = list(db.scalars(text("SELECT answer::text FROM paper_summary_cache")))
    assert len(payloads) == 1
    assert "Good contribution." in payloads[0] and "fabricated" not in payloads[0]
    assert "Bad contribution." not in payloads[0]

    # The verified paper is reused from cache; the rejected one is not.
    assert summarize(owner, project, good).headers["X-Summary-Cache"] == "hit"
    assert len(model_api.calls) == 2
