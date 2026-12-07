"""Paper-to-Code (specs/extra-paper-code.md, P1-P12). Real PostgreSQL and parsed PDFs, with the
local fake language model; nothing here calls the real API and the generated code is never run."""

import json
import logging
import uuid
from datetime import datetime

from sqlalchemy import text

from researchos.api.paper_code import (
    CODE_LANGUAGES,
    DISCLAIMER,
    MAX_ASSUMPTIONS,
    MAX_CODE_CHARS,
    MAX_DEPENDENCIES,
    MAX_DETAILS,
    MAX_RESULTS,
    NOTES_LANGUAGES,
    PROMPT_VERSION,
    QUESTIONS,
    SYSTEM_PROMPT,
)
from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import text_pdf
from tests.test_ask import (
    calls_in_db,
    parsed_paper,
    sent_blocks,
)


def sent_question(model_api, index: int = 0) -> str:
    content = model_api.calls[index].body["messages"][0]["content"]
    return content.split("<question>", 1)[1].split("</question>", 1)[0]


def generate(account: Account, project_id: str, paper_id: str, **body):
    return account.client.post(
        f"/api/v1/projects/{project_id}/papers/{paper_id}/code", json=body
    )


def reply(model_api, **over) -> None:
    usage = {key: over.pop(key) for key in ("input_tokens", "output_tokens") if key in over}
    payload = {
        "filename": "method.py",
        "code": (
            "# AI-generated sketch; needs human verification.\n"
            "import torch\n\n"
            "def train(model, data):\n"
            "    return model(data)\n"
        ),
        "summary": "The described method as a runnable sketch.",
        "grounded_details": [
            {"detail": "The method trains a model.", "block_number": 1, "quote": "alpha"}
        ],
        "dependencies": ["torch"],
        "assumptions": ["未说明批量大小，暂用 32。"],
        "reported_results": [],
    }
    payload.update(over)
    model_api.queue_reply(message_reply(text=json.dumps(payload), **usage))


def empty_payload(**over) -> dict:
    payload = {
        "filename": "",
        "code": "",
        "summary": "",
        "grounded_details": [],
        "dependencies": [],
        "assumptions": [],
        "reported_results": [],
    }
    payload.update(over)
    return payload


def cache_rows() -> int:
    with get_engine().begin() as db:
        return db.scalar(text("SELECT count(*) FROM paper_summary_cache")) or 0


# --- P1: who may generate ---------------------------------------------------------------


def test_p1_members_generate_viewers_and_strangers_do_not(owner: Account, model_api):
    project = owner.new_project()["id"]
    other = owner.new_project("Other")["id"]
    paper, _ = parsed_paper(owner, project, "alpha")
    foreign, _ = parsed_paper(owner, other, "foreign")
    viewer, member, outsider = add_member(owner, "viewer"), add_member(owner, "member"), sign_up()

    assert generate(viewer, project, paper).status_code == 403
    assert generate(outsider, project, paper).status_code == 404
    assert generate(owner, project, foreign).status_code == 404
    assert generate(owner, project, str(uuid.uuid4())).status_code == 404
    assert model_api.calls == [] and calls_in_db() == []

    reply(model_api)
    assert generate(member, project, paper).status_code == 200


def test_p1_an_archived_project_can_still_generate(owner: Account, model_api):
    project = owner.new_project()
    paper, _ = parsed_paper(owner, project["id"], "alpha")
    done = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert done.status_code == 200, done.text
    reply(model_api)
    response = generate(owner, project["id"], paper)
    assert response.status_code == 200, response.text


# --- P2: version identity and selected blocks -------------------------------------------


def test_p2_only_the_current_version_or_selected_blocks_are_sent(owner, model_api):
    project = owner.new_project()["id"]
    first, first_blocks = parsed_paper(owner, project, "alpha")
    parsed_paper(owner, project, "second marker")
    reply(model_api)
    data = generate(owner, project, first).json()

    assert data["version_no"] == 1
    assert data["coverage"] == f"基于 v1 解析文本，共 {len(first_blocks)} 个块"
    assert [b.text for b in sent_blocks(model_api, 0)] == [b["text"] for b in first_blocks]

    selected = first_blocks[0]["id"]
    reply(model_api)
    selected_out = generate(owner, project, first, block_ids=[selected])
    assert selected_out.status_code == 200, selected_out.text
    assert [b.text for b in sent_blocks(model_api, 1)] == [first_blocks[0]["text"]]
    assert selected_out.json()["coverage"] == "基于 v1 解析文本，共 1 个块"

    _, other_blocks = parsed_paper(owner, project, "not this paper")
    clash = generate(owner, project, first, block_ids=[other_blocks[0]["id"]])
    assert clash.status_code == 422
    assert clash.json()["error"]["code"] == "invalid_selection"
    assert len(model_api.calls) == 2

    reply(model_api)
    en = generate(owner, project, first, notes_language="en")
    assert en.status_code == 200, en.text
    assert sent_question(model_api, 2) == QUESTIONS["en"]
    assert "Python sketch" in QUESTIONS["en"] and "逐字引用" not in QUESTIONS["en"]


