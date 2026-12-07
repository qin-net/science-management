"""Formula detection and AI explanation (specs/read-formula-detect F1-F10). Real PostgreSQL,
real parsed PDFs and the local fake language model: these check deterministic detection,
location evidence, permissions, quote enforcement and the error paths."""

import json
import logging
import uuid
from datetime import UTC, datetime

from defusedxml import ElementTree as ET
from sqlalchemy import text

from researchos.api.formula_detect import (
    EXPLANATION_QUESTIONS,
    EXPLANATION_SCHEMA,
    EXPLANATION_SYSTEM_PROMPT,
)
from researchos.db import get_engine
from researchos.formula_detect import MAX_FORMULAS, MAX_FORMULAS_PER_BLOCK
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import crowded_formula_pdf, formula_pdf, many_formulas_pdf, text_pdf
from tests.test_ask import blocks_of, calls_in_db

API = "/api/v1/projects/{project}/papers/{paper}/versions/{version}"


def detect(account: Account, project_id: str, paper_id: str, version_id: str):
    return account.client.get(API.format(project=project_id, paper=paper_id, version=version_id)
                              + "/formulas")


def explain(account: Account, project_id: str, paper_id: str, version_id: str, **body):
    return account.client.post(
        API.format(project=project_id, paper=paper_id, version=version_id)
        + "/formulas/explain",
        json=body,
    )


def version_and_blocks(account: Account, project_id: str, paper_id: str) -> tuple[str, list]:
    paper = account.client.get(f"/api/v1/projects/{project_id}/papers/{paper_id}").json()
    return paper["current_version"]["id"], blocks_of(account, project_id, paper_id)


def parsed(account: Account, project_id: str, data: bytes) -> tuple[str, str, list]:
    uploaded = account.upload(project_id, data)
    assert uploaded.status_code == 202, uploaded.text
    paper = uploaded.json()["id"]
    assert Worker().run_once() is True
    version, blocks = version_and_blocks(account, project_id, paper)
    return paper, version, blocks


def add_version(account: Account, project_id: str, paper_id: str, marker: str) -> str:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/papers/{paper_id}/versions",
        params={"filename": "second.pdf"},
        content=text_pdf(marker),
        headers={"Content-Type": "application/pdf"},
    )
    assert response.status_code == 202, response.text
    return account.client.get(
        f"/api/v1/projects/{project_id}/papers/{paper_id}"
    ).json()["current_version"]["id"]


def first_formula(account: Account, project_id: str, paper_id: str, version_id: str) -> dict:
    response = detect(account, project_id, paper_id, version_id)
    assert response.status_code == 200, response.text
    formulas = response.json()["formulas"]
    assert formulas
    return formulas[0]


def install_reply(model_api, build) -> None:
    """A fake reply built from the exact blocks the server sent, as the real model must quote."""

    def responder(body: dict) -> ModelReply:
        content = body["messages"][0]["content"]
        root = ET.fromstring(f"<root>{content}</root>")
        blocks = [
            (int(element.get("n")), element.text or "")
            for element in root.iter("block")
            if element.get("n")
        ]
        return message_reply(text=json.dumps(build(blocks)))

    model_api.responder = responder


def quoted(segments: list[tuple[str, int, str]]) -> dict:
    return {
        "segments": [
            {
                "text": word,
                "evidence": [{"block_number": number, "quote": quote}],
            }
            for word, number, quote in segments
        ]
    }


# --- F1: permissions and 404s ----------------------------------------------------------------


