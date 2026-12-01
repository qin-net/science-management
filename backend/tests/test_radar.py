"""Radar snapshots against real PostgreSQL and the recorded upstream fixtures."""

from sqlalchemy import text

from researchos.db import get_engine
from tests.conftest import add_member
from tests.fake_upstream import ARXIV_EMPTY, Reply


def test_radar_matching_scope_and_incomplete_baseline(owner, outsider, upstream):
    pid = owner.new_project()["id"]
    route = f"/api/v1/projects/{pid}/radar"
    viewer = add_member(owner, "viewer")
    request = {"query": "attention", "sources": ["arxiv", "crossref"]}

    def sample(**overrides):
        response = owner.client.post(route, json={**request, **overrides})
        assert response.status_code == 201, response.text
        return response.json()

    def clear_cache():
        with get_engine().begin() as conn:
            conn.execute(text("DELETE FROM search_cache"))

    baseline = sample()
    assert baseline["complete"] and baseline["diff"] is None
    assert all("abstract" not in row for row in baseline["results"])
    stable = sample(sources=list(reversed(request["sources"])))
    assert stable["diff"]["baseline_id"] == baseline["id"]
    assert stable["diff"]["added"] == stable["diff"]["removed"] == []
    assert any(source["cached"] for source in stable["sources"].values())
    assert sample(year_from=2017)["diff"] is None

    clear_cache()
    upstream.set("arxiv", Reply(503, "offline"))
    incomplete = sample()
    assert not incomplete["complete"] and incomplete["diff"] is None
    assert incomplete["sources"]["arxiv"]["status"] == "unavailable"
    clear_cache()
    upstream.set("arxiv", Reply(body=ARXIV_EMPTY))
    update = sample()
    assert update["complete"] and update["diff"]["baseline_id"] == stable["id"]
    assert any(item["arxiv_id"] == "1706.03762" for item in update["diff"]["removed"])
    assert not update["diff"]["added"]

    assert viewer.client.get(route).json()[0] == update
    assert viewer.client.post(route, json=request).status_code == 403
    assert outsider.client.get(route).status_code == 404
    assert outsider.client.post(route, json=request).status_code == 404


def test_watch_scope_is_reusable_without_sending_requests(owner, outsider, upstream, monkeypatch):
    from researchos.api import radar

    monkeypatch.setattr(radar, "MAX_WATCHES", 1)
    pid = owner.new_project()["id"]
    route = f"/api/v1/projects/{pid}/radar"
    watches = f"{route}/watches"
    viewer = add_member(owner, "viewer")
    scope = {"query": "attention", "sources": ["arxiv", "crossref"], "limit": 7}
    first = owner.client.post(watches, json=scope)
    assert first.status_code == 200, first.text
    watch = first.json()
    assert watch["latest"] is None
    duplicate = owner.client.post(watches, json={**scope, "sources": ["crossref", "arxiv"]})
    assert duplicate.json()["id"] == watch["id"]
    assert owner.client.post(watches, json={**scope, "limit": 8}).status_code == 409
    assert viewer.client.post(watches, json=scope).status_code == 403
    assert outsider.client.get(watches).status_code == 404
    assert upstream.count("arxiv") == 0 and upstream.count("crossref") == 0
    sample = owner.client.post(route, json=scope)
    assert sample.status_code == 201, sample.text
    assert viewer.client.get(watches).json()[0]["latest"]["id"] == sample.json()["id"]
    item = f"{watches}/{watch['id']}"
    assert viewer.client.delete(item).status_code == 403
    assert owner.client.delete(item).status_code == 204
    assert owner.client.get(watches).json() == []
    assert owner.client.get(route).json()[0]["id"] == sample.json()["id"]


def test_workspace_radar_is_scoped_and_deduplicates_latest_range(owner, outsider, upstream):
    project = owner.new_project()
    archived = owner.new_project()
    hidden = outsider.new_project()
    viewer = add_member(owner, "viewer")
    body = {"query": "attention", "sources": ["arxiv"]}
    for actor, row in ((owner, project), (owner, project), (owner, archived), (outsider, hidden)):
        result = actor.client.post(f"/api/v1/projects/{row['id']}/radar", json=body)
        assert result.status_code == 201, result.text
    assert (
        owner.client.patch(
            f"/api/v1/projects/{archived['id']}",
            json={
                "status": "archived",
                "expected_version": archived["version"],
            },
        ).status_code
        == 200
    )
    endpoint = f"/api/v1/workspaces/{owner.workspace_id}/radar"
    assert outsider.client.get(endpoint).status_code == 404
    response = viewer.client.get(endpoint)
    assert response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
    (sample,) = response.json()
    assert sample["project_id"] == project["id"]
    assert sample["scope"]["query"] == "attention"
    assert sample["changes"] == {"added": 0, "removed": 0}
    assert "results" not in sample
