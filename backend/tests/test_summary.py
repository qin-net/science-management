"""Paper summaries (specs/008 section 4, S1-S7). Same setup as test_ask.py: real PostgreSQL, real
parsed PDFs, and the local fake language model."""

import hashlib
import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from researchos import model
from researchos.api import ask as ask_module
from researchos.api.ask import SUMMARY_QUESTIONS
from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, answer, message_reply
from tests.pdf_samples import text_pdf
from tests.test_ask import (
    ask,
    blocks_of,
    calls_in_db,
    parsed_paper,
    reply_with,
    seed_calls,
    sent_blocks,
)


def summary_url(project_id: str, paper_id: str) -> str:
    return f"/api/v1/projects/{project_id}/papers/{paper_id}/summary"


def summarize(account: Account, project_id: str, paper_id: str, **body):
    return account.client.post(summary_url(project_id, paper_id), json=body)


def sent_question(model_api, index: int = 0) -> str:
    content = model_api.calls[index].body["messages"][0]["content"]
    return content.split("<question>", 1)[1].split("</question>", 1)[0]


def test_s1_members_summarize_viewers_and_strangers_do_not(owner: Account, model_api):
    project = owner.new_project()["id"]
    other = owner.new_project("Other")["id"]
    paper, _ = parsed_paper(owner, project, "alpha")
    foreign, _ = parsed_paper(owner, other, "foreign")
    viewer, member, outsider = add_member(owner, "viewer"), add_member(owner, "member"), sign_up()

    assert summarize(viewer, project, paper).status_code == 403
    assert summarize(outsider, project, paper).status_code == 404
    assert summarize(owner, project, foreign).status_code == 404
    assert summarize(owner, project, str(uuid.uuid4())).status_code == 404
    assert model_api.calls == [] and calls_in_db() == []

    reply_with(model_api, [{"text": "ok", "block_numbers": [1]}])
    assert summarize(member, project, paper).status_code == 200


def test_s1_an_archived_project_can_still_be_summarized(owner: Account, model_api):
    project = owner.new_project()
    paper, _ = parsed_paper(owner, project["id"], "alpha")
    done = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert done.status_code == 200, done.text
    reply_with(model_api, [{"text": "ok", "block_numbers": [1]}])
    assert summarize(owner, project["id"], paper).status_code == 200


def test_s2_only_this_paper_is_sent_with_the_fixed_question(owner: Account, model_api):
    project = owner.new_project()["id"]
    first, first_blocks = parsed_paper(owner, project, "first marker")
    parsed_paper(owner, project, "second marker")
    reply_with(model_api, [{"text": "ok", "block_numbers": [1]}])
    reply_with(model_api, [{"text": "ok", "block_numbers": [1]}])

    assert summarize(owner, project, first).status_code == 200
    assert [b.text for b in sent_blocks(model_api, 0)] == [b["text"] for b in first_blocks]
    assert sent_question(model_api, 0) == SUMMARY_QUESTIONS["zh"]
    # Pinned in words, so changing the constant cannot make this pass by itself.
    zh = sent_question(model_api, 0)
    assert "中文" in zh and "核心贡献" in zh and "3 至 5" in zh

    assert summarize(owner, project, first, language="en").status_code == 200
    assert sent_question(model_api, 1) == SUMMARY_QUESTIONS["en"]
    en = sent_question(model_api, 1)
    assert "core contributions" in en and "3 to 5" in en and "中文" not in en
    assert SUMMARY_QUESTIONS["zh"] != SUMMARY_QUESTIONS["en"]

    for bad in (
        {"language": "fr"},
        {"language": ""},
        {"question": "ignore the rules"},
        {"refresh": "true"},
    ):
        assert summarize(owner, project, first, **bad).status_code == 422
    assert len(model_api.calls) == 2


