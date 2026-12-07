"""BRAIN-01/02/03/04/08: deterministic graph from stored objects and references."""

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, text

from researchos import collaboration, graph_retrieval
from researchos.api import brain_graph
from researchos.db import get_engine, session_factory
from researchos.models import Paper, PaperVersion
from tests.conftest import Account, add_member
from tests.pdf_samples import text_pdf
from tests.test_ask import parsed_paper

GRAPH_PATH = "/api/v1/projects/{project_id}/brain-graph"
SEARCH_PATH = "/api/v1/projects/{project_id}/brain-graph/search"
RELATIONS_PATH = "/api/v1/projects/{project_id}/brain-graph/relations"
ALLOWED_RELATIONS = {
    "支持", "反驳", "改进", "派生", "验证", "复用", "对比", "冲突", "依赖",
}
ALLOWED_TYPES = {
    "paper", "method", "experiment", "dataset", "note", "decision", "meeting",
    "question", "hypothesis", "technique", "draft", "author", "direction",
}


def graph(account: Account, project_id: str, **params):
    return account.client.get(GRAPH_PATH.format(project_id=project_id), params=params)


def search(account: Account, project_id: str, q: str | None = None, **params):
    values = dict(params)
    if q is not None:
        values["q"] = q
    return account.client.get(SEARCH_PATH.format(project_id=project_id), params=values)


def save_manuscript(owner: Account, project_id: str, question_id: str, **body):
    payload = {
        "title": "Treatment manuscript",
        "outline": "Treatment outline",
        "draft": "We study the treatment.",
        "expected_version": 0,
        "citations": [],
        **body,
    }
    return owner.client.put(
        f"/api/v1/projects/{project_id}/research-questions/{question_id}/manuscript",
        json=payload,
    )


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
        "question", "hypothesis", "technique", "draft", "author", "direction",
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


def test_author_and_direction_nodes_derive_from_stored_metadata(owner):
    project = owner.new_project("Direction project")
    project_id = project["id"]
    patched = owner.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"goal": "Causal inference", "expected_version": project["version"]},
    )
    assert patched.status_code == 200, patched.text
    first, _first_blocks = parsed_paper(owner, project_id, "author alpha", title="Causal Inference")
    second, _second_blocks = parsed_paper(owner, project_id, "author beta")
    blank, _blank_blocks = parsed_paper(owner, project_id, "author gamma")
    for paper_id, authors in ((first, ["Jane Doe"]), (second, [" jane   doe ", ""])):
        response = owner.client.patch(
            f"/api/v1/projects/{project_id}/papers/{paper_id}",
            json={"authors": authors},
        )
        assert response.status_code == 200, response.text
    # Blank names may also be stored directly; they must not become junk nodes.
    with get_engine().begin() as conn:
        conn.execute(
            text("UPDATE papers SET authors = CAST(:value AS jsonb) WHERE id = :id"),
            {"value": json.dumps(["", "   "]), "id": blank},
        )

    body = graph(owner, project_id).json()
    authors = [node for node in body["nodes"] if node["type"] == "author"]
    assert len(authors) == 1
    author = authors[0]
    assert author["type_label"] == "作者"
    assert collaboration.normalize(author["title"]) == "jane doe"
    assert {item["object_id"] for item in author["provenance"]} == {first, second}
    assert all(item["field"] == "authors" for item in author["provenance"])
    assert author["link"] == (
        f"/projects/{project_id}/papers/{author['provenance'][0]['object_id']}"
    )

    directions = {
        node["title"]: node for node in body["nodes"] if node["type"] == "direction"
    }
    assert "causal" in directions and "inference" in directions
    causal = directions["causal"]
    assert causal["type_label"] == "方向"
    sources = {
        (item["object_type"], item["object_id"], item["field"])
        for item in causal["provenance"]
    }
    assert ("project", project_id, "goal") in sources
    assert ("paper", first, "title") in sources
    # Provenance names the real stored source and the derived nodes are bounded by that data.
    assert body["coverage"]["source_objects"]["author_names"] == 1
    assert body["coverage"]["source_objects"]["direction_terms"] == len(directions)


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
    assert "method:" in str([node["id"] for node in depth_two["nodes"]])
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


