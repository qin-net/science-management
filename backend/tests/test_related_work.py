"""MATRIX-04: Related Work drafts assembled only from selected matrix cells.

The language model is the local fake in tests/fake_model.py. These tests cover deterministic
assembly, citation-key validation, fallback on bad or missing model output, bounds and the
permissions around generating versus appending to a manuscript.
"""

import json
import uuid
from datetime import datetime, timedelta
from xml.etree.ElementTree import Element

from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.test_ask import blocks_of, calls_in_db, parsed_paper


def related_work(
    account: Account,
    project_id: str,
    paper_ids: list[str],
    dimensions: list[str],
    **body,
):
    return account.client.post(
        f"/api/v1/projects/{project_id}/literature-matrix/related-work",
        json={"paper_ids": paper_ids, "dimensions": dimensions, **body},
    )


def paper(account: Account, project_id: str, paper_id: str) -> dict:
    response = account.client.get(f"/api/v1/projects/{project_id}/papers/{paper_id}")
    assert response.status_code == 200, response.text
    return response.json()


def blocks(account: Account, project_id: str, paper_id: str) -> list[dict]:
    return blocks_of(account, project_id, paper_id)


def set_cell(
    account: Account,
    project_id: str,
    paper_id: str,
    dimension: str,
    text: str,
    block_id: str | None = None,
    *,
    expected_version: int = 0,
) -> dict:
    response = account.client.put(
        f"/api/v1/projects/{project_id}/literature-matrix/{paper_id}/{dimension}",
        json={"text": text, "block_id": block_id, "expected_version": expected_version},
    )
    assert response.status_code == 200, response.text
    return response.json()


def two_papers(account: Account, project_id: str) -> tuple[str, str, str, str]:
    """Two titled, parsed papers with stable persisted citation keys."""
    first, _ = parsed_paper(account, project_id, "alpha", title="Alpha Study")
    second, _ = parsed_paper(account, project_id, "beta", title="Beta Study")
    return (
        first,
        second,
        paper(account, project_id, first)["citation_key"],
        paper(account, project_id, second)["citation_key"],
    )


def reply(title: str, sections: list[dict]) -> str:
    return json.dumps({"title": title, "sections": sections})


def paragraph(cell_ids: list[str], keys: list[str], text: str = "A supported claim.") -> dict:
    return {"text": text, "cell_ids": cell_ids, "citation_keys": keys}


def sent_cells(model_api, index: int = 0) -> list[Element]:
    content = model_api.calls[index].body["messages"][0]["content"]
    from defusedxml.ElementTree import fromstring

    root = fromstring(f"<root>{content}</root>")
    return list(root.iter("cell"))


def test_related_work_permissions_bounds_and_foreign_ids(owner: Account, model_api):
    project = owner.new_project()
    pid = project["id"]
    first, second, _first_key, _second_key = two_papers(owner, pid)
    other = owner.new_project("Other")["id"]
    foreign, _ = parsed_paper(owner, other, "foreign", title="Foreign Study")
    foreign_dimension = owner.client.post(
        f"/api/v1/projects/{other}/matrix-dimensions", json={"name": "Foreign dimension"}
    ).json()["id"]
    viewer = add_member(owner, "viewer")
    outsider = sign_up()

    assert related_work(viewer, pid, [first, second], ["method"]).status_code == 200
    assert related_work(outsider, pid, [first, second], ["method"]).status_code == 404
    assert related_work(owner, pid, [first, foreign], ["method"]).status_code == 404
    assert related_work(owner, pid, [first, str(uuid.uuid4())], ["method"]).status_code == 404
    assert (
        related_work(owner, pid, [first, second], [f"custom:{foreign_dimension}"]).status_code
        == 422
    )
    assert related_work(owner, pid, [first, second], ["unknown"]).status_code == 422
    assert related_work(owner, pid, [first, second], ["custom:not-a-uuid"]).status_code == 422
    # One paper is below the minimum; nine exceed the maximum; repeats are rejected.
    assert related_work(owner, pid, [first], ["method"]).status_code == 422
    assert related_work(owner, pid, [first, second] * 5, ["method"]).status_code == 422
    assert related_work(owner, pid, [first, first], ["method"]).status_code == 422
    assert related_work(owner, pid, [first, second], ["method", "method"]).status_code == 422
    assert related_work(owner, pid, [first, second], []).status_code == 422
    assert (
        related_work(owner, pid, [first, second], ["method"], corpus="client text").status_code
        == 422
    )
    # Nothing was generated or charged while validating the request.
    assert model_api.calls == [] and calls_in_db() == []


