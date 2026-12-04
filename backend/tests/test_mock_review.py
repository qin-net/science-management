"""Simulated review committee (specs/047, WRITE-12). Real PostgreSQL and the local fake model.

These check the exact prompt and the server-side grounding, aggregation and error handling;
they do not claim anything about what a real reviewer model would write.
"""

import json

from sqlalchemy import text

from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.test_ask import calls_in_db

PERSONAS = ["innovation", "method", "experiment", "writing", "ethics"]


def setup(owner: Account) -> tuple[dict, str]:
    project = owner.new_project()
    qbase = f"/api/v1/projects/{project['id']}/research-questions"
    response = owner.client.post(qbase, json={"question": "Is this manuscript ready?"})
    assert response.status_code == 201, response.text
    return project, f"{qbase}/{response.json()['id']}"


def save(
    account: Account,
    question: str,
    *,
    title: str = "Seed paper",
    outline: str = "Outline seed",
    draft: str = "Seed claim with details.",
    expected: int = 0,
) -> dict:
    response = account.client.put(
        f"{question}/manuscript",
        json={
            "title": title,
            "outline": outline,
            "draft": draft,
            "expected_version": expected,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def review(account: Account, question: str, **body):
    return account.client.post(f"{question}/manuscript/mock-review", json=body)


def raw_reviewer(
    persona: str,
    severity: str = "minor",
    anchors: list[dict] | None = None,
    summary: str | None = None,
) -> dict:
    return {
        "persona": persona,
        "summary": summary if summary is not None else f"{persona} summary",
        "strengths": [f"{persona} strength"],
        "weaknesses": [f"{persona} weakness"],
        "questions": [f"{persona} question"],
        "severity": severity,
        "anchors": anchors
        if anchors is not None
        else [
            {"section_id": "draft", "section_title": "草稿", "quote": "Seed claim"},
        ],
    }


def committee(
    severities: list[str] | None = None,
    personas: list[str] | None = None,
    anchors: list[dict] | None = None,
) -> dict:
    ids = personas if personas is not None else PERSONAS
    levels = severities if severities is not None else ["minor"] * len(ids)
    return {
        "reviewers": [
            raw_reviewer(persona, levels[index], anchors)
            for index, persona in enumerate(ids)
        ]
    }


def reply(model_api, body: dict | None = None, **kw) -> None:
    model_api.queue_reply(message_reply(text=json.dumps(body or committee()), **kw))


def sent_prompt(model_api, index: int = 0) -> str:
    return model_api.calls[index].body["messages"][0]["content"]


def sent_system(model_api, index: int = 0) -> str:
    return model_api.calls[index].body["system"]


def test_permissions_versions_and_archived_projects(owner: Account, model_api):
    project, question = setup(owner)
    save(owner, question)
    viewer, outsider = add_member(owner, "viewer"), sign_up()

    _, other_question = setup(owner)
    foreign = (
        f"/api/v1/projects/{project['id']}/research-questions/"
        f"{other_question.rsplit('/', 1)[1]}/manuscript/mock-review"
    )
    assert owner.client.post(foreign, json={}).status_code == 404
    assert review(owner, f"{question}-not-a-real-id").status_code == 422

    reply(model_api)
    assert review(viewer, question).status_code == 200
    assert review(outsider, question).status_code == 404

    saved = save(owner, question, draft="Second claim.", expected=1)
    assert saved["version_no"] == 2
    reply(model_api)
    data = review(viewer, question, version=1).json()
    assert data["version_no"] == 1
    assert data["manuscript_id"] == saved["manuscript_id"]
    assert [c["status"] for c in calls_in_db()] == ["succeeded", "succeeded"]
    assert {c["kind"] for c in calls_in_db()} == {"summary"}

    assert review(owner, question, version=99).status_code == 404
    assert review(owner, question, version=0).status_code == 422
    assert calls_in_db()[0]["input_tokens"] == 10

    archived = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    reply(model_api)
    assert review(owner, question).status_code == 200


def test_prompt_is_the_exact_version_and_empty_or_oversized_is_422(
    owner: Account, model_api, settings
):
    _, question = setup(owner)
    save(owner, question)
    save(owner, question, title="Second title", draft="Second claim.", expected=1)

    reply(model_api, committee(personas=["innovation"]))
    data = review(owner, question, version=1, reviewers=["innovation"]).json()
    prompt = sent_prompt(model_api)
    assert "Seed claim with details." in prompt
    assert "Outline seed" in prompt
    assert "Second claim." not in prompt and "Second title" not in prompt
    assert '<section id="draft" title="草稿">' in prompt
    assert f'<manuscript version="1"' in prompt
    assert data["sections"] == [
        {"id": "outline", "title": "大纲", "characters": len("Outline seed")},
        {"id": "draft", "title": "草稿", "characters": len("Seed claim with details.")},
    ]

    settings.set(model_context_chars=5)
    too_big = review(owner, question)
    assert too_big.status_code == 422
    assert too_big.json()["error"]["code"] == "context_too_large"
    assert too_big.json()["error"]["details"]["characters"] > 5
    assert len(model_api.calls) == 1

    settings.set(model_context_chars=120_000)
    shown = owner.client.get(f"{question}/manuscript/versions/1").json()
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE manuscript_versions "
                "SET content = content || '{\"outline\":\"\",\"draft\":\"\"}'::jsonb "
                "WHERE id = :id"
            ),
            {"id": shown["id"]},
        )
    empty = review(owner, question, version=1)
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "empty_manuscript"
    assert len(model_api.calls) == 1

    for bad in (
        {"reviewers": []},
        {"reviewers": ["innovation", "innovation"]},
        {"reviewers": ["unknown"]},
        {"reviewers": ["innovation", "method", "experiment", "writing", "ethics", "innovation"]},
        {"version": 1, "extra": True},
    ):
        assert review(owner, question, **bad).status_code == 422
    assert len(model_api.calls) == 1


