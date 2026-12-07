"""On-demand related research against the loopback OpenAlex fixture (specs/related-research)."""

import json

import pytest

from researchos.literature.related_research import AUTHORSHIP_LIMIT, public_identifier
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


ROOT_PATH = "/openalex/works/doi:10.1038/nature14539"


def _root_work(**overrides) -> dict:
    root = {
        "id": "https://openalex.org/W1001/",
        "doi": "https://doi.org/10.1038/nature14539",
        "title": "Center paper",
        "publication_year": 2017,
        "cited_by_count": 100,
        "authorships": [
            {"author": {"id": "https://openalex.org/A1/", "display_name": "Root Author"}}
        ],
        "primary_topic": {"id": "https://openalex.org/T1/", "display_name": "Topic"},
        "referenced_works": [],
        "referenced_works_count": 0,
    }
    root.update(overrides)
    return root


def test_malformed_root_is_bounded_cjk_kept_and_types_are_safe(owner, upstream):
    paper = import_root(owner, owner.new_project()["id"])
    authorships = [
        {
            "author": {
                "id": f"https://openalex.org/A{1000 + index}/",
                "display_name": f"作者{index}",
            }
        }
        for index in range(500)
    ]
    authorships[:0] = [None, "wrong", {"author": "not-a-dict"}]
    root = _root_work(
        id="https://openalex.org/W7777/",
        doi="https://doi.org/10.1038/NATURE14539",
        title="注意力机制：综述",
        publication_year="2020",  # wrong type: stays missing
        cited_by_count="many",  # wrong type: stays missing
        authorships=authorships,
        primary_topic={"id": "https://openalex.org/T2222/", "display_name": "深度学习"},
        primary_location={"source": "not-a-dict"},
        locations=[None, "bad", {"doi": ["not-a-doi"]},
                   {"doi": "https://doi.org/10.1038/nature14539"}],
        referenced_works=[None, 7, "W5555/", "http://openalex.org/W6666",
                          "W7777", "not-an-id"],
        referenced_works_count="bad",
    )

    def answer(request):
        if request.path == ROOT_PATH:
            return Reply(body=json.dumps(root))
        filter_ = request.query.get("filter", [""])[0]
        if filter_.startswith("authorships.author.id:"):
            return Reply(body=json.dumps({"meta": {"count": "bad"}, "results": []}))
        if filter_.startswith("primary_topic.id:"):
            return Reply(body=json.dumps({"results": None}))
        if filter_.startswith("openalex:"):
            return Reply(body=json.dumps({"meta": {"count": 2}, "results": []}))
        return default_openalex(request)

    upstream.set("openalex", answer)
    payload = related(owner, paper).json()
    assert payload["status"] == "ok"
    assert payload["root"]["id"] == "W7777"
    assert payload["root"]["title"] == "注意力机制：综述"
    assert payload["root"]["doi"] == ROOT_DOI
    assert payload["root"]["topic"] == {"id": "T2222", "name": "深度学习"}
    assert len(payload["root"]["author_ids"]) <= AUTHORSHIP_LIMIT
    assert payload["root"]["author_ids"][0] == "A1000"

    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert by_key["same_author"]["status"] == "ok"
    assert by_key["same_topic"]["status"] == "bad_response"
    assert by_key["key_reference"]["status"] == "ok"
    assert payload["items"] == []

    filters = [
        request.query["filter"][0]
        for request in upstream.seen["openalex"]
        if request.path == "/openalex/works"
    ]
    assert filters[0] == "authorships.author.id:" + "|".join(
        payload["root"]["author_ids"][:10]
    )
    assert filters[2] == "openalex:W5555|W6666"