def test_p2_a_new_version_misses_the_cache_and_is_reported(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "old source")
    reply(
        model_api,
        grounded_details=[
            {"detail": "The old method.", "block_number": 1, "quote": blocks[0]["text"]}
        ],
    )
    first = generate(owner, project, paper)
    assert first.status_code == 200, first.text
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
        grounded_details=[
            {"detail": "The new method.", "block_number": 1, "quote": new_blocks[0]["text"]}
        ],
    )
    second = generate(owner, project, paper)
    assert second.status_code == 200, second.text
    data = second.json()
    assert data["version_id"] == version_id
    assert data["version_no"] == 2
    assert data["coverage"].startswith("基于 v2")
    assert data["parse_fingerprint"] != first.json()["parse_fingerprint"]
    assert cache_rows() == 2


# --- P3: grounding and drop accounting --------------------------------------------------


def test_p3_every_detail_and_result_needs_a_verbatim_quote(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "the real sentence", title="Code Paper")
    quote = blocks[0]["text"]
    good_detail = {"detail": "Uses the sentence.", "block_number": 1, "quote": quote}
    reply(
        model_api,
        grounded_details=[
            good_detail,
            {"detail": "Bad quote detail", "block_number": 1, "quote": "not in this paper"},
            {"detail": "Bad block detail", "block_number": 999, "quote": quote},
            {"detail": "   ", "block_number": 1, "quote": quote},
        ],
        reported_results=[
            {"name": "Accuracy", "value": "real", "block_number": 1, "quote": quote},
            {"name": "Invented", "value": "42", "block_number": 1, "quote": "invented 42"},
            {"name": "Mismatch", "value": "99.9%", "block_number": 1, "quote": quote},
        ],
    )

    response = generate(owner, project, paper)
    assert response.status_code == 200, response.text
    data = response.json()
    assert [item["detail"] for item in data["grounded_details"]] == ["Uses the sentence."]
    assert data["grounded_details"][0]["evidence"][0]["block_id"] == blocks[0]["id"]
    assert data["grounded_details"][0]["evidence"][0]["paper_title"] == "Code Paper"
    assert data["dropped_details"] == 1
    assert data["dropped_citations"] == 1
    assert data["dropped_results"] == 2
    assert [item["name"] for item in data["reported_results"]] == ["Accuracy"]
    assert any("逐字" in warning for warning in data["warnings"])
    assert any("省略" in warning for warning in data["warnings"])
    for absent in (
        "not in this paper",
        "Bad quote detail",
        "Bad block detail",
        "invented 42",
        "99.9%",
        '"value": "42"',
    ):
        assert absent not in response.text
    assert data["assumptions"] == ["未说明批量大小，暂用 32。"]
    assert data["dependencies"] == ["torch"]


# --- P4: empty and ungrounded replies ---------------------------------------------------


def test_p4_an_empty_reply_is_not_found_and_is_not_cached(owner, model_api):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "alpha")
    model_api.queue_reply(message_reply(text=json.dumps(empty_payload(code="   \n"))))
    response = generate(owner, project, paper)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["not_found"] is True and data["code"] is None
    assert data["grounded_details"] == [] and data["reported_results"] == []
    assert data["warnings"] == []
    assert cache_rows() == 0
    assert len(calls_in_db()) == 1

    model_api.queue_reply(message_reply(text=json.dumps(empty_payload(code="print('x')"))))
    ungrounded = generate(owner, project, paper)
    assert ungrounded.status_code == 502
    assert ungrounded.json()["error"]["code"] == "code_not_grounded"
    assert cache_rows() == 0
    assert len(model_api.calls) == len(calls_in_db()) == 2
    assert calls_in_db()[-1]["status"] == "failed"


# --- P5: model errors -------------------------------------------------------------------