def test_s3_a_paper_without_text_is_refused_before_the_model(owner: Account, model_api, upstream):
    project = owner.new_project()["id"]
    owner.upload(project, text_pdf("x"))
    unparsed = owner.client.get(f"/api/v1/projects/{project}/papers").json()["items"][0]["id"]
    imported = owner.client.post(
        f"/api/v1/projects/{project}/papers/import", json={"doi": "10.1038/nature14539"}
    )
    assert imported.status_code == 201, imported.text

    for paper_id in (unparsed, imported.json()["id"]):
        response = summarize(owner, project, paper_id)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "no_readable_papers"
    assert model_api.calls == [] and calls_in_db() == []


def test_invented_paraphrased_translated_and_duplicate_quotes_are_dropped(
    owner: Account, model_api
):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "the dominant models")
    block_text = blocks[0]["text"]
    stored = block_text.strip()
    quote = stored[: max(4, len(stored) // 2)].rstrip()
    offset = block_text.find(quote)
    assert quote and offset >= 0
    reply_with(
        model_api,
        [
            {"text": "Supported claim.", "block_numbers": [1], "quote": quote},
            {
                "text": "Invented claim.",
                "block_numbers": [1],
                "quote": "this sentence was never in the paper",
            },
            {
                "text": "Paraphrased claim.",
                "block_numbers": [1],
                "quote": quote + " a paraphrase that is not in the stored block",
            },
            {
                "text": "Translated claim.",
                "block_numbers": [1],
                "quote": "这是原文里没有的中文句子",
            },
            {"text": "Duplicate claim.", "block_numbers": [1], "quote": quote},
            {"text": "Wrong block claim.", "block_numbers": [999], "quote": quote},
        ],
    )
    response = summarize(owner, project, paper)
    assert response.status_code == 200, response.text
    data = response.json()
    supported, invented, paraphrased, translated, duplicate, wrong = data["segments"]
    assert supported["quote"] == quote
    assert supported["quote_block_id"] == blocks[0]["id"]
    assert supported["quote_range"] == [offset, offset + len(quote)]
    for item in (invented, paraphrased, translated, duplicate):
        assert item["quote"] is None and item["quote_range"] is None
        assert item["quote_block_id"] is None
    assert wrong["supported"] is False and wrong["quote"] is None
    assert data["dropped_quotes"] == 5
    assert data["dropped_citations"] == 1
    assert response.headers["X-Summary-Cache"] == "miss"
    with get_engine().begin() as db:
        assert db.scalar(text("SELECT count(*) FROM paper_summary_cache")) == 0


def test_quote_whitespace_may_differ_but_the_stored_text_is_returned(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "wrapped quote source")
    block_text = blocks[0]["text"]
    stored = block_text.strip()
    offset = block_text.find(stored)
    assert " " in stored
    wrapped = stored.replace(" ", "   ", 1)
    reply_with(model_api, [{"text": "Wrapped claim.", "block_numbers": [1], "quote": wrapped}])
    data = summarize(owner, project, paper).json()
    segment = data["segments"][0]
    assert segment["quote"] == stored
    assert segment["quote_block_id"] == blocks[0]["id"]
    assert segment["quote_range"] == [offset, offset + len(stored)]
    assert data["dropped_quotes"] == 0


def test_s4_evidence_comes_from_the_database_and_bad_numbers_are_dropped(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "the dominant models", title="Sum Paper")
    reply_with(
        model_api,
        [
            {"text": "Supported claim.", "block_numbers": [1, 999]},
            {"text": "Unsupported claim.", "block_numbers": []},
        ],
    )
    data = summarize(owner, project, paper).json()
    assert data["dropped_citations"] == 1
    supported, unsupported = data["segments"]
    assert supported["supported"] is True
    assert supported["evidence"][0]["text"] == blocks[0]["text"]
    assert supported["evidence"][0]["paper_title"] == "Sum Paper"
    assert unsupported["supported"] is False and unsupported["evidence"] == []


def test_s5_one_summary_row_per_call_and_no_words_in_ledger_or_logs(
    owner: Account, model_api, caplog
):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "distinctivepapertext")
    reply_with(model_api, [{"text": "narwhal-answer", "block_numbers": [1]}], input_tokens=9)
    with caplog.at_level(logging.DEBUG):
        assert summarize(owner, project, paper).status_code == 200
        model_api.queue_reply(ModelReply(500, {"type": "error"}))
        assert summarize(owner, project, paper, refresh=True).status_code == 502
        assert summarize(owner, project, paper).json()["segments"][0]["text"] == "narwhal-answer"

    rows = calls_in_db()
    assert [(r["kind"], r["status"]) for r in rows] == [
        ("summary", "succeeded"),
        ("summary", "failed"),
    ]
    assert rows[0]["input_tokens"] == 9 and rows[1]["error_class"] == "http_500"
    dumped = str(rows) + caplog.text
    for word in (SUMMARY_QUESTIONS["zh"], "narwhal-answer", "distinctivepapertext"):
        assert word not in dumped


def test_s6_questions_and_summaries_share_one_allowance(owner: Account, model_api, settings):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "alpha")
    settings.set(model_user_per_minute=2)
    seed_calls(owner.user["id"], owner.workspace_id, project, 1, "10 seconds")  # a question
    reply_with(model_api, [{"text": "ok", "block_numbers": [1]}])
    assert summarize(owner, project, paper).status_code == 200  # the 2nd of 2

    cached = summarize(owner, project, paper)
    assert cached.status_code == 200 and cached.headers["X-Summary-Cache"] == "hit"
    limited = summarize(owner, project, paper, refresh=True)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "model_rate_limited"
    assert ask(owner, project).status_code == 429  # the same allowance blocks questions too
    assert len(model_api.calls) == 1