def test_cjk_titles_authors_and_duplicate_url_ids_are_preserved(owner, upstream):
    paper = import_root(owner, owner.new_project()["id"])
    root = _root_work(
        authorships=[
            {"author": {"id": "https://openalex.org/A1/", "display_name": "张三"}},
            {"author": {"id": "http://openalex.org/A2", "display_name": "李四"}},
        ],
        primary_topic={"id": "https://openalex.org/T1/", "display_name": "深度学习"},
        referenced_works=["W9301/"],
        referenced_works_count=1,
    )
    by_author = [
        {
            "id": "https://openalex.org/W9101/",
            "title": "同作者的中文论文",
            "publication_year": 2021,
            "cited_by_count": 12,
            "authorships": [{"author": {"id": "A1", "display_name": "张三"}}],
        },
        {
            "id": "W9101",
            "title": "同作者的中文论文（重复形式）",
            "publication_year": 2021,
            "cited_by_count": 12,
            "authorships": [
                {"author": {"id": "https://openalex.org/A1", "display_name": "张三"}}
            ],
        },
        {
            "id": "http://openalex.org/W9102",
            "title": "同一作者的第二篇",
            "publication_year": 2019,
            "cited_by_count": 5,
            "authorships": [{"author": {"id": "A1", "display_name": "张三"}}],
        },
    ]
    by_topic = [
        {
            "id": "http://openalex.org/W9201",
            "title": "主题相关的中文论文",
            "publication_year": 2020,
            "cited_by_count": 8,
            "authorships": [{"author": {"id": "A2", "display_name": "李四"}}],
            "primary_topic": {"id": "T1", "display_name": "深度学习"},
        }
    ]
    by_reference = [
        {
            "id": "W9301/",
            "title": "关键中文参考文献",
            "publication_year": 2018,
            "cited_by_count": 30,
            "authorships": [{"author": {"id": "A9", "display_name": "王五"}}],
        }
    ]

    def answer(request):
        if request.path == ROOT_PATH:
            return Reply(body=json.dumps(root))
        filter_ = request.query.get("filter", [""])[0]
        if filter_.startswith("authorships.author.id:"):
            return Reply(body=json.dumps({"meta": {"count": 3}, "results": by_author}))
        if filter_.startswith("primary_topic.id:"):
            return Reply(body=json.dumps({"meta": {"count": 1}, "results": by_topic}))
        if filter_.startswith("openalex:"):
            return Reply(body=json.dumps({"meta": {"count": 1}, "results": by_reference}))
        return default_openalex(request)

    upstream.set("openalex", answer)
    payload = related(owner, paper).json()
    items = {item["openalex_id"]: item for item in payload["items"]}
    assert list(items) == ["W9101", "W9102", "W9201", "W9301"]
    assert items["W9101"]["title"] == "同作者的中文论文"
    assert items["W9101"]["authors"] == ["张三"]
    assert items["W9101"]["reasons"] == ["同一作者（张三）", "被引 12 次"]
    assert items["W9201"]["authors"] == ["李四"]
    assert items["W9201"]["reasons"] == ["同主题：深度学习", "被引 8 次"]
    assert items["W9301"]["title"] == "关键中文参考文献"
    assert items["W9301"]["reasons"] == ["关键参考文献", "被引 30 次"]

    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert [item["openalex_id"] for item in by_key["same_author"]["items"]] == [
        "W9101", "W9102",
    ]
    assert by_key["same_author"]["fetched"] == 2  # two URL forms of W9101

    seen = upstream.seen["openalex"]
    assert all("张三" not in request.request_line for request in seen)
    assert all("李四" not in request.request_line for request in seen)
    filters = [
        request.query["filter"][0]
        for request in seen
        if request.path == "/openalex/works"
    ]
    assert filters == [
        "authorships.author.id:A1|A2",
        "primary_topic.id:T1",
        "openalex:W9301",
    ]


def test_root_and_self_exclusion_cover_id_doi_and_url_variants(owner, upstream):
    paper = import_root(owner, owner.new_project()["id"])
    # The root omits its DOI; only locations[] confirms the stored public DOI.
    root = _root_work(
        doi=None,
        locations=[{"doi": "https://doi.org/10.1038/NATURE14539"}],
        referenced_works=[
            "https://openalex.org/W1001/", "W1001",
            "http://openalex.org/W3001/", "W3001", "not-an-id",
        ],
        referenced_works_count=2,
    )
    by_topic = [
        {"id": "W1001", "doi": "10.1038/nature14539", "title": "root by id"},
        {
            "id": "W2001",
            "doi": "https://doi.org/10.1038/NATURE14539",
            "title": "root by DOI",
        },
        {"id": "https://openalex.org/W2002/", "title": "duplicate URL form"},
        {"id": "W2002", "title": "duplicate bare id"},
        {"id": "W2003", "title": "distinct work"},
    ]
    by_reference = [
        {"id": "W3001", "title": "the only valid reference"},
        {"id": "W9999", "title": "extra not in the requested filter"},
    ]

    def answer(request):
        if request.path == ROOT_PATH:
            return Reply(body=json.dumps(root))
        filter_ = request.query.get("filter", [""])[0]
        if filter_.startswith("authorships.author.id:"):
            return Reply(body=json.dumps({"meta": {"count": 0}, "results": []}))
        if filter_.startswith("primary_topic.id:"):
            return Reply(body=json.dumps({"meta": {"count": 5}, "results": by_topic}))
        if filter_.startswith("openalex:"):
            return Reply(body=json.dumps({"meta": {"count": 2}, "results": by_reference}))
        return default_openalex(request)

    upstream.set("openalex", answer)
    payload = related(owner, paper).json()
    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert payload["root"]["id"] == "W1001"
    assert [item["openalex_id"] for item in payload["items"]] == [
        "W2002", "W2003", "W3001",
    ]
    assert [item["openalex_id"] for item in by_key["same_topic"]["items"]] == [
        "W2002", "W2003",
    ]
    assert by_key["same_topic"]["fetched"] == 4  # root + DOI-equivalent root collapsed
    assert [item["openalex_id"] for item in by_key["key_reference"]["items"]] == [
        "W3001",
    ]
    filters = [
        request.query["filter"][0]
        for request in upstream.seen["openalex"]
        if request.path == "/openalex/works"
    ]
    assert filters[2] == "openalex:W3001"


