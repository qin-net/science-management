"""On-demand related research against the loopback OpenAlex fixture (specs/related-research)."""

import json

from researchos.literature.related_research import public_identifier
from tests.conftest import add_member
from tests.fake_upstream import Reply, default_openalex
from tests.pdf_samples import single_page_pdf

ROOT_DOI = "10.1038/nature14539"


def import_root(owner, project) -> str:
    response = owner.client.post(
        f"/api/v1/projects/{project}/papers/import", json={"doi": ROOT_DOI}
    )
    assert response.status_code == 201, response.text
    return f"/api/v1/projects/{project}/papers/{response.json()['id']}"


def related(account, paper: str):
    return account.client.get(f"{paper}/related-research")


def test_public_identifier_prefers_doi_then_openalex_id():
    assert public_identifier("https://doi.org/10.1234/ABC", None) == ("doi", "10.1234/abc")
    assert public_identifier(None, {"openalex_id": "W123"}) == ("openalex", "W123")
    assert public_identifier(None, {"landing_url": "https://openalex.org/W456"}) == (
        "openalex", "W456"
    )
    assert public_identifier(None, {}) is None
    assert public_identifier("not-a-doi", {"landing_url": "https://example.org/W1"}) is None


def test_buckets_reasons_dedupe_and_only_public_parameters(owner, upstream):
    project = owner.new_project()["id"]
    paper = import_root(owner, project)
    private_title = "private title never sent to OpenAlex"
    edit = owner.client.patch(paper, json={"title": private_title})
    assert edit.status_code == 200, edit.text
    assert upstream.count("openalex") == 0

    response = related(owner, paper)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["source"] == "openalex" and payload["status"] == "ok"
    assert payload["limit"] == 10
    assert payload["root"] == {
        "id": "W1001",
        "title": "Synthetic root study",
        "doi": ROOT_DOI,
        "author_ids": ["A1001", "A1002"],
        "topic": {"id": "T10001", "name": "Deep learning"},
        "url": "https://openalex.org/W1001",
    }

    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert list(by_key) == ["same_author", "same_topic", "key_reference"]
    assert by_key["same_author"]["label"] == "同作者其他论文"
    assert by_key["same_author"]["count"] == 2
    assert by_key["same_author"]["total"] == 25
    assert by_key["same_author"]["fetched"] == 4  # the duplicate W2001 is collapsed
    assert by_key["same_author"]["truncated"] is True
    assert [item["openalex_id"] for item in by_key["same_author"]["items"]] == ["W2001", "W2002"]
    assert by_key["same_topic"]["count"] == 2 and by_key["same_topic"]["truncated"] is False
    assert [item["openalex_id"] for item in by_key["same_topic"]["items"]] == ["W2003", "W2001"]
    assert [item["openalex_id"] for item in by_key["key_reference"]["items"]] == [
        "W3002", "W2003", "W3001", "W3003",
    ]

    items = {item["openalex_id"]: item for item in payload["items"]}
    assert list(items) == ["W2001", "W2002", "W2003", "W3002", "W3001", "W3003"]
    assert "W1001" not in items
    assert "W2004" not in items  # same display name, different OpenAlex author ID
    assert items["W2001"]["buckets"] == ["same_author", "same_topic"]
    assert items["W2001"]["reasons"] == [
        "同一作者（Jane Doe）", "同主题：Deep learning", "被引 50 次",
    ]
    assert items["W2002"]["year"] is None and items["W2002"]["doi"] is None
    assert items["W2002"]["reasons"] == ["同一作者（John Roe）", "被引 10 次"]
    assert items["W2003"]["buckets"] == ["same_topic", "key_reference"]
    assert items["W2003"]["reasons"] == [
        "同主题：Deep learning", "关键参考文献", "被引 500 次",
    ]
    assert items["W3001"]["authors"] == ["Reference Author A"]
    assert items["W3002"]["venue"] == "Venue B"
    assert items["W3003"]["cited_by_count"] == 20

    seen = upstream.seen["openalex"]
    assert [request.path for request in seen] == [
        "/openalex/works/doi:10.1038/nature14539",
        "/openalex/works",
        "/openalex/works",
        "/openalex/works",
    ]
    filters = [request.query["filter"][0] for request in seen[1:]]
    assert filters == [
        "authorships.author.id:A1001|A1002",
        "primary_topic.id:T10001",
        "openalex:W3001|W3002|W3003|W2003",
    ]
    for request in seen[1:]:
        assert request.query["per_page"] == ["10"]
        assert request.query["sort"] == ["cited_by_count:desc"]
        assert "authorships" in request.query["select"][0]
        assert private_title not in request.request_line
        assert "Jane" not in request.request_line and "John" not in request.request_line

    assert related(owner, paper).json() == payload
    assert upstream.count("openalex") == 4  # the second call is served from the source cache