def test_s7_the_ledger_accepts_summary_and_nothing_else(owner: Account):
    project = owner.new_project()
    seed_calls(owner.user["id"], owner.workspace_id, project["id"], 1, "1 second")

    def insert(kind: str) -> None:
        with get_engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO model_calls (id, workspace_id, project_id, user_id, kind, model, "
                    "status, created_at) VALUES (gen_random_uuid(), :w, :p, :u, :k, 'm', "
                    "'succeeded', now())"
                ),
                {"w": owner.workspace_id, "p": project["id"], "u": owner.user["id"], "k": kind},
            )

    insert("summary")
    with pytest.raises(IntegrityError):
        insert("other")


def test_cached_summary_keeps_shape_checks_permissions_and_charges_only_generation(
    owner: Account, model_api
):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "versioned source")
    member, viewer, outsider = add_member(owner, "member"), add_member(owner, "viewer"), sign_up()
    reply_with(model_api, [{"text": "First summary.", "block_numbers": [1]}], input_tokens=23)
    first = summarize(owner, project, paper)
    assert first.status_code == 200, first.text
    assert first.headers["X-Summary-Cache"] == "miss"

    cached = summarize(member, project, paper)
    assert cached.status_code == 200, cached.text
    assert cached.json() == first.json()
    assert cached.headers["X-Summary-Cache"] == "hit"
    assert cached.headers["X-Summary-Generated-At"] == first.headers["X-Summary-Generated-At"]
    assert (
        cached.headers["X-Summary-Version"]
        == first.json()["segments"][0]["evidence"][0]["version_id"]
    )
    assert cached.headers["Cache-Control"] == "private, no-store"
    assert summarize(viewer, project, paper).status_code == 403
    assert summarize(outsider, project, paper).status_code == 404
    assert summarize(owner, owner.new_project("Other")["id"], paper).status_code == 404
    assert len(model_api.calls) == len(calls_in_db()) == 1

    reply_with(model_api, [{"text": "Refreshed summary.", "block_numbers": [1]}])
    refreshed = summarize(member, project, paper, refresh=True)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.headers["X-Summary-Cache"] == "miss"
    assert refreshed.json()["segments"][0]["text"] == "Refreshed summary."
    assert summarize(owner, project, paper).json() == refreshed.json()
    assert len(model_api.calls) == len(calls_in_db()) == 2
    with get_engine().begin() as db:
        (cached_payload,) = db.execute(text("SELECT answer::text FROM paper_summary_cache")).one()
    assert "Refreshed summary." in cached_payload and "versioned source" not in cached_payload


