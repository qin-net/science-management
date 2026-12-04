"""WRITE-08: DOI verification against the Crossref-shaped fixture."""

from tests.conftest import add_member
from tests.fake_upstream import Reply
from tests.pdf_samples import text_pdf


def upload(owner, project):
    response = owner.upload(project, text_pdf())
    assert response.status_code == 202, response.text
    return response.json()


def patch(owner, project, paper, **values):
    response = owner.client.patch(
        f"/api/v1/projects/{project}/papers/{paper['id']}", json=values
    )
    assert response.status_code == 200, response.text
    return response.json()


def verify(account, project, paper):
    return account.client.post(
        f"/api/v1/projects/{project}/papers/{paper['id']}/verify-doi"
    )


def test_verified_mismatch_and_missing_doi(owner, outsider):
    project = owner.new_project()["id"]
    paper = upload(owner, project)
    no_doi = verify(owner, project, paper)
    assert no_doi.status_code == 422
    assert no_doi.json()["error"]["code"] == "no_doi"

    paper = patch(
        owner,
        project,
        paper,
        doi="https://doi.org/10.1038/NATURE14539",
        title="Deep learning",
        year=2015,
    )
    viewer = add_member(owner, "viewer")
    assert verify(viewer, project, paper).status_code == 403
    assert verify(outsider, project, paper).status_code == 404

    response = verify(owner, project, paper)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "verified"
    assert body["doi"] == "10.1038/nature14539"
    checked = {item["field"]: item for item in body["checked"]}
    assert checked["doi"]["match"] is True
    assert checked["title"]["actual"] == "Deep learning"
    assert checked["title"]["match"] is True
    assert checked["year"] == {
        "field": "year", "expected": "2015", "actual": "2015", "match": True,
    }

    paper = patch(owner, project, paper, title="A different title")
    mismatch = verify(owner, project, paper).json()
    assert mismatch["status"] == "mismatch"
    assert {item["field"]: item for item in mismatch["checked"]}["title"]["match"] is False


def test_not_found_and_unavailable_never_invent_metadata(owner, upstream):
    project = owner.new_project()["id"]
    paper = upload(owner, project)
    paper = patch(owner, project, paper, doi="10.9999/not-registered")

    missing = verify(owner, project, paper)
    assert missing.status_code == 200
    assert missing.json() == {
        "paper_id": paper["id"],
        "doi": "10.9999/not-registered",
        "status": "not_found",
        "checked": [],
        "message": "Crossref 没有登记这个 DOI。",
    }

    upstream.set("crossref", Reply(drop=True))
    unavailable = verify(owner, project, paper)
    assert unavailable.status_code == 200
    body = unavailable.json()
    assert body["status"] == "unavailable"
    assert body["checked"] == []
    assert "Crossref" in body["message"]
