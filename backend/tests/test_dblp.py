"""DBLP publication search against a local stand-in and the shared source gateway."""

import json

from researchos.config import get_settings
from researchos.literature.parsers import parse_dblp_search
from tests.fake_upstream import Reply
from tests.test_literature_search import ok, search


def test_dblp_is_opt_in_and_respects_limits_provenance_and_caching(owner, upstream):
    project = owner.new_project()["id"]
    defaults = ok(search(owner, project, query="default selection"))
    assert set(defaults["sources"]) == {"arxiv", "openalex", "crossref"}
    assert upstream.count("dblp") == 0

    args = {"query": "index-backed systems", "sources": ["dblp"], "limit": 2}
    data = ok(search(owner, project, **args))
    (request,) = upstream.seen["dblp"]
    assert request.path == "/dblp/search/publ/api"
    assert request.query == {
        "q": ["index-backed systems"],
        "format": ["json"],
        "h": ["2"],
        "c": ["0"],
    }
    assert "authorization" not in request.headers
    assert data["sources"]["dblp"]["total"] == 3
    assert data["sources"]["dblp"]["count"] == 2
    first, second = data["results"]
    assert first["title"] == "Synthetic DBLP lead."
    assert first["authors"] == ["Rui Chen", "A. García"] and first["year"] == 2023
    assert first["provenance"]["venue"] == "dblp" and first["venue"] == "Fixture Conf"
    assert first["landing_url"] == "https://dblp.org/rec/conf/fixture/ChenG23"
    assert first["open_access_url"] is None and first["citations"] == {}
    assert first["doi"] == "10.1038/nature14539"
    assert second["authors"] == ["R. Singh"] and second["doi"] is None
    assert second["landing_url"] == "https://dblp.org/rec/journals/fixture/Singh24"
    assert ok(search(owner, project, **args))["sources"]["dblp"]["cached"]
    assert upstream.count("dblp") == 1

    imported = owner.client.post(
        f"/api/v1/projects/{project}/papers/import", json={"doi": first["doi"]}
    )
    assert imported.status_code == 201, imported.text
    reviewed = ok(search(owner, project, **args))
    assert reviewed["results"][0]["in_project"] == imported.json()["id"]

    upstream.set(
        "crossref",
        Reply(body=json.dumps({
            "message": {
                "total-results": 1,
                "items": [{"DOI": first["doi"], "title": ["Crossref title"]}],
            },
        })),
    )
    mixed = ok(search(owner, project, **{**args, "sources": ["dblp", "crossref"]}))
    merged = [row for row in mixed["results"] if row["doi"] == first["doi"]]
    assert len(merged) == 1 and merged[0]["sources"] == ["crossref", "dblp"]
    assert merged[0]["title"] == "Crossref title"
    assert merged[0]["provenance"]["authors"] == "dblp"


def test_dblp_year_ranges_are_rejected_before_any_source_or_radar_watch(owner, upstream):
    project = owner.new_project()["id"]
    invalid = {"query": "systems", "sources": ["dblp", "crossref"], "year_to": 2024}
    rejected = search(owner, project, **invalid)
    assert rejected.status_code == 422
    assert "DBLP" in rejected.json()["error"]["message"]
    response = owner.client.post(f"/api/v1/projects/{project}/radar/watches", json=invalid)
    assert response.status_code == 422 and "DBLP" in response.json()["error"]["message"]
    assert upstream.count("dblp") == upstream.count("crossref") == 0


def test_dblp_requests_share_spacing_and_429_cooldown(owner, upstream, monkeypatch):
    project = owner.new_project()["id"]
    first = ok(search(owner, project, query="first batch", sources=["dblp"]))
    assert first["sources"]["dblp"]["status"] == "ok"
    monkeypatch.setattr(get_settings(), "search_max_wait_seconds", 0.01)
    throttled = ok(search(owner, project, query="another batch", sources=["dblp"]))
    assert throttled["sources"]["dblp"]["status"] == "throttled" and upstream.count("dblp") == 1

    monkeypatch.setattr(get_settings(), "search_max_wait_seconds", 5.0)
    upstream.set("dblp", Reply(429, "", {"Retry-After": "20"}))
    mixed = ok(search(owner, project, query="mixed batch", sources=["dblp", "openalex"]))
    assert mixed["outcome"] == "partial" and mixed["results"]
    assert mixed["sources"]["dblp"]["status"] == "rate_limited"
    assert mixed["sources"]["dblp"]["retry_after"] == 20
    assert upstream.seen["dblp"][1].started - upstream.seen["dblp"][0].started >= 1.99
    cooled = ok(search(owner, project, query="cooldown batch", sources=["dblp"]))
    assert cooled["sources"]["dblp"]["status"] == "cooling_down" and upstream.count("dblp") == 2


def test_dblp_empty_results_and_unsafe_record_links():
    empty = {"result": {"hits": {"@total": "0"}}}
    assert parse_dblp_search(json.dumps(empty).encode(), 25) == ([], 0)
    hit = {"info": {"key": "conf/../../other", "url": "https://outside.invalid", "title": "T"}}
    singleton = {"result": {"hits": {"@total": 1, "hit": hit}}}
    records, total = parse_dblp_search(json.dumps(singleton).encode(), 1)
    assert total == 1 and len(records) == 1 and records[0].landing_url is None
