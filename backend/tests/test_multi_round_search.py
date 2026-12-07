"""Research-question-driven multi-round retrieval (LIT-09).

A local fake model proposes the sub-queries and the fake literature sources replay recorded
responses. Nothing here reaches the network or a paid API.
"""

import json

import pytest
from sqlalchemy import text

from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.fake_upstream import Reply

SOURCES = ["arxiv", "openalex"]

ARXIV_WITHOUT_ID = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<feed xmlns="http://www.w3.org/2005/Atom" '
    'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
    "<opensearch:totalResults>1</opensearch:totalResults>"
    "<entry><id></id><title>Same title, no identifier</title>"
    "<published>2020-01-01T00:00:00Z</published>"
    "<summary>from arXiv</summary></entry></feed>"
)


def openalex_reply(*works: dict) -> Reply:
    return Reply(
        body=json.dumps({"results": list(works), "meta": {"count": len(works)}}),
        headers={"Content-Type": "application/json"},
    )


def queries_reply(*texts: str) -> ModelReply:
    return message_reply(
        text=json.dumps(
            {"queries": [{"text": text, "rationale": "测试理由"} for text in texts]}
        )
    )


def multi(account: Account, project_id: str, **body):
    body.setdefault("question", "How does attention scale to long sequences?")
    return account.client.post(
        f"/api/v1/projects/{project_id}/papers/multi-round-search", json=body
    )


def ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


def count(table: str, where: str = "", params: dict | None = None) -> int:
    with get_engine().connect() as conn:
        sql = f"SELECT count(*) FROM {table}" + (f" WHERE {where}" if where else "")
        return conn.execute(text(sql), params or {}).scalar()


def upstream_calls(upstream) -> int:
    return sum(upstream.count(name) for name in upstream.seen)


@pytest.fixture
def project(owner: Account) -> dict:
    return owner.new_project()


def test_two_rounds_dedupe_with_provenance(owner, project, model_api, upstream):
    model_api.queue_reply(queries_reply("attention long sequences", "self attention"))
    model_api.queue_reply(queries_reply("transformer survey"))

    data = ok(
        multi(
            owner,
            project["id"],
            sources=SOURCES,
            max_rounds=2,
            max_results=10,
        )
    )

    assert data["mode"] == "model"
    assert data["stop_reason"] == "no_new_results"
    assert [round_["round"] for round_ in data["rounds"]] == [1, 2]
    assert [q["query"] for q in data["rounds"][0]["queries"]] == [
        "attention long sequences",
        "self attention",
    ]
    assert [q["query"] for q in data["rounds"][1]["queries"]] == ["transformer survey"]
    assert data["total_queries"] == 3
    assert len(model_api.calls) == 2

    # The same recorded papers come back for every query: they are merged once, not repeated.
    identifiers = [(result["doi"], result["arxiv_id"]) for result in data["results"]]
    assert len(identifiers) == len(set(identifiers))
    assert identifiers
    for result in data["results"]:
        assert {ref["query"] for ref in result["provenance_queries"]} == {
            "attention long sequences",
            "self attention",
            "transformer survey",
        }
        assert {"round", "query", "sources"} <= set(result["provenance_queries"][0])
        assert "第1轮查询" in result["why"] and "第2轮查询" in result["why"]
        assert result["sources"]

    first, second = data["rounds"][0]["queries"]
    assert first["new_count"] == len(data["results"])
    assert second["new_count"] == 0
    assert data["rounds"][1]["queries"][0]["new_count"] == 0
    assert data["rounds"][1]["new_count"] == 0


def test_max_rounds_stop(owner, project, model_api, upstream):
    model_api.queue_reply(queries_reply("attention"))
    data = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=1, max_results=5))
    assert data["stop_reason"] == "max_rounds"
    assert len(data["rounds"]) == 1
    assert data["truncated"] is False


def test_model_not_configured_uses_labelled_fallback(settings, owner, project, model_api):
    settings.set(anthropic_api_key="")
    data = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=2))
    assert data["mode"] == "keyword_fallback"
    assert data["fallback_reason"] == "model_not_configured"
    assert data["stop_reason"] == "model_fallback"
    assert model_api.calls == []
    assert data["rounds"][0]["queries"]
    assert data["results"]
    rationale = "模型不可用时的确定性关键词检索"
    assert all(q["rationale"] == rationale for q in data["rounds"][0]["queries"])


def test_model_failure_uses_labelled_fallback(owner, project, model_api, upstream):
    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    data = ok(multi(owner, project["id"], sources=SOURCES))
    assert data["mode"] == "keyword_fallback"
    assert data["fallback_reason"] == "model_unavailable"
    assert data["stop_reason"] == "model_fallback"
    assert len(model_api.calls) == 1
    assert data["rounds"][0]["queries"]
    assert data["results"]