def test_missing_identifier_and_permissions_never_reach_upstream(owner, outsider, upstream):
    project = owner.new_project()["id"]
    paper = import_root(owner, project)
    uri = f"{paper}/related-research"

    assert outsider.client.get(uri).status_code == 404
    different = owner.new_project()["id"]
    other = owner.client.get(paper.replace(project, different) + "/related-research")
    assert other.status_code == 404

    private = owner.upload(project, single_page_pdf("Unpublished private manuscript"))
    assert private.status_code == 202, private.text
    missing = owner.client.get(
        f"/api/v1/projects/{project}/papers/{private.json()['id']}/related-research"
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "public_identifier_required"

    arxiv_only = owner.client.post(
        f"/api/v1/projects/{project}/papers/import", json={"arxiv_id": "1706.03762"}
    )
    assert arxiv_only.status_code == 201, arxiv_only.text
    no_doi = owner.client.get(
        f"/api/v1/projects/{project}/papers/{arxiv_only.json()['id']}/related-research"
    )
    assert no_doi.status_code == 422
    assert no_doi.json()["error"]["code"] == "public_identifier_required"
    assert upstream.count("openalex") == 0

    viewer = add_member(owner, "viewer")
    assert viewer.client.get(uri).status_code == 200
    assert upstream.count("openalex") == 4


def test_bucket_failures_are_independent_and_truncation_is_reported(owner, upstream):
    paper = import_root(owner, owner.new_project()["id"])

    def answer(request):
        filter_ = request.query.get("filter", [""])[0]
        if filter_.startswith("authorships.author.id:"):
            return Reply(503, "down")
        if filter_ == "primary_topic.id:T10001":
            return Reply(body=json.dumps({
                "meta": {"count": 40},
                "results": [{
                    "id": "https://openalex.org/W2003",
                    "title": "Top topic paper",
                    "publication_year": 2021,
                    "cited_by_count": 500,
                    "authorships": [
                        {"author": {"id": "https://openalex.org/A9003",
                                    "display_name": "Topic Author"}}
                    ],
                    "primary_topic": {
                        "id": "https://openalex.org/T10001",
                        "display_name": "Deep learning",
                    },
                }],
            }))
        if filter_.startswith("openalex:"):
            return Reply(body="{not json")
        return default_openalex(request)

    upstream.set("openalex", answer)
    payload = related(owner, paper).json()
    assert payload["status"] == "ok" and payload["root"]["id"] == "W1001"
    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert by_key["same_author"]["status"] == "unavailable"
    assert by_key["same_author"]["items"] == [] and by_key["same_author"]["count"] == 0
    assert by_key["same_topic"]["status"] == "ok"
    assert by_key["same_topic"]["total"] == 40 and by_key["same_topic"]["truncated"] is True
    assert by_key["same_topic"]["count"] == 1
    assert by_key["key_reference"]["status"] == "bad_response"
    assert by_key["key_reference"]["items"] == []
    assert [item["openalex_id"] for item in payload["items"]] == ["W2003"]


def test_anchor_mismatch_and_rate_limit_do_not_invent_candidates(owner, upstream):
    paper = import_root(owner, owner.new_project()["id"])
    upstream.set("openalex", Reply(body='{"id":"W1234","doi":"https://doi.org/10.1234/other"}'))
    payload = related(owner, paper).json()
    assert payload["status"] == "bad_response"
    assert payload["root"] is None and payload["items"] == [] and payload["buckets"] == []
    assert upstream.count("openalex") == 1

    upstream.set("openalex", Reply(429, "", {"Retry-After": "60"}))
    payload = related(owner, paper).json()
    assert payload["status"] == "rate_limited" and payload["root"] is None
    payload = related(owner, paper).json()
    assert payload["status"] == "cooling_down" and payload["root"] is None
    assert upstream.count("openalex") == 2
