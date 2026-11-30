"""S024: immutable manuscript, citation integrity and textual comparison."""

from concurrent.futures import ThreadPoolExecutor

from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf


def setup(owner):
    project = owner.new_project()["id"]
    qbase = f"/api/v1/projects/{project}/research-questions"
    question = owner.client.post(qbase, json={"question": "How to replicate?"}).json()["id"]
    return project, f"{qbase}/{question}"


def upload(owner, project):
    response = owner.upload(project, text_pdf())
    assert response.status_code == 202
    paper = response.json()
    path = f"/api/v1/projects/{project}/papers/{paper['id']}"
    version = paper["current_version"]["id"]
    assert Worker().run_once()
    block = owner.client.get(f"{path}/versions/{version}/blocks").json()["items"][0]
    return path, version, block


def test_manuscript_history_and_citation_scope(owner, outsider):
    project, question = setup(owner)
    base = f"{question}/manuscript"
    paper, version, block = upload(owner, project)
    other, _ = setup(owner)
    _, _, foreign = upload(owner, other)
    viewer = add_member(owner, "viewer")
    result = owner.client.put(
        f"{question}/plan",
        json={
            "title": "Plan",
            "method": "Measure",
            "validation": "Replicate",
            "expected_version": 0,
        },
    )
    assert result.status_code == 200
    cite = {"key": "source1", "block_id": block["id"]}
    payload = {
        "title": "Replication",
        "outline": "Methods",
        "draft": "Old draft [[cite:source1]]",
        "plan_version": 1,
        "citations": [cite],
        "expected_version": 0,
    }
    assert viewer.client.get(base).json() == {"latest": None, "versions": [], "has_more": False}
    assert viewer.client.put(base, json=payload).status_code == 403
    assert outsider.client.get(base).status_code == 404
    assert owner.client.get(base.replace(project, other)).status_code == 404
    assert owner.client.put(base, json={**payload, "plan_version": 2}).status_code == 404
    assert (
        owner.client.put(
            base, json={**payload, "citations": [{**cite, "block_id": foreign["id"]}]}
        ).status_code
        == 404
    )
    for invalid in (
        {"citations": []},
        {"citations": [cite, cite]},
        {"draft": "[[cite:source 1]]"},
        {"outline": "", "draft": "", "citations": []},
    ):
        assert owner.client.put(base, json={**payload, **invalid}).status_code == 422
    response = owner.client.put(base, json=payload)
    assert response.status_code == 200, response.text
    first = response.json()
    assert first["citations"][0]["status"] == "current"
    assert first["citations"][0]["version_id"] == version
    assert first["citations"][0]["content_hash"] == block["content_hash"]
    assert owner.client.put(base, json=payload).status_code == 409
    second = owner.client.put(
        base, json={**payload, "draft": "New draft [[cite:source1]]", "expected_version": 1}
    ).json()
    assert second["manuscript_id"] == first["manuscript_id"] and second["id"] != first["id"]
    page = viewer.client.get(base, params={"limit": 1}).json()
    assert page["latest"] == second and page["has_more"] and len(page["versions"]) == 1
    compare = viewer.client.get(f"{base}/compare?before=1&after=2")
    assert compare.headers["cache-control"] == "private, no-store"
    assert "-Old draft [[cite:source1]]" in compare.json()["lines"]
    assert "+New draft [[cite:source1]]" in compare.json()["lines"]
    assert viewer.client.get(f"{base}/compare?before=1&after=1").status_code == 422
    assert viewer.client.get(f"{base}/versions/1").json() == first
    assert owner.client.post(f"{paper}/versions/{version}/parse").status_code == 202
    assert Worker().run_once()
    assert (
        viewer.client.get(f"{base}/versions/1").json()["citations"][0]["status"]
        == "superseded_parse"
    )
    assert owner.client.put(base, json={**payload, "expected_version": 2}).status_code == 404
    assert (
        owner.client.post(
            f"{paper}/versions",
            content=text_pdf(),
            params={"filename": "new.pdf"},
            headers={"Content-Type": "application/pdf"},
        ).status_code
        == 202
    )
    assert Worker().run_once()
    assert (
        viewer.client.get(f"{base}/versions/1").json()["citations"][0]["status"]
        == "superseded_version"
    )
    assert owner.client.delete(paper).status_code == 204
    old = viewer.client.get(f"{base}/versions/1").json()
    assert old == {**first, "citations": [{**first["citations"][0], "status": "missing"}]}
    assert (
        owner.client.patch(
            f"/api/v1/projects/{project}", json={"status": "archived", "expected_version": 1}
        ).status_code
        == 200
    )
    assert owner.client.put(base, json={**payload, "expected_version": 2}).status_code == 409
    assert viewer.client.get(base).status_code == 200


def test_manuscript_concurrent_create_and_diff_cap(owner):
    _, question = setup(owner)
    base = f"{question}/manuscript"
    draft = "\n".join(f"original {i}" for i in range(510))
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(
            pool.map(
                lambda title: (
                    owner.client.put(
                        base,
                        json={
                            "title": title,
                            "draft": draft,
                            "expected_version": 0,
                        },
                    ).status_code
                ),
                ["First", "Second"],
            )
        )
    assert sorted(result) == [200, 409]
    assert (
        owner.client.put(
            base, json={"title": "Revised", "draft": "Different", "expected_version": 1}
        ).status_code
        == 200
    )
    result = owner.client.get(f"{base}/compare?before=1&after=2").json()
    assert result["truncated"] is True and len(result["lines"]) == 500
