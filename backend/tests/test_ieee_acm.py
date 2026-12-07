"""IEEE Xplore (Metadata API) and the ACM Digital Library view over Crossref.

The IEEE key is absent in the default test environment, which is the state the browser also
sees. Successful IEEE queries use the local fake upstream; no real key or network is involved.
The ACM source is a Crossref filter for DOI prefix 10.1145 and never touches an ACM page.
"""

import json
import logging

import pytest
from pydantic import SecretStr

from researchos.config import get_settings
from researchos.literature.parsers import parse_acm_search, parse_ieee_search
from researchos.literature.sources import ACM_DOI_PREFIX, build_search
from researchos.literature.types import BadResponse
from tests.fake_upstream import Reply
from tests.test_literature_search import ok, search

IEEE_KEY = "fake-ieee-key-for-tests-only"
ACM_DOI = "10.1145/3571234.3571235"


def _with_key(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "ieee_api_key", SecretStr(IEEE_KEY))


# --- IEEE Xplore -------------------------------------------------------------------


def test_ieee_is_opt_in_and_a_missing_key_is_explicit_without_network(owner, upstream):
    project = owner.new_project()["id"]
    defaults = ok(search(owner, project, query="default sources"))
    assert set(defaults["sources"]) == {"arxiv", "openalex", "crossref"}
    assert upstream.count("ieee") == 0

    data = ok(search(owner, project, query="ieee without a key", sources=["ieee"]))
    view = data["sources"]["ieee"]
    assert view["status"] == "unavailable"
    assert view["reason"] == "ieee_api_key_missing"
    assert "IEEE Xplore API key" in view["message"]
    assert view["count"] == 0 and view["total"] is None
    assert data["outcome"] == "all_failed" and data["results"] == []
    assert upstream.count("ieee") == 0


def test_ieee_metadata_query_normalises_results_request_and_cache(owner, upstream, monkeypatch):
    _with_key(monkeypatch)
    project = owner.new_project()["id"]
    args = {
        "query": "photonics metadata",
        "sources": ["ieee"],
        "limit": 2,
        "year_from": 2018,
        "year_to": 2020,
    }
    data = ok(search(owner, project, **args))
    (request,) = upstream.seen["ieee"]
    assert request.path == "/ieee/api/v1/search/articles"
    assert request.query == {
        "apikey": [IEEE_KEY],
        "format": ["json"],
        "querytext": ["photonics metadata"],
        "max_records": ["2"],
        "start_record": ["1"],
        "start_year": ["2018"],
        "end_year": ["2020"],
    }
    assert data["sources"]["ieee"]["status"] == "ok"
    assert data["sources"]["ieee"]["total"] == 2 and data["sources"]["ieee"]["count"] == 2
    lead, journal = data["results"]
    assert lead["title"] == "Synthetic IEEE lead"
    assert lead["authors"] == ["Ada Lovelace", "Grace Hopper"]
    assert lead["year"] == 2020
    assert lead["venue"] == "IEEE Fixture Conference"
    assert lead["doi"] == "10.1109/fixture.2020.90000001"
    assert lead["ieee_id"] == "90000001"
    assert lead["landing_url"] == "https://ieeexplore.ieee.org/document/90000001/"
    assert lead["abstract"] == "A synthetic IEEE abstract."
    # Xplore gives a stamped PDF link, but that is not evidence of open access.
    assert lead["open_access_url"] is None
    assert lead["provenance"]["title"] == "ieee" and lead["sources"] == ["ieee"]
    assert journal["ieee_id"] == "90000002" and journal["authors"] == ["Rui Chen"]

    cached = ok(search(owner, project, **args))
    assert cached["sources"]["ieee"]["cached"] is True
    assert upstream.count("ieee") == 1


def test_ieee_key_does_not_leak_into_responses_or_logs(owner, upstream, monkeypatch, caplog):
    _with_key(monkeypatch)
    caplog.set_level(logging.DEBUG)
    response = search(owner, owner.new_project()["id"], query="secret scan", sources=["ieee"])
    assert ok(response)["sources"]["ieee"]["status"] == "ok"
    assert IEEE_KEY not in response.text
    assert IEEE_KEY not in caplog.text
    # The API contract puts the credential in the query string, so this is the unavoidable
    # copy that never reaches a log line or a response.
    assert IEEE_KEY in upstream.seen["ieee"][0].request_line