def test_upstream_order_extra_results_and_ties_are_deterministic(owner, upstream):
    paper = import_root(owner, owner.new_project()["id"])
    root = _root_work(
        referenced_works=["W5001", "W5002"],
        referenced_works_count=2,
    )
    raw = [
        ("W6003", 50), ("W6001", 10), ("W6002", 50), ("W6005", 70),
        ("W6004", None), ("W6006", 90), ("W6007", 30), ("W6008", 20),
        ("W6009", 80), ("W6010", 60), ("W6011", 100), ("W6012", 40),
        ("W6013", 0),
    ]
    works = [
        {
            "id": f"https://openalex.org/{work_id}/",
            "title": work_id,
            "cited_by_count": citations,
            "authorships": [
                {"author": {"id": "https://openalex.org/A1", "display_name": "作者甲"}}
            ],
        }
        for work_id, citations in raw
    ]
    references = [
        {"id": "W5001", "title": "first", "cited_by_count": 5},
        {"id": "W5002", "title": "second", "cited_by_count": 7},
    ]

    def answer(request):
        if request.path == ROOT_PATH:
            return Reply(body=json.dumps(root))
        filter_ = request.query.get("filter", [""])[0]
        if filter_.startswith("authorships.author.id:"):
            return Reply(body=json.dumps({"meta": {"count": 100}, "results": works}))
        if filter_.startswith("primary_topic.id:"):
            return Reply(body=json.dumps({"meta": {"count": 100}, "results": works}))
        if filter_.startswith("openalex:"):
            return Reply(body=json.dumps({"meta": {"count": 2}, "results": references}))
        return default_openalex(request)

    upstream.set("openalex", answer)
    payload = related(owner, paper).json()
    expected = [
        "W6006", "W6009", "W6005", "W6010", "W6002",
        "W6003", "W6007", "W6008", "W6001", "W6004",
    ]
    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert [item["openalex_id"] for item in by_key["same_author"]["items"]] == expected
    assert [item["openalex_id"] for item in by_key["same_topic"]["items"]] == expected
    assert by_key["same_author"]["fetched"] == 10
    assert by_key["same_author"]["total"] == 100
    assert by_key["same_author"]["truncated"] is True
    # The first page window stops before W6011(100); upstream order never leaks through.
    assert "W6011" not in {item["openalex_id"] for item in payload["items"]}
    assert [item["openalex_id"] for item in by_key["key_reference"]["items"]] == [
        "W5002", "W5001",
    ]