def test_model_queries_are_capped_deduped_and_cleaned(owner, project, model_api, upstream):
    model_api.queue_reply(
        queries_reply(
            "attention",
            "attention",
            "",
            "long sequences",
            "x" * 301,
            "extra query",
        )
    )
    data = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=1))
    executed = [q["query"] for q in data["rounds"][0]["queries"]]
    assert executed == ["attention", "long sequences", "extra query"]
    assert data["total_queries"] == 3


def test_repeated_query_in_a_later_round_is_dropped(owner, project, model_api, upstream):
    model_api.queue_reply(queries_reply("attention long sequences"))
    model_api.queue_reply(queries_reply("attention long sequences"))
    data = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=2))
    assert len(data["rounds"]) == 1
    assert data["stop_reason"] == "no_new_results"
    assert len(model_api.calls) == 2


def test_model_with_no_queries_stops_without_sources(owner, project, model_api, upstream):
    model_api.queue_reply(queries_reply())
    data = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=2))
    assert data["rounds"] == []
    assert data["results"] == []
    assert data["total_queries"] == 0
    assert data["stop_reason"] == "no_new_results"
    assert upstream_calls(upstream) == 0


def test_one_failing_source_is_isolated(owner, project, model_api, upstream):
    upstream.set("openalex", Reply(503, "down"))
    model_api.queue_reply(queries_reply("attention long sequences"))
    data = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=1))

    query = data["rounds"][0]["queries"][0]
    assert query["sources"]["openalex"]["status"] == "unavailable"
    assert query["sources"]["openalex"]["message"]
    assert query["sources"]["arxiv"]["status"] == "ok"
    assert query["status"] == "partial"
    assert data["results"]
    errors = [error for error in data["source_errors"] if error["source"] == "openalex"]
    assert errors and errors[0]["status"] == "unavailable"
    assert upstream.count("openalex") == 2  # one retry
    assert upstream.count("arxiv") == 1


def test_all_sources_failing_returns_no_invented_results(owner, project, model_api, upstream):
    upstream.set("arxiv", Reply(503, "down"))
    upstream.set("openalex", Reply(503, "down"))
    model_api.queue_reply(queries_reply("attention long sequences"))
    data = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=1))

    assert data["results"] == []
    assert data["total_queries"] == 1
    assert data["stop_reason"] == "no_new_results"
    assert {error["source"] for error in data["source_errors"]} == {"arxiv", "openalex"}
    query = data["rounds"][0]["queries"][0]
    assert query["status"] == "all_failed"
    assert query["result_count"] == 0 and query["new_count"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 501},
        {"question": "bad\x00char"},
        {"question": "ok", "sources": []},
        {"question": "ok", "sources": ["arxiv", "arxiv"]},
        {"question": "ok", "sources": ["google"]},
        {"question": "ok", "max_rounds": 0},
        {"question": "ok", "max_rounds": 5},
        {"question": "ok", "max_results": 0},
        {"question": "ok", "max_results": 51},
        {"question": "ok", "language": "fr"},
        {"question": "ok", "unknown": 1},
        {},
    ],
)
def test_invalid_input_is_422_without_any_external_call(
    owner, project, model_api, upstream, body
):
    response = owner.client.post(
        f"/api/v1/projects/{project['id']}/papers/multi-round-search", json=body
    )
    assert response.status_code == 422, response.text
    assert upstream_calls(upstream) == 0
    assert model_api.calls == []
    assert count("search_calls") == 0
    assert count("model_calls") == 0


def test_permissions_and_archived_project(owner, project, model_api, upstream):
    viewer = add_member(owner, "viewer")
    member = add_member(owner, "member")
    stranger = sign_up()

    assert multi(viewer, project["id"]).status_code == 403
    assert multi(stranger, project["id"]).status_code == 404

    archived = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"expected_version": 1, "status": "archived"},
    )
    assert archived.status_code == 200
    assert multi(member, project["id"]).status_code == 409
    assert upstream_calls(upstream) == 0
    assert model_api.calls == []


def test_unauthenticated_is_refused(project, model_api, upstream):
    from fastapi.testclient import TestClient

    from researchos.main import app

    response = TestClient(app).post(
        f"/api/v1/projects/{project['id']}/papers/multi-round-search",
        json={"question": "attention"},
    )
    assert response.status_code in {401, 403}
    assert upstream_calls(upstream) == 0
    assert model_api.calls == []


def test_existing_search_rate_limit_is_enforced(settings, owner, project, model_api, upstream):
    settings.set(search_user_per_minute=1)
    model_api.queue_reply(queries_reply("attention one", "attention two"))
    response = multi(owner, project["id"], sources=SOURCES, max_rounds=1)
    assert response.status_code == 429, response.text
    assert response.json()["error"]["code"] == "search_rate_limited"
    # Only the first query reached the sources; the second was refused before any request.
    assert upstream.count("arxiv") == 1
    assert upstream.count("openalex") == 1
    assert len(model_api.calls) == 1


