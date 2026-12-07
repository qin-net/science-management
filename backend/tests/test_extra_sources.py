"""EXTRA-03 code, dataset and conference sources, all against the local fake upstream."""

from pydantic import SecretStr

from researchos.config import get_settings
from researchos.literature import gateway
from tests.test_literature_search import ok, search


def sources_report(account, project_id: str):
    return account.client.get(f"/api/v1/projects/{project_id}/literature-sources")


def test_source_availability_report_includes_new_views_without_network(owner, upstream, outsider):
    project = owner.new_project()["id"]
    response = sources_report(owner, project)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["default_sources"] == ["arxiv", "openalex", "crossref"]
    by_name = {item["name"]: item for item in data["sources"]}
    for name in ("github", "zenodo", "conference"):
        assert by_name[name]["available"] is True
        assert by_name[name]["requires_key"] is False
    assert by_name["ieee"]["available"] is False
    assert by_name["ieee"]["reason"] == "ieee_api_key_missing"
    assert upstream.count("github") == upstream.count("zenodo") == 0
    assert sources_report(outsider, project).status_code == 404


def test_github_repository_search_is_opt_in_and_never_uses_the_scholar_key(
    owner, upstream, monkeypatch
):
    project = owner.new_project()["id"]
    defaults = ok(search(owner, project, query="defaults"))
    assert set(defaults["sources"]) == {"arxiv", "openalex", "crossref"}
    assert upstream.count("github") == 0
    monkeypatch.setattr(
        get_settings(), "semantic_scholar_api_key", SecretStr("must-not-reach-github")
    )

    args = {"query": "attention transformer", "sources": ["github"], "limit": 2}
    data = ok(search(owner, project, **args))
    (request,) = upstream.seen["github"]
    assert request.path == "/github/search/repositories"
    assert request.query == {"q": ["attention transformer"], "per_page": ["2"]}
    assert "authorization" not in request.headers
    assert request.headers["x-github-api-version"] == "2022-11-28"
    assert data["sources"]["github"]["status"] == "ok"
    assert data["sources"]["github"]["total"] == 2
    first = data["results"][0]
    assert first["title"] == "alice/attention-is-all-you-need"
    assert first["authors"] == ["alice"]
    assert first["year"] == 2020
    assert first["citations"] == {"github": 42}
    assert first["landing_url"] == "https://github.com/alice/attention-is-all-you-need"
    assert first["provenance"]["title"] == "github"
    assert first["sources"] == ["github"]
    assert "must-not-reach-github" not in str(request.headers)

    cached = ok(search(owner, project, **args))
    assert cached["sources"]["github"]["cached"] is True
    assert upstream.count("github") == 1


def test_zenodo_dataset_search_returns_real_records(owner, upstream):
    project = owner.new_project()["id"]
    args = {"query": "benchmark dataset", "sources": ["zenodo"], "limit": 2}
    data = ok(search(owner, project, **args))
    (request,) = upstream.seen["zenodo"]
    assert request.path == "/zenodo/api/records"
    assert request.query == {
        "q": ["benchmark dataset"],
        "size": ["2"],
        "sort": ["bestmatch"],
        "type": ["dataset"],
    }
    view = data["sources"]["zenodo"]
    assert view["status"] == "ok" and view["total"] == 2 and view["count"] == 2
    first, second = data["results"]
    assert first["title"] == "Synthetic benchmark dataset"
    assert first["authors"] == ["Ada Lovelace", "Rui Chen"]
    assert first["year"] == 2021
    assert first["doi"] == "10.5281/zenodo.900001"
    assert first["venue"] == "Dataset"
    assert first["landing_url"] == "https://zenodo.org/records/900001"
    assert first["provenance"]["doi"] == "zenodo"
    assert second["doi"] is None
    assert second["landing_url"] == "https://zenodo.org/records/900002"


def test_conference_view_filters_openalex_proceedings(owner, upstream):
    project = owner.new_project()["id"]
    data = ok(search(owner, project, query="systems conference", sources=["conference"]))
    (request,) = upstream.seen["openalex"]
    assert request.path == "/openalex/works"
    assert request.query["filter"] == ["type:proceedings-article"]
    assert data["sources"]["conference"]["status"] == "ok"
    assert data["results"]
    assert data["results"][0]["sources"] == ["conference"]
    assert data["results"][0]["provenance"]["title"] == "conference"
    assert upstream.count("conference") == 0


def test_conference_view_does_not_share_the_arxiv_lock(owner, upstream):
    # The conference view is OpenAlex metadata, so it must not queue behind arXiv. OpenAlex
    # sources use the atomic pacing reservation instead of an advisory lock.
    assert gateway.LOCK_KEYS.get("conference") != gateway.LOCK_KEYS["arxiv"]
    assert "conference" in gateway.OPENALEX_VIEWS
    project = owner.new_project()["id"]
    ok(search(owner, project, query="conference", sources=["conference"]))
    assert upstream.count("conference") == 0 and upstream.count("openalex") == 1


def test_year_filters_are_rejected_for_no_year_sources_before_any_request(owner, upstream):
    project = owner.new_project()["id"]
    for name in ("github", "zenodo"):
        invalid = {"query": "anything", "sources": [name], "year_from": 2020}
        rejected = search(owner, project, **invalid)
        assert rejected.status_code == 422
        assert name in rejected.json()["error"]["message"]
        watch = owner.client.post(f"/api/v1/projects/{project}/radar/watches", json=invalid)
        assert watch.status_code == 422
    assert upstream.count("github") == upstream.count("zenodo") == 0
    # The conference view is OpenAlex-backed and does support a year range.
    accepted = ok(
        search(
            owner,
            project,
            query="conference",
            sources=["conference"],
            year_from=2020,
            year_to=2024,
        )
    )
    assert accepted["sources"]["conference"]["status"] == "ok"
