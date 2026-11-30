"""S021: matrix cell permissions, optimistic updates and provenance."""

from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf


def upload(owner, pid):
    response = owner.upload(pid, text_pdf(), "source.pdf")
    assert response.status_code == 202
    paper = response.json()
    doc = f"/api/v1/projects/{pid}/papers/{paper['id']}"
    version = f"{doc}/versions/{paper['current_version']['id']}"
    assert Worker().run_once()
    block = owner.client.get(f"{version}/blocks").json()["items"][0]
    return paper, doc, version, block


def test_matrix_persists_authenticated_edit_and_keeps_original_citation(owner, outsider):
    pid = owner.new_project()["id"]
    paper, doc, version, block = upload(owner, pid)
    _, _, _, other = upload(owner, pid)
    viewer = add_member(owner, "viewer")
    root = f"/api/v1/projects/{pid}/literature-matrix"
    cell = f"{root}/{paper['id']}/method"
    request = {
        "text": "Measured treatment response.",
        "block_id": block["id"],
        "expected_version": 0,
    }
    assert outsider.client.get(root).status_code == 404
    assert viewer.client.put(cell, json=request).status_code == 403
    assert owner.client.put(cell, json={**request, "block_id": other["id"]}).status_code == 404
    assert owner.client.put(cell, json={**request, "text": "a" * 2001}).status_code == 422
    result = owner.client.put(cell, json=request)
    assert result.status_code == 200, result.text
    original = result.json()
    assert original["version"] == 1
    assert original["source"]["status"] == "current"
    assert original["source"]["page_no"] == block["page_no"]
    assert original["source"]["content_hash"] == block["content_hash"]
    assert owner.client.put(cell, json={**request, "text": "Overwrite"}).status_code == 409
    get_engine().dispose()

    def saved():
        response = viewer.client.get(root)
        assert (
            response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
        )
        return next(
            item["cells"][0] for item in response.json()["rows"] if item["paper_id"] == paper["id"]
        )

    assert saved() == original
    page = viewer.client.get(root, params={"limit": 1}).json()
    assert page["has_more"] and len(page["rows"]) == 1
    assert owner.client.post(f"{version}/parse").status_code == 202
    assert Worker().run_once()
    assert saved()["source"] == {**original["source"], "status": "superseded_parse"}
    assert (
        owner.client.post(
            f"{doc}/versions",
            content=text_pdf(),
            params={"filename": "new.pdf"},
            headers={"Content-Type": "application/pdf"},
        ).status_code
        == 202
    )
    assert Worker().run_once()
    assert saved()["source"] == {**original["source"], "status": "superseded_version"}
    assert owner.client.put(cell, json={**request, "expected_version": 1}).status_code == 404
    result = owner.client.put(cell, json={"text": "", "expected_version": 1})
    assert result.json() == {"dimension": "method", "version": 2, "text": "", "source": None}
    assert owner.client.delete(doc).status_code == 204
    assert all(item["paper_id"] != paper["id"] for item in viewer.client.get(root).json()["rows"])