@pytest.mark.parametrize("status", [401, 403])
def test_ieee_invalid_key_is_unauthorized_and_not_retried(owner, upstream, monkeypatch, status):
    _with_key(monkeypatch)
    upstream.set("ieee", Reply(status, "unauthorized"))
    project = owner.new_project()["id"]
    data = ok(search(owner, project, query=f"rejected {status}", sources=["ieee", "crossref"]))
    view = data["sources"]["ieee"]
    assert view["status"] == "unauthorized"
    assert view["reason"] == "ieee_api_key_invalid"
    assert "API key" in view["message"]
    assert upstream.count("ieee") == 1  # no retry
    assert data["outcome"] == "partial" and data["results"]


def test_ieee_429_sets_a_cooldown_and_keeps_other_results(owner, upstream, monkeypatch):
    _with_key(monkeypatch)
    upstream.set("ieee", Reply(429, "", {"Retry-After": "30"}))
    project = owner.new_project()["id"]
    data = ok(search(owner, project, query="limited", sources=["ieee", "crossref"]))
    assert data["sources"]["ieee"]["status"] == "rate_limited"
    assert data["sources"]["ieee"]["retry_after"] == 30
    assert data["outcome"] == "partial" and data["results"]
    assert upstream.count("ieee") == 1  # a 429 is not retried

    cooled = ok(search(owner, project, query="cooled", sources=["ieee"]))
    assert cooled["sources"]["ieee"]["status"] == "cooling_down"
    assert cooled["sources"]["ieee"]["until"]
    assert upstream.count("ieee") == 1


def test_ieee_timeout_retries_once_and_does_not_crash(owner, upstream, monkeypatch):
    _with_key(monkeypatch)
    upstream.set("ieee", Reply(delay=5))
    data = ok(search(owner, owner.new_project()["id"], query="slow", sources=["ieee"]))
    assert data["sources"]["ieee"]["status"] == "timeout"
    assert data["sources"]["ieee"]["count"] == 0
    assert upstream.count("ieee") == 2  # one retry, like sibling connectors
    assert data["outcome"] == "all_failed" and data["results"] == []


@pytest.mark.parametrize(
    "reply",
    [
        Reply(body="{not json", headers={"Content-Type": "application/json"}),
        Reply(body='{"total_records": 2}', headers={"Content-Type": "application/json"}),
        Reply(body='{"total_records": 2, "articles": []}'),
        Reply(
            body='{"total_records": 1, "articles": '
            '[{"article_number": "90000001"}, {"article_number": "90000002"}]}'
        ),
        Reply(body='{"total_records": 1, "articles": [{"abstract": "no identifier"}]}'),
        Reply(200, "<xml>not the requested JSON</xml>"),
    ],
)
def test_ieee_malformed_responses_are_bad_response_not_500(owner, upstream, monkeypatch, reply):
    _with_key(monkeypatch)
    upstream.set("ieee", reply)
    project = owner.new_project()["id"]
    data = ok(search(owner, project, query="malformed", sources=["ieee", "crossref"]))
    assert data["sources"]["ieee"]["status"] == "bad_response"
    assert data["sources"]["ieee"]["count"] == 0
    assert data["outcome"] == "partial" and data["results"]


def test_ieee_request_needs_a_key_and_year_parameters_are_optional(monkeypatch):
    monkeypatch.setattr(get_settings(), "ieee_api_key", SecretStr(""))
    assert build_search(get_settings(), "ieee", "anything", 5, None, None) is None
    _with_key(monkeypatch)
    single = build_search(get_settings(), "ieee", "anything", 5, 2020, 2020)
    assert single is not None
    assert single.params["start_year"] == 2020 and single.params["end_year"] == 2020


