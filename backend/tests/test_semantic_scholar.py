"""Contract coverage for opt-in Graph API queries over the shared literature gateway."""

import json

import pytest
from pydantic import SecretStr

from researchos.config import get_settings
from researchos.literature import gateway, service
from researchos.literature.parsers import parse_semantic_scholar_search
from researchos.literature.sources import SEMANTIC_SCHOLAR_FIELDS, build_search
from researchos.literature.types import BadResponse
from tests.fake_upstream import Reply
from tests.test_literature_search import ok, search

SOURCE = "semantic_scholar"
LEAD_URL = (
    "https://www.semanticscholar.org/paper/"
    "aabbcc00112233445566778899aabbccddeeff00?utm_source=api"
)


def test_scholar_defaults_opt_in_metadata_doi_import_and_cache(owner, upstream):
    project = owner.new_project()["id"]
    defaults = ok(search(owner, project, query="default sources"))
    assert list(defaults["sources"]) == ["arxiv", "openalex", "crossref"]
    assert upstream.count(SOURCE) == 0

    args = {
        "query": "metadata ranking",
        "sources": [SOURCE],
        "limit": 2,
        "year_from": 2018,
        "year_to": 2020,
    }
    result = ok(search(owner, project, **args))
    (request,) = upstream.seen[SOURCE]
    assert request.path == "/semantic_scholar/graph/v1/paper/search"
    assert request.query == {
        "query": ["metadata ranking"],
        "limit": ["2"],
        "fields": [SEMANTIC_SCHOLAR_FIELDS],
        "year": ["2018-2020"],
    }
    assert "x-api-key" not in request.headers
    assert result["sources"][SOURCE]["total"] == 3
    lead, preprint = result["results"]
    assert lead["landing_url"] == LEAD_URL
    assert lead["authors"] == ["Dana Chen", "Marta Silva"]
    assert lead["doi"] == "10.1038/nature14539"
    assert lead["citations"] == {SOURCE: 19} and preprint["citations"] == {SOURCE: 0}
    assert lead["provenance"]["venue"] == SOURCE
    assert preprint["arxiv_id"] == "1706.03762"
    assert lead["abstract"] is None and lead["open_access_url"] is None
    assert ok(search(owner, project, **args))["sources"][SOURCE]["cached"]
    assert upstream.count(SOURCE) == 1

    imported = owner.client.post(
        f"/api/v1/projects/{project}/papers/import", json={"doi": lead["doi"]}
    )
    assert imported.status_code == 201, imported.text
    upstream.set(
        "crossref",
        Reply(body=json.dumps({
            "message": {
                "total-results": 1,
                "items": [{
                    "DOI": lead["doi"], "title": ["Preferred title"], "is-referenced-by-count": 7,
                }],
            },
        })),
    )
    mixed = ok(search(owner, project, **{**args, "sources": [SOURCE, "crossref"]}))
    (merged,) = [row for row in mixed["results"] if row["doi"] == lead["doi"]]
    assert merged["sources"] == ["crossref", SOURCE]
    assert merged["title"] == "Preferred title" and merged["provenance"]["authors"] == SOURCE
    assert merged["citations"] == {"crossref": 7, SOURCE: 19}
    assert merged["in_project"] == imported.json()["id"]


@pytest.mark.parametrize(
    ("start", "end", "year"),
    [(None, None, None), (2020, 2020, "2020"), (2020, None, "2020-"), (None, 2020, "-2020")],
)
def test_scholar_year_parameter(start, end, year):
    request = build_search(get_settings(), SOURCE, "ranking", 5, start, end)
    assert request.params.get("year") == year


def test_scholar_api_key_is_header_only_and_upstream_error_is_redacted(
    owner, upstream, monkeypatch, caplog
):
    key = "fake-scholar-key-do-not-emit"
    monkeypatch.setattr(get_settings(), "semantic_scholar_api_key", SecretStr(key))
    upstream.set(SOURCE, Reply(400, json.dumps({"error": key})))
    project = owner.new_project()["id"]
    response = search(owner, project, query="rejected", sources=[SOURCE, "crossref"])
    view = ok(response)["sources"][SOURCE]
    assert view["status"] == "bad_request"
    # The upstream explanation is kept (spec 002 F7) but any credential in it is redacted.
    assert "拒绝了请求" in view["message"] and "[redacted]" in view["message"]
    (request,) = upstream.seen[SOURCE]
    assert request.headers["x-api-key"] == key
    assert key not in request.request_line
    assert key not in response.text and key not in caplog.text
    assert "x-api-key" not in upstream.seen["crossref"][0].headers


def test_scholar_spacing_and_429_preserve_other_sources(owner, upstream):
    project = owner.new_project()["id"]
    upstream.set(SOURCE, Reply(body='{"total":0,"data":[]}'))
    empty = ok(search(owner, project, query="empty search", sources=[SOURCE]))
    assert empty["outcome"] == "no_match"
    upstream.set(SOURCE, Reply(429, "", {"Retry-After": "30"}))
    partial = ok(search(owner, project, query="mixed", sources=[SOURCE, "crossref"]))
    assert partial["outcome"] == "partial" and partial["results"]
    assert partial["sources"][SOURCE]["status"] == "rate_limited"
    first, second = upstream.seen[SOURCE]
    assert second.started - first.started >= gateway.SEMANTIC_SCHOLAR_INTERVAL - 0.02
    blocked = ok(search(owner, project, query="follow-up", sources=[SOURCE]))
    assert blocked["sources"][SOURCE]["status"] == "cooling_down"
    assert upstream.count(SOURCE) == 2


def test_scholar_results_stay_inside_service_for_remote_reranking(owner, upstream, monkeypatch):
    def reject_remote(*args):
        pytest.fail("Semantic Scholar results reached a remote ranking service")

    monkeypatch.setattr(service.embedding, "rerank", reject_remote)
    project = owner.new_project()["id"]
    response = search(owner, project, query="service-only", sources=[SOURCE], remote_semantic=True)
    assert ok(response)["sources"][SOURCE]["status"] == "ok"


def test_scholar_rejects_unusable_identifiers():
    with pytest.raises(BadResponse, match="no usable publication records"):
        parse_semantic_scholar_search(b'{"total":1,"data":[{"paperId":"javascript:alert(1)"}]}', 1)


def test_scholar_zero_total_accepts_absent_data():
    assert parse_semantic_scholar_search(b'{"total":0,"offset":0}', 1) == ([], 0)
