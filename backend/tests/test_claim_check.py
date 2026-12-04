"""WRITE-08: deterministic lexical support for [[cite:key]] claim sentences."""

from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf

MARKER = "Orion trial measured a 71 percent success rate in validation runs."


def setup(owner):
    project = owner.new_project()["id"]
    paper = owner.upload(project, text_pdf(MARKER)).json()
    assert Worker().run_once() is True
    detail = f"/api/v1/projects/{project}/papers/{paper['id']}"
    version_id = paper["current_version"]["id"]
    block = owner.client.get(f"{detail}/versions/{version_id}/blocks").json()["items"][0]
    created = owner.client.post(
        f"/api/v1/projects/{project}/research-questions",
        json={"question": "Did the Orion trial succeed?"},
    )
    assert created.status_code == 201, created.text
    question = created.json()["id"]
    base = f"/api/v1/projects/{project}/research-questions/{question}/manuscript"
    return project, base, block, paper


def test_claim_support_uses_the_cited_block_and_reports_offsets(owner, outsider):
    project, base, block, _ = setup(owner)
    citation = {"key": "source1", "block_id": block["id"]}
    saved = owner.client.put(
        base,
        json={
            "title": "Trial report",
            "outline": "Methods",
            "draft": (
                "The Orion trial measured a 71 percent success rate [[cite:source1]].\n"
                "Quantum entanglement violates local realism [[cite:source1]]."
            ),
            "citations": [citation],
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    manuscript_id = saved.json()["manuscript_id"]
    url = (
        f"/api/v1/projects/{project}/manuscripts/{manuscript_id}"
        "/versions/1/claim-check"
    )

    viewer = add_member(owner, "viewer")
    response = viewer.client.post(url)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["available"] is True and body["version_no"] == 1
    assert body["total_claims"] == 2
    supported, unsupported = body["claims"]
    assert supported["key"] == "source1" and supported["section"] == "draft"
    assert supported["status"] in ("supported", "weak")
    assert "orion" in supported["matched_terms"]
    assert supported["evidence"]
    for item in supported["evidence"]:
        assert 0 <= item["start"] < item["end"] and item["term"]
    assert unsupported["status"] == "unsupported"
    assert unsupported["reason"] == "no_term_overlap"
    assert unsupported["evidence"] == []
    assert body["note"] and "模型" in body["note"]

    assert outsider.client.post(url).status_code == 404


def test_a_missing_manuscript_version_is_not_found(owner):
    project, base, block, _ = setup(owner)
    saved = owner.client.put(
        base,
        json={
            "title": "Trial report",
            "draft": "The Orion trial [[cite:source1]]",
            "citations": [{"key": "source1", "block_id": block["id"]}],
            "expected_version": 0,
        },
    )
    manuscript_id = saved.json()["manuscript_id"]
    response = owner.client.post(
        f"/api/v1/projects/{project}/manuscripts/{manuscript_id}/versions/99/claim-check"
    )
    assert response.status_code == 404
