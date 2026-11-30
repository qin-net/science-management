"""S022: human-authored research questions and falsifiable hypotheses."""

from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf


def test_hypotheses_enforce_scope_permissions_revisions_and_paper_removal(owner, outsider):
    pid, foreign = (owner.new_project()["id"] for _ in range(2))
    url = f"/api/v1/projects/{pid}/research-questions"
    other = f"/api/v1/projects/{foreign}/research-questions"
    paper = owner.upload(pid, text_pdf()).json()["id"]
    assert Worker().run_once()
    viewer = add_member(owner, "viewer")
    payload = {
        "question": "What changes under treatment?",
        "scope": "A fixed dataset",
        "paper_ids": [paper],
    }
    assert outsider.client.get(url).status_code == 404
    assert viewer.client.post(url, json=payload).status_code == 403
    assert owner.client.post(other, json=payload).status_code == 404
    assert owner.client.post(url, json={"question": "  "}).status_code == 422
    response = owner.client.post(url, json=payload)
    assert response.status_code == 201, response.text
    question = response.json()
    assert question["version"] == 1 and question["paper_ids"] == [paper]
    question_path = f"{url}/{question['id']}"
    body = {
        "statement": "Treatment changes the benchmark",
        "falsification": "No difference at the preset threshold",
    }
    assert owner.client.post(f"{other}/{question['id']}/hypotheses", json=body).status_code == 404
    assert (
        owner.client.post(
            f"{question_path}/hypotheses", json={**body, "falsification": ""}
        ).status_code
        == 422
    )
    res = owner.client.post(f"{question_path}/hypotheses", json=body)
    assert res.status_code == 201, res.text
    hyp = res.json()
    assert hyp["status"] == "draft"
    updated = {**body, "status": "pending", "expected_version": 1}
    hypothesis_path = f"{question_path}/hypotheses/{hyp['id']}"
    unrelated = owner.client.post(url, json={"question": "Unrelated"}).json()
    assert (
        owner.client.put(
            f"{url}/{unrelated['id']}/hypotheses/{hyp['id']}", json=updated
        ).status_code
        == 404
    )
    assert viewer.client.put(hypothesis_path, json=updated).status_code == 403
    assert owner.client.put(hypothesis_path, json=updated).json()["version"] == 2
    assert owner.client.put(hypothesis_path, json=updated).status_code == 409
    update = {**payload, "status": "closed", "expected_version": 1}
    assert owner.client.put(question_path, json=update).json()["status"] == "closed"
    assert owner.client.put(question_path, json=update).status_code == 409
    get_engine().dispose()
    assert owner.client.delete(f"/api/v1/projects/{pid}/papers/{paper}").status_code == 204
    response = viewer.client.get(url)
    assert response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
    persisted = next(r for r in response.json()["items"] if r["id"] == question["id"])
    assert persisted["paper_ids"] == []
    assert persisted["status"] == "closed" and persisted["hypotheses"][0]["status"] == "pending"
    assert (
        owner.client.patch(
            f"/api/v1/projects/{pid}", json={"status": "archived", "expected_version": 1}
        ).status_code
        == 200
    )
    assert owner.client.post(url, json={"question": "Another"}).status_code == 409
    assert viewer.client.get(url).status_code == 200
