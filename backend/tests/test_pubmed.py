"""PubMed contract over the gated literature search and a local NCBI stand-in."""

import json

import pytest

from researchos.config import get_settings
from researchos.literature import sources
from researchos.literature.parsers import parse_pubmed_ids
from researchos.literature.types import BadResponse
from tests.fake_upstream import Reply, default_pubmed
from tests.test_literature_search import ok, search


def test_pubmed_is_opt_in_and_preserves_search_order_provenance_and_doi_import(owner, upstream):
    project = owner.new_project()["id"]
    defaults = ok(search(owner, project, query="default sources only", limit=2))
    assert set(defaults["sources"]) == {"arxiv", "openalex", "crossref"}
    assert upstream.count("pubmed") == 0

    args = {
        "query": "outcomes assessment",
        "sources": ["pubmed"],
        "limit": 2,
        "year_from": 2018,
        "year_to": 2021,
    }
    data = ok(search(owner, project, **args))
    esearch, esummary = upstream.seen["pubmed"]
    assert esearch.path.endswith("/esearch.fcgi") and esummary.path.endswith("/esummary.fcgi")
    assert esearch.query["db"] == ["pubmed"] and esearch.query["term"] == ["outcomes assessment"]
    assert esearch.query["sort"] == ["relevance"] and esearch.query["retmax"] == ["2"]
    assert esearch.query["datetype"] == ["pdat"]
    assert esearch.query["mindate"] == ["2018/01/01"] and esearch.query["maxdate"] == ["2021/12/31"]
    assert esummary.query["id"] == ["90000002,90000001"]
    assert esummary.started - esearch.started >= sources.PUBMED_SPACING - 0.01
    assert data["sources"]["pubmed"]["total"] == 3
    first, second = data["results"]
    assert first["title"] == "Synthetic PubMed lead" and first["doi"] == "10.1038/nature14539"
    assert first["sources"] == ["pubmed"] and first["provenance"]["doi"] == "pubmed"
    assert first["year"] == 2020 and first["authors"] == ["Example AB"]
    assert first["landing_url"] == "https://pubmed.ncbi.nlm.nih.gov/90000002/"
    assert first["pmid"] == "90000002" and first["pmcid"] == "PMC90000002"
    assert first["provenance"]["pmid"] == first["provenance"]["pmcid"] == "pubmed"
    assert second["title"] == "Synthetic secondary PubMed record" and not second["doi"]
    assert second["pmid"] == "90000001" and "pmcid" not in second
    assert "abstract" in second["missing"] and not second["citations"]
    assert ok(search(owner, project, **args))["sources"]["pubmed"]["cached"] is True
    assert upstream.count("pubmed") == 2

    imported = owner.client.post(
        f"/api/v1/projects/{project}/papers/import", json={"doi": first["doi"]}
    )
    assert imported.status_code == 201, imported.text
    assert imported.json()["doi"] == first["doi"]

    upstream.set(
        "crossref",
        Reply(body=json.dumps({
            "message": {
                "total-results": 1,
                "items": [{"DOI": first["doi"], "title": ["Matching Crossref title"]}],
            },
        })),
    )
    mixed = ok(search(owner, project, **{**args, "sources": ["pubmed", "crossref"]}))
    matches = [row for row in mixed["results"] if row["doi"] == first["doi"]]
    assert len(matches) == 1
    assert matches[0]["sources"] == ["crossref", "pubmed"]
    assert matches[0]["title"] == "Matching Crossref title"
    assert matches[0]["provenance"]["authors"] == "pubmed"
    assert matches[0]["pmid"] == first["pmid"] and matches[0]["pmcid"] == first["pmcid"]
    assert matches[0]["provenance"]["pmid"] == matches[0]["provenance"]["pmcid"] == "pubmed"
    assert matches[0]["in_project"] == imported.json()["id"]


def test_empty_search_skips_summary_and_second_stage_429_cools_down_pubmed(owner, upstream):
    project = owner.new_project()["id"]
    upstream.set("pubmed", Reply(body='{"esearchresult":{"count":"0","idlist":[]}}'))
    empty = ok(search(owner, project, query="empty", sources=["pubmed"], limit=2))
    assert empty["outcome"] == "no_match" and upstream.count("pubmed") == 1
    assert empty["sources"]["pubmed"]["total"] == 0

    def summary_rate_limited(seen):
        if seen.path.endswith("/esummary.fcgi"):
            return Reply(429, "", {"Retry-After": "60"})
        return default_pubmed(seen)

    upstream.set("pubmed", summary_rate_limited)
    mixed = ok(search(owner, project, query="mixed", sources=["pubmed", "openalex"], limit=2))
    assert mixed["outcome"] == "partial" and mixed["results"]
    assert mixed["sources"]["pubmed"]["status"] == "rate_limited"
    assert upstream.count("pubmed") == 3
    cooled = ok(search(owner, project, query="next", sources=["pubmed"], limit=2))
    assert cooled["sources"]["pubmed"]["status"] == "cooling_down"
    assert upstream.count("pubmed") == 3


def test_pubmed_uses_one_timeout_budget_for_both_requests(owner, upstream, monkeypatch):
    monkeypatch.setattr(get_settings(), "search_source_timeout_seconds", 1)
    project = owner.new_project()["id"]

    def slow_stages(seen):
        response = default_pubmed(seen)
        response.delay = 0.7 if seen.path.endswith("/esearch.fcgi") else 0.8
        return response

    upstream.set("pubmed", slow_stages)
    data = ok(search(owner, project, query="slow", sources=["pubmed"], limit=2))
    assert data["sources"]["pubmed"]["status"] == "timeout"
    assert upstream.count("pubmed") == 1  # the required delay will not fit the remaining budget


@pytest.mark.parametrize("ids", [["90000001,123"], ["90000001", "90000002"]])
def test_pubmed_does_not_forward_malformed_or_excess_ids(ids):
    body = json.dumps({"esearchresult": {"count": "2", "idlist": ids}}).encode()
    with pytest.raises(BadResponse, match="invalid PMIDs"):
        parse_pubmed_ids(body, limit=1)
