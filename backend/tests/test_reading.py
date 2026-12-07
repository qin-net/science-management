"""Private reading marks, current-version coverage and idempotent writes on PostgreSQL."""

import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from researchos.db import get_engine
from researchos.models import ResearchEvent
from researchos.reading import CLEARED, MARKED
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import text_pdf
from tests.test_overview import archive, card, overview, url


def target(owner: Account) -> tuple[str, str, str]:
    project_id = owner.new_project()["id"]
    response = owner.upload(project_id, text_pdf())
    assert response.status_code == 202, response.text
    paper = response.json()
    paper_url = f"/api/v1/projects/{project_id}/papers/{paper['id']}"
    return project_id, paper_url, paper["current_version"]["id"]


def event_count(version_id: str, actor_id: str) -> int:
    with get_engine().connect() as conn:
        return (
            conn.scalar(
                select(func.count()).where(
                    ResearchEvent.object_id == uuid.UUID(version_id),
                    ResearchEvent.actor_id == uuid.UUID(actor_id),
                    ResearchEvent.event_type.in_((MARKED, CLEARED)),
                )
            )
            or 0
        )


def test_concurrent_reader_marks_are_private_and_idempotent(owner: Account):
    viewer = add_member(owner, "viewer")
    project, paper, version = target(owner)
    endpoint = f"{paper}/versions/{version}/reading"
    response = viewer.client.get(endpoint)
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json() == {"version_id": version, "read": False, "read_at": None}
    assert sign_up().client.get(endpoint).status_code == 404
    before = overview(owner)

    def mark_read():
        return viewer.client.put(endpoint, json={"read": True})

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = tuple(pool.submit(mark_read) for _ in range(2))
        replies = (first.result(), second.result())
    assert all(reply.status_code == 200 for reply in replies)
    marked = replies[0].json()
    assert marked == replies[1].json() and marked["read"] is True and marked["read_at"]
    assert event_count(version, viewer.user["id"]) == 1
    assert owner.client.get(endpoint).json()["read"] is False

    overview_response = viewer.client.get(url(viewer))
    assert overview_response.headers["cache-control"] == "private, no-store"
    mine = overview_response.json()
    assert mine["reading_coverage"] == {"current_versions": 1, "read_versions": 1}
    assert card(mine, project)["reading_coverage"] == mine["reading_coverage"]
    assert mine["totals"]["parsed_papers"] == mine["totals"]["noted_papers"] == 0
    public = overview(owner)
    assert public["reading_coverage"] == {"current_versions": 1, "read_versions": 0}
    assert public["recent_events"] == before["recent_events"]
    assert public["activity"] == before["activity"]
    feed = owner.client.get(f"/api/v1/projects/{project}/events")
    assert feed.status_code == 200 and all(
        event["event_type"] not in (MARKED, CLEARED) for event in feed.json()
    )

    for _ in range(2):
        cleared = viewer.client.put(endpoint, json={"read": False})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json() == {"version_id": version, "read": False, "read_at": None}
    assert event_count(version, viewer.user["id"]) == 2
    assert overview(viewer)["reading_coverage"]["read_versions"] == 0
    assert mark_read().json()["read"] is True
    assert event_count(version, viewer.user["id"]) == 3

    revoked = owner.client.delete(
        f"/api/v1/workspaces/{owner.workspace_id}/members/{viewer.user['id']}"
    )
    assert revoked.status_code == 204
    assert viewer.client.get(endpoint).status_code == 404
    assert viewer.client.put(endpoint, json={"read": False}).status_code == 404
    assert viewer.client.get(url(owner)).status_code == 404


def test_coverage_ignores_previous_versions_and_metadata_only_documents(owner: Account):
    project, paper, old = target(owner)
    old_url = f"{paper}/versions/{old}/reading"
    assert owner.client.put(old_url, json={"read": True}).status_code == 200
    imported = owner.client.post(
        f"/api/v1/projects/{project}/papers/import", json={"doi": "10.1038/nature14539"}
    )
    assert imported.status_code == 201, imported.text
    assert overview(owner)["reading_coverage"] == {"current_versions": 1, "read_versions": 1}

    replacement = owner.client.post(
        f"{paper}/versions",
        content=text_pdf("New source"),
        params={"filename": "replacement.pdf"},
        headers={"Content-Type": "application/pdf"},
    )
    assert replacement.status_code == 202, replacement.text
    new = replacement.json()["current_version"]["id"]
    new_url = f"{paper}/versions/{new}/reading"
    assert owner.client.get(new_url).json()["read"] is False
    assert owner.client.get(old_url).json()["read"] is True
    assert overview(owner)["reading_coverage"] == {"current_versions": 1, "read_versions": 0}
    stale = owner.client.put(old_url, json={"read": False})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "reading_version_changed"

    assert owner.client.put(new_url, json={"read": True}).status_code == 200
    archive(owner, project)
    assert owner.client.get(new_url).json()["read"] is True
    locked = owner.client.put(new_url, json={"read": False})
    assert locked.status_code == 409 and locked.json()["error"]["code"] == "project_archived"
    assert overview(owner)["reading_coverage"] == {"current_versions": 1, "read_versions": 1}


