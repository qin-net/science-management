"""Research debate (specs/extra-debate.md, EXTRA-07). Real PostgreSQL and the local fake model.

These check the evidence pool we build, the exact prompt contract, server-side quote validation
and every failure path. They do not claim anything about how a real model would argue.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import text_pdf
from tests.test_ask import calls_in_db, parsed_paper

ROLES = ("proposer", "challenger", "synthesizer")
LABELS = ("提议者", "质疑者", "综合者")


def debate(account: Account, project_id: str, **body):
    return account.client.post(f"/api/v1/projects/{project_id}/debate", json=body)


def add_claim(
    account: Account,
    project_id: str,
    *,
    statement: str = "Treatment increases the score",
    falsification: str = "The score does not rise under the same protocol",
) -> dict:
    question = account.client.post(
        f"/api/v1/projects/{project_id}/research-questions",
        json={"question": "Does treatment change the score?"},
    )
    assert question.status_code == 201, question.text
    response = account.client.post(
        f"/api/v1/projects/{project_id}/research-questions/"
        f"{question.json()['id']}/hypotheses",
        json={"statement": statement, "falsification": falsification, "status": "pending"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_note(account: Account, project_id: str, body: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/notes", json={"body": body}
    )
    assert response.status_code == 201, response.text
    return response.json()


def turn(
    role: str,
    evidence: list[dict],
    *,
    uncertainty: str = "medium",
    text: str | None = None,
    open_questions: list[str] | None = None,
) -> dict:
    return {
        "role": role,
        "text": text or f"{role} 的中文发言。",
        "evidence": evidence,
        "uncertainty": uncertainty,
        "open_questions": open_questions or [],
    }


def evidence(source: int = 1, quote: str = "Treatment increases the score") -> dict:
    return {"source": source, "quote": quote}


def three_turns(quote: str = "Treatment increases the score", source: int = 1) -> list[dict]:
    return [turn(role, [evidence(source, quote)]) for role in ROLES]


def reply(model_api, turns: list[dict] | None = None, **kw) -> None:
    model_api.queue_reply(
        message_reply(text=json.dumps({"turns": turns or three_turns()}), **kw)
    )


def sent_content(model_api, index: int = 0) -> str:
    return model_api.calls[index].body["messages"][0]["content"]


def sent_system(model_api, index: int = 0) -> str:
    return model_api.calls[index].body["system"]


# --- D1: permissions and scope ---------------------------------------------------------------


def test_d1_permissions_and_scope(owner: Account, model_api):
    project = owner.new_project()
    project_id = project["id"]
    add_claim(owner, project_id)
    other = owner.new_project("Other")["id"]
    foreign, _ = parsed_paper(owner, other, "foreign")
    viewer, outsider = add_member(owner, "viewer"), sign_up()

    assert debate(outsider, project_id, question="Does it hold?").status_code == 404
    assert debate(owner, str(uuid.uuid4()), question="Does it hold?").status_code == 404
    assert model_api.calls == [] and calls_in_db() == []

    reply(model_api)
    assert debate(viewer, project_id, question="Does it hold?").status_code == 200

    refused = debate(owner, project_id, question="Does it hold?", paper_ids=[foreign])
    assert refused.status_code == 404
    assert len(model_api.calls) == 1

    archived = owner.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    reply(model_api)
    assert debate(owner, project_id, question="Does it hold?").status_code == 200


# --- D2: role structure ----------------------------------------------------------------------


def test_d2_roles_and_order(owner: Account, model_api):
    project_id = owner.new_project()["id"]
    add_claim(owner, project_id)

    reply(model_api)
    data = debate(owner, project_id, question="Does it hold?").json()
    assert [item["role"] for item in data["turns"]] == list(ROLES)
    assert [item["role_label"] for item in data["turns"]] == list(LABELS)
    assert [item["uncertainty"] for item in data["turns"]] == ["medium"] * 3

    for bad in (
        [turn("challenger", [evidence()]), turn("proposer", [evidence()]),
         turn("synthesizer", [evidence()])],
        [turn("proposer", [evidence()]), turn("proposer", [evidence()]),
         turn("synthesizer", [evidence()])],
        [turn("proposer", [evidence()]), turn("challenger", [evidence()])],
        three_turns() + [turn("synthesizer", [evidence()])],
    ):
        reply(model_api, bad)
        response = debate(owner, project_id, question="Does it hold?")
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "model_bad_output"

    reply(model_api, three_turns())
    assert debate(owner, project_id, question="Does it hold?").status_code == 200


# --- D3: evidence enforcement and dropped accounting -----------------------------------------


def test_d3_evidence_validated_and_dropped_counted(owner: Account, model_api):
    project_id = owner.new_project()["id"]
    add_claim(owner, project_id)
    turns = [
        turn(
            "proposer",
            [
                evidence(1, "Treatment increases the score"),
                evidence(99, "Treatment increases the score"),
                evidence(1, "This sentence was never in the claim"),
                evidence(1, "The score does not rise"),
            ],
        ),
        turn("challenger", [evidence(99, "invented source")]),
        turn("synthesizer", [evidence(1, "Treatment increases the score")]),
    ]
    reply(model_api, turns)
    data = debate(owner, project_id, question="Does it hold?").json()

    assert [item["role"] for item in data["turns"]] == ["proposer", "synthesizer"]
    proposer = data["turns"][0]
    assert [item["quote"] for item in proposer["evidence"]] == [
        "Treatment increases the score",
        "The score does not rise",
    ]
    assert proposer["dropped_evidence"] == 2
    assert data["dropped_turns"] == 1
    assert data["dropped_evidence"] == 3
    assert data["warnings"]
    assert all(
        "This sentence was never in the claim" not in item["quote"]
        for item in proposer["evidence"]
    )


# --- D4: no evidence -------------------------------------------------------------------------


def test_d4_empty_context_without_model_call(owner: Account, model_api):
    empty = owner.new_project("Empty")["id"]
    response = debate(owner, empty, question="Does anything hold?")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "no_debate_evidence"
    assert model_api.calls == [] and calls_in_db() == []

    project = owner.new_project("Unparsed")["id"]
    owner.upload(project, text_pdf("x"))
    response = debate(owner, project, question="Does anything hold?")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "no_debate_evidence"
    assert model_api.calls == [] and calls_in_db() == []


# --- D5: model failures ----------------------------------------------------------------------


def test_d5_model_failures_and_bad_output(owner: Account, model_api, settings):
    project_id = owner.new_project()["id"]
    add_claim(owner, project_id)

    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    down = debate(owner, project_id, question="Does it hold?")
    assert down.status_code == 502
    assert down.json()["error"]["code"] == "model_unavailable"

    model_api.queue_reply(message_reply(text="{not json"))
    broken = debate(owner, project_id, question="Does it hold?")
    assert broken.status_code == 502
    assert broken.json()["error"]["code"] == "model_bad_output"

    reply(model_api, stop_reason="max_tokens")
    truncated = debate(owner, project_id, question="Does it hold?")
    assert truncated.status_code == 502
    assert truncated.json()["error"]["code"] == "model_bad_output"

    settings.set(anthropic_api_key="")
    off = debate(owner, project_id, question="Does it hold?")
    assert off.status_code == 503
    assert off.json()["error"]["code"] == "model_not_configured"
    assert "test-key-not-a-secret" not in down.text

    states = [(row["status"], row["error_class"]) for row in calls_in_db()]
    assert states == [
        ("failed", "http_500"),
        ("failed", "bad_output"),
        ("failed", "bad_output"),
    ]


# --- D6: UTC and cache headers ---------------------------------------------------------------


def test_d6_utc_and_cache_headers(owner: Account, model_api):
    project_id = owner.new_project()["id"]
    add_claim(owner, project_id)
    reply(model_api)
    response = debate(owner, project_id, question="Does it hold?")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()
    header = response.headers["x-debate-generated-at"]
    assert header.endswith("+00:00")
    assert response.headers["x-debate-sources"] == str(len(data["sources"]))
    parsed = datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00"))
    assert parsed.utcoffset() == timedelta(0) == UTC.utcoffset(None)
    assert parsed == datetime.fromisoformat(header)


# --- D7: bounded input and context -----------------------------------------------------------


def test_d7_bounded_input_and_context(owner: Account, model_api, settings):
    project_id = owner.new_project()["id"]
    add_claim(owner, project_id, statement="Marker claim", falsification="Marker failure")

    for bad in (
        {"question": ""},
        {"question": "x" * 501},
        {"question": "Does it hold?", "paper_ids": [str(uuid.uuid4())] * 2},
        {"question": "Does it hold?", "paper_ids": [str(uuid.uuid4()) for _ in range(51)]},
        {"question": "Does it hold?", "extra": True},
    ):
        assert debate(owner, project_id, **bad).status_code == 422
    assert model_api.calls == [] and calls_in_db() == []

    settings.set(model_context_chars=5)
    too_big = debate(owner, project_id, question="Does it hold?")
    assert too_big.status_code == 422
    error = too_big.json()["error"]
    assert error["code"] == "context_too_large"
    assert error["details"]["limit"] == 5
    assert error["details"]["characters"] > 5
    assert model_api.calls == []

    settings.set(model_context_chars=120_000)
    reply(model_api, three_turns() + [turn("synthesizer", [evidence(1, "Marker claim")])])
    assert debate(owner, project_id, question="Does it hold?").status_code == 502


# --- D8: papers, notes and claims in the pool -------------------------------------------------


def test_d8_evidence_pool_includes_papers_notes_claims(owner: Account, model_api):
    project_id = owner.new_project()["id"]
    add_claim(owner, project_id, statement="Claim marker", falsification="Claim failure")
    add_note(owner, project_id, "Note marker about the experiment")
    parsed_paper(owner, project_id, "Paper marker")

    turns = [
        turn("proposer", [evidence(1, "Claim marker")]),
        turn("challenger", [evidence(2, "Note marker about the experiment")]),
        turn("synthesizer", [evidence(3, "Paper marker")]),
    ]
    reply(model_api, turns)
    data = debate(owner, project_id, question="Does the paper marker hold?").json()
    assert [source["kind"] for source in data["sources"]][:3] == ["claim", "note", "paper"]
    assert {source["kind"] for source in data["sources"]} == {"claim", "note", "paper"}
    assert [item["kind"] for item in data["turns"][0]["evidence"]] == ["claim"]
    assert [item["kind"] for item in data["turns"][1]["evidence"]] == ["note"]
    assert [item["kind"] for item in data["turns"][2]["evidence"]] == ["paper"]

    content = sent_content(model_api)
    assert 'kind="claim"' in content and 'kind="note"' in content and 'kind="paper"' in content
    assert "Claim marker" in content and "Note marker about the experiment" in content
    system = sent_system(model_api)
    assert "proposer" in system and "challenger" in system and "synthesizer" in system
    assert "Chinese" in system and "numeric score" in system


# --- D9: notes and claims without papers ------------------------------------------------------


def test_d9_notes_and_claims_without_papers(owner: Account, model_api):
    project_id = owner.new_project()["id"]
    add_claim(owner, project_id, statement="Claim marker", falsification="Claim failure")
    add_note(owner, project_id, "Note marker")
    reply(
        model_api,
        [
            turn("proposer", [evidence(1, "Claim marker")]),
            turn("challenger", [evidence(2, "Note marker")]),
            turn("synthesizer", [evidence(1, "Claim failure")]),
        ],
    )
    data = debate(owner, project_id, question="Does it hold?").json()
    assert [source["kind"] for source in data["sources"]] == ["claim", "note"]
    assert any("仅来自笔记与研究假设" in warning for warning in data["warnings"])


# --- D10: ledger and read-only ---------------------------------------------------------------


def test_d10_ledger_and_read_only(owner: Account, model_api):
    project = owner.new_project()
    project_id = project["id"]
    claim = add_claim(owner, project_id)
    note = add_note(owner, project_id, "Note marker")
    reply(model_api, three_turns("Treatment increases the score"))
    data = debate(owner, project_id, question="Does it hold?").json()

    assert "score" not in data and "probability" not in data
    assert {item["uncertainty"] for item in data["turns"]} <= {"low", "medium", "high"}
    rows = calls_in_db()
    assert len(rows) == 1
    assert rows[0]["kind"] == "summary"
    assert rows[0]["status"] == "succeeded"
    assert rows[0]["input_tokens"] == 10 and rows[0]["output_tokens"] == 5

    with get_engine().begin() as conn:
        assert conn.scalar(
            text("SELECT statement FROM research_hypotheses WHERE id = :id"),
            {"id": claim["id"]},
        ) == "Treatment increases the score"
        assert conn.scalar(
            text("SELECT body FROM notes WHERE id = :id"), {"id": note["id"]}
        ) == "Note marker"
        assert conn.scalar(
            text("SELECT version FROM projects WHERE id = :id"), {"id": project_id}
        ) == project["version"]