def test_no_configured_model_makes_no_call(owner: Account, model_api, settings):
    _, question = setup(owner)
    save(owner, question)
    settings.set(anthropic_api_key="")
    response = review(owner, question)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls_in_db() == []


def test_anchors_are_grounded_and_invalid_ones_are_dropped(owner: Account, model_api):
    _, question = setup(owner)
    save(owner, question)
    anchors = [
        {"section_id": "draft", "section_title": "草稿", "quote": "Seed   claim"},
        {"section_id": "outline", "section_title": "大纲", "quote": "Outline"},
        {"section_id": "draft", "section_title": "摘要", "quote": "Seed claim"},
        {"section_id": "missing", "section_title": "草稿", "quote": "Seed claim"},
        {"section_id": "draft", "section_title": "草稿", "quote": "Not in this version"},
        {"section_id": "draft", "section_title": "草稿", "quote": "   "},
    ]
    reply(model_api, committee(anchors=anchors))
    data = review(owner, question).json()
    reviewer = next(r for r in data["reviewers"] if r["persona"] == "innovation")
    assert reviewer["persona"] == "innovation"
    assert reviewer["persona_label"] == "创新性"
    assert reviewer["severity"] == "minor"
    assert reviewer["anchors"] == [
        {"section_id": "draft", "section_title": "草稿", "quote": "Seed   claim"},
        {"section_id": "outline", "section_title": "大纲", "quote": "Outline"},
    ]
    assert reviewer["dropped_anchors"] == 4
    assert "score" not in reviewer


def test_aggregation_uses_severity_mapping_and_keeps_disagreement(
    owner: Account, model_api
):
    _, question = setup(owner)
    save(owner, question)

    reply(model_api, committee(["blocking", "major", "minor", "minor", "none"]))
    data = review(owner, question).json()
    assert [r["persona"] for r in data["reviewers"]] == PERSONAS
    assert [r["persona_label"] for r in data["reviewers"]] == [
        "创新性",
        "方法严谨性",
        "实验充分性",
        "写作表达",
        "伦理/可复现性",
    ]
    assert data["severity_counts"] == {"blocking": 1, "major": 1, "minor": 2, "none": 1}
    assert data["disagreement"] is True
    assert data["recommendation"] == "reject"

    reply(model_api, committee(["major", "none", "none", "none", "minor"]))
    assert review(owner, question).json()["recommendation"] == "major_revision"

    reply(model_api, committee(["minor", "none", "none", "none", "none"]))
    data = review(owner, question).json()
    assert data["recommendation"] == "minor_revision" and data["disagreement"] is True

    reply(model_api, committee(["none"] * 5))
    data = review(owner, question).json()
    assert data["recommendation"] == "accept" and data["disagreement"] is False


def test_a_requested_subset_is_returned_in_order(owner: Account, model_api):
    _, question = setup(owner)
    save(owner, question)
    reply(model_api, committee(["major", "minor"], personas=["ethics", "writing"]))
    data = review(owner, question, reviewers=["writing", "ethics"]).json()
    assert [r["persona"] for r in data["reviewers"]] == ["writing", "ethics"]
    assert data["recommendation"] == "major_revision" and data["disagreement"] is True
    system = sent_system(model_api, 0)
    assert "writing = 写作表达" in system and "ethics = 伦理/可复现性" in system
    assert "innovation = 创新性" not in system  # only the requested personas are instructed
    assert "Seed claim with details." not in system  # manuscript text stays in the user turn
    assert "Seed claim with details." in sent_prompt(model_api, 0)


def test_upstream_and_output_failures_follow_the_model_contract(owner: Account, model_api):
    _, question = setup(owner)
    save(owner, question)

    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    down = review(owner, question)
    assert down.status_code == 502
    assert down.json()["error"]["code"] == "model_unavailable"

    model_api.queue_reply(message_reply(text="{not json"))
    broken = review(owner, question)
    assert broken.status_code == 502
    assert broken.json()["error"]["code"] == "model_bad_output"

    # A valid JSON object that does not match the requested personas is unusable.
    missing_ethics = committee(personas=PERSONAS[:-1])
    reply(model_api, missing_ethics)
    missing = review(owner, question)
    assert missing.status_code == 502
    assert missing.json()["error"]["code"] == "model_bad_output"

    duplicated = {"reviewers": [raw_reviewer("innovation")] + committee()["reviewers"][1:]}
    duplicated["reviewers"][-1] = raw_reviewer("innovation")
    reply(model_api, duplicated)
    assert review(owner, question).status_code == 502

    reply(model_api, committee(), stop_reason="max_tokens")
    truncated = review(owner, question)
    assert truncated.status_code == 502
    assert truncated.json()["error"]["code"] == "model_bad_output"

    states = [(row["status"], row["error_class"]) for row in calls_in_db()]
    assert states == [
        ("failed", "http_500"),
        ("failed", "bad_output"),
        ("failed", "bad_output"),
        ("failed", "bad_output"),
        ("failed", "bad_output"),
    ]
    assert "test-key-not-a-secret" not in down.text