def test_order_is_deterministic_and_results_are_bounded(owner, project, model_api, upstream):
    model_api.queue_reply(queries_reply("attention long sequences"))
    first = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=1, max_results=10))
    model_api.queue_reply(queries_reply("attention long sequences"))
    second = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=1, max_results=10))

    def key(result: dict) -> tuple:
        return (result["doi"], result["arxiv_id"], result["title"])

    assert [key(result) for result in first["results"]] == [
        key(result) for result in second["results"]
    ]
    assert len(second["results"]) == len(set(map(key, second["results"])))
    assert second["truncated"] is False

    model_api.queue_reply(queries_reply("attention long sequences"))
    third = ok(multi(owner, project["id"], sources=SOURCES, max_rounds=1, max_results=1))
    assert len(third["results"]) == 1
    assert third["truncated"] is True
    assert third["results"][0]["title"]


def test_response_is_private_and_nothing_else_is_persisted(owner, project, model_api, upstream):
    model_api.queue_reply(queries_reply("attention long sequences"))
    response = multi(owner, project["id"], sources=SOURCES, max_rounds=1)
    data = ok(response)

    assert response.headers["cache-control"] == "private, no-store"
    assert "test-key-not-a-secret" not in response.text
    assert data["question"] == "How does attention scale to long sequences?"
    assert count("search_plans", "query = :q", {"q": data["question"]}) == 0
    assert count("model_calls", "kind = 'search_plan'") == 1
    assert count("search_calls") == 1
    # The prompt carries the question and previous query list, never any project paper text.
    prompt = model_api.calls[0].body["messages"][0]["content"]
    assert data["question"] in prompt
    assert "<documents>" not in prompt


def test_default_sources_and_language_reach_the_prompt(owner, project, model_api, upstream):
    model_api.queue_reply(queries_reply("attention"))
    data = ok(multi(owner, project["id"], max_rounds=1, language="en", max_results=3))

    assert set(data["rounds"][0]["queries"][0]["sources"]) == {
        "arxiv",
        "openalex",
        "crossref",
    }
    prompt = model_api.calls[0].body["messages"][0]["content"]
    assert 'language="en"' in prompt
    assert "<question>How does attention scale to long sequences?</question>" in prompt
    assert data["language"] == "en"


def test_unidentified_records_only_dedupe_within_their_source(
    owner, project, model_api, upstream
):
    # No DOI or arXiv ID: the same title from two sources can still be two different papers.
    upstream.set(
        "arxiv",
        Reply(body=ARXIV_WITHOUT_ID, headers={"Content-Type": "application/xml"}),
    )
    upstream.set("openalex", openalex_reply({"title": "Same title, no identifier"}))
    model_api.queue_reply(queries_reply("shared title"))

    data = ok(
        multi(owner, project["id"], sources=SOURCES, max_rounds=1, max_results=10)
    )

    assert len(data["results"]) == 2
    assert {tuple(result["sources"]) for result in data["results"]} == {
        ("arxiv",),
        ("openalex",),
    }
    assert {result["title"] for result in data["results"]} == {"Same title, no identifier"}


def test_first_seen_metadata_survives_a_bridging_query(
    owner, project, model_api, upstream
):
    payloads = {
        "first query": {
            "results": [
                {
                    "title": "Earlier title",
                    "publication_year": 2020,
                    "authorships": [{"author": {"display_name": "Earlier Author"}}],
                    "locations": [
                        {"landing_page_url": "https://arxiv.org/abs/2101.00001"}
                    ],
                }
            ],
            "meta": {"count": 1},
        },
        "second query": {
            "results": [
                {
                    "title": "Later title",
                    "publication_year": 2021,
                    "doi": "https://doi.org/10.1234/later",
                    "authorships": [{"author": {"display_name": "Later Author"}}],
                }
            ],
            "meta": {"count": 1},
        },
        "third query": {
            "results": [
                {
                    "title": "Bridge title",
                    "publication_year": 2022,
                    "doi": "https://doi.org/10.1234/later",
                    "authorships": [{"author": {"display_name": "Bridge Author"}}],
                    "locations": [
                        {"landing_page_url": "https://arxiv.org/abs/2101.00001"}
                    ],
                }
            ],
            "meta": {"count": 1},
        },
    }

    def handler(seen):
        body = payloads[seen.query["search"][0]]
        return Reply(body=json.dumps(body), headers={"Content-Type": "application/json"})

    upstream.set("openalex", handler)
    model_api.queue_reply(queries_reply("first query", "second query", "third query"))

    data = ok(
        multi(owner, project["id"], sources=["openalex"], max_rounds=1, max_results=10)
    )

    assert len(data["results"]) == 1
    merged = data["results"][0]
    assert merged["doi"] == "10.1234/later" and merged["arxiv_id"] == "2101.00001"
    # The DOI-only record was seen in the second query, but the earlier arXiv-only record
    # keeps the metadata when the third query bridges the two identifiers.
    assert merged["title"] == "Earlier title"
    assert merged["authors"] == ["Earlier Author"]
    assert {ref["query"] for ref in merged["provenance_queries"]} == {
        "first query",
        "second query",
        "third query",
    }