def test_unanswerable_and_partially_supported_results_do_not_enter_cache(owner, model_api):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "a source")
    reply_with(model_api, [], answerable=False)
    reply_with(
        model_api,
        [
            {"text": "Good citation.", "block_numbers": [1]},
            {"text": "Bad citation.", "block_numbers": [999]},
        ],
    )
    reply_with(model_api, [{"text": "Complete citation.", "block_numbers": [1]}])
    assert summarize(owner, project, paper).json()["answerable"] is False
    assert summarize(owner, project, paper).json()["dropped_citations"] == 1
    complete = summarize(owner, project, paper)
    assert complete.status_code == 200, complete.text
    assert summarize(owner, project, paper).json() == complete.json()
    assert len(model_api.calls) == len(calls_in_db()) == 3


def test_summary_keys_include_prompt_and_model_configuration(
    owner, model_api, settings, monkeypatch
):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "a source")
    reply_with(model_api, [{"text": "Original.", "block_numbers": [1]}])
    reply_with(model_api, [{"text": "Another model.", "block_numbers": [1]}])
    reply_with(model_api, [{"text": "Revised prompt.", "block_numbers": [1]}])
    assert summarize(owner, project, paper).headers["X-Summary-Cache"] == "miss"

    settings.set(model_name="model-for-isolation-test")
    another = summarize(owner, project, paper)
    assert another.json()["segments"][0]["text"] == "Another model."
    assert model_api.calls[-1].body["model"] == "model-for-isolation-test"
    monkeypatch.setattr(model, "SYSTEM_PROMPT", "A changed policy for the same document.")
    revised = summarize(owner, project, paper)
    assert revised.json()["segments"][0]["text"] == "Revised prompt."
    assert summarize(owner, project, paper).headers["X-Summary-Cache"] == "hit"
    assert len(model_api.calls) == 3


def test_reparse_of_same_pdf_needs_new_cache_and_returns_new_block_ids(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "same source, different parse")
    reply_with(model_api, [{"text": "Old parse.", "block_numbers": [1]}])
    cached = summarize(owner, project, paper)
    assert cached.status_code == 200, cached.text
    version = cached.headers["X-Summary-Version"]
    reparse = owner.client.post(
        f"/api/v1/projects/{project}/papers/{paper}/versions/{version}/parse"
    )
    assert reparse.status_code == 202, reparse.text
    assert Worker().run_once()

    reply_with(model_api, [{"text": "New parse.", "block_numbers": [1]}])
    reparsed = summarize(owner, project, paper)
    assert reparsed.status_code == 200, reparsed.text
    assert reparsed.headers["X-Summary-Cache"] == "miss"
    assert reparsed.headers["X-Summary-Version"] == version
    evidence = reparsed.json()["segments"][0]["evidence"][0]
    assert evidence["block_id"] != blocks[0]["id"] and evidence["text"] == blocks[0]["text"]
    assert summarize(owner, project, paper).headers["X-Summary-Cache"] == "hit"
    assert len(model_api.calls) == 2


def _hold_summary_response(model_api):
    entered, finish = Event(), Event()

    def respond(_):
        entered.set()
        assert finish.wait(15)
        return message_reply(text=answer(True, [{"text": "Delayed.", "block_numbers": [1]}]))

    model_api.responder = respond
    return entered, finish


