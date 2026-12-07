"""The literature agent is orchestrated by a real compiled LangGraph state graph (AUDIT-02).

The endpoint tests keep the public JSON contract and read the persisted event ledger to prove
the node/tool path. The direct test compiles the graph and invokes it without the HTTP layer.
"""

import json
import uuid

from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import select

from researchos import literature_analysis
from researchos.agent_records import transition
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.models import (
    AgentExecution,
    AnalysisCheckpoint,
    ArtifactVersion,
    Project,
    ResearchEvidence,
    User,
)
from tests.fake_model import ModelReply
from tests.fake_upstream import Reply
from tests.test_literature_analysis import advance, project_base, reply, start

NODE_EVENTS = {
    "model_reserved",
    "search_requested",
    "external_reserved",
    "external_finished",
}


def _node_path(events: list[dict]) -> list[tuple[str, str | None]]:
    return [(event["kind"], event.get("node")) for event in events if event["kind"] in NODE_EVENTS]


def test_graph_runs_local_search_then_conditional_public_search(owner, model_api, upstream):
    pid, base = project_base(owner)
    model_api.queue_reply(reply("search", query="beta"))
    model_api.queue_reply(reply("external_search"))
    model_api.queue_reply(reply("report", claims=[{"text": "PDF finding.", "sources": [9]}]))
    path = start(owner, base, budget=3, public_keywords="  graph public fixture  ")

    first = advance(owner, path, 0)
    assert first["execution"]["status"] == "running"
    assert not upstream.seen["crossref"]

    second = advance(owner, path, 1)
    assert second["analysis"]["external_status"] == "results"
    assert second["analysis"]["external_leads"]
    assert len(upstream.seen["crossref"]) == 1
    request = upstream.seen["crossref"][0]
    assert request.query["query.bibliographic"] == ["graph public fixture"]
    assert not any(secret in request.request_line for secret in ("alpha", "beta", "finding"))

    third = advance(owner, path, 2)
    assert third["execution"]["status"] == "succeeded"
    assert third["analysis"]["reason"] == "report_published"

    detail = owner.client.get(path).json()
    # The persisted ledger is the call ledger: a local search decision, then the conditional
    # public-search node, all produced by the compiled graph.
    assert _node_path(detail["analysis"]["events"]) == [
        ("model_reserved", "decide"),
        ("search_requested", "draft"),
        ("model_reserved", "decide"),
        ("external_reserved", "search_public"),
        ("external_finished", "search_public"),
        ("model_reserved", "decide"),
    ]

    (evidence,) = detail["evidence"]
    assert evidence["status"] == "current"
    papers = owner.client.get(f"/api/v1/projects/{pid}/papers").json()["items"]
    assert evidence["paper_id"] in {paper["id"] for paper in papers}
    (artifact,) = detail["artifacts"]
    report = owner.client.get(f"{path}/artifacts/{artifact['id']}/file").text
    assert "PDF finding. [9]" in report and evidence["id"] in report

    for call in model_api.calls:
        body = json.dumps(call.body)
        assert "graph public fixture" not in body
        assert detail["analysis"]["external_leads"][0]["title"] not in body


def test_graph_does_not_enter_public_node_when_model_does_not_ask(owner, model_api, upstream):
    _, base = project_base(owner)
    model_api.queue_reply(reply("report", claims=[{"text": "Alpha baseline.", "sources": [1]}]))
    path = start(owner, base, public_keywords="authorized but unused keywords")

    done = advance(owner, path, 0)
    assert done["execution"]["status"] == "succeeded"
    assert done["analysis"]["reason"] == "report_published"
    assert done["analysis"]["external_status"] is None
    assert not done["analysis"]["external_leads"]
    assert not upstream.seen["crossref"]
    assert ("external_reserved", "search_public") not in _node_path(done["analysis"]["events"])
    assert _node_path(done["analysis"]["events"]) == [("model_reserved", "decide")]


def test_compiled_graph_invokes_directly_and_grounds_evidence(owner, model_api):
    pid, base = project_base(owner)
    model_api.queue_reply(reply("report", claims=[{"text": "Alpha baseline.", "sources": [1]}]))
    path = start(owner, base)
    ident = uuid.UUID(path.rsplit("/", 1)[-1])

    graph = literature_analysis.build_graph()
    assert isinstance(graph, CompiledStateGraph)

    with session_factory()() as db:
        user = db.get_one(User, uuid.UUID(owner.user["id"]))
        project = db.get_one(Project, uuid.UUID(pid))
        run = db.get_one(AgentExecution, ident)
        point = db.get_one(AnalysisCheckpoint, ident)
        transition(db, user, project.id, run.id, "running")
        db.commit()
        context = literature_analysis._GraphContext(
            db=db,
            settings=get_settings(),
            user=user,
            project_id=project.id,
            workspace_id=project.workspace_id,
            execution_id=run.id,
            run=run,
            point=point,
        )
        graph.invoke({"ctx": context, "run": run, "point": point})
        db.commit()

        run = db.get_one(AgentExecution, ident)
        point = db.get_one(AnalysisCheckpoint, ident)
        assert run.status == "succeeded"
        assert point.reason == "report_published"
        assert point.question is None and point.query is None and point.call_id is None
        assert _node_path(point.events) == [("model_reserved", "decide")]
        (evidence,) = list(db.scalars(select(ResearchEvidence)))
        (artifact,) = list(db.scalars(select(ArtifactVersion)))
        assert evidence.block_id is not None
        assert artifact.artifact_id
        assert str(evidence.id) in artifact.content.decode()


def test_graph_model_failure_finalizes_without_artifact_and_is_idempotent(owner, model_api):
    _, base = project_base(owner)
    path = start(owner, base)
    model_api.queue_reply(ModelReply(drop=True))

    failed = advance(owner, path, 0)
    assert failed["execution"]["status"] == "failed"
    assert failed["analysis"]["reason"] == "model_unavailable"
    assert _node_path(failed["analysis"]["events"]) == [("model_reserved", "decide")]
    detail = owner.client.get(path).json()
    assert detail["evidence"] == detail["artifacts"] == []

    assert advance(owner, path, 1)["execution"]["status"] == "failed"
    assert len(model_api.calls) == 1


def test_graph_public_failure_degrades_to_local_report_once(owner, model_api, upstream):
    _, base = project_base(owner)
    upstream.handlers["crossref"] = lambda _: Reply(status=503)
    model_api.queue_reply(reply("external_search"))
    model_api.queue_reply(reply("report", claims=[{"text": "PDF finding.", "sources": [1]}]))
    path = start(owner, base, public_keywords="graph failure fixture")

    first = advance(owner, path, 0)
    assert first["analysis"]["external_status"] == "unavailable"
    nodes = _node_path(first["analysis"]["events"])
    assert ("external_reserved", "search_public") in nodes
    assert ("external_finished", "search_public") in nodes

    second = advance(owner, path, 1)
    assert second["execution"]["status"] == "succeeded"
    detail = owner.client.get(path).json()
    assert detail["evidence"] and detail["artifacts"]
    assert len(upstream.seen["crossref"]) == 1
