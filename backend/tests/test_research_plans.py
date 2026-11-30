"""S023: validated source snapshots, immutable versions and concurrency."""

from concurrent.futures import ThreadPoolExecutor

from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf


def test_plan_versions_keep_original_inputs_and_check_scope(owner, outsider):
    project = owner.new_project()["id"]
    other = owner.new_project()["id"]
    questions = f"/api/v1/projects/{project}/research-questions"
    question = owner.client.post(questions, json={"question": "Original question?"}).json()
    other_question = owner.client.post(questions, json={"question": "Other question?"}).json()
    q = f"{questions}/{question['id']}"
    plan = f"{q}/plan"
    hypothesis = owner.client.post(
        f"{q}/hypotheses", json={"statement": "Initial claim", "falsification": "Initial criterion"}
    ).json()
    unrelated = owner.client.post(
        f"{questions}/{other_question['id']}/hypotheses",
        json={"statement": "Other claim", "falsification": "Other criterion"},
    ).json()
    paper = owner.upload(project, text_pdf()).json()
    foreign_paper = owner.upload(other, text_pdf()).json()
    assert Worker().run_once() and Worker().run_once()
    viewer = add_member(owner, "viewer")
    payload = {
        "title": "Study",
        "method": "Measure baseline",
        "validation": "Replicate controls",
        "expected_version": 0,
        "hypothesis_ids": [hypothesis["id"]],
        "paper_ids": [paper["id"]],
    }
    assert viewer.client.get(plan).json()["latest"] is None
    assert outsider.client.get(plan).status_code == 404
    assert owner.client.get(plan.replace(project, other)).status_code == 404
    assert viewer.client.put(plan, json=payload).status_code == 403
    assert (
        owner.client.put(plan, json={**payload, "hypothesis_ids": [unrelated["id"]]}).status_code
        == 404
    )
    assert (
        owner.client.put(plan, json={**payload, "paper_ids": [foreign_paper["id"]]}).status_code
        == 404
    )
    assert owner.client.put(plan, json={**payload, "method": "  "}).status_code == 422
    saved = owner.client.put(plan, json=payload)
    assert saved.status_code == 200, saved.text
    first = saved.json()
    assert first["papers"][0]["version_id"] == paper["current_version"]["id"]
    assert first["papers"][0]["status"] == "current"
    assert first["question_version"] == first["hypotheses"][0]["version"] == 1
    assert owner.client.put(plan, json=payload).status_code == 409
    assert (
        owner.client.put(
            q, json={"question": "Refined question?", "expected_version": 1}
        ).status_code
        == 200
    )
    assert (
        owner.client.put(
            f"{q}/hypotheses/{hypothesis['id']}",
            json={
                "statement": "Refined claim",
                "falsification": "Updated criterion",
                "expected_version": 1,
            },
        ).status_code
        == 200
    )
    doc = f"/api/v1/projects/{project}/papers/{paper['id']}"
    res = owner.client.post(
        f"{doc}/versions",
        content=text_pdf(),
        params={"filename": "updated.pdf"},
        headers={"Content-Type": "application/pdf"},
    )
    assert res.status_code == 202
    assert Worker().run_once()
    new = owner.client.put(
        plan, json={**payload, "method": "Measure twice", "expected_version": 1}
    ).json()
    assert new["plan_id"] == first["plan_id"] and new["id"] != first["id"]
    assert (
        new["question"] == "Refined question?"
        and new["hypotheses"][0]["statement"] == "Refined claim"
    )
    assert new["papers"][0]["version_id"] != first["papers"][0]["version_id"]
    get_engine().dispose()
    history = viewer.client.get(f"{plan}/versions/1")
    assert history.headers["cache-control"] == "private, no-store"
    assert history.json() == {**first, "papers": [{**first["papers"][0], "status": "superseded"}]}
    head = viewer.client.get(plan, params={"offset": 1, "limit": 1}).json()
    assert head["latest"] == new and head["versions"][0]["version_no"] == 1 and not head["has_more"]
    assert viewer.client.get(f"{plan}/versions/10").status_code == 404
    assert owner.client.delete(doc).status_code == 204
    assert viewer.client.get(f"{plan}/versions/1").json()["papers"][0]["status"] == "missing"
    assert (
        owner.client.patch(
            f"/api/v1/projects/{project}", json={"status": "archived", "expected_version": 1}
        ).status_code
        == 200
    )
    assert owner.client.put(plan, json={**payload, "expected_version": 2}).status_code == 409
    assert viewer.client.get(plan).status_code == 200


def test_concurrent_plan_creation_has_one_winner(owner):
    project = owner.new_project()["id"]
    questions = f"/api/v1/projects/{project}/research-questions"
    q = owner.client.post(questions, json={"question": "One question?"}).json()["id"]
    plan = f"{questions}/{q}/plan"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda title: (
                    owner.client.put(
                        plan,
                        json={
                            "title": title,
                            "method": "Method",
                            "validation": "Check",
                            "expected_version": 0,
                        },
                    ).status_code
                ),
                ["First", "Second"],
            )
        )
    assert sorted(results) == [200, 409]
    assert len(owner.client.get(plan).json()["versions"]) == 1