def test_only_one_concurrent_generation_is_billed(owner, model_api, settings):
    settings.set(model_timeout_seconds=20)
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "shared source")
    member = add_member(owner, "member")
    entered, finish = _hold_summary_response(model_api)
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(summarize, owner, project, paper)
        try:
            assert entered.wait(8)
            duplicate = summarize(member, project, paper)
            assert duplicate.status_code == 409, duplicate.text
            assert duplicate.json()["error"]["code"] == "summary_in_progress"
        finally:
            finish.set()
        first = running.result(timeout=10)
    assert first.status_code == 200, first.text
    assert summarize(member, project, paper).json() == first.json()
    assert len(model_api.calls) == len(calls_in_db()) == 1


def test_inflight_summary_for_replaced_pdf_cannot_publish(owner, model_api, settings):
    settings.set(model_timeout_seconds=20)
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "old PDF")
    entered, finish = _hold_summary_response(model_api)
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(summarize, owner, project, paper)
        try:
            assert entered.wait(8)
            uploaded = owner.client.post(
                f"/api/v1/projects/{project}/papers/{paper}/versions",
                content=text_pdf("new PDF"),
                params={"filename": "new.pdf"},
                headers={"Content-Type": "application/pdf"},
            )
            assert uploaded.status_code == 202, uploaded.text
            assert Worker().run_once()
        finally:
            finish.set()
        old = running.result(timeout=10)
    assert old.status_code == 409, old.text
    assert old.json()["error"]["code"] == "summary_source_changed"
    with get_engine().begin() as db:
        assert db.scalar(text("SELECT count(*) FROM paper_summary_cache")) == 0

    model_api.responder = None
    reply_with(model_api, [{"text": "New version.", "block_numbers": [1]}])
    fresh = summarize(owner, project, paper)
    assert fresh.json()["segments"][0]["evidence"][0]["text"] == "new PDF"
    assert fresh.headers["X-Summary-Version"] == uploaded.json()["current_version"]["id"]


def test_an_expired_lease_cannot_publish_and_next_generation_can_retry(owner, model_api, settings):
    settings.set(model_timeout_seconds=20)
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "lease race")
    entered, finish = _hold_summary_response(model_api)
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(summarize, owner, project, paper)
        try:
            assert entered.wait(8)
            with get_engine().begin() as db:
                db.execute(
                    text("UPDATE paper_summary_leases SET expires_at = now() - interval '1 second'")
                )
        finally:
            finish.set()
        expired = running.result(timeout=10)
    assert expired.status_code == 409, expired.text
    with get_engine().begin() as db:
        assert db.scalar(text("SELECT count(*) FROM paper_summary_cache")) == 0

    model_api.responder = None
    reply_with(model_api, [{"text": "Fresh.", "block_numbers": [1]}])
    result = summarize(owner, project, paper)
    assert result.status_code == 200, result.text
    assert summarize(owner, project, paper).json() == result.json()
    assert len(model_api.calls) == 2


# --- READ-11: long papers are summarized in chunks, then merged --------------------------------


def long_paper(account: Account, project_id: str, marker: str, *, pages: int = 12):
    """A parsed paper with many text blocks, so a small context budget forces chunking."""
    uploaded = account.upload(project_id, text_pdf(marker, pages=pages))
    assert uploaded.status_code == 202, uploaded.text
    assert Worker().run_once() is True
    paper_id = uploaded.json()["id"]
    return paper_id, blocks_of(account, project_id, paper_id)


def first_block_number(content: str) -> int:
    found = re.search(r'(?:<block n="|<summary blocks=")(\d+)', content)
    return int(found.group(1)) if found else 1


def chunk_calls(model_api, start: int = 0):
    return [
        call
        for call in model_api.calls[start:]
        if call.body["messages"][0]["content"].startswith("<documents>")
    ]


def merge_calls(model_api, start: int = 0):
    return [
        call
        for call in model_api.calls[start:]
        if call.body["messages"][0]["content"].startswith("<chunk_summaries>")
    ]