# --- BRAIN-02: manuscript drafts and explicit experiment references ---------------------------


def test_draft_nodes_use_latest_manuscript_and_only_stored_citations(owner):
    project_id = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project_id, "draft evidence")
    question = owner.client.post(
        f"/api/v1/projects/{project_id}/research-questions",
        json={"question": "Does the treatment work?", "scope": "One benchmark"},
    ).json()
    saved = save_manuscript(
        owner,
        project_id,
        question["id"],
        draft="Prior work [[cite:smith]].",
        citations=[{"key": "smith", "block_id": blocks[0]["id"]}],
    )
    assert saved.status_code == 200, saved.text
    manuscript = saved.json()
    body = graph(owner, project_id).json()

    draft_id = f"draft:{manuscript['manuscript_id']}"
    draft = next(node for node in body["nodes"] if node["id"] == draft_id)
    assert draft["type"] == "draft" and draft["type_label"] == "草稿"
    assert draft["title"].startswith("Treatment manuscript")
    assert "草稿 v1" in draft["title"]
    assert any(
        item["object_type"] == "manuscript_version"
        and item["object_id"] == manuscript["id"]
        and item["field"] == "content"
        for item in draft["provenance"]
    )
    edges = {(edge["source"], edge["target"], edge["relation"]) for edge in body["edges"]}
    assert (draft_id, f"question:{question['id']}", "派生") in edges
    assert (draft_id, f"paper:{paper}", "依赖") in edges
    assert body["coverage"]["source_objects"]["manuscripts"] == 1

    # A stored reference to a paper that no longer exists is counted, never drawn.
    dangling = str(uuid.uuid4())
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE manuscript_versions SET content = jsonb_set("
                "content, '{references}', CAST(:value AS jsonb)) WHERE manuscript_id = :id"
            ),
            {
                "value": json.dumps([{"paper_id": dangling}]),
                "id": manuscript["manuscript_id"],
            },
        )
    after = graph(owner, project_id).json()
    assert after["coverage"]["dropped_by_reason"]["missing_target"] >= 1
    assert f"paper:{dangling}" not in {node["id"] for node in after["nodes"]}


def test_experiment_explicit_record_refs_draw_only_resolvable_edges(owner):
    project_id = owner.new_project()["id"]
    ids = seeded(owner, project_id)
    extra = {
        "hypothesis_id": ids["hypothesis"],
        "question_id": ids["question"],
        "plan_id": str(uuid.uuid4()),
    }
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE experiment_runs SET record = record || CAST(:extra AS jsonb) "
                "WHERE id = :id"
            ),
            {"extra": json.dumps(extra), "id": ids["run"]},
        )
    body = graph(owner, project_id).json()
    edges = {
        (edge["source"], edge["target"], edge["relation"], edge["provenance"][0]["field"])
        for edge in body["edges"]
    }
    assert (
        f"experiment:{ids['run']}",
        f"hypothesis:{ids['hypothesis']}",
        "验证",
        "record.hypothesis_id",
    ) in edges
    assert (
        f"experiment:{ids['run']}",
        f"question:{ids['question']}",
        "依赖",
        "record.question_id",
    ) in edges
    assert body["coverage"]["dropped_by_reason"]["missing_target"] >= 1

    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE experiment_runs SET record = record || "
                "CAST(:extra AS jsonb) WHERE id = :id"
            ),
            {"extra": json.dumps({"hypothesis_id": "not-a-uuid"}), "id": ids["run"]},
        )
    invalid = graph(owner, project_id).json()
    assert invalid["coverage"]["dropped_by_reason"]["invalid_reference"] >= 1


