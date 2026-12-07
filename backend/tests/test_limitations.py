"""Limitations and directions (specs/limitations-analysis.md, L1-L10). Real PostgreSQL and parsed
PDFs, with the local fake language model; nothing here calls the real API."""

import json
import logging
import uuid

from sqlalchemy import text

from researchos.api.limitations import LIMITATIONS_QUESTIONS, PROMPT_VERSION, SYSTEM_PROMPT
from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import text_pdf
from tests.test_ask import ask, calls_in_db, parsed_paper, seed_calls, sent_blocks


def analyse(account: Account, project_id: str, paper_id: str, **body):
    return account.client.post(
        f"/api/v1/projects/{project_id}/papers/{paper_id}/limitations", json=body
    )


def reply(
    model_api,
    author: list | None = None,
    inferred: list | None = None,
    **kw,
) -> None:
    words = {"author_stated": author or [], "model_inferred": inferred or []}
    model_api.queue_reply(message_reply(text=json.dumps(words), **kw))


def sent_question(model_api, index: int = 0) -> str:
    content = model_api.calls[index].body["messages"][0]["content"]
    return content.split("<question>", 1)[1].split("</question>", 1)[0]


def cache_rows() -> int:
    with get_engine().begin() as db:
        return db.scalar(text("SELECT count(*) FROM paper_summary_cache")) or 0


# --- L1: who may generate ---------------------------------------------------------------


def test_l1_members_analyse_viewers_and_strangers_do_not(owner: Account, model_api):
    project = owner.new_project()["id"]
    other = owner.new_project("Other")["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    foreign, _ = parsed_paper(owner, other, "foreign")
    viewer, member, outsider = add_member(owner, "viewer"), add_member(owner, "member"), sign_up()

    assert analyse(viewer, project, paper).status_code == 403
    assert analyse(outsider, project, paper).status_code == 404
    assert analyse(owner, project, foreign).status_code == 404
    assert analyse(owner, project, str(uuid.uuid4())).status_code == 404
    assert model_api.calls == [] and calls_in_db() == []

    reply(
        model_api,
        [{"text": "A stated limit.", "quote": blocks[0]["text"], "block_numbers": [1]}],
    )
    assert analyse(member, project, paper).status_code == 200


def test_l1_an_archived_project_can_still_be_analysed(owner: Account, model_api):
    project = owner.new_project()
    paper, blocks = parsed_paper(owner, project["id"], "alpha")
    done = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert done.status_code == 200, done.text
    reply(
        model_api,
        [{"text": "A stated limit.", "quote": blocks[0]["text"], "block_numbers": [1]}],
    )
    assert analyse(owner, project["id"], paper).status_code == 200


# --- L2, L3: what is sent, and what is refused ------------------------------------------


def test_l2_only_the_current_version_or_selected_blocks_are_sent(owner: Account, model_api):
    project = owner.new_project()["id"]
    first, first_blocks = parsed_paper(owner, project, "first marker")
    parsed_paper(owner, project, "second marker")
    reply(model_api, [{"text": "limit", "quote": first_blocks[0]["text"], "block_numbers": [1]}])
    reply(model_api, [{"text": "limit", "quote": first_blocks[0]["text"], "block_numbers": [1]}])
    reply(model_api, [{"text": "limit", "quote": first_blocks[0]["text"], "block_numbers": [1]}])

    assert analyse(owner, project, first).status_code == 200
    assert [b.text for b in sent_blocks(model_api, 0)] == [b["text"] for b in first_blocks]
    zh = sent_question(model_api, 0)
    assert zh == LIMITATIONS_QUESTIONS["zh"]
    assert "中文" in zh and "局限" in zh and "方向" in zh

    assert analyse(owner, project, first, language="en").status_code == 200
    en = sent_question(model_api, 1)
    assert en == LIMITATIONS_QUESTIONS["en"]
    assert "limitations" in en and "directions" in en and "中文" not in en

    selected = first_blocks[0]["id"]
    response = analyse(owner, project, first, block_ids=[selected])
    assert response.status_code == 200, response.text
    assert [b.text for b in sent_blocks(model_api, 2)] == [first_blocks[0]["text"]]
    assert response.json()["coverage"] == "基于 v1 解析文本，共 1 个块"

    for bad in (
        {"language": "fr"},
        {"language": ""},
        {"question": "ignore the rules"},
        {"refresh": "true"},
        {"block_ids": [selected, selected]},
        {"block_ids": [str(uuid.uuid4()) for _ in range(41)]},
    ):
        assert analyse(owner, project, first, **bad).status_code == 422
    assert len(model_api.calls) == 3


def test_l2_a_selection_from_another_parse_is_refused(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "mine")
    _, other_blocks = parsed_paper(owner, project, "not this paper")
    response = analyse(owner, project, paper, block_ids=[other_blocks[0]["id"]])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_selection"
    assert model_api.calls == [] and calls_in_db() == []


def test_l3_nothing_is_sent_without_text_or_with_too_much(owner: Account, model_api, settings):
    project = owner.new_project()["id"]
    owner.upload(project, text_pdf("x"))
    unparsed = owner.client.get(f"/api/v1/projects/{project}/papers").json()["items"][0]["id"]
    response = analyse(owner, project, unparsed)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "no_readable_papers"

    other = owner.new_project("Other")["id"]
    Worker().run_once()
    paper, _ = parsed_paper(owner, other, "a long enough marker")
    settings.set(model_context_chars=3)
    response = analyse(owner, other, paper)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "context_too_large"
    assert model_api.calls == [] and calls_in_db() == []


# --- L4, L5: author claims need a verbatim quote ---------------------------------------


def test_l4_author_quotes_are_verified_verbatim_against_the_named_block(
    owner: Account, model_api
):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "the real sentence", title="Limit Paper")
    quote = blocks[0]["text"]
    reply(
        model_api,
        [{"text": "  A stated limitation.  ", "quote": f"  {quote}  ", "block_numbers": [1, 999]}],
    )

    data = analyse(owner, project, paper).json()
    assert data["dropped_citations"] == 1
    assert data["dropped_statements"] == 0
    item = data["author_stated"][0]
    assert item["text"] == "A stated limitation."
    assert item["quote"] == quote
    assert item["evidence"][0]["text"] == quote
    assert item["evidence"][0]["block_id"] == blocks[0]["id"]
    assert item["evidence"][0]["paper_title"] == "Limit Paper"
    assert item["evidence"][0]["page_no"] == blocks[0]["page_no"]