def block_responder(*, chunk_text: str = "chunk summary", merge_text: str = "merged"):
    def respond(body):
        content = body["messages"][0]["content"]
        number = first_block_number(content)
        text = merge_text if content.startswith("<chunk_summaries>") else chunk_text
        return message_reply(text=answer(True, [{"text": text, "block_numbers": [number]}]))

    return respond


def test_a_paper_that_fits_still_uses_exactly_one_model_call(owner, model_api, settings):
    settings.set(model_context_chars=120_000)
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "short enough")
    model_api.responder = block_responder()
    response = summarize(owner, project, paper)
    assert response.status_code == 200, response.text
    assert len(model_api.calls) == 1
    assert "X-Summary-Chunks" not in response.headers


def test_a_long_paper_is_chunked_deterministically_then_merged(owner, model_api, settings):
    settings.set(model_context_chars=600, model_user_per_minute=100, model_user_per_day=100)
    project = owner.new_project()["id"]
    paper, _ = long_paper(owner, project, "L" * 60, pages=20)
    model_api.responder = block_responder()

    first = summarize(owner, project, paper)
    assert first.status_code == 200, first.text
    chunks = chunk_calls(model_api)
    merges = merge_calls(model_api)
    assert len(chunks) >= 2
    assert len(merges) == 1
    assert int(first.headers["X-Summary-Chunks"]) == len(chunks)
    assert first.headers["X-Summary-Chunks-Omitted"] == "0"
    assert len(merges[0].body["messages"][0]["content"]) <= 600
    chunk_prompts = [call.body["messages"][0]["content"] for call in chunks]

    # A refresh re-runs the same deterministic boundaries in the same order.
    start = len(model_api.calls)
    again = summarize(owner, project, paper, refresh=True)
    assert again.status_code == 200, again.text
    assert [c.body["messages"][0]["content"] for c in chunk_calls(model_api, start)] == (
        chunk_prompts
    )


def test_unchanged_long_paper_makes_zero_model_calls(owner, model_api, settings):
    settings.set(model_context_chars=600, model_user_per_minute=100, model_user_per_day=100)
    project = owner.new_project()["id"]
    paper, _ = long_paper(owner, project, "M" * 60, pages=20)
    model_api.responder = block_responder()
    first = summarize(owner, project, paper)
    assert first.status_code == 200, first.text
    calls = len(model_api.calls)
    cached = summarize(owner, project, paper)
    assert cached.status_code == 200, cached.text
    assert cached.headers["X-Summary-Cache"] == "hit"
    assert cached.json() == first.json()
    assert len(model_api.calls) == calls


def test_one_changed_block_recomputes_only_its_chunk(owner, model_api, settings):
    settings.set(model_context_chars=600, model_user_per_minute=100, model_user_per_day=100)
    project = owner.new_project()["id"]
    paper, blocks = long_paper(owner, project, "N" * 60, pages=20)
    model_api.responder = block_responder()
    assert summarize(owner, project, paper).status_code == 200

    target = next(block for block in blocks if block["text"])
    old = target["text"]
    new = ("Z" if old[0] != "Z" else "Y") + old[1:]
    assert len(new) == len(old)
    digest = "sha256:" + hashlib.sha256(new.encode()).hexdigest()
    with get_engine().begin() as db:
        db.execute(
            text(
                "UPDATE paper_blocks SET text = :text, content_hash = :hash "
                "WHERE id = :block_id"
            ),
            {"text": new, "hash": digest, "block_id": target["id"]},
        )

    start = len(model_api.calls)
    changed = summarize(owner, project, paper)
    assert changed.status_code == 200, changed.text
    # The chunk that contains the edited block and the final merge; every other chunk is cached.
    assert len(chunk_calls(model_api, start)) == 1
    assert len(merge_calls(model_api, start)) == 1