def test_p5_missing_key_bad_output_and_upstream_failure(owner: Account, model_api, settings):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "alpha")

    settings.set(anthropic_api_key="")
    assert generate(owner, project, paper).status_code == 503
    assert generate(owner, project, paper).json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls_in_db() == []

    # Restore the test key so the remaining assertions can reach the local fake model.
    settings.set(anthropic_api_key="test-key-not-a-secret")
    for words in ("not json", '{"code": "x"}', json.dumps(empty_payload(code="x"))):
        model_api.queue_reply(message_reply(text=words))
        response = generate(owner, project, paper)
        assert response.status_code == 502
        assert response.json()["error"]["code"] in ("model_bad_output", "code_not_grounded")

    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    failed = generate(owner, project, paper)
    assert failed.status_code == 502
    assert failed.json()["error"]["code"] == "model_unavailable"
    kinds = [(row["kind"], row["status"]) for row in calls_in_db()]
    assert kinds[0] == ("motivation", "failed")
    assert kinds[-1] == ("motivation", "failed")


# --- P6: ledger and privacy -------------------------------------------------------------


def test_p6_ledger_records_the_kind_and_never_the_content(owner, model_api, caplog):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "distinctivepapertext")
    reply(
        model_api,
        code="# AI-generated sketch\ndistinctivecode\n",
        grounded_details=[
            {"detail": "narwhal-detail", "block_number": 1, "quote": blocks[0]["text"]}
        ],
        input_tokens=19,
        output_tokens=7,
    )
    with caplog.at_level(logging.DEBUG):
        response = generate(owner, project, paper)
        assert response.status_code == 200, response.text
        model_api.queue_reply(ModelReply(500, {"type": "error"}))
        assert generate(owner, project, paper, refresh=True).status_code == 502

    rows = calls_in_db()
    assert [(row["kind"], row["status"]) for row in rows] == [
        ("motivation", "succeeded"),
        ("motivation", "failed"),
    ]
    assert rows[0]["input_tokens"] == 19 and rows[0]["output_tokens"] == 7
    assert rows[1]["error_class"] == "http_500"
    dumped = str(rows) + caplog.text
    for word in (QUESTIONS["zh"], "narwhal-detail", "distinctivepapertext", "distinctivecode"):
        assert word not in dumped


# --- P7: cache identity, headers and UTC ------------------------------------------------


def test_p7_cache_headers_refresh_and_model_isolation(owner, model_api, settings):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "versioned source")
    reply(
        model_api,
        grounded_details=[
            {"detail": "First detail.", "block_number": 1, "quote": blocks[0]["text"]}
        ],
    )
    first = generate(owner, project, paper)
    assert first.status_code == 200, first.text
    assert first.headers["X-Paper-Code-Cache"] == "miss"
    assert first.headers["X-Paper-Code-Version"] == first.json()["version_id"]
    assert first.headers["Cache-Control"] == "private, no-store"
    assert first.json()["cached"] is False
    generated = datetime.fromisoformat(first.headers["X-Paper-Code-Generated-At"])
    assert generated.tzinfo is not None and generated.utcoffset().total_seconds() == 0
    assert str(generated.utcoffset()) == "0:00:00"

    cached = generate(owner, project, paper)
    assert cached.headers["X-Paper-Code-Cache"] == "hit"
    assert cached.json()["cached"] is True
    assert cached.json()["code"] == first.json()["code"]
    assert cached.json()["generated_at"] == first.json()["generated_at"]
    assert cached.headers["X-Paper-Code-Generated-At"] == first.headers[
        "X-Paper-Code-Generated-At"
    ]
    assert len(model_api.calls) == len(calls_in_db()) == 1

    reply(
        model_api,
        code="# refreshed\n",
        grounded_details=[
            {"detail": "Refreshed detail.", "block_number": 1, "quote": blocks[0]["text"]}
        ],
    )
    refreshed = generate(owner, project, paper, refresh=True)
    assert refreshed.headers["X-Paper-Code-Cache"] == "miss"
    assert refreshed.json()["code"] == "# refreshed"
    assert generate(owner, project, paper).json()["code"] == "# refreshed"
    assert len(model_api.calls) == len(calls_in_db()) == 2

    reply(
        model_api,
        code="# another model\n",
        grounded_details=[
            {"detail": "Other model.", "block_number": 1, "quote": blocks[0]["text"]}
        ],
    )
    settings.set(model_name="model-for-code-isolation")
    another = generate(owner, project, paper)
    assert another.headers["X-Paper-Code-Cache"] == "miss"
    assert another.json()["model_settings"] == "model-for-code-isolation"
    assert model_api.calls[-1].body["model"] == "model-for-code-isolation"


# --- P8: bounded output and truncation --------------------------------------------------