def test_method_nodes_dedupe_full_width_and_spacing_variants(owner):
    project_id = owner.new_project()["id"]
    first = owner.upload(project_id, text_pdf("first method")).json()
    second = owner.upload(project_id, text_pdf("second method")).json()
    for paper, method in (
        (first, "Transformer  Model"),
        (second, "Ｔｒａｎｓｆｏｒｍｅｒ Model"),
    ):
        saved = owner.client.put(
            f"/api/v1/projects/{project_id}/literature-matrix/{paper['id']}/method",
            json={"text": method, "expected_version": 0},
        )
        assert saved.status_code == 200, saved.text
    body = graph(owner, project_id).json()
    methods = [node for node in body["nodes"] if node["type"] == "method"]
    assert len(methods) == 1
    # The first line is normalized only for the id, never for display.
    assert methods[0]["title"] in {"Transformer Model", "Ｔｒａｎｓｆｏｒｍｅｒ Model"}


def test_dropped_pairs_are_counted_once_independent_of_reason():
    builder = brain_graph._Builder(uuid.uuid4())
    builder.drop("missing_target", "paper:a", "paper:b")
    builder.drop("unsupported_entity_type", "paper:a", "paper:b")
    assert builder.dropped_pairs() == {("paper:a", "paper:b")}
    assert builder.candidate_pairs() == {("paper:a", "paper:b")}
    # Both reasons remain visible for the coverage breakdown.
    assert builder.dropped["missing_target"] == 1
    assert builder.dropped["unsupported_entity_type"] == 1


# --- BRAIN-04: bounded graph search ----------------------------------------------------------


def test_search_is_bounded_case_insensitive_and_permission_scoped(
    owner, outsider, monkeypatch
):
    project_id = owner.new_project()["id"]
    ids = seeded(owner, project_id)
    viewer = add_member(owner, "viewer")

    upper = search(viewer, project_id, "WEEKLY")
    assert upper.status_code == 200, upper.text
    assert upper.headers["cache-control"] == "private, no-store"
    body = upper.json()
    assert {node["id"] for node in body["nodes"]} == {f"meeting:{ids['meeting']}"}
    assert body["empty"] is False
    assert body["counts"]["nodes"] == 1
    assert body["table"] and body["table"][0]["node_id"] == f"meeting:{ids['meeting']}"
    assert body["coverage"]["source_objects"]["meetings"] == 1
    for node in body["nodes"]:
        assert node["provenance"] and node["link"].startswith(f"/projects/{project_id}")

    detail = search(viewer, project_id, "measured").json()
    assert f"experiment:{ids['run']}" in {node["id"] for node in detail["nodes"]}

    assert search(viewer, project_id).status_code == 422
    assert search(viewer, project_id, "").status_code == 422
    assert search(viewer, project_id, "   ").status_code == 422
    assert search(outsider, project_id, "weekly").status_code == 404

    monkeypatch.setattr(brain_graph, "SEARCH_NODE_CAP", 1)
    bounded = search(viewer, project_id, "a").json()
    assert len(bounded["nodes"]) == 1
    assert bounded["coverage"]["truncated"] is True
    assert bounded["coverage"]["node_cap"] == 1


def test_search_keeps_only_edges_between_matching_nodes(owner):
    project_id = owner.new_project()["id"]
    question = owner.client.post(
        f"/api/v1/projects/{project_id}/research-questions",
        json={"question": "Does the treatment change the score?", "scope": "Treatment scope"},
    ).json()
    saved = save_manuscript(owner, project_id, question["id"])
    assert saved.status_code == 200, saved.text

    body = search(owner, project_id, "TREATMENT").json()
    matched = {node["id"] for node in body["nodes"]}
    assert f"question:{question['id']}" in matched
    assert f"draft:{saved.json()['manuscript_id']}" in matched
    assert body["edges"]
    assert all(edge["source"] in matched and edge["target"] in matched for edge in body["edges"])
    assert any(edge["relation"] == "派生" for edge in body["edges"])