def test_ieee_parser_accepts_empty_and_rejects_unusable_documents():
    assert parse_ieee_search(b'{"total_records": 0, "articles": []}', 25) == ([], 0)
    with pytest.raises(BadResponse):
        parse_ieee_search(b"{not json", 25)
    with pytest.raises(BadResponse, match="no usable"):
        parse_ieee_search(b'{"total_records": 1, "articles": [{"article_number": "x"}]}', 25)


def test_ieee_parser_rejects_contradictory_total_record_counts():
    # A positive count with no rows, and more rows than the claimed total, are both
    # contradictions rather than plausible empty/partial results.
    with pytest.raises(BadResponse, match="positive result count"):
        parse_ieee_search(b'{"total_records": 2, "articles": []}', 25)
    with pytest.raises(BadResponse, match="inconsistent"):
        parse_ieee_search(
            b'{"total_records": 1, "articles": '
            b'[{"article_number": "90000001"}, {"article_number": "90000002"}]}',
            25,
        )


# --- ACM Digital Library view ------------------------------------------------------


def test_acm_view_is_opt_in_and_only_returns_10_1145_records(owner, upstream):
    project = owner.new_project()["id"]
    defaults = ok(search(owner, project, query="default sources"))
    assert set(defaults["sources"]) == {"arxiv", "openalex", "crossref"}
    assert upstream.count("acm") == 0

    args = {
        "query": "acm metadata",
        "sources": ["acm"],
        "limit": 2,
        "year_from": 2020,
        "year_to": 2023,
    }
    data = ok(search(owner, project, **args))
    (request,) = upstream.seen["acm"]
    assert request.path == "/acm/works"
    assert request.query["query.bibliographic"] == ["acm metadata"]
    assert request.query["filter"] == [
        f"prefix:{ACM_DOI_PREFIX.rstrip('/')},from-pub-date:2020,until-pub-date:2023"
    ]
    assert request.query["rows"] == ["2"]
    view = data["sources"]["acm"]
    assert view["status"] == "ok" and view["count"] == 2 and view["total"] == 2
    assert all(row["doi"].startswith(ACM_DOI_PREFIX) for row in data["results"])
    assert all(row["sources"] == ["acm"] for row in data["results"])
    lead = data["results"][0]
    assert lead["title"] == "Synthetic ACM lead"
    assert lead["authors"] == ["Dana Chen", "Marta Silva"]
    assert lead["venue"] == "ACM Fixture Conference"
    assert lead["abstract"] == "A synthetic ACM abstract."
    assert lead["citations"] == {"acm": 12}
    assert lead["provenance"]["title"] == "acm"
    assert "A record outside the ACM prefix" not in json.dumps(data)

    cached = ok(search(owner, project, **args))
    assert cached["sources"]["acm"]["cached"] is True
    assert upstream.count("acm") == 1


def test_acm_records_merge_with_crossref_and_keep_provenance(owner, upstream):
    project = owner.new_project()["id"]
    body = json.dumps(
        {
            "message": {
                "total-results": 1,
                "items": [{"DOI": ACM_DOI, "title": ["Crossref ACM title"]}],
            }
        }
    )
    upstream.set("crossref", Reply(body=body))
    data = ok(search(owner, project, query="merged acm", sources=["acm", "crossref"]))
    merged = [row for row in data["results"] if row["doi"] == ACM_DOI]
    assert len(merged) == 1
    assert merged[0]["sources"] == ["crossref", "acm"]
    assert merged[0]["title"] == "Crossref ACM title"
    assert merged[0]["provenance"]["title"] == "crossref"
    assert merged[0]["provenance"]["authors"] == "acm"


def test_acm_view_rejects_records_outside_the_prefix_and_accepts_empty():
    assert parse_acm_search(b'{"message": {"total-results": 0, "items": []}}', 25) == ([], 0)
    outside = {
        "message": {
            "total-results": 1,
            "items": [{"DOI": "10.9999/not-acm", "title": ["Not ACM"]}],
        }
    }
    with pytest.raises(BadResponse, match="no ACM records"):
        parse_acm_search(json.dumps(outside).encode(), 25)