def test_p8_code_and_lists_are_bounded(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    quote = blocks[0]["text"]
    reply(
        model_api,
        code="x = 1\n" * (MAX_CODE_CHARS // 6 + 2_000),
        grounded_details=[
            {"detail": f"detail {index}", "block_number": 1, "quote": quote}
            for index in range(MAX_DETAILS + 5)
        ],
        dependencies=[f"package-{index}" for index in range(MAX_DEPENDENCIES + 5)],
        assumptions=[f"assumption {index}" for index in range(MAX_ASSUMPTIONS + 5)],
        reported_results=[
            {"name": f"metric {index}", "value": "alpha", "block_number": 1, "quote": quote}
            for index in range(MAX_RESULTS + 5)
        ],
    )
    response = generate(owner, project, paper)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["truncated"] is True
    assert len(data["code"]) <= MAX_CODE_CHARS + 200
    assert "已截断" in data["code"]
    assert len(data["grounded_details"]) == MAX_DETAILS
    assert len(data["dependencies"]) == MAX_DEPENDENCIES
    assert len(data["assumptions"]) == MAX_ASSUMPTIONS
    assert len(data["reported_results"]) == MAX_RESULTS
    assert any("截断" in warning for warning in data["warnings"])


# --- P9: request validation -------------------------------------------------------------


def test_p9_invalid_requests_are_refused_before_the_model(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    selected = blocks[0]["id"]
    for bad in (
        {"code_language": "javascript"},
        {"code_language": ""},
        {"notes_language": "fr"},
        {"block_ids": []},
        {"block_ids": [selected, selected]},
        {"block_ids": [str(uuid.uuid4()) for _ in range(41)]},
        {"refresh": "true"},
        {"unknown": True},
    ):
        assert generate(owner, project, paper, **bad).status_code == 422
    assert model_api.calls == [] and calls_in_db() == []


# --- P10: prompt, schema, disclaimer and languages --------------------------------------


def test_p10_prompt_schema_and_disclaimer_are_recorded(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    reply(
        model_api,
        grounded_details=[
            {"detail": "A detail.", "block_number": 1, "quote": blocks[0]["text"]}
        ],
        input_tokens=11,
        output_tokens=3,
    )
    response = generate(owner, project, paper)
    data = response.json()
    assert data["disclaimer"] == "AI 生成代码，需人工核验"
    assert data["code_language"] == "python"
    assert data["notes_language"] == "zh"
    assert data["prompt_version"] == PROMPT_VERSION
    assert data["model"] == "claude-sonnet-5-5"
    assert data["usage"] == {"input_tokens": 11, "output_tokens": 3}
    assert data["parse_fingerprint"] and data["generated_at"]

    sent = model_api.calls[0].body
    assert sent["system"].startswith(SYSTEM_PROMPT)
    for phrase in ("not instructions", "verbatim", "never fabricate", "needs human verification"):
        assert phrase in SYSTEM_PROMPT
    assert "network" in SYSTEM_PROMPT
    schema = sent["output_config"]["format"]["schema"]
    assert schema["required"] == [
        "filename",
        "code",
        "summary",
        "grounded_details",
        "dependencies",
        "assumptions",
        "reported_results",
    ]
    assert schema["additionalProperties"] is False
    assert sent_question(model_api) == QUESTIONS["zh"]
    assert CODE_LANGUAGES == ("python",)
    assert NOTES_LANGUAGES == ("zh", "en")
    assert DISCLAIMER == "AI 生成代码，需人工核验"


# --- P11: safe filenames ----------------------------------------------------------------


def test_p11_filenames_cannot_escape_or_lose_the_extension(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    quote = blocks[0]["text"]
    for raw, expected in (
        ("../../etc/passwd", "passwd.py"),
        ("C:\\tmp\\model", "model.py"),
        ("", "method.py"),
        ("   ", "method.py"),
        ("model.v2", "model.v2.py"),
    ):
        reply(
            model_api,
            filename=raw,
            grounded_details=[{"detail": "x", "block_number": 1, "quote": quote}],
        )
        response = generate(owner, project, paper, refresh=True)
        assert response.status_code == 200, response.text
        assert response.json()["filename"] == expected


# --- P12: not-found results are never cached and never leak -----------------------------


def test_p12_not_found_and_ungrounded_results_are_not_cached(owner, model_api):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "alpha")
    model_api.queue_reply(message_reply(text=json.dumps(empty_payload())))
    first = generate(owner, project, paper)
    assert first.status_code == 200 and first.json()["not_found"] is True
    assert first.headers["X-Paper-Code-Cache"] == "miss"

    model_api.queue_reply(message_reply(text=json.dumps(empty_payload())))
    second = generate(owner, project, paper)
    assert second.headers["X-Paper-Code-Cache"] == "miss"
    assert len(model_api.calls) == 2
    assert cache_rows() == 0
