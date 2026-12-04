"""Automatic literature surveys (LIT-13): server-built corpus, verified evidence and citations.

The language model is the local fake in tests/fake_model.py, so these check the corpus we send,
how every reply is validated and that nothing is generated without a configured model.
"""

import json
import uuid
from xml.etree.ElementTree import Element

from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import text_pdf
from tests.test_ask import blocks_of, calls_in_db, parsed_paper, sent_blocks


def survey_url(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/papers/survey"


def survey(
    account: Account,
    project_id: str,
    papers: list[dict | str],
    topic: str = "How is the marker used?",
    **body,
):
    selection = [
        {"paper_id": item} if isinstance(item, str) else item for item in papers
    ]
    return account.client.post(
        survey_url(project_id), json={"papers": selection, "topic": topic, **body}
    )


def paper_versions(account: Account, project_id: str, paper_id: str) -> list[dict]:
    response = account.client.get(
        f"/api/v1/projects/{project_id}/papers/{paper_id}/versions"
    )
    assert response.status_code == 200, response.text
    return response.json()


def section(
    block: dict,
    *,
    heading: str = "Theme",
    text: str = "Thematic text [1].",
    papers: list[int] | None = None,
    quote: str | None = None,
    page: int | None = None,
    paper: int = 1,
) -> dict:
    return {
        "heading": heading,
        "text": text,
        "papers": [1] if papers is None else papers,
        "evidence": [
            {
                "paper": paper,
                "block": 1,
                "quote": block["text"] if quote is None else quote,
                "page": block["page_no"] if page is None else page,
            }
        ],
    }


def survey_reply(
    block: dict,
    *,
    sections: int = 1,
    references: list[int] | None = None,
    **overrides,
) -> str:
    body = section(block, **overrides)
    return json.dumps(
        {
            "title": "A survey of marker studies",
            "introduction": body,
            "sections": [section(block, **overrides) for _ in range(sections)],
            "future_directions": body,
            "references": [1] if references is None else references,
        }
    )


def test_survey_checks_permissions_and_membership_before_any_model_call(
    owner: Account, model_api
):
    project = owner.new_project()["id"]
    paper, _blocks = parsed_paper(owner, project, "mine")
    other = owner.new_project("Other")["id"]
    foreign, _foreign_blocks = parsed_paper(owner, other, "foreign")
    foreign_version = paper_versions(owner, other, foreign)[0]["id"]
    viewer = add_member(owner, "viewer")
    outsider = sign_up()

    assert survey(viewer, project, [paper]).status_code == 403
    assert survey(outsider, project, [paper]).status_code == 404
    assert survey(owner, project, [foreign]).status_code == 404
    assert survey(owner, project, [str(uuid.uuid4())]).status_code == 404
    assert survey(
        owner, project, [{"paper_id": paper, "version_id": foreign_version}]
    ).status_code == 404
    assert survey(owner, project, [paper], corpus="client supplied text").status_code == 422
    assert model_api.calls == [] and calls_in_db() == []


def test_survey_empty_and_unparsed_sets_return_an_empty_state_without_a_model_call(
    owner: Account, model_api
):
    empty = owner.new_project("Empty")["id"]
    response = survey(owner, empty, [])
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    body = response.json()
    assert (body["status"], body["empty_reason"]) == ("empty", "no_papers")
    assert body["survey"] is None and body["model"] is None

    project = owner.new_project()["id"]
    pending = owner.upload(project, text_pdf("not parsed yet"))
    assert pending.status_code == 202, pending.text
    body = survey(owner, project, [pending.json()["id"]]).json()
    assert (body["status"], body["empty_reason"]) == ("empty", "no_parsed_papers")
    assert [item["reason"] for item in body["unavailable"]] == ["not_parsed"]
    assert model_api.calls == [] and calls_in_db() == []


def test_survey_builds_the_corpus_from_server_blocks_and_verifies_every_citation(
    owner: Account, model_api
):
    project = owner.new_project()["id"]
    first, first_blocks = parsed_paper(owner, project, "alpha", title="Alpha paper")
    second, second_blocks = parsed_paper(owner, project, "beta", title="Beta paper")
    # Reverse input order: paper 1 is the second-created paper and its blocks keep numbering.
    reply = survey_reply(
        second_blocks[0],
        sections=2,
        text="Themes use the marker [1] and an invented [999].",
        papers=[1, 999],
        references=[1, 999],
    )
    model_api.queue_reply(message_reply(text=reply))

    response = survey(
        owner,
        project,
        [second, first],
        topic="Compare alpha and beta",
        language="en",
        sections=2,
    )
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    body = response.json()
    assert body["status"] == "completed" and body["empty_reason"] is None
    assert body["generated_at"] and body["model"] == "claude-sonnet-5-5"
    result = body["survey"]
    assert result["title"] == "A survey of marker studies"
    assert len(result["sections"]) == 2
    assert [reference["paper_id"] for reference in result["references"]] == [second]
    assert body["dropped_references"] == 1
    # Four sections each drop the invented paper index and the [999] marker.
    assert body["dropped_citations"] == 8

    evidence = result["introduction"]["evidence"][0]
    assert evidence["paper_id"] == second
    assert evidence["block_id"] == second_blocks[0]["id"]
    assert evidence["page_no"] == second_blocks[0]["page_no"]
    assert evidence["quote"] == second_blocks[0]["text"]
    assert evidence["range"] == [0, len(second_blocks[0]["text"])]
    assert "[999]" not in result["sections"][0]["text"]
    assert "[1]" in result["sections"][0]["text"]

    blocks: list[Element] = sent_blocks(model_api)
    assert [block.text for block in blocks] == [
        block["text"] for block in second_blocks + first_blocks
    ]
    assert [(block.get("paper"), block.get("page")) for block in blocks[:1]] == [
        ("1", str(second_blocks[0]["page_no"]))
    ]
    content = model_api.calls[0].body["messages"][0]["content"]
    assert "<topic>Compare alpha and beta</topic>" in content
    assert "Beta paper" in content and "Alpha paper" in content
    assert "client supplied text" not in content

    calls = calls_in_db()
    assert len(calls) == len(model_api.calls) == 1
    assert (calls[0]["kind"], calls[0]["status"]) == ("summary", "succeeded")


def test_survey_uses_the_requested_parsed_version_not_only_the_current_one(
    owner: Account, model_api
):
    project = owner.new_project()["id"]
    paper, _first_blocks = parsed_paper(owner, project, "first version")
    versions = paper_versions(owner, project, paper)
    first_version = versions[0]["id"]
    first_blocks = blocks_of(owner, project, paper)

    added = owner.client.post(
        f"/api/v1/projects/{project}/papers/{paper}/versions?filename=v2.pdf",
        content=text_pdf("second version"),
        headers={"Content-Type": "application/pdf"},
    )
    assert added.status_code == 202, added.text
    assert Worker().run_once() is True
    second_blocks = blocks_of(owner, project, paper)
    assert first_blocks[0]["text"] != second_blocks[0]["text"]

    model_api.queue_reply(message_reply(text=survey_reply(first_blocks[0])))
    response = survey(
        owner, project, [{"paper_id": paper, "version_id": first_version}], sections=1
    )
    assert response.status_code == 200, response.text
    evidence = response.json()["survey"]["introduction"]["evidence"][0]
    assert evidence["version_id"] == first_version
    assert evidence["quote"] == first_blocks[0]["text"]
    sent = sent_blocks(model_api)
    assert [block.text for block in sent] == [block["text"] for block in first_blocks]
    assert "second version" not in model_api.calls[0].body["messages"][0]["content"]


def test_survey_rejects_evidence_that_is_not_in_the_corpus(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")

    model_api.queue_reply(
        message_reply(text=survey_reply(blocks[0], quote="Not in this paper."))
    )
    response = survey(owner, project, [paper], sections=1)
    assert response.status_code == 502, response.text
    error = response.json()["error"]
    assert error["code"] == "survey_evidence_invalid"
    assert error["details"]["reason"] == "quote_not_in_block"

    model_api.queue_reply(
        message_reply(text=survey_reply(blocks[0], page=blocks[0]["page_no"] + 1))
    )
    response = survey(owner, project, [paper], sections=1)
    assert response.status_code == 502, response.text
    assert response.json()["error"]["details"]["reason"] == "page_mismatch"

    empty = section(blocks[0])
    empty["evidence"] = []
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "title": "No evidence",
                    "introduction": empty,
                    "sections": [empty],
                    "future_directions": empty,
                    "references": [1],
                }
            )
        )
    )
    response = survey(owner, project, [paper], sections=1)
    assert response.status_code == 502, response.text
    assert response.json()["error"]["details"]["reason"] == "no_evidence"

    calls = calls_in_db()
    assert [call["status"] for call in calls] == ["failed", "failed", "failed"]
    assert all(call["error_class"] == "bad_output" for call in calls)


def test_survey_rejects_the_wrong_section_count(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    model_api.queue_reply(message_reply(text=survey_reply(blocks[0], sections=3)))
    response = survey(owner, project, [paper], sections=1)
    assert response.status_code == 502, response.text
    assert response.json()["error"]["details"]["reason"] == "section_count"


def test_survey_reports_model_failures_and_missing_configuration(
    owner: Account, model_api, settings
):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    model_api.queue_reply(ModelReply(500, {"type": "error"}))

    response = survey(owner, project, [paper], sections=1)
    assert response.status_code == 502, response.text
    assert response.json()["error"]["code"] == "model_unavailable"

    model_api.queue_reply(message_reply(text="{not json"))
    response = survey(owner, project, [paper], sections=1)
    assert response.status_code == 502, response.text
    assert response.json()["error"]["code"] == "model_bad_output"

    settings.set(anthropic_api_key="")
    response = survey(owner, project, [paper], sections=1)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "model_not_configured"
    assert len(model_api.calls) == 2
    assert len(calls_in_db()) == 2