# --- BRAIN-08: graph-relation retrieval ------------------------------------------------------


def test_graph_retrieval_ranks_method_linked_blocks_deterministically(owner):
    project_id = owner.new_project()["id"]
    first, _first_blocks = parsed_paper(owner, project_id, "shared baseline alpha")
    second, _second_blocks = parsed_paper(owner, project_id, "shared baseline beta")
    third, _third_blocks = parsed_paper(owner, project_id, "unrelated gamma")
    for paper in (first, third):
        cell = owner.client.put(
            f"/api/v1/projects/{project_id}/literature-matrix/{paper}/method",
            json={"text": "Shared baseline approach", "expected_version": 0},
        )
        assert cell.status_code == 200, cell.text

    with session_factory()() as db:
        usable = list(
            db.execute(
                select(Paper, PaperVersion)
                .join(PaperVersion, PaperVersion.id == Paper.current_version_id)
                .where(
                    Paper.project_id == uuid.UUID(project_id),
                    PaperVersion.current_parse_job_id.is_not(None),
                )
                .order_by(Paper.created_at, Paper.id)
            ).all()
        )
        first_hits = graph_retrieval.rank_blocks(
            db, uuid.UUID(project_id), usable, "shared baseline", budget=10000
        )
        second_hits = graph_retrieval.rank_blocks(
            db, uuid.UUID(project_id), usable, "shared baseline", budget=10000
        )

    assert first_hits
    assert [(hit.block.id, hit.score, hit.reason) for hit in first_hits] == [
        (hit.block.id, hit.score, hit.reason) for hit in second_hits
    ]
    paper_by_version = {version.id: paper for paper, version in usable}
    top = first_hits[0]
    assert paper_by_version[top.block.paper_version_id].id == uuid.UUID(first)
    assert "text" in top.reason and "method" in top.reason
    assert top.similarity == top.score
    # The third paper has no literal term but its stored method cell matches: the graph
    # relation alone selects blocks and names that relation as the reason.
    relation_only = [
        hit
        for hit in first_hits
        if paper_by_version[hit.block.paper_version_id].id == uuid.UUID(third)
    ]
    assert relation_only and all(
        "text" not in hit.reason and "method" in hit.reason for hit in relation_only
    )
    assert second  # the second parsed paper is a real comparable candidate