def test_topic_coverage_uses_visible_titles_and_counts_reads(owner: Account):
    project = owner.new_project()["id"]
    first = owner.upload(
        project,
        text_pdf("Graph one", title="Graph neural networks for protein design"),
    )
    second = owner.upload(
        project,
        text_pdf("Graph two", title="Graph neural networks for molecule design"),
    )
    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text
    paper = first.json()
    other = second.json()
    for row, title in (
        (paper, "Graph neural networks for protein design"),
        (other, "Graph neural networks for molecule design"),
    ):
        patched = owner.client.patch(
            f"/api/v1/projects/{project}/papers/{row['id']}", json={"title": title}
        )
        assert patched.status_code == 200, patched.text
    version = paper["current_version"]["id"]
    endpoint = f"/api/v1/projects/{project}/papers/{paper['id']}/versions/{version}/reading"
    assert owner.client.put(endpoint, json={"read": True}).status_code == 200

    topics = card(overview(owner), project)["reading_topics"]
    terms = {topic["term"]: topic for topic in topics}
    assert terms["graph"] == {"term": "graph", "papers": 2, "read_papers": 1}
    # Each paper contributes a term once even when it repeats in title and abstract.
    assert terms["neural"]["papers"] == 2
    assert len(topics) <= 8


def rename(account: Account, project_id: str, paper_id: str, title: str) -> None:
    response = account.client.patch(
        f"/api/v1/projects/{project_id}/papers/{paper_id}", json={"title": title}
    )
    assert response.status_code == 200, response.text


def upload_named(account: Account, project_id: str, marker: str, title: str) -> dict:
    response = account.upload(project_id, text_pdf(marker))
    assert response.status_code == 202, response.text
    paper = response.json()
    rename(account, project_id, paper["id"], title)
    return paper


def test_topic_coverage_is_capped_deterministic_and_handles_cjk_and_blank_titles(owner: Account):
    project = owner.new_project()["id"]
    for index in range(10):
        upload_named(owner, project, f"latin {index}", f"term{index:02d}x")
    cjk = [upload_named(owner, project, f"cjk {index}", "知识图谱") for index in range(2)]
    upload_named(owner, project, "punctuation", "!!! ??? ---")
    upload_named(owner, project, "blank", "   ")

    version = cjk[0]["current_version"]["id"]
    endpoint = f"/api/v1/projects/{project}/papers/{cjk[0]['id']}/versions/{version}/reading"
    assert owner.client.put(endpoint, json={"read": True}).status_code == 200

    first = card(overview(owner), project)["reading_topics"]
    second = card(overview(owner), project)["reading_topics"]
    assert first == second  # same rows, same order: no set/dict iteration leaks out.
    assert len(first) == 8  # TOPIC_LIMIT, even though more than eight terms exist.
    terms = {item["term"]: item for item in first}
    # CJK runs contribute overlapping two-character chunks and carry the read count.
    for term in ("知识", "识图", "图谱"):
        assert terms[term] == {"term": term, "papers": 2, "read_papers": 1}
    # Punctuation-only and whitespace-only titles contribute no terms at all.
    assert not any(term in terms for term in ("!!!", "???", "---"))
    # With equal counts the remaining slots are chosen lexicographically.
    assert [item["term"] for item in first[3:]] == [f"term{index:02d}x" for index in range(5)]


def test_deleted_pdf_version_drops_out_of_reading_coverage(owner: Account):
    project, paper, version = target(owner)
    assert Worker().run_once()
    endpoint = f"{paper}/versions/{version}/reading"
    assert owner.client.put(endpoint, json={"read": True}).status_code == 200
    assert overview(owner)["reading_coverage"] == {"current_versions": 1, "read_versions": 1}
    assert owner.client.delete(paper).status_code == 204
    assert owner.client.get(endpoint).status_code == 404
    assert card(overview(owner), project)["reading_coverage"] == {
        "current_versions": 0,
        "read_versions": 0,
    }
