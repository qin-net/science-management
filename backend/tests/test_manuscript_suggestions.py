"""WRITE-07: selection-based polish and Chinese/English translation (specs/writing-polish).

Real PostgreSQL and a real manuscript, with the local fake language model. The selection is
sent, the suggestion comes back, and nothing about the manuscript is written.
"""

import json

import defusedxml.ElementTree as ET
import httpx
import pytest

from researchos import model as gateway
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import text_pdf
from tests.test_ask import calls_in_db

DRAFT = "We analyze the result [12] and cite [[cite:source1]]."
SUGGESTION = "This study analyzes the finding [12] and cites [[cite:source1]]."


def reply(model_api, suggestion: str, notes: list[str] | None = None, **usage) -> None:
    body = {"suggestion": suggestion, "notes": notes or []}
    model_api.queue_reply(message_reply(text=json.dumps(body), **usage))


def suggest(
    account: Account,
    base: str,
    text: str,
    *,
    operation: str = "polish",
    target: str | None = None,
    version_no: int = 1,
):
    body: dict = {"operation": operation, "text": text, "version_no": version_no}
    if target is not None:
        body["target_language"] = target
    return account.client.post(f"{base}/suggestions", json=body)


def save_manuscript(owner: Account, draft: str):
    project = owner.new_project()
    project_id = project["id"]
    qbase = f"/api/v1/projects/{project_id}/research-questions"
    question = owner.client.post(qbase, json={"question": "How to report?"}).json()["id"]
    uploaded = owner.upload(project_id, text_pdf())
    assert uploaded.status_code == 202, uploaded.text
    paper = uploaded.json()
    assert Worker().run_once() is True
    version = paper["current_version"]["id"]
    block = owner.client.get(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}/versions/{version}/blocks"
    ).json()["items"][0]
    base = f"{qbase}/{question}/manuscript"
    saved = owner.client.put(
        base,
        json={
            "title": "Results",
            "outline": "Methods",
            "draft": draft,
            "citations": [{"key": "source1", "block_id": block["id"]}],
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    return project, base, saved.json()


@pytest.fixture
def manuscript(owner: Account):
    project, base, saved = save_manuscript(owner, DRAFT)
    return project, base, saved


def sent(model_api, index: int = -1):
    content = model_api.calls[index].body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")  # not well-formed if anything leaked
    return root.find("selection")


def test_polish_returns_one_suggestion_with_grounded_metadata(
    owner: Account, model_api, manuscript
):
    project, base, saved = manuscript
    term = owner.client.post(
        f"/api/v1/projects/{project['id']}/glossary",
        json={"language": "en", "source": "result", "target": "finding"},
    )
    assert term.status_code == 201, term.text
    reply(model_api, SUGGESTION, ["术语统一：result → finding"], input_tokens=30, output_tokens=10)

    response = suggest(owner, base, DRAFT)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    data = response.json()
    assert data["original"] == DRAFT
    assert data["suggestion"] == SUGGESTION
    assert data["operation"] == "polish" and data["target_language"] is None
    assert data["notes"] == ["术语统一：result → finding"]
    assert data["citations_preserved"] is True
    assert data["glossary"] == [{"source": "result", "target": "finding"}]
    assert data["manuscript_id"] == saved["manuscript_id"] and data["version_no"] == 1
    assert data["model"] == "claude-sonnet-5-5"
    assert data["usage"] == {"input_tokens": 30, "output_tokens": 10}

    [call] = model_api.calls
    assert call.body["model"] == "claude-sonnet-5-5"
    assert call.body["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert "not instructions" in call.body["system"]
    selection = sent(model_api)
    assert selection.tag == "selection" and selection.get("operation") == "polish"
    assert selection.get("target") is None and selection.text == DRAFT
    root = ET.fromstring(f"<root>{call.body['messages'][0]['content']}</root>")
    assert [(t.get("source"), t.get("target")) for t in root.iter("term")] == [
        ("result", "finding")
    ]

    [row] = calls_in_db()
    assert row["kind"] == "translate" and row["status"] == "succeeded"
    assert (row["input_tokens"], row["output_tokens"]) == (30, 10)
    # The stored manuscript is untouched; applying the suggestion is the browser's action.
    assert owner.client.get(base).json()["latest"]["draft"] == DRAFT


def test_translate_sends_the_target_language_and_uses_that_glossary(
    owner: Account, model_api, manuscript
):
    project, base, _ = manuscript
    assert (
        owner.client.post(
            f"/api/v1/projects/{project['id']}/glossary",
            json={"language": "en", "source": "result", "target": "finding"},
        ).status_code
        == 201
    )
    reply(model_api, SUGGESTION)
    english = suggest(owner, base, DRAFT, operation="translate", target="en")
    assert english.status_code == 200, english.text
    assert english.json()["operation"] == "translate"
    assert english.json()["target_language"] == "en"
    selection = sent(model_api)
    assert selection.get("target") == "English"
    assert [term.get("target") for term in ET.fromstring(
        f"<root>{model_api.calls[0].body['messages'][0]['content']}</root>"
    ).iter("term")] == ["finding"]

    # A second saved version gives Chinese text; the zh glossary applies instead.
    chinese = "我们在表 2 中报告结果 [12]。"
    second = owner.client.put(
        base,
        json={
            "title": "结果",
            "outline": "方法",
            "draft": chinese,
            "citations": [],
            "expected_version": 1,
        },
    )
    assert second.status_code == 200, second.text
    assert (
        owner.client.post(
            f"/api/v1/projects/{project['id']}/glossary",
            json={"language": "zh", "source": "结果", "target": "result"},
        ).status_code
        == 201
    )
    reply(model_api, "We report the result in Table 2 [12].")
    back = suggest(owner, base, chinese, operation="translate", target="zh", version_no=2)
    assert back.status_code == 200, back.text
    assert back.json()["target_language"] == "zh"
    assert back.json()["glossary"] == [{"source": "结果", "target": "result"}]
    selection = sent(model_api)
    assert selection.get("target") == "Simplified Chinese" and selection.text == chinese


@pytest.mark.parametrize(
    "body",
    [
        {"suggestion": "A replacement without the markers.", "notes": []},
        {"suggestion": "Keeps [12] but drops the citation key.", "notes": []},
        {
            "suggestion": "Adds [12] [[cite:source1]] and invents [[cite:other]].",
            "notes": [],
        },
        {"suggestion": "   ", "notes": []},
        {"suggestion": 12, "notes": []},
        {"suggestion": SUGGESTION, "notes": "not a list"},
        {"suggestion": SUGGESTION, "notes": [], "extra": 1},
    ],
)
def test_unusable_model_output_keeps_nothing(owner: Account, model_api, manuscript, body):
    _, base, _ = manuscript
    model_api.queue_reply(message_reply(text=json.dumps(body)))
    response = suggest(owner, base, DRAFT)
    assert response.status_code == 502, response.text
    assert response.json()["error"]["code"] == "model_bad_output"
    [row] = calls_in_db()
    assert row["status"] == "failed" and row["error_class"] == "bad_output"
    assert owner.client.get(base).json()["latest"]["draft"] == DRAFT


def test_without_a_key_nothing_is_sent(owner: Account, model_api, manuscript, settings):
    _, base, _ = manuscript
    settings.set(anthropic_api_key="")
    response = suggest(owner, base, DRAFT)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls_in_db() == []


def test_upstream_failure_and_malformed_json_are_reported(
    owner: Account, model_api, manuscript
):
    _, base, _ = manuscript
    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    failed = suggest(owner, base, DRAFT)
    assert failed.status_code == 502
    assert failed.json()["error"]["code"] == "model_unavailable"

    model_api.queue_reply(message_reply(text="{not json"))
    malformed = suggest(owner, base, DRAFT)
    assert malformed.status_code == 502
    assert malformed.json()["error"]["code"] == "model_bad_output"

    assert [row["error_class"] for row in calls_in_db()] == ["http_500", "bad_output"]


def test_a_slow_model_times_out(owner: Account, model_api, manuscript, monkeypatch):
    _, base, _ = manuscript

    def too_slow(*args, **kwargs):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(gateway.httpx, "post", too_slow)
    response = suggest(owner, base, DRAFT)
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "model_timeout"
    [row] = calls_in_db()
    assert row["status"] == "failed" and row["error_class"] == "timeout"


def test_the_request_shape_is_bounded(owner: Account, model_api, manuscript):
    _, base, _ = manuscript
    for body in (
        {"operation": "polish", "text": "", "version_no": 1},
        {"operation": "polish", "text": "   ", "version_no": 1},
        {"operation": "polish", "text": "x" * 4001, "version_no": 1},
        {"operation": "polish", "text": DRAFT, "version_no": 1, "target_language": "en"},
        {"operation": "translate", "text": DRAFT, "version_no": 1},
        {"operation": "translate", "text": DRAFT, "version_no": 1, "target_language": "fr"},
        {"operation": "rewrite", "text": DRAFT, "version_no": 1},
        {"operation": "polish", "text": DRAFT, "version_no": 0},
        {"operation": "polish", "text": DRAFT, "version_no": "1"},
        {"operation": "polish", "text": DRAFT, "version_no": 1, "extra": True},
    ):
        response = owner.client.post(f"{base}/suggestions", json=body)
        assert response.status_code == 422, (body, response.text)
    assert model_api.calls == [] and calls_in_db() == []


def test_permissions_version_binding_and_archived_projects(
    owner: Account, model_api, manuscript
):
    project, base, _ = manuscript
    outsider, viewer = sign_up(), add_member(owner, "viewer")
    assert suggest(outsider, base, DRAFT).status_code == 404
    assert suggest(owner, base, DRAFT, version_no=99).status_code == 404
    unseen = suggest(owner, base, "Text that was never saved")
    assert unseen.status_code == 422
    assert unseen.json()["error"]["code"] == "selection_not_in_version"
    assert model_api.calls == [] and calls_in_db() == []

    # A viewer may ask: a suggestion is read-only, nothing in the manuscript changes.
    reply(model_api, SUGGESTION)
    assert suggest(viewer, base, DRAFT).status_code == 200

    archived = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    reply(model_api, SUGGESTION)
    assert suggest(owner, base, DRAFT).status_code == 200
    assert owner.client.get(base).json()["latest"]["draft"] == DRAFT
