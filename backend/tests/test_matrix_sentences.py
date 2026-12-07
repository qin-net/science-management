"""MATRIX-05: sentence offsets and stored-claim mapping for matrix cells."""

from researchos.api.literature_matrix import _sentence_spans
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf

MARKER = (
    "Gene editing improves crop yield. "
    "The Orion trial measured a 71 percent success rate."
)


def setup(owner, text: str = MARKER):
    project = owner.new_project()["id"]
    paper = owner.upload(project, text_pdf(text)).json()
    assert Worker().run_once() is True
    detail = f"/api/v1/projects/{project}/papers/{paper['id']}"
    version_id = paper["current_version"]["id"]
    block = owner.client.get(f"{detail}/versions/{version_id}/blocks").json()["items"][0]
    question = owner.client.post(
        f"/api/v1/projects/{project}/research-questions",
        json={"question": "Does the Orion trial improve the success rate?"},
    )
    assert question.status_code == 201, question.text
    question_id = question.json()["id"]
    hypothesis = owner.client.post(
        f"/api/v1/projects/{project}/research-questions/{question_id}/hypotheses",
        json={
            "statement": "Orion trial success rate is higher than the baseline.",
            "falsification": "Measure the success rate in a repeated trial.",
        },
    )
    assert hypothesis.status_code == 201, hypothesis.text
    root = f"/api/v1/projects/{project}/literature-matrix"
    cell = f"{root}/{paper['id']}/method"
    saved = owner.client.put(
        cell,
        json={
            "text": block["text"],
            "block_id": block["id"],
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    return project, paper, version_id, block, root, cell


def test_sentence_spans_preserve_offsets_across_newlines_and_abbreviations():
    text = "First line.\nSecond line e.g. here. Third"
    spans = list(_sentence_spans(text, 10))
    assert [text[start - 10 : end - 10] for _, start, end in spans] == [
        "First line.",
        "\n",
        "Second line e.g. here.",
        " Third",
    ]
    for raw, start, end in spans:
        assert text[start - 10 : end - 10] == raw


def test_sentences_have_exact_block_offsets_and_mapped_claims(owner, outsider):
    project, paper, _, block, root, _ = setup(owner)
    url = f"{root}/{paper['id']}/method/sentences"
    viewer = add_member(owner, "viewer")
    response = viewer.client.get(url)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["source_status"] == "located"
    assert body["block_id"] == block["id"]
    assert body["page_no"] == block["page_no"]
    assert body["block_start"] == 0
    assert len(body["sentences"]) == 2
    for sentence in body["sentences"]:
        assert block["text"][sentence["start"] : sentence["end"]] == sentence["text"]
    claims = [claim for sentence in body["sentences"] for claim in sentence["claims"]]
    assert claims, body
    assert {claim["kind"] for claim in claims} == {"question", "hypothesis"}
    assert all(claim["link"].endswith("#project-questions") for claim in claims)
    assert all(claim["score"] >= 1 for claim in claims)
    assert len([claim for claim in body["sentences"][1]["claims"]]) <= 3

    assert outsider.client.get(url).status_code == 404
    assert viewer.client.get(f"{root}/{paper['id']}/dataset/sentences").status_code == 404


def test_a_reparse_marks_the_source_stale_but_keeps_its_sentences(owner):
    project, paper, version_id, block, root, _ = setup(owner)
    url = f"{root}/{paper['id']}/method/sentences"
    assert owner.client.post(
        f"/api/v1/projects/{project}/papers/{paper['id']}/versions/{version_id}/parse"
    ).status_code == 202
    assert Worker().run_once() is True
    body = owner.client.get(url).json()
    assert body["source_status"] == "stale"
    assert body["source_reason"] == "superseded_parse"
    assert body["block_id"] == block["id"]
    assert body["sentences"] and body["sentences"][0]["text"]


def test_abbreviations_initials_and_decimals_do_not_split_sentences(owner):
    text = (
        "We used the method e.g. in Fig. 2. "
        "Values rose 3.14 percent. "
        "J. Smith agreed; results differ. "
        "The follow-up used et al. and Eq. 4."
    )
    project, paper, _, block, root, _ = setup(owner, text)
    body = owner.client.get(f"{root}/{paper['id']}/method/sentences").json()
    sentences = [item["text"] for item in body["sentences"]]
    assert sentences == [
        "We used the method e.g. in Fig. 2.",
        "Values rose 3.14 percent.",
        "J. Smith agreed;",
        "results differ.",
        "The follow-up used et al. and Eq. 4.",
    ]
    assert body["truncated"] is False
    for sentence in body["sentences"]:
        assert block["text"][sentence["start"] : sentence["end"]] == sentence["text"]


def test_a_cell_without_a_source_has_an_explicit_reason(owner):
    project, paper, _, _, root, cell = setup(owner)
    saved = owner.client.put(
        cell,
        json={"text": "No cited source for this cell.", "expected_version": 1},
    )
    assert saved.status_code == 200, saved.text
    body = owner.client.get(f"{root}/{paper['id']}/method/sentences").json()
    assert body["source_status"] == "stale"
    assert body["source_reason"] == "no_source"
    assert body["sentences"] == [] and body["reason"] == "no_source"
