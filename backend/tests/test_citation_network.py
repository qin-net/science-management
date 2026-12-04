"""Project-scoped OpenAlex citation edges against a loopback provider."""

import json

from researchos.config import get_settings
from tests.conftest import add_member
from tests.fake_upstream import Reply, default_openalex
from tests.pdf_samples import single_page_pdf


def import_root(owner, project):
    response = owner.client.post(
        f"/api/v1/projects/{project}/papers/import", json={"arxiv_id": "1706.03762"}
    )
    assert response.status_code == 201, response.text
    return f"/api/v1/projects/{project}/papers/{response.json()['id']}"


def test_network_has_verified_directions_and_only_public_parameters(owner, upstream):
    project = owner.new_project()["id"]
    paper = import_root(owner, project)
    private_title = "private title never sent to OpenAlex"
    edit = owner.client.patch(paper, json={"title": private_title})
    assert edit.status_code == 200, edit.text

    assert owner.client.get(paper).status_code == 200
    assert upstream.count("openalex") == 0
    network = owner.client.post(f"{paper}/citation-network")
    assert network.status_code == 200, network.text
    payload = network.json()
    assert payload["source"] == "openalex" and payload["status"] == "ok"
    assert payload["root"]["id"] == "W1001"
    assert payload["root"]["url"] == "https://openalex.org/W1001"
    assert payload["references"] == {
        "status": "ok", "count": 2, "total": 2, "truncated": False, "message": None,
    }
    assert payload["citations"]["count"] == payload["citations"]["total"] == 1
    assert payload["edges"] == [
        {"from": "W1001", "to": "W1002", "source": "openalex"},
        {"from": "W1001", "to": "W1003", "source": "openalex"},
        {"from": "W1004", "to": "W1001", "source": "openalex"},
    ]
    nodes = {node["id"]: node for node in payload["nodes"]}
    assert nodes["W1002"]["title"] == "Synthetic cited study" and nodes["W1002"]["year"] == 2016
    assert nodes["W1004"]["title"] == "Synthetic citing study" and nodes["W1004"]["year"] == 2024
    assert nodes["W1003"]["year"] is None
    anchor, *directions = upstream.seen["openalex"]
    assert anchor.path == "/openalex/works/doi:10.48550/arxiv.1706.03762"
    assert {request.query["filter"][0] for request in directions} == {
        "cites:W1001", "openalex:W1002|W1003",
    }
    assert all(request.query["per_page"] == ["20"] for request in directions)
    incoming = next(request for request in directions if request.query["filter"] == ["cites:W1001"])
    assert incoming.query["sort"] == ["publication_date:desc"]
    assert all(private_title not in request.request_line for request in [anchor, *directions])
    assert owner.client.post(f"{paper}/citation-network").json() == payload
    assert upstream.count("openalex") == 3


def test_invalid_permissions_and_identifiers_never_reach_upstream(owner, outsider, upstream):
    project = owner.new_project()["id"]
    paper = import_root(owner, project)
    assert outsider.client.post(f"{paper}/citation-network").status_code == 404
    viewer = add_member(owner, "viewer")
    assert viewer.client.post(f"{paper}/citation-network").status_code == 403
    different = owner.new_project()["id"]
    wrong_project = paper.replace(project, different)
    assert owner.client.post(f"{wrong_project}/citation-network").status_code == 404

    private = owner.upload(project, single_page_pdf("Unpublished private manuscript"))
    assert private.status_code == 202, private.text
    uri = f"/api/v1/projects/{project}/papers/{private.json()['id']}/citation-network"
    missing = owner.client.post(uri)
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "public_identifier_required"
    assert upstream.count("openalex") == 0


def test_network_reports_truncated_and_unusable_edges_and_preserves_verified_references(
    owner, upstream
):
    paper = import_root(owner, owner.new_project()["id"])

    def answer(request):
        filter_ = request.query.get("filter", [""])[0]
        if filter_ == "cites:W1001":
            return Reply(body=json.dumps({
                "meta": {"count": 52},
                "results": [
                    {
                        "id": "W1004", "title": "Verified citing document",
                        "referenced_works": ["W1001"],
                    },
                    {"id": "W2005", "title": "Unrelated", "referenced_works": ["W4002"]},
                    {"id": "W1004", "referenced_works": ["W1001"]},
                ],
            }))
        if filter_.startswith("openalex:"):
            return Reply(503)
        return default_openalex(request)

    upstream.set("openalex", answer)
    result = owner.client.post(f"{paper}/citation-network")
    assert result.status_code == 200, result.text
    report = result.json()
    assert report["citations"]["status"] == "partial"
    assert report["citations"]["truncated"] and report["citations"]["total"] == 52
    assert report["citations"]["count"] == 1
    assert report["references"]["status"] == "partial"
    assert report["references"]["count"] == 2
    nodes = {node["id"]: node for node in report["nodes"]}
    assert nodes["W1002"]["url"] == "https://openalex.org/W1002"
    assert nodes["W1002"]["title"] is None and "W2005" not in nodes
    assert len(report["edges"]) == 3


def test_anchor_mismatch_and_rate_limit_do_not_invent_network(owner, upstream, monkeypatch):
    paper = import_root(owner, owner.new_project()["id"])
    upstream.set("openalex", Reply(body='{"id":"W1234","doi":"https://doi.org/10.1234/other"}'))
    response = owner.client.post(f"{paper}/citation-network").json()
    assert response["status"] == "bad_response"
    assert response["root"] is None and not response["edges"]
    assert upstream.count("openalex") == 1

    upstream.set("openalex", Reply(429, "", {"Retry-After": "60"}))
    response = owner.client.post(f"{paper}/citation-network").json()
    assert response["status"] == "rate_limited" and not response["edges"]
    response = owner.client.post(f"{paper}/citation-network").json()
    assert response["status"] == "cooling_down" and not response["edges"]
    assert upstream.count("openalex") == 2

    monkeypatch.setattr(get_settings(), "search_user_per_minute", 4)
    rejected = owner.client.post(f"{paper}/citation-network")
    assert rejected.status_code == 429 and rejected.json()["error"]["code"] == "search_rate_limited"
    assert upstream.count("openalex") == 2