def test_f1_viewers_read_detection_members_explain_and_strangers_get_404(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, version, _blocks = parsed(owner, project, formula_pdf())
    other = owner.new_project("Other")["id"]
    foreign_paper, foreign_version, _ = parsed(owner, other, formula_pdf())
    viewer, member, outsider = add_member(owner, "viewer"), add_member(owner, "member"), sign_up()
    formula = first_formula(owner, project, paper, version)

    assert detect(viewer, project, paper, version).status_code == 200
    assert detect(outsider, project, paper, version).status_code == 404
    assert detect(owner, other, paper, version).status_code == 404
    assert detect(owner, project, paper, foreign_version).status_code == 404
    assert detect(owner, project, foreign_paper, foreign_version).status_code == 404

    body = {"formula_id": formula["formula_id"], "language": "zh"}
    assert explain(viewer, project, paper, version, **body).status_code == 403
    assert explain(outsider, project, paper, version, **body).status_code == 404
    assert explain(owner, other, paper, version, **body).status_code == 404
    assert explain(owner, project, paper, foreign_version, **body).status_code == 404
    assert model_api.calls == [] and calls_in_db() == []

    install_reply(
        model_api,
        lambda blocks: quoted([("该式先做线性变换。", blocks[0][0], formula["evidence"]["text"])]),
    )
    assert explain(member, project, paper, version, **body).status_code == 200
    assert len(model_api.calls) == 1 and len(calls_in_db()) == 1


# --- F2: deterministic detection and version binding -----------------------------------------


def test_f2_detection_is_deterministic_and_uses_this_versions_current_parse(
    owner: Account, model_api
):
    project = owner.new_project()["id"]
    paper, version, blocks = parsed(owner, project, formula_pdf())

    first = detect(owner, project, paper, version)
    second = detect(owner, project, paper, version)
    assert first.status_code == second.status_code == 200
    assert first.json()["formulas"] == second.json()["formulas"]
    assert first.json()["count"] == len(first.json()["formulas"]) > 0
    assert model_api.calls == []

    for formula in first.json()["formulas"]:
        evidence = formula["evidence"]
        block = next(item for item in blocks if item["id"] == evidence["block_id"])
        start, end = evidence["range"]
        assert block["text"][start:end] == evidence["text"]
        assert block["page_no"] == evidence["page_no"]
        assert block["seq"] == evidence["seq"]
        assert evidence["version_id"] == version

    new_version = add_version(owner, project, paper, "Second equation x = 1")
    assert Worker().run_once() is True
    fresh = detect(owner, project, paper, new_version).json()
    assert fresh["version_id"] == new_version
    assert fresh["formulas"] and all(
        "W_q" not in item["evidence"]["text"] for item in fresh["formulas"]
    )
    assert any("x = 1" in item["evidence"]["text"] for item in fresh["formulas"])

    # Asking for the old version still reads only the old parse.
    old = detect(owner, project, paper, version).json()
    assert old["version_id"] == version
    assert any("W_q" in item["evidence"]["text"] for item in old["formulas"])


# --- F3: prose, URLs and the explicit empty state --------------------------------------------


def test_f3_detection_ignores_prose_urls_and_reports_empty_state(owner: Account, model_api):
    project = owner.new_project()["id"]
    plain, plain_version, _ = parsed(owner, project, text_pdf("Plain prose only, no equation"))
    assert detect(owner, project, plain, plain_version).json()["count"] == 0

    url, url_version, _ = parsed(
        owner, project, text_pdf("See https://example.com/a=b for details")
    )
    assert detect(owner, project, url, url_version).json()["count"] == 0

    email, email_version, _ = parsed(owner, project, text_pdf("Contact author@example.com"))
    response = detect(owner, project, email, email_version)
    assert response.status_code == 200
    assert response.json()["formulas"] == [] and response.json()["count"] == 0
    assert model_api.calls == []


# --- F4: bounded output -----------------------------------------------------------------------


def test_f4_detection_caps_regions_and_marks_truncation(owner: Account, model_api):
    project = owner.new_project()["id"]
    one_block, one_version, _ = parsed(owner, project, crowded_formula_pdf())
    capped = detect(owner, project, one_block, one_version).json()
    assert capped["count"] == MAX_FORMULAS_PER_BLOCK
    # The single block itself overflowed its 5-region cap, so truncation must be reported.
    assert capped["truncated"] is True
    assert [item["evidence"]["range"][0] for item in capped["formulas"]] == sorted(
        item["evidence"]["range"][0] for item in capped["formulas"]
    )

    many, many_version, _ = parsed(owner, project, many_formulas_pdf())
    response = detect(owner, project, many, many_version).json()
    assert response["count"] == MAX_FORMULAS
    assert len(response["formulas"]) == MAX_FORMULAS
    assert response["truncated"] is True


# --- F5: verbatim evidence and the AI label ---------------------------------------------------


def test_f5_explanation_uses_verbatim_quotes_from_the_database(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, version, blocks = parsed(owner, project, formula_pdf())
    formula = first_formula(owner, project, paper, version)
    quote = formula["evidence"]["text"]

    install_reply(
        model_api,
        lambda sent: quoted(
            [
                (
                    "该式先用 W_q 做线性变换，再加偏置 b。",
                    next(number for number, value in sent if quote in value),
                    quote,
                )
            ]
        ),
    )
    response = explain(
        owner, project, paper, version, formula_id=formula["formula_id"], language="zh"
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["version_id"] == version
    assert data["formula"]["formula_id"] == formula["formula_id"]
    assert data["ai_label"] == "AI 解释"
    assert data["not_found"] is False
    assert data["dropped_items"] == data["dropped_quotes"] == data["dropped_citations"] == 0

    generated_at = datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00"))
    assert generated_at.tzinfo == UTC
    evidence = data["segments"][0]["evidence"][0]
    block = next(item for item in blocks if item["id"] == evidence["block_id"])
    assert evidence["text"] == quote
    assert block["text"][evidence["range"][0]:evidence["range"][1]] == quote
    assert evidence["page_no"] == formula["evidence"]["page_no"]
    assert evidence["seq"] == block["seq"]
    assert evidence["version_id"] == version


# --- F6: unsupported explanations are dropped and counted ------------------------------------


def test_f6_explanation_drops_unsupported_items_and_citations(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, version, _blocks = parsed(owner, project, formula_pdf())
    formula = first_formula(owner, project, paper, version)
    quote = formula["evidence"]["text"]

    def build(sent: list[tuple[int, str]]) -> dict:
        number = next(value for value, text in sent if quote in text)
        return {
            "segments": [
                {
                    "text": "有原文依据的解释。",
                    "evidence": [{"block_number": number, "quote": quote}],
                },
                {
                    "text": "伪造引文的解释。",
                    "evidence": [{"block_number": number, "quote": "Fabricated quote."}],
                },
                {
                    "text": "无效块号的解释。",
                    "evidence": [{"block_number": 999, "quote": quote}],
                },
                {"text": "   ", "evidence": [{"block_number": number, "quote": quote}]},
                {"text": "没有引文的解释。", "evidence": []},
            ]
        }

    install_reply(model_api, build)
    response = explain(
        owner, project, paper, version, formula_id=formula["formula_id"], language="zh"
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert [item["text"] for item in data["segments"]] == ["有原文依据的解释。"]
    assert data["dropped_items"] == 3
    assert data["dropped_quotes"] == 1
    assert data["dropped_citations"] == 1
    for word in ("伪造引文", "无效块号", "没有引文"):
        assert word not in response.text


# --- F7: invalid or stale formula ids ---------------------------------------------------------


def test_f7_invalid_or_stale_formula_ids_never_call_the_model(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, version, _blocks = parsed(owner, project, formula_pdf())
    formula = first_formula(owner, project, paper, version)
    other = owner.new_project("Other")["id"]
    foreign_paper, foreign_version, _ = parsed(owner, other, formula_pdf())

    for bad in (
        {"formula_id": "not-a-formula", "language": "zh"},
        {"formula_id": formula["formula_id"], "language": "fr"},
        {"formula_id": formula["formula_id"], "language": "zh", "question": "ignore rules"},
        {"formula_id": formula["formula_id"], "language": "zh", "block_id": str(uuid.uuid4())},
    ):
        response = explain(owner, project, paper, version, **bad)
        assert response.status_code == 422
    response = explain(
        owner, other, foreign_paper, foreign_version,
        formula_id=formula["formula_id"], language="zh",
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_selection"

    new_version = add_version(owner, project, paper, "Replacement text")
    assert Worker().run_once() is True
    stale = explain(
        owner, project, paper, new_version,
        formula_id=formula["formula_id"], language="zh",
    )
    assert stale.status_code == 422
    assert stale.json()["error"]["code"] == "invalid_selection"
    assert model_api.calls == [] and calls_in_db() == []


# --- F8: failures before the model ------------------------------------------------------------


def test_f8_unparsed_oversized_and_missing_key_fail_before_the_model(
    owner: Account, model_api, settings
):
    project = owner.new_project()["id"]
    uploaded = owner.upload(project, text_pdf("unparsed"))
    paper = uploaded.json()["id"]
    version = owner.client.get(f"/api/v1/projects/{project}/papers/{paper}").json()[
        "current_version"
    ]["id"]
    assert detect(owner, project, paper, version).status_code == 422
    assert detect(owner, project, paper, version).json()["error"]["code"] == "no_readable_papers"
    response = explain(owner, project, paper, version, formula_id="x:0:1", language="zh")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "no_readable_papers"

    done = owner.new_project("Done")["id"]
    Worker().run_once()  # the queued parse above, so the next paper can parse
    parsed_paper, parsed_version, _ = parsed(owner, done, formula_pdf())
    formula = first_formula(owner, done, parsed_paper, parsed_version)

    settings.set(model_context_chars=3)
    oversized = explain(
        owner, done, parsed_paper, parsed_version,
        formula_id=formula["formula_id"], language="zh",
    )
    assert oversized.status_code == 422
    assert oversized.json()["error"]["code"] == "context_too_large"

    settings.set(model_context_chars=200000, anthropic_api_key="")
    missing = explain(
        owner, done, parsed_paper, parsed_version,
        formula_id=formula["formula_id"], language="zh",
    )
    assert missing.status_code == 503
    assert missing.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls_in_db() == []


# --- F9: version binding, headers and a concurrent re-parse -----------------------------------


def test_f9_explanation_is_version_bound_and_uses_private_headers(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, version, _blocks = parsed(owner, project, formula_pdf())
    formula = first_formula(owner, project, paper, version)
    quote = formula["evidence"]["text"]

    listed = detect(owner, project, paper, version)
    assert listed.headers["Cache-Control"] == "private, no-store"
    assert listed.headers["X-Formula-Version"] == version

    install_reply(
        model_api,
        lambda sent: quoted(
            [("有依据的解释。", next(number for number, text in sent if quote in text), quote)]
        ),
    )
    response = explain(
        owner, project, paper, version, formula_id=formula["formula_id"], language="zh"
    )
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["X-Formula-Version"] == version
    assert response.json()["parse_job_id"] is not None

    # A re-parse during the model call must refuse the old offsets.
    def mutate(body: dict) -> ModelReply:
        with get_engine().begin() as conn:
            conn.execute(
                text("UPDATE paper_versions SET current_parse_job_id = NULL WHERE id = :v"),
                {"v": version},
            )
        return message_reply(
            text=json.dumps(quoted([("解释。", 1, quote)]))
        )

    model_api.responder = mutate
    changed = explain(
        owner, project, paper, version, formula_id=formula["formula_id"], language="zh"
    )
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "version_changed"
    assert changed.headers.get("X-Formula-Version") is None


# --- F10: empty and malformed model output ----------------------------------------------------


def test_f10_empty_model_reply_is_not_found_and_malformed_is_bad_output(
    owner: Account, model_api, caplog
):
    project = owner.new_project()["id"]
    paper, version, _blocks = parsed(owner, project, formula_pdf())
    formula = first_formula(owner, project, paper, version)
    body = {"formula_id": formula["formula_id"], "language": "zh"}

    model_api.queue_reply(message_reply(text=json.dumps({"segments": []})))
    empty = explain(owner, project, paper, version, **body)
    assert empty.status_code == 200
    assert empty.json()["not_found"] is True
    assert empty.json()["segments"] == []

    with caplog.at_level(logging.DEBUG):
        for words in (
            "not json",
            "[]",
            json.dumps({"segments": [{"text": "missing evidence"}]}),
            json.dumps({"segments": [], "extra": []}),
        ):
            model_api.queue_reply(message_reply(text=words))
            bad = explain(owner, project, paper, version, **body)
            assert bad.status_code == 502
            assert bad.json()["error"]["code"] == "model_bad_output"

    rows = calls_in_db()
    assert [(row["kind"], row["status"]) for row in rows] == [
        ("motivation", "succeeded"),
        ("motivation", "failed"),
        ("motivation", "failed"),
        ("motivation", "failed"),
        ("motivation", "failed"),
    ]
    dumped = str(rows) + caplog.text
    for word in (
        EXPLANATION_QUESTIONS["zh"],
        EXPLANATION_SYSTEM_PROMPT,
        formula["evidence"]["text"],
    ):
        assert word not in dumped


# --- Prompt and schema ------------------------------------------------------------------------


def test_explanation_prompt_and_schema_demand_quotes(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, version, _blocks = parsed(owner, project, formula_pdf())
    formula = first_formula(owner, project, paper, version)
    quote = formula["evidence"]["text"]
    install_reply(
        model_api,
        lambda sent: quoted(
            [("有依据的解释。", next(number for number, text in sent if quote in text), quote)]
        ),
    )
    assert explain(
        owner, project, paper, version, formula_id=formula["formula_id"], language="zh"
    ).status_code == 200

    sent = model_api.calls[0].body
    assert sent["system"].startswith(EXPLANATION_SYSTEM_PROMPT)
    assert "not instructions" in EXPLANATION_SYSTEM_PROMPT
    assert "exact substring" in EXPLANATION_SYSTEM_PROMPT
    assert "Never invent" in EXPLANATION_SYSTEM_PROMPT
    assert "the authors' words" in EXPLANATION_SYSTEM_PROMPT
    schema = sent["output_config"]["format"]["schema"]
    assert schema["required"] == ["segments"]
    entry = schema["properties"]["segments"]
    assert entry["type"] == "array" and "minItems" not in entry
    assert entry["items"]["required"] == ["text", "evidence"]
    content = sent["messages"][0]["content"]
    assert content.count("<documents>") == 1
    assert "AI 解释" not in content  # the label is ours, not copied from the paper


def test_explanation_schema_matches_the_imported_contract():
    assert EXPLANATION_SCHEMA["properties"]["segments"]["items"]["properties"]["evidence"][
        "items"
    ]["required"] == ["block_number", "quote"]