def test_malformed_candidates_are_filtered_without_inventing_fields(owner, upstream):
    paper = import_root(owner, owner.new_project()["id"])
    root = _root_work(
        authorships=[
            {"author": {"id": "https://openalex.org/A1", "display_name": "韩梅梅"}}
        ],
        referenced_works=["W7001"],
        referenced_works_count=1,
    )
    malformed = {
        "id": "W7001",
        "title": "valid id, malformed fields",
        "authorships": {"not": "a list"},
        "publication_year": {"year": 2020},
        "cited_by_count": [3],
        "doi": ["10.1234/x"],
        "primary_topic": "not-a-dict",
        "primary_location": "not-a-dict",
    }
    by_author = [
        None,
        "not a work",
        {"title": "missing id"},
        {"id": 42, "title": "wrong id type"},
        malformed,
        {
            "id": "https://openalex.org/W7002/",
            "title": 123,
            "authorships": [
                None,
                "bad",
                {"author": {"id": 5, "display_name": 7}},
                {"author": {"id": "https://openalex.org/A1", "display_name": "李雷"}},
            ],
            "publication_year": 2020,
            "cited_by_count": 3,
            "primary_location": {"source": {"display_name": "中文期刊"}},
        },
    ]

    def answer(request):
        if request.path == ROOT_PATH:
            return Reply(body=json.dumps(root))
        filter_ = request.query.get("filter", [""])[0]
        if filter_.startswith("authorships.author.id:"):
            return Reply(body=json.dumps({"meta": {"count": 6}, "results": by_author}))
        if filter_.startswith("primary_topic.id:"):
            return Reply(body=json.dumps({"meta": {"count": 0}, "results": []}))
        if filter_.startswith("openalex:"):
            return Reply(body=json.dumps({"meta": {"count": 1}, "results": [malformed]}))
        return default_openalex(request)

    upstream.set("openalex", answer)
    payload = related(owner, paper).json()
    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert payload["status"] == "ok"
    items = {item["openalex_id"]: item for item in payload["items"]}
    assert list(items) == ["W7002", "W7001"]
    assert items["W7002"]["title"] is None
    assert items["W7002"]["authors"] == ["李雷"]
    assert items["W7002"]["year"] == 2020
    assert items["W7002"]["venue"] == "中文期刊"
    assert items["W7002"]["doi"] is None
    assert items["W7002"]["cited_by_count"] == 3
    assert items["W7001"]["authors"] == []
    assert items["W7001"]["year"] is None
    assert items["W7001"]["doi"] is None
    assert items["W7001"]["cited_by_count"] is None
    assert items["W7001"]["reasons"] == ["关键参考文献"]
    assert by_key["same_author"]["fetched"] == 2
    assert by_key["same_author"]["count"] == 1


@pytest.mark.parametrize("retry_headers", [{}, {"Retry-After": "42"}])
def test_bucket_rate_limit_with_and_without_retry_after(
    owner, upstream, retry_headers
):
    paper = import_root(owner, owner.new_project()["id"])

    def answer(request):
        if request.path == ROOT_PATH:
            return default_openalex(request)
        filter_ = request.query.get("filter", [""])[0]
        if filter_.startswith("authorships.author.id:"):
            return Reply(429, "", retry_headers)
        return default_openalex(request)

    upstream.set("openalex", answer)
    payload = related(owner, paper).json()
    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert payload["status"] == "ok" and payload["root"]["id"] == "W1001"
    assert by_key["same_author"]["status"] == "rate_limited"
    assert by_key["same_topic"]["status"] == "cooling_down"
    assert by_key["key_reference"]["status"] == "cooling_down"
    assert all(bucket["items"] == [] for bucket in payload["buckets"])
    assert payload["items"] == []
    assert upstream.count("openalex") == 2  # root + the one request that was limited


def test_all_three_bucket_failures_are_isolated(owner, upstream):
    paper = import_root(owner, owner.new_project()["id"])

    def answer(request):
        if request.path == ROOT_PATH:
            return default_openalex(request)
        filter_ = request.query.get("filter", [""])[0]
        if filter_.startswith("authorships.author.id:"):
            return Reply(503, "down")
        if filter_.startswith("primary_topic.id:"):
            return Reply(body="{not json")
        if filter_.startswith("openalex:"):
            return Reply(403, "forbidden")
        return default_openalex(request)

    upstream.set("openalex", answer)
    payload = related(owner, paper).json()
    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert payload["status"] == "ok" and payload["root"]["id"] == "W1001"
    assert by_key["same_author"]["status"] == "unavailable"
    assert by_key["same_topic"]["status"] == "bad_response"
    assert by_key["key_reference"]["status"] == "bad_response"
    assert all(bucket["items"] == [] for bucket in payload["buckets"])
    assert payload["items"] == []


def test_two_bucket_failures_leave_the_third_bucket_intact(owner, upstream):
    paper = import_root(owner, owner.new_project()["id"])

    def answer(request):
        if request.path == ROOT_PATH:
            return default_openalex(request)
        filter_ = request.query.get("filter", [""])[0]
        if filter_.startswith("authorships.author.id:"):
            return Reply(503, "down")
        if filter_.startswith("primary_topic.id:"):
            return Reply(body="{not json")
        return default_openalex(request)

    upstream.set("openalex", answer)
    payload = related(owner, paper).json()
    by_key = {bucket["key"]: bucket for bucket in payload["buckets"]}
    assert payload["status"] == "ok" and payload["root"]["id"] == "W1001"
    assert by_key["same_author"]["status"] == "unavailable"
    assert by_key["same_topic"]["status"] == "bad_response"
    assert by_key["key_reference"]["status"] == "ok"
    assert [item["openalex_id"] for item in by_key["key_reference"]["items"]] == [
        "W3002", "W2003", "W3001", "W3003",
    ]
    assert [item["openalex_id"] for item in payload["items"]] == [
        "W3002", "W2003", "W3001", "W3003",
    ]