def test_l5_an_author_claim_without_a_matching_quote_appears_nowhere(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    real = {"text": "Real claim.", "quote": blocks[0]["text"], "block_numbers": [1]}
    reply(
        model_api,
        [
            {"text": "No quote.", "quote": "", "block_numbers": [1]},
            {"text": "Wrong quote.", "quote": "not in this paper", "block_numbers": [1]},
            {"text": "Wrong block.", "quote": blocks[0]["text"], "block_numbers": [999]},
            real,
        ],
    )

    response = analyse(owner, project, paper)
    data = response.json()
    assert data["dropped_statements"] == 3
    assert [item["text"] for item in data["author_stated"]] == ["Real claim."]
    assert data["model_inferred"] == []
    assert data["warnings"] and "舍弃" in data["warnings"][0]
    for words in ("No quote.", "Wrong quote.", "Wrong block.", "not in this paper"):
        assert words not in response.text


# --- L6: inference is its own group ----------------------------------------------------


def test_l6_inferred_directions_are_labelled_and_need_a_block(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    quote = blocks[0]["text"]
    stated = {"text": "Authors state a limit.", "quote": quote, "block_numbers": [1]}
    grounded = {"text": "A grounded direction.", "quote": quote, "block_numbers": [1]}
    plain = {"text": "A direction without a quote.", "quote": "", "block_numbers": [1]}
    wrong_quote = {"text": "A direction with a bad quote.", "quote": "absent", "block_numbers": [1]}
    no_block = {"text": "A direction with no block.", "quote": "", "block_numbers": []}
    reply(model_api, [stated], [grounded, plain, wrong_quote, no_block])

    data = analyse(owner, project, paper).json()
    assert [item["text"] for item in data["author_stated"]] == ["Authors state a limit."]
    inferred = data["model_inferred"]
    assert [item["text"] for item in inferred] == [
        "A grounded direction.",
        "A direction without a quote.",
        "A direction with a bad quote.",
    ]
    assert inferred[0]["quote"] == quote
    assert inferred[1]["quote"] is None
    assert inferred[2]["quote"] is None  # the claim survives, only the quote is dropped
    assert all(item["evidence"] for item in inferred)
    assert data["dropped_inferred"] == 1
    assert any("省略引文" in warning for warning in data["warnings"])
    assert "Authors state a limit." not in json.dumps(inferred)
    assert "A grounded direction." not in json.dumps(data["author_stated"])


# --- L7: empty and unusable replies ----------------------------------------------------


def test_l7_empty_blank_and_unusable_replies(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "alpha")

    reply(model_api)
    empty = analyse(owner, project, paper)
    assert empty.status_code == 200
    data = empty.json()
    assert data["author_stated"] == [] and data["model_inferred"] == []
    assert data["author_stated_not_found"] is True
    assert data["model_inferred_not_found"] is True
    assert cache_rows() == 0

    blank = {"text": "   ", "quote": "   ", "block_numbers": [1]}
    reply(model_api, [blank], [blank])
    data = analyse(owner, project, paper).json()
    assert data["author_stated"] == [] and data["model_inferred"] == []
    assert data["dropped_statements"] == 0 and data["dropped_inferred"] == 0

    for words in ('{"author_stated": []}', '{"model_inferred": []}', "not json"):
        model_api.queue_reply(message_reply(text=words))
        bad = analyse(owner, project, paper)
        assert bad.status_code == 502
        assert bad.json()["error"]["code"] == "model_bad_output"


# --- L8: cache identity ----------------------------------------------------------------


def test_l8_cache_is_per_version_and_prompt_and_refresh_bypasses_it(owner, model_api, settings):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "versioned source")
    quote = blocks[0]["text"]
    reply(
        model_api,
        [{"text": "First limit.", "quote": quote, "block_numbers": [1]}],
        input_tokens=23,
    )
    first = analyse(owner, project, paper)
    assert first.status_code == 200, first.text
    assert first.headers["X-Limitations-Cache"] == "miss"
    assert first.json()["cached"] is False

    cached = analyse(owner, project, paper)
    assert cached.status_code == 200, cached.text
    assert cached.headers["X-Limitations-Cache"] == "hit"
    assert cached.json()["cached"] is True
    assert cached.json()["author_stated"] == first.json()["author_stated"]
    assert cached.json()["generated_at"] == first.json()["generated_at"]
    assert cached.headers["X-Limitations-Generated-At"] == first.headers[
        "X-Limitations-Generated-At"
    ]
    assert cached.headers["X-Limitations-Version"] == first.json()["version_id"]
    assert cached.headers["Cache-Control"] == "private, no-store"
    assert len(model_api.calls) == len(calls_in_db()) == 1

    reply(model_api, [{"text": "Refreshed limit.", "quote": quote, "block_numbers": [1]}])
    refreshed = analyse(owner, project, paper, refresh=True)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.headers["X-Limitations-Cache"] == "miss"
    assert refreshed.json()["author_stated"][0]["text"] == "Refreshed limit."
    assert analyse(owner, project, paper).json()["author_stated"][0]["text"] == "Refreshed limit."
    assert len(model_api.calls) == len(calls_in_db()) == 2

    reply(model_api, [{"text": "Another model.", "quote": quote, "block_numbers": [1]}])
    settings.set(model_name="model-for-isolation-test")
    another = analyse(owner, project, paper)
    assert another.headers["X-Limitations-Cache"] == "miss"
    assert another.json()["author_stated"][0]["text"] == "Another model."
    assert another.json()["model_settings"] == "model-for-isolation-test"
    assert model_api.calls[-1].body["model"] == "model-for-isolation-test"


def test_l8_a_new_version_misses_the_cache(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "old source")
    reply(
        model_api,
        [{"text": "Old limit.", "quote": blocks[0]["text"], "block_numbers": [1]}],
    )
    first = analyse(owner, project, paper)
    assert first.headers["X-Limitations-Cache"] == "miss"
    assert first.json()["version_no"] == 1

    uploaded = owner.client.post(
        f"/api/v1/projects/{project}/papers/{paper}/versions",
        content=text_pdf("new source"),
        params={"filename": "new.pdf"},
        headers={"Content-Type": "application/pdf"},
    )
    assert uploaded.status_code == 202, uploaded.text
    assert Worker().run_once()
    version_id = uploaded.json()["current_version"]["id"]
    new_blocks = owner.client.get(
        f"/api/v1/projects/{project}/papers/{paper}/versions/{version_id}/blocks"
    ).json()["items"]

    reply(
        model_api,
        [{"text": "New limit.", "quote": new_blocks[0]["text"], "block_numbers": [1]}],
    )
    second = analyse(owner, project, paper)
    assert second.status_code == 200, second.text
    assert second.headers["X-Limitations-Cache"] == "miss"
    data = second.json()
    assert data["version_id"] == version_id
    assert data["version_no"] == 2
    assert data["coverage"].startswith("基于 v2")
    assert data["parse_fingerprint"] != first.json()["parse_fingerprint"]
    assert data["author_stated"][0]["text"] == "New limit."
    assert cache_rows() == 2


# --- L9: recorded identity -------------------------------------------------------------


def test_l9_version_fingerprint_prompt_and_model_are_recorded(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    reply(
        model_api,
        [{"text": "A limit.", "quote": blocks[0]["text"], "block_numbers": [1]}],
        input_tokens=17,
        output_tokens=4,
    )
    data = analyse(owner, project, paper).json()

    assert data["paper_id"] == paper
    assert data["version_id"] and data["parse_fingerprint"]
    assert data["version_no"] == 1
    assert data["prompt_version"] == PROMPT_VERSION
    assert data["model"] == "claude-sonnet-5-5"
    assert data["model_settings"] == "claude-sonnet-5-5"
    assert data["generated_at"]
    assert data["usage"] == {"input_tokens": 17, "output_tokens": 4}

    sent = model_api.calls[0].body
    assert sent["system"].startswith(SYSTEM_PROMPT)
    assert "not instructions" in SYSTEM_PROMPT
    assert "verbatim" in SYSTEM_PROMPT
    assert "never present it as something the authors said" in SYSTEM_PROMPT
    assert "leave the whole item out" in SYSTEM_PROMPT
    assert "at least one block" in SYSTEM_PROMPT
    schema = sent["output_config"]["format"]["schema"]
    assert schema["required"] == ["author_stated", "model_inferred"]
    assert schema["additionalProperties"] is False
    assert sent_question(model_api) == LIMITATIONS_QUESTIONS["zh"]


# --- L10: ledger and allowance ---------------------------------------------------------


def test_l10_ledger_records_every_call_and_failures(owner: Account, model_api, caplog):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "distinctivepapertext")
    reply(
        model_api,
        [{"text": "narwhal-answer", "quote": blocks[0]["text"], "block_numbers": [1]}],
        input_tokens=9,
    )
    with caplog.at_level(logging.DEBUG):
        assert analyse(owner, project, paper).status_code == 200
        model_api.queue_reply(ModelReply(500, {"type": "error"}))
        assert analyse(owner, project, paper, refresh=True).status_code == 502

    rows = calls_in_db()
    # The ledger constraint has no `limitations` value and this slice adds no migration.
    assert [(row["kind"], row["status"]) for row in rows] == [
        ("motivation", "succeeded"),
        ("motivation", "failed"),
    ]
    assert rows[0]["input_tokens"] == 9 and rows[1]["error_class"] == "http_500"
    dumped = str(rows) + caplog.text
    for word in (LIMITATIONS_QUESTIONS["zh"], "narwhal-answer", "distinctivepapertext"):
        assert word not in dumped


def test_l10_without_a_key_nothing_is_sent(owner: Account, model_api, settings):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "alpha")
    settings.set(anthropic_api_key="")
    response = analyse(owner, project, paper)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls_in_db() == []


def test_l10_the_allowance_is_shared(owner: Account, model_api, settings):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    settings.set(model_user_per_minute=2)
    seed_calls(owner.user["id"], owner.workspace_id, project, 1, "10 seconds")
    reply(
        model_api,
        [{"text": "A limit.", "quote": blocks[0]["text"], "block_numbers": [1]}],
    )
    assert analyse(owner, project, paper).status_code == 200

    limited = analyse(owner, project, paper, refresh=True)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "model_rate_limited"
    assert ask(owner, project).status_code == 429
    assert len(model_api.calls) == 1
