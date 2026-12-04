"""BRAIN-01/03/04: deterministic project graph from stored objects and references."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import text

from researchos.api import brain_graph
from researchos.db import get_engine
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import text_pdf

GRAPH_PATH = "/api/v1/projects/{project_id}/brain-graph"
ALLOWED_RELATIONS = {
    "支持", "反驳", "改进", "派生", "验证", "复用", "对比", "冲突", "依赖",
}
ALLOWED_TYPES = {
    "paper", "method", "experiment", "dataset", "note", "decision", "meeting",
    "question", "hypothesis", "technique",
}


def graph(account: Account, project_id: str, **params):
    return account.client.get(GRAPH_PATH.format(project_id=project_id), params=params)


def seeded(owner: Account, project_id: str) -> dict[str, str]:
    """Create one stored object of each supported kind and the real references between them."""
    paper = owner.upload(project_id, text_pdf()).json()
    question = owner.client.post(
        f"/api/v1/projects/{project_id}/research-questions",
        json={
            "question": "Does the treatment change the score?",
            "scope": "One benchmark",
            "paper_ids": [paper["id"]],
        },
    ).json()
    question_path = f"/api/v1/projects/{project_id}/research-questions/{question['id']}"
    hypothesis = owner.client.post(
        f"{question_path}/hypotheses",
        json={"statement": "The treatment raises the score", "falsification": "No rise"},
    ).json()
    plan = owner.client.put(
        f"{question_path}/plan",
        json={
            "title": "Evaluation design",
            "method": "Controlled comparison",
            "validation": "Replicate twice",
            "expected_version": 0,
            "paper_ids": [paper["id"]],
            "hypothesis_ids": [hypothesis["id"]],
        },
    )
    assert plan.status_code == 200, plan.text
    note = owner.client.post(
        f"/api/v1/projects/{project_id}/notes",
        json={"body": "The score table needs a second reader", "paper_id": paper["id"]},
    ).json()
    meeting = owner.client.post(
        f"/api/v1/projects/{project_id}/meetings",
        json={
            "title": "Weekly sync",
            "starts_at": "2026-05-01T10:00:00+00:00",
            "timezone": "UTC",
            "duration_minutes": 30,
        },
    )
    assert meeting.status_code == 201, meeting.text
    decision = owner.client.post(
        f"/api/v1/projects/{project_id}/decisions",
        json={"title": "Keep the benchmark", "decision": "Use the original split"},
    )
    assert decision.status_code == 201, decision.text
    dataset = owner.client.post(
        f"/api/v1/projects/{project_id}/experiment-input-versions",
        json={"kind": "dataset", "name": "Benchmark", "version": "v1"},
    )
    assert dataset.status_code == 201, dataset.text
    environment = owner.client.post(
        f"/api/v1/projects/{project_id}/experiment-input-versions",
        json={"kind": "environment", "name": "CPU image", "version": "3.12"},
    )
    assert environment.status_code == 201, environment.text
    run = owner.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs",
        json={
            "title": "Baseline run",
            "commit": "a" * 40,
            "seed": 0,
            "result": "Baseline measured",
            "outcome": "completed",
            "dataset_input_id": dataset.json()["id"],
            "environment_input_id": environment.json()["id"],
        },
    )
    assert run.status_code == 201, run.text
    cell = owner.client.put(
        f"/api/v1/projects/{project_id}/literature-matrix/{paper['id']}/method",
        json={"text": "Shared baseline method", "expected_version": 0},
    )
    assert cell.status_code == 200, cell.text
    memory = owner.client.post(
        f"/api/v1/projects/{project_id}/memories",
        json={
            "kind": "fact",
            "title": "The benchmark is fixed",
            "body": "Do not change the split.",
            "source_refs": [
                {"object_type": "paper", "object_id": str(uuid.uuid4())},
                {"object_type": "task", "object_id": str(uuid.uuid4())},
            ],
        },
    )
    assert memory.status_code == 201, memory.text
    return {
        "paper": paper["id"],
        "question": question["id"],
        "hypothesis": hypothesis["id"],
        "note": note["id"],
        "meeting": meeting.json()["id"],
        "decision": decision.json()["id"],
        "dataset": dataset.json()["id"],
        "run": run.json()["id"],
    }


def test_entities_edges_provenance_and_table_use_only_stored_objects(owner, outsider):
    project_id = owner.new_project()["id"]
    ids = seeded(owner, project_id)
    response = graph(owner, project_id)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()

    assert body["empty"] is False
    assert body["project_id"] == project_id
    assert body["expansion"] is None
    assert [item["type"] for item in body["node_types"]] == [
        "paper", "method", "experiment", "dataset", "note", "decision", "meeting",
        "question", "hypothesis", "technique",
    ]
    assert {item["relation"] for item in body["relation_types"]} == ALLOWED_RELATIONS
    assert {node["type"] for node in body["nodes"]} <= ALLOWED_TYPES
    assert {edge["relation"] for edge in body["edges"]} <= ALLOWED_RELATIONS

    node_ids = {node["id"] for node in body["nodes"]}
    assert f"paper:{ids['paper']}" in node_ids
    assert f"question:{ids['question']}" in node_ids
    assert f"hypothesis:{ids['hypothesis']}" in node_ids
    assert f"note:{ids['note']}" in node_ids
    assert f"meeting:{ids['meeting']}" in node_ids
    assert f"decision:{ids['decision']}" in node_ids
    assert f"dataset:{ids['dataset']}" in node_ids
    assert f"experiment:{ids['run']}" in node_ids
    assert any(node["type"] == "method" for node in body["nodes"])

    for node in body["nodes"]:
        assert node["provenance"], node
        for item in node["provenance"]:
            uuid.UUID(item["object_id"])
            assert item["field"]
        assert node["type_label"]
        assert node["link"].startswith(f"/projects/{project_id}")

    edges = {(edge["source"], edge["target"], edge["relation"]) for edge in body["edges"]}
    assert (f"question:{ids['question']}", f"paper:{ids['paper']}", "依赖") in edges
    assert (
        f"question:{ids['question']}", f"hypothesis:{ids['hypothesis']}", "派生"
    ) in edges
    assert (f"note:{ids['note']}", f"paper:{ids['paper']}", "依赖") in edges
    assert (f"experiment:{ids['run']}", f"dataset:{ids['dataset']}", "复用") in edges
    for edge in body["edges"]:
        assert edge["provenance"], edge
        assert edge["relation_label"] == edge["relation"]

    # The plan references the same paper and hypothesis: one typed edge, two provenances.
    question_paper = next(
        edge
        for edge in body["edges"]
        if edge["source"] == f"question:{ids['question']}"
        and edge["target"] == f"paper:{ids['paper']}"
        and edge["relation"] == "依赖"
    )
    assert {item["object_type"] for item in question_paper["provenance"]} == {
        "research_question", "research_plan_version",
    }
    assert len(question_paper["provenance"]) == 2

    # Every node is represented in the accessible table, and the table carries provenance.
    table = body["table"]
    table_ids = {
        row["node_id"]
        for node in body["nodes"]
        for row in table
        if row["node_id"] == node["id"]
    }
    assert table_ids == node_ids
    assert all(row["source"]["object_type"] for row in table)
    assert any(row["relation"] == "派生" for row in table)
    assert any(row["relation"] == "复用" for row in table)
    assert body["counts"]["nodes"] == len(body["nodes"])
    assert body["counts"]["edges"] == len(body["edges"])
    assert body["counts"]["table_rows"] == len(table)

    # Another workspace/project never contributes nodes.
    other = owner.new_project("Other")["id"]
    other_node = owner.client.post(
        f"/api/v1/projects/{other}/research-questions",
        json={"question": "Unrelated question"},
    ).json()
    unrelated = graph(owner, other).json()
    assert f"question:{other_node['id']}" not in node_ids
    assert unrelated["counts"]["nodes"] == 1
    assert outsider.client.get(GRAPH_PATH.format(project_id=project_id)).status_code == 404


def test_dropped_weak_evidence_dedupe_and_caps(owner, monkeypatch):
    project_id = owner.new_project()["id"]
    ids = seeded(owner, project_id)
    body = graph(owner, project_id).json()

    coverage = body["coverage"]
    # One missing memory target, one task reference and one environment version link cannot be
    # drawn as supported typed edges; they are counted instead of guessed.
    assert coverage["dropped_edges"] >= 3
    assert coverage["dropped_by_reason"]["missing_target"] >= 1
    assert coverage["dropped_by_reason"]["unsupported_entity_type"] >= 2
    assert coverage["accepted_edges"] == len(body["edges"])
    assert coverage["candidate_edges"] == coverage["accepted_edges"] + coverage["dropped_edges"]
    assert coverage["truncated"] is False
    assert coverage["notes"]

    # Duplicate references from the question and the plan do not duplicate the edge.
    same = [
        edge
        for edge in body["edges"]
        if edge["source"] == f"question:{ids['question']}"
        and edge["target"] == f"paper:{ids['paper']}"
    ]
    assert len(same) == 1

    # A JSON reference that is not a UUID is reported, never turned into a guessed edge.
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE research_questions SET paper_ids = CAST(:value AS jsonb) "
                "WHERE id = :id"
            ),
            {"value": '["not-a-uuid"]', "id": ids["question"]},
        )
    invalid = graph(owner, project_id).json()
    assert invalid["coverage"]["dropped_by_reason"]["invalid_reference"] == 1

    monkeypatch.setattr(brain_graph, "NODE_CAP", 2)
    monkeypatch.setattr(brain_graph, "EDGE_CAP", 1)
    capped = graph(owner, project_id).json()
    assert len(capped["nodes"]) == 2
    assert len(capped["edges"]) <= 1
    assert capped["coverage"]["truncated"] is True
    assert capped["coverage"]["node_cap"] == 2
    assert capped["coverage"]["edge_cap"] == 1


def test_expansion_is_bounded_cycle_safe_and_404_for_unknown_or_foreign(owner):
    project_id = owner.new_project()["id"]
    ids = seeded(owner, project_id)
    root = f"question:{ids['question']}"

    depth_one = graph(owner, project_id, node_id=root, depth=1)
    assert depth_one.status_code == 200, depth_one.text
    first = depth_one.json()
    assert first["expansion"] == {
        "root": root, "depth": 1, "visited": 3, "truncated": False,
    }
    assert {node["id"] for node in first["nodes"]} == {
        root, f"paper:{ids['paper']}", f"hypothesis:{ids['hypothesis']}",
    }
    assert first["counts"]["nodes"] == 3

    depth_two = graph(owner, project_id, node_id=root, depth=2).json()
    assert f"method:" in str([node["id"] for node in depth_two["nodes"]])
    assert len({node["id"] for node in depth_two["nodes"]}) == len(depth_two["nodes"])

    # Cycles (or diamonds) cannot visit a node twice, and repeated calls are byte-stable apart
    # from the generated timestamp.
    again = graph(owner, project_id, node_id=root, depth=2).json()
    assert [node["id"] for node in depth_two["nodes"]] == [node["id"] for node in again["nodes"]]
    assert [edge["id"] for edge in depth_two["edges"]] == [edge["id"] for edge in again["edges"]]

    path = f"/api/v1/projects/{project_id}/brain-graph/nodes/{root}"
    assert owner.client.get(path, params={"depth": 2}).json()["nodes"] == depth_two["nodes"]

    assert graph(owner, project_id, node_id=f"paper:{uuid.uuid4()}").status_code == 404
    assert graph(owner, project_id, node_id="not-a-node").status_code == 404
    other = owner.new_project("Foreign")["id"]
    foreign = owner.client.post(
        f"/api/v1/projects/{other}/research-questions",
        json={"question": "Foreign question"},
    ).json()
    assert graph(owner, project_id, node_id=f"question:{foreign['id']}").status_code == 404
    assert owner.client.get(path, params={"depth": 4}).status_code == 422


def test_empty_archived_utc_and_deterministic_order(owner, outsider):
    empty_id = owner.new_project("Empty")["id"]
    empty = graph(owner, empty_id)
    assert empty.status_code == 200 and empty.headers["cache-control"] == "private, no-store"
    body = empty.json()
    assert body["empty"] is True
    assert body["nodes"] == body["edges"] == body["table"] == []
    assert body["counts"] == {"nodes": 0, "edges": 0, "table_rows": 0}
    assert body["coverage"]["dropped_edges"] == 0

    project_id = owner.new_project("Graph")["id"]
    seeded(owner, project_id)
    viewer = add_member(owner, "viewer")
    assert viewer.client.get(GRAPH_PATH.format(project_id=project_id)).status_code == 200
    assert outsider.client.get(GRAPH_PATH.format(project_id=project_id)).status_code == 404

    first = graph(viewer, project_id).json()
    second = graph(viewer, project_id).json()
    assert [node["id"] for node in first["nodes"]] == [node["id"] for node in second["nodes"]]
    assert [edge["id"] for edge in first["edges"]] == [edge["id"] for edge in second["edges"]]
    assert [row["node_id"] for row in first["table"]] == [row["node_id"] for row in second["table"]]
    stamp = datetime.fromisoformat(first["generated_at"].replace("Z", "+00:00"))
    assert stamp.tzinfo is not None and stamp.utcoffset() == UTC.utcoffset(None)
    for node in first["nodes"]:
        for key in ("created_at", "updated_at"):
            if node[key]:
                parsed = datetime.fromisoformat(node[key].replace("Z", "+00:00"))
                assert parsed.tzinfo is not None and parsed.utcoffset() == UTC.utcoffset(None)

    project = owner.client.get(f"/api/v1/projects/{project_id}").json()
    archived = owner.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    read = graph(viewer, project_id)
    assert read.status_code == 200
    assert read.json()["counts"]["nodes"] == first["counts"]["nodes"]
    assert owner.client.post(
        GRAPH_PATH.format(project_id=project_id)
    ).status_code == 405