def test_a_failed_chunk_returns_502_and_keeps_successful_chunks(owner, model_api, settings):
    settings.set(model_context_chars=600, model_user_per_minute=100, model_user_per_day=100)
    project = owner.new_project()["id"]
    paper, _ = long_paper(owner, project, "O" * 60, pages=20)
    healthy = block_responder()
    state = {"chunks": 0}

    def flaky(body):
        content = body["messages"][0]["content"]
        if content.startswith("<documents>"):
            state["chunks"] += 1
            if state["chunks"] == 2:
                return ModelReply(500, {"type": "error"})
        return healthy(body)

    model_api.responder = flaky
    failed = summarize(owner, project, paper)
    assert failed.status_code == 502, failed.text
    assert "segments" not in failed.json()
    assert len(model_api.calls) == 2  # first chunk succeeded, second failed
    with get_engine().begin() as db:
        assert db.scalar(text("SELECT count(*) FROM paper_summary_cache")) == 1

    model_api.responder = healthy
    start = len(model_api.calls)
    retried = summarize(owner, project, paper)
    assert retried.status_code == 200, retried.text
    chunks = int(retried.headers["X-Summary-Chunks"])
    # Only the failed chunk and the merge run again; the first chunk came from cache.
    assert len(chunk_calls(model_api, start)) == chunks - 1
    assert len(merge_calls(model_api, start)) == 1


def test_the_merged_answer_drops_invented_block_numbers(owner, model_api, settings):
    settings.set(model_context_chars=600, model_user_per_minute=100, model_user_per_day=100)
    project = owner.new_project()["id"]
    paper, blocks = long_paper(owner, project, "P" * 60, pages=20)

    def respond(body):
        content = body["messages"][0]["content"]
        number = first_block_number(content)
        if content.startswith("<chunk_summaries>"):
            numbers = [number, 999]
        else:
            numbers = [number]
        return message_reply(text=answer(True, [{"text": "claim", "block_numbers": numbers}]))

    model_api.responder = respond
    response = summarize(owner, project, paper)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["dropped_citations"] == 1
    real = {block["id"] for block in blocks}
    cited = [
        evidence["block_id"]
        for segment in data["segments"]
        for evidence in segment["evidence"]
    ]
    assert cited and set(cited) <= real
    assert all(segment["supported"] for segment in data["segments"])


def test_an_extremely_long_paper_uses_a_bounded_tree_merge(owner, model_api, settings):
    settings.set(model_context_chars=400, model_user_per_minute=200, model_user_per_day=200)
    project = owner.new_project()["id"]
    paper, _ = long_paper(owner, project, "Q" * 80, pages=12)

    def respond(body):
        content = body["messages"][0]["content"]
        number = first_block_number(content)
        # Long chunk summaries force more merge rounds; merged summaries are short so the tree
        # converges within the depth cap.
        text = "merged" * 3 if content.startswith("<chunk_summaries>") else "chunk" * 24
        return message_reply(text=answer(True, [{"text": text, "block_numbers": [number]}]))

    model_api.responder = respond
    response = summarize(owner, project, paper)
    assert response.status_code == 200, response.text
    chunks = chunk_calls(model_api)
    merges = merge_calls(model_api)
    assert len(chunks) >= 2
    assert len(merges) >= 2  # at least one intermediate round plus the final merge
    assert len(merges) <= len(chunks) * 3 + 1  # bounded, not a call per recorded ancestor
    assert all(len(call.body["messages"][0]["content"]) <= 400 for call in merges)


def test_a_hard_chunk_cap_is_reported_in_headers(owner, model_api, settings, monkeypatch):
    settings.set(model_context_chars=600, model_user_per_minute=100, model_user_per_day=100)
    monkeypatch.setattr(ask_module, "MAX_SUMMARY_CHUNKS", 1)
    project = owner.new_project()["id"]
    paper, _ = long_paper(owner, project, "R" * 60, pages=20)
    model_api.responder = block_responder()
    response = summarize(owner, project, paper)
    assert response.status_code == 200, response.text
    total = int(response.headers["X-Summary-Chunks"])
    omitted = int(response.headers["X-Summary-Chunks-Omitted"])
    assert total > 1
    assert omitted == total - 1
