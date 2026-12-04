"""EXTRA-05: deterministic, provenance-only Idea Galaxy graph and expansion."""

import uuid
from datetime import datetime

from sqlalchemy import delete, update

from researchos import idea_galaxy
from researchos.db import get_engine
from researchos.idea_galaxy import neighbourhood_ids
from researchos.models import Paper, PaperBlock
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf

NODE_TYPES = {"problem", "hypothesis", "method", "technology"}


def parsed_paper(owner, pid: str, marker: str = "Method source") -> tuple[str, dict]:
    response = owner.upload(pid, text_pdf(marker), f"{marker}.pdf")
    assert response.status_code == 202, response.text
    paper = response.json()
    version = paper["current_version"]["id"]
    assert Worker().run_once()
    blocks = owner.client.get(
        f"/api/v1/projects/{pid}/papers/{paper['id']}/versions/{version}/blocks"
    )
    assert blocks.status_code == 200, blocks.text
    return paper["id"], blocks.json()["items"][0]


def add_question(owner, pid: str, paper_id: str | None = None) -> dict:
    payload = {"question": "Does treatment change the outcome?", "scope": "A fixed benchmark"}
    if paper_id:
        payload["paper_ids"] = [paper_id]
    response = owner.client.post(f"/api/v1/projects/{pid}/research-questions", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def add_hypothesis(owner, pid: str, question_id: str) -> dict:
    response = owner.client.post(
        f"/api/v1/projects/{pid}/research-questions/{question_id}/hypotheses",
        json={
            "statement": "Treatment increases the outcome",
            "falsification": "The outcome does not change under the same protocol",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def save_plan(owner, pid: str, question_id: str, hypothesis_id: str, paper_id: str) -> dict:
    response = owner.client.put(
        f"/api/v1/projects/{pid}/research-questions/{question_id}/plan",
        json={
            "title": "Protocol A",
            "method": "Run a controlled comparison on the recorded benchmark",
            "validation": "Compare the primary metric at a fixed threshold",
            "search_scope": "",
            "unknowns": "",
            "expected_version": 0,
            "hypothesis_ids": [hypothesis_id],
            "paper_ids": [paper_id],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def add_environment(owner, pid: str) -> dict:
    response = owner.client.post(
        f"/api/v1/projects/{pid}/experiment-input-versions",
        json={
            "kind": "environment",
            "name": "PyTorch",
            "version": "2.4",
            "source": "requirements.txt",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_method_cell(owner, pid: str, paper_id: str, block: dict, text: str = "Transformer") -> dict:
    response = owner.client.put(
        f"/api/v1/projects/{pid}/literature-matrix/{paper_id}/method",
        json={"text": text, "block_id": block["id"], "expected_version": 0},
    )
    assert response.status_code == 200, response.text
    return response.json()


def graph(account, pid: str) -> dict:
    response = account.client.get(f"/api/v1/projects/{pid}/idea-galaxy")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def seed(owner, pid: str) -> dict:
    paper_id, block = parsed_paper(owner, pid)
    question = add_question(owner, pid, paper_id)
    hypothesis = add_hypothesis(owner, pid, question["id"])
    save_plan(owner, pid, question["id"], hypothesis["id"], paper_id)
    add_environment(owner, pid)
    add_method_cell(owner, pid, paper_id, block)
    return {
        "paper_id": paper_id,
        "block": block,
        "question": question,
        "hypothesis": hypothesis,
    }


def test_assembles_typed_nodes_with_provenance_and_verbatim_quotes(owner, outsider):
    pid = owner.new_project()["id"]
    other = owner.new_project()["id"]
    seeded = seed(owner, pid)
    add_question(owner, other)
    viewer = add_member(owner, "viewer")

    data = graph(viewer, pid)
    nodes = data["nodes"]
    edges = data["edges"]
    by_id = {node["id"]: node for node in nodes}
    assert {node["type"] for node in nodes} == NODE_TYPES
    assert data["counts"] == {
        "problem": 1,
        "hypothesis": 1,
        "method": 2,
        "technology": 1,
        "total": 5,
    }
    assert all(node["provenance"] for node in nodes)
    assert all(node["type"] in NODE_TYPES for node in nodes)
    for node in nodes:
        requested = datetime.fromisoformat(node["created_at"].replace("Z", "+00:00"))
        assert requested.tzinfo is not None
        for ref in node["provenance"]:
            assert ref["object_id"] and uuid.UUID(ref["object_id"])

    problem = next(node for node in nodes if node["type"] == "problem")
    assert problem["id"] == f"problem:{seeded['question']['id']}"
    assert any(ref["object_type"] == "paper" for ref in problem["provenance"])
    assert [node["id"] for node in nodes if node["type"] == "problem"] == [problem["id"]]

    cell_node = by_id[f"method:cell:{seeded['paper_id']}"]
    assert cell_node["claim"] == "Transformer"
    (evidence,) = cell_node["evidence"]
    assert evidence["status"] == "current"
    assert evidence["quote"] and evidence["quote"] in seeded["block"]["text"]
    assert evidence["page_no"] == seeded["block"]["page_no"]
    assert evidence["block_id"] == seeded["block"]["id"]
    assert {ref["object_type"] for ref in cell_node["provenance"]} >= {
        "literature_matrix_cell",
        "paper",
        "paper_block",
    }

    assert {edge["type"] for edge in edges} == {"hypothesis_of", "method_for"}
    assert all(edge["source"] in by_id and edge["target"] in by_id for edge in edges)
    assert all(edge["provenance"] for edge in edges)

    assert outsider.client.get(f"/api/v1/projects/{pid}/idea-galaxy").status_code == 404
    assert data["truncated"] is False
    assert data["dropped"] == {"nodes": 0, "edges": 0, "evidence": 0}


def test_expansion_is_bounded_cycle_safe_and_rejects_unknown_nodes(owner):
    pid = owner.new_project()["id"]
    seeded = seed(owner, pid)
    root = f"problem:{seeded['question']['id']}"

    one = owner.client.get(
        f"/api/v1/projects/{pid}/idea-galaxy/expand",
        params={"node_id": root, "depth": 1},
    )
    assert one.status_code == 200, one.text
    direct = one.json()
    assert direct["center"] == root
    assert {node["id"] for node in direct["nodes"]} >= {root}
    assert all(
        edge["source"] in {node["id"] for node in direct["nodes"]}
        and edge["target"] in {node["id"] for node in direct["nodes"]}
        for edge in direct["edges"]
    )

    two = owner.client.get(
        f"/api/v1/projects/{pid}/idea-galaxy/expand",
        params={"node_id": root, "depth": 2},
    )
    assert two.status_code == 200
    assert two.json()["center"] == root
    too_deep = owner.client.get(
        f"/api/v1/projects/{pid}/idea-galaxy/expand",
        params={"node_id": root, "depth": 3},
    )
    assert too_deep.status_code == 422

    unknown = owner.client.get(
        f"/api/v1/projects/{pid}/idea-galaxy/expand",
        params={"node_id": f"problem:{uuid.uuid4()}"},
    )
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "idea_node_not_found"


def test_neighbourhood_walk_terminates_on_cycles():
    edges = [("a", "b"), ("b", "c"), ("c", "a"), ("c", "d")]
    assert neighbourhood_ids("a", edges, 1) == {"a", "b", "c"}
    assert neighbourhood_ids("a", edges, 2) == {"a", "b", "c", "d"}
    assert neighbourhood_ids("a", edges, 99) == {"a", "b", "c", "d"}


def test_dedupes_recorded_link_hosts_and_reports_caps(owner, monkeypatch):
    pid = owner.new_project()["id"]
    first = owner.upload(pid, text_pdf("First"), "first.pdf").json()["id"]
    second = owner.upload(pid, text_pdf("Second"), "second.pdf").json()["id"]
    with get_engine().begin() as conn:
        conn.execute(
            update(Paper)
            .where(Paper.id == first)
            .values(source_links={"landing_url": "https://github.com/acme/one"})
        )
        conn.execute(
            update(Paper)
            .where(Paper.id == second)
            .values(source_links={"open_access_url": "https://github.com/acme/two"})
        )
    get_engine().dispose()

    data = graph(owner, pid)
    links = [
        node for node in data["nodes"] if node["id"] == "technology:link:github.com"
    ]
    assert len(links) == 1
    paper_refs = [
        ref for ref in links[0]["provenance"] if ref["object_type"] == "paper"
    ]
    assert {ref["object_id"] for ref in paper_refs} == {first, second}
    assert all(ref["url"].startswith("https://github.com/") for ref in paper_refs)
    assert all(
        node["id"] != "technology:link:arxiv.org" for node in data["nodes"]
    )

    question = add_question(owner, pid)
    add_hypothesis(owner, pid, question["id"])
    monkeypatch.setattr(idea_galaxy, "MAX_GRAPH_NODES", 2)
    capped = graph(owner, pid)
    assert len(capped["nodes"]) == 2
    assert capped["truncated"] is True
    assert capped["dropped"]["nodes"] >= 1
    kept = {node["id"] for node in capped["nodes"]}
    assert all(edge["source"] in kept and edge["target"] in kept for edge in capped["edges"])


def test_empty_project_archived_readable_and_project_isolation(owner, outsider):
    pid = owner.new_project("Empty")["id"]
    empty = graph(owner, pid)
    assert empty["nodes"] == [] and empty["edges"] == []
    assert empty["counts"]["total"] == 0
    assert empty["truncated"] is False and empty["dropped"]["nodes"] == 0

    other = owner.new_project("Other")["id"]
    seeded_other = seed(owner, other)
    still_empty = graph(owner, pid)
    assert still_empty["nodes"] == []
    assert all(
        seeded_other["question"]["id"] not in node["id"] for node in still_empty["nodes"]
    )

    viewer = add_member(owner, "viewer")
    project = owner.client.get(f"/api/v1/projects/{other}").json()
    archived = owner.client.patch(
        f"/api/v1/projects/{other}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    archived_graph = viewer.client.get(f"/api/v1/projects/{other}/idea-galaxy")
    assert archived_graph.status_code == 200
    assert archived_graph.json()["counts"]["total"] > 0
    assert outsider.client.get(f"/api/v1/projects/{other}/idea-galaxy").status_code == 404


def test_stale_evidence_is_dropped_and_counted(owner):
    pid = owner.new_project()["id"]
    paper_id, block = parsed_paper(owner, pid)
    add_method_cell(owner, pid, paper_id, block)
    version = owner.client.get(f"/api/v1/projects/{pid}/papers/{paper_id}").json()[
        "current_version"
    ]["id"]
    # Re-parsing the same version is idempotent, so simulate a stale snapshot the way an
    # upstream re-parse would: the cited block's content hash no longer matches.
    with get_engine().begin() as conn:
        result = conn.execute(delete(PaperBlock).where(PaperBlock.id == block["id"]))
        assert result.rowcount == 1

    data = graph(owner, pid)
    node = next(item for item in data["nodes"] if item["id"] == f"method:cell:{paper_id}")
    # A stale source is reported as a non-current placeholder without quote text, never
    # as usable evidence (specs/idea-galaxy.md 3.2).
    assert all(item["quote"] is None for item in node["evidence"])
    assert all(item["status"] == "missing" for item in node["evidence"])
    assert data["dropped"]["evidence"] >= 1
    # The manually entered cell remains a real object, but no stale quote is shown.
    assert node["claim"] == "Transformer"
    assert all(ref["object_type"] != "paper_block" for ref in node["provenance"])


def test_response_order_is_deterministic(owner):
    pid = owner.new_project()["id"]
    seed(owner, pid)
    first = graph(owner, pid)
    second = graph(owner, pid)
    assert [node["id"] for node in first["nodes"]] == [
        node["id"] for node in second["nodes"]
    ]
    assert [edge["id"] for edge in first["edges"]] == [
        edge["id"] for edge in second["edges"]
    ]