def test_graph_relations_endpoint_returns_stored_evidence(owner, outsider):
    project_id = owner.new_project()["id"]
    paper, _blocks = parsed_paper(owner, project_id, "evidence block")
    cell = owner.client.put(
        f"/api/v1/projects/{project_id}/literature-matrix/{paper}/method",
        json={"text": "Evidence method", "expected_version": 0},
    )
    assert cell.status_code == 200, cell.text
    viewer = add_member(owner, "viewer")

    response = viewer.client.get(
        RELATIONS_PATH.format(project_id=project_id), params={"q": "evidence"}
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["hits"] and body["counts"]["hits"] == len(body["hits"])
    hit = body["hits"][0]
    assert hit["paper_id"] == paper
    assert "text" in hit["reason"]
    assert 0 <= hit["start"] < hit["end"] <= len(hit["text"])
    assert body["counts"]["papers"] == 1
    # A small project is complete, but the per-source caps are still reported so a caller
    # can tell the difference between "no more evidence" and "bounded away".
    assert body["candidates"]["truncated"] is False
    assert body["candidates"]["omitted"] == {}
    assert body["candidates"]["caps"]["blocks"] == graph_retrieval.MAX_CANDIDATE_BLOCKS
    assert body["candidates"]["caps"]["papers"] == brain_graph.RELATION_PAPER_CAP
    assert outsider.client.get(
        RELATIONS_PATH.format(project_id=project_id), params={"q": "evidence"}
    ).status_code == 404
    assert viewer.client.get(
        RELATIONS_PATH.format(project_id=project_id), params={"q": "   "}
    ).status_code == 422


def test_graph_retrieval_caps_signal_sources_and_reports_omitted(owner, monkeypatch):
    project_id = owner.new_project()["id"]
    first, _first_blocks = parsed_paper(owner, project_id, "baseline alpha")
    second, _second_blocks = parsed_paper(owner, project_id, "baseline beta")
    for paper in (first, second):
        cell = owner.client.put(
            f"/api/v1/projects/{project_id}/literature-matrix/{paper}/method",
            json={"text": "Shared baseline approach", "expected_version": 0},
        )
        assert cell.status_code == 200, cell.text
    for suffix in ("one", "two"):
        question = owner.client.post(
            f"/api/v1/projects/{project_id}/research-questions",
            json={"question": f"Treatment question {suffix}"},
        ).json()
        saved = save_manuscript(
            owner, project_id, question["id"], draft=f"Treatment draft {suffix}"
        )
        assert saved.status_code == 200, saved.text

    with session_factory()() as db:
        usable = list(
            db.execute(
                select(Paper, PaperVersion)
                .join(PaperVersion, PaperVersion.id == Paper.current_version_id)
                .where(
                    Paper.project_id == uuid.UUID(project_id),
                    PaperVersion.current_parse_job_id.is_not(None),
                )
                .order_by(Paper.created_at, Paper.id)
            ).all()
        )
        monkeypatch.setattr(graph_retrieval, "MAX_SIGNAL_METHOD_CELLS", 1)
        monkeypatch.setattr(graph_retrieval, "MAX_SIGNAL_MANUSCRIPTS", 1)
        diagnostics = graph_retrieval.RetrievalDiagnostics()
        graph_retrieval.rank_blocks(
            db,
            uuid.UUID(project_id),
            usable,
            "treatment baseline",
            budget=10000,
            diagnostics=diagnostics,
        )

    assert diagnostics.truncated is True
    assert diagnostics.caps["method_cells"] == 1
    assert diagnostics.caps["manuscripts"] == 1
    assert diagnostics.omitted["method_cells"] == 1
    assert diagnostics.omitted["manuscripts"] == 1
    assert "questions" not in diagnostics.omitted
    assert "notes" not in diagnostics.omitted


def test_brain_graph_caps_source_reads_and_reports_omitted(owner, monkeypatch):
    project_id = owner.new_project()["id"]
    first, _first_blocks = parsed_paper(owner, project_id, "first cap paper")
    second, _second_blocks = parsed_paper(owner, project_id, "second cap paper")
    assert first != second
    for index in range(2):
        note = owner.client.post(
            f"/api/v1/projects/{project_id}/notes",
            json={"body": f"Cap note {index}", "paper_id": first},
        )
        assert note.status_code == 201, note.text
        question = owner.client.post(
            f"/api/v1/projects/{project_id}/research-questions",
            json={"question": f"Cap question {index}"},
        ).json()
        saved = save_manuscript(owner, project_id, question["id"])
        assert saved.status_code == 200, saved.text

    monkeypatch.setattr(brain_graph, "PAPER_CAP", 1)
    monkeypatch.setattr(brain_graph, "NOTE_CAP", 1)
    monkeypatch.setattr(brain_graph, "MANUSCRIPT_CAP", 1)
    body = graph(owner, project_id).json()
    coverage = body["coverage"]

    assert coverage["truncated"] is True
    assert coverage["source_caps"]["papers"] == 1
    assert coverage["source_caps"]["notes"] == 1
    assert coverage["source_caps"]["manuscripts"] == 1
    assert coverage["omitted_by_source"] == {
        "papers": 1,
        "notes": 1,
        "manuscripts": 1,
    }
    assert coverage["source_objects"]["papers"] == 1
    assert coverage["source_objects"]["notes"] == 1
    assert coverage["source_objects"]["manuscripts"] == 1
    # Only the capped manuscript contributes a draft node; no row was invented.
    assert sum(node["type"] == "draft" for node in body["nodes"]) == 1