def test_related_work_is_deterministic_and_cites_only_selected_papers(
    owner: Account, model_api, settings
):
    settings.set(anthropic_api_key="")
    pid = owner.new_project()["id"]
    first, second, first_key, second_key = two_papers(owner, pid)
    third, _ = parsed_paper(owner, pid, "gamma", title="Gamma Study")
    first_blocks = blocks(owner, pid, first)
    second_blocks = blocks(owner, pid, second)
    third_blocks = blocks(owner, pid, third)
    set_cell(owner, pid, first, "method", "Uses a controlled trial.", first_blocks[0]["id"])
    set_cell(owner, pid, second, "method", "Uses a field study.", second_blocks[0]["id"])
    set_cell(owner, pid, first, "dataset", "Two public datasets.", first_blocks[0]["id"])
    set_cell(owner, pid, second, "dataset", "One private dataset.", second_blocks[0]["id"])
    set_cell(owner, pid, third, "method", "A paper not selected.", third_blocks[0]["id"])

    response = related_work(
        owner, pid, [second, first], ["dataset", "method"]
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["status"] == "completed"
    assert body["mode"] == "template"
    assert body["fallback_reason"] == "model_not_configured"
    assert body["missing_cells"] == 0
    assert [section["heading"] for section in body["draft"]["sections"]] == ["数据集", "方法"]
    assert [
        [cell["paper_id"] for cell in p["cells"]]
        for s in body["draft"]["sections"]
        for p in s["paragraphs"]
    ] == [[second], [first], [second], [first]]
    assert [
        p["citation_keys"]
        for s in body["draft"]["sections"]
        for p in s["paragraphs"]
    ] == [[second_key], [first_key], [second_key], [first_key]]
    for section in body["draft"]["sections"]:
        for item in section["paragraphs"]:
            cell = item["cells"][0]
            assert cell["cell_id"] == f"{cell['paper_id']}:{cell['dimension']}"
            assert f"[[cite:{item['citation_keys'][0]}]]" in item["text"]
            assert item["cells"][0]["source"]["status"] == "current"
            assert item["cells"][0]["source"]["page_no"] == 1
    references = body["draft"]["references"]
    assert [item["paper_id"] for item in references] == [second, first]
    assert {item["key"] for item in references} == {first_key, second_key}
    assert all(item["key_source"] == "citation_key" for item in references)
    assert third not in {item["paper_id"] for item in references}
    # Instants leave the API in UTC.
    generated = datetime.fromisoformat(body["generated_at"].replace("Z", "+00:00"))
    assert generated.utcoffset() == timedelta(0)
    assert model_api.calls == []


def test_related_work_partial_missing_cells_and_no_key(owner: Account, settings):
    settings.set(anthropic_api_key="")
    pid = owner.new_project()["id"]
    first, second, _first_key, _second_key = two_papers(owner, pid)
    first_blocks = blocks(owner, pid, first)
    set_cell(owner, pid, first, "method", "Only the method is recorded.", first_blocks[0]["id"])
    # A parsed paper without a title never receives a citation key.
    untitled, untitled_blocks = parsed_paper(owner, pid, "untitled")
    assert paper(owner, pid, untitled)["citation_key"] is None
    set_cell(
        owner, pid, untitled, "method", "Text without citation metadata.", untitled_blocks[0]["id"]
    )

    response = related_work(owner, pid, [first, second], ["method", "dataset"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "partial"
    assert body["missing_cells"] == 3  # first/dataset and both second cells
    assert [(item["paper_id"], item["reason"]) for item in body["unavailable"]] == [
        (second, "no_cells")
    ]
    assert len(body["draft"]["sections"]) == 1

    response = related_work(owner, pid, [first, untitled], ["method"])
    body = response.json()
    assert body["status"] == "partial"
    assert [(item["paper_id"], item["reason"]) for item in body["unavailable"]] == [
        (untitled, "no_citation_key")
    ]
    assert {item["paper_id"] for item in body["draft"]["references"]} == {first}


def test_related_work_uses_custom_dimensions_from_the_same_project(owner: Account, settings):
    settings.set(anthropic_api_key="")
    pid = owner.new_project()["id"]
    first, second, _first_key, _second_key = two_papers(owner, pid)
    dimension = owner.client.post(
        f"/api/v1/projects/{pid}/matrix-dimensions", json={"name": "可复现性"}
    )
    assert dimension.status_code == 201, dimension.text
    dimension_id = dimension.json()["id"]
    for paper_id, marker in ((first, "alpha"), (second, "beta")):
        block = blocks(owner, pid, paper_id)[0]
        response = owner.client.put(
            f"/api/v1/projects/{pid}/literature-matrix/{paper_id}/custom/{dimension_id}",
            json={
                "text": f"Reproducible setup for {marker}.",
                "block_id": block["id"],
                "expected_version": 0,
            },
        )
        assert response.status_code == 200, response.text

    body = related_work(
        owner, pid, [first, second], [f"custom:{dimension_id}"]
    ).json()
    assert body["status"] == "completed"
    assert [section["heading"] for section in body["draft"]["sections"]] == ["可复现性"]
    paragraphs = body["draft"]["sections"][0]["paragraphs"]
    assert [item["cells"][0]["dimension"] for item in paragraphs] == [
        f"custom:{dimension_id}",
        f"custom:{dimension_id}",
    ]
    assert [item["cells"][0]["dimension_label"] for item in paragraphs] == [
        "可复现性",
        "可复现性",
    ]


def test_related_work_empty_states_without_a_model_call(owner: Account, model_api):
    pid = owner.new_project()["id"]
    first, second, _first_key, _second_key = two_papers(owner, pid)
    response = related_work(owner, pid, [first, second], ["method"])
    body = response.json()
    assert (body["status"], body["empty_reason"]) == ("empty", "no_cells")
    assert body["draft"] is None and body["model"] is None
    assert model_api.calls == []

    set_cell(owner, pid, first, "method", "   ", None)
    response = related_work(owner, pid, [first, second], ["method"])
    body = response.json()
    assert (body["status"], body["empty_reason"]) == ("empty", "empty_cells")
    assert model_api.calls == []


def test_related_work_model_output_is_validated_and_defanged(
    owner: Account, model_api
):
    pid = owner.new_project()["id"]
    first, second, first_key, _second_key = two_papers(owner, pid)
    first_blocks = blocks(owner, pid, first)
    second_blocks = blocks(owner, pid, second)
    set_cell(owner, pid, first, "method", "A controlled trial.", first_blocks[0]["id"])
    set_cell(owner, pid, second, "method", "A field study.", second_blocks[0]["id"])
    cell_one = f"{first}:method"
    cell_two = f"{second}:method"
    model_api.queue_reply(
        message_reply(
            text=reply(
                "Model Related Work",
                [
                    {
                        "heading": "Methods",
                        "paragraphs": [
                            paragraph(
                                [cell_one],
                                [first_key, "invented"],
                                "First [[cite:invented]].",
                            ),
                            paragraph(["not-a-cell"], [], "A claim with no selected cell."),
                            paragraph([cell_two], [], "Second [[cite:missing]]."),
                        ],
                    }
                ],
            )
        )
    )

    response = related_work(owner, pid, [first, second], ["method"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "model"
    assert body["model"] == "claude-sonnet-5-5"
    paragraphs = body["draft"]["sections"][0]["paragraphs"]
    assert len(paragraphs) == 2
    assert body["dropped_claims"] == 1
    assert body["dropped_citations"] == 3  # declared invented + text markers invented, missing
    assert all("invented" not in p["text"] and "missing" not in p["text"] for p in paragraphs)
    assert paragraphs[0]["citation_keys"] == [first_key]
    assert paragraphs[1]["citation_keys"] == [_second_key_for(owner, pid, second)]

    # The prompt carried only selected cells and their values.
    cells = sent_cells(model_api)
    assert [cell.get("id") for cell in cells] == [cell_one, cell_two]
    assert all(cell.text in {"A controlled trial.", "A field study."} for cell in cells)


def _second_key_for(owner: Account, pid: str, paper_id: str) -> str | None:
    return paper(owner, pid, paper_id)["citation_key"]


def test_related_work_falls_back_on_malformed_or_upstream_errors(
    owner: Account, model_api, settings
):
    pid = owner.new_project()["id"]
    first, second, _first_key, _second_key = two_papers(owner, pid)
    first_blocks = blocks(owner, pid, first)
    second_blocks = blocks(owner, pid, second)
    set_cell(owner, pid, first, "method", "First method.", first_blocks[0]["id"])
    set_cell(owner, pid, second, "method", "Second method.", second_blocks[0]["id"])

    model_api.queue_reply(message_reply(text="{not json"))
    body = related_work(owner, pid, [first, second], ["method"]).json()
    assert body["mode"] == "template"
    assert body["fallback_reason"] == "invalid_output"
    assert body["model"] is None and body["usage"] is None
    assert body["draft"]["sections"]

    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    body = related_work(owner, pid, [first, second], ["method"]).json()
    assert body["mode"] == "template"
    assert body["fallback_reason"] == "model_error"
    assert body["draft"]["sections"]

    # A valid reply whose every paragraph is unsupported also falls back to the template.
    model_api.queue_reply(
        message_reply(
            text=reply(
                "Unsupported",
                [{"heading": "Methods", "paragraphs": [paragraph([], [], "No cells.")]}],
            )
        )
    )
    body = related_work(owner, pid, [first, second], ["method"]).json()
    assert body["mode"] == "template"
    assert body["fallback_reason"] == "invalid_output"
    assert body["dropped_claims"] == 1

    settings.set(anthropic_api_key="")
    calls = len(model_api.calls)
    body = related_work(owner, pid, [first, second], ["method"]).json()
    assert body["fallback_reason"] == "model_not_configured"
    assert len(model_api.calls) == calls


def test_related_work_fallback_key_and_evidence_status(owner: Account, settings):
    settings.set(anthropic_api_key="")
    pid = owner.new_project()["id"]
    first, _ = parsed_paper(owner, pid, "doi")
    second, _ = parsed_paper(owner, pid, "arxiv")
    # No title means the worker never persisted a citation key; the documented fallback applies.
    assert paper(owner, pid, first)["citation_key"] is None
    assert owner.client.patch(
        f"/api/v1/projects/{pid}/papers/{first}", json={"doi": "10.1234/Fallback.One"}
    ).status_code == 200
    assert owner.client.patch(
        f"/api/v1/projects/{pid}/papers/{second}", json={"arxiv_id": "1706.03762"}
    ).status_code == 200
    first_blocks = blocks(owner, pid, first)
    second_blocks = blocks(owner, pid, second)
    set_cell(owner, pid, first, "method", "DOI method.", first_blocks[0]["id"])
    set_cell(owner, pid, second, "method", "arXiv method.", second_blocks[0]["id"])

    body = related_work(owner, pid, [first, second], ["method"]).json()
    references = {item["paper_id"]: item for item in body["draft"]["references"]}
    assert references[first]["key"] == "doi-10-1234-fallback-one"
    assert references[first]["key_source"] == "doi"
    assert references[second]["key"] == "arxiv-1706-03762"
    assert references[second]["key_source"] == "arxiv_id"

    # Re-parsing keeps the saved cell snapshot but marks the evidence stale.
    current_second = paper(owner, pid, second)
    version = (
        f"/api/v1/projects/{pid}/papers/{second}/versions/"
        f"{current_second['current_version']['id']}"
    )
    assert owner.client.post(f"{version}/parse").status_code == 202
    assert Worker().run_once()
    body = related_work(owner, pid, [first, second], ["method"]).json()
    source = [
        cell["source"]
        for section in body["draft"]["sections"]
        for item in section["paragraphs"]
        for cell in item["cells"]
        if cell["paper_id"] == second
    ][0]
    assert source["status"] == "superseded_parse"


def test_related_work_append_uses_manuscript_api_and_keeps_matrix(
    owner: Account, settings
):
    settings.set(anthropic_api_key="")
    pid = owner.new_project()["id"]
    first, second, first_key, second_key = two_papers(owner, pid)
    first_blocks = blocks(owner, pid, first)
    second_blocks = blocks(owner, pid, second)
    set_cell(owner, pid, first, "method", "First method.", first_blocks[0]["id"])
    set_cell(owner, pid, second, "method", "Second method.", second_blocks[0]["id"])
    viewer = add_member(owner, "viewer")
    member = add_member(owner, "member")
    question = owner.client.post(
        f"/api/v1/projects/{pid}/research-questions", json={"question": "How do they compare?"}
    )
    assert question.status_code == 201, question.text
    question_id = question.json()["id"]
    base = f"/api/v1/projects/{pid}/research-questions/{question_id}/manuscript"
    matrix_before = owner.client.get(f"/api/v1/projects/{pid}/literature-matrix").json()

    draft = related_work(viewer, pid, [first, second], ["method"]).json()["draft"]
    text = "\n\n".join(
        paragraph["text"]
        for section in draft["sections"]
        for paragraph in section["paragraphs"]
    )
    citations = []
    for reference in draft["references"]:
        block = next(
            cell["source"]["block_id"]
            for section in draft["sections"]
            for paragraph in section["paragraphs"]
            for cell in paragraph["cells"]
            if cell["paper_id"] == reference["paper_id"]
            and cell["source"]["status"] == "current"
        )
        citations.append({"key": reference["key"], "block_id": block})
    payload = {
        "title": draft["title"],
        "outline": "",
        "draft": text,
        "citations": citations,
        "expected_version": 0,
    }

    assert viewer.client.put(base, json=payload).status_code == 403
    response = member.client.put(base, json=payload)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["version_no"] == 1
    assert text in saved["draft"]
    assert {item["key"] for item in saved["citations"]} == {first_key, second_key}
    assert member.client.get(base).json()["latest"]["draft"] == text

    # Generating and appending a manuscript never writes the matrix.
    matrix_after = owner.client.get(f"/api/v1/projects/{pid}/literature-matrix").json()
    assert matrix_after == matrix_before


def test_related_work_archived_project_is_readable_but_append_is_rejected(
    owner: Account, settings
):
    settings.set(anthropic_api_key="")
    project = owner.new_project()
    pid = project["id"]
    first, second, _first_key, _second_key = two_papers(owner, pid)
    first_blocks = blocks(owner, pid, first)
    second_blocks = blocks(owner, pid, second)
    set_cell(owner, pid, first, "method", "First method.", first_blocks[0]["id"])
    set_cell(owner, pid, second, "method", "Second method.", second_blocks[0]["id"])
    archived = owner.client.patch(
        f"/api/v1/projects/{pid}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    assert related_work(owner, pid, [first, second], ["method"]).status_code == 200

    question = owner.client.post(
        f"/api/v1/projects/{pid}/research-questions", json={"question": "Archived?"}
    )
    assert question.status_code == 409  # writes stay blocked on archived projects
