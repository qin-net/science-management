"""Graphiti temporal graph adapter (specs/graphiti-temporal-graph).

The adapter's derivation from real ResearchOS objects and its explicit unavailable
states are tested locally. The Neo4j roundtrip is an integration test gated on
``GRAPHITI_NEO4J_URI``; it uses graphiti-core's real API with deterministic LLM and
embedding clients, so it does not call a public model.
"""

import os
import uuid
from typing import get_origin

import pytest
from sqlalchemy import select

from researchos import graphiti_backend
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.models import Decision, Meeting, Note, Paper, Project, utcnow
from researchos.worker import Worker
from tests.conftest import add_member, sign_up
from tests.pdf_samples import text_pdf


def parse_paper(owner, project_id: str) -> dict:
    response = owner.upload(project_id, text_pdf("A paper that supports a decision."))
    assert response.status_code == 202, response.text
    assert Worker().run_once()
    paper = response.json()
    titled = owner.client.patch(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}",
        json={"title": "A paper that supports a decision."},
    )
    assert titled.status_code == 200, titled.text
    return titled.json()


def seed_objects(owner, project_id: str) -> dict[str, uuid.UUID]:
    parse_paper(owner, project_id)
    with session_factory()() as db:
        project = db.get(Project, uuid.UUID(project_id))
        author = uuid.UUID(owner.user["id"])
        note = Note(
            workspace_id=project.workspace_id,
            project_id=project.id,
            author_id=author,
            body="The mentor suggested a narrower validation scope.",
            body_format="plain",
        )
        decision = Decision(
            workspace_id=project.workspace_id,
            project_id=project.id,
            title="Adopt the temporal graph",
            decision="Store project episodes in Graphiti with a group per project.",
            rationale="Decisions need their evidence and time preserved.",
            decided_at=utcnow(),
            created_by=author,
            updated_by=author,
        )
        meeting = Meeting(
            workspace_id=project.workspace_id,
            project_id=project.id,
            title="Weekly lab meeting",
            starts_at=utcnow(),
            duration_minutes=45,
            created_by=author,
        )
        paper = db.scalar(select(Paper).where(Paper.project_id == project.id))
        db.add_all([note, decision, meeting])
        db.commit()
        return {
            "paper": paper.id,
            "note": note.id,
            "decision": decision.id,
            "meeting": meeting.id,
        }


def test_note_episode_prefers_the_anchored_quote_over_the_whole_block(owner, settings):
    project_id = owner.new_project()["id"]
    parse_paper(owner, project_id)
    with session_factory()() as db:
        project = db.get(Project, uuid.UUID(project_id))
        paper = db.scalar(select(Paper).where(Paper.project_id == project.id))
        note = Note(
            workspace_id=project.workspace_id,
            project_id=project.id,
            paper_id=paper.id,
            version_id=paper.current_version_id,
            author_id=uuid.UUID(owner.user["id"]),
            body="The mentor suggested a narrower validation scope.",
            body_format="plain",
            anchor={
                "quote": "the anchored sentence",
                "text": "the entire source block text",
            },
        )
        db.add(note)
        db.commit()
        note_id = note.id

    with session_factory()() as db:
        spec = graphiti_backend.episode_for_object(
            db, uuid.UUID(project_id), "note", note_id
        )
    assert "Anchored quote: the anchored sentence" in spec.body
    assert "the entire source block text" not in spec.body


def test_graphiti_is_explicitly_unavailable_when_not_configured(owner, settings):
    project = owner.new_project()["id"]
    outsider = sign_up()
    viewer = add_member(owner, "viewer")

    status = owner.client.get(f"/api/v1/projects/{project}/graphiti/status")
    assert status.status_code == 200
    assert status.json()["enabled"] is False
    assert status.json()["available"] is False
    assert status.json()["reason"] == "disabled"
    assert status.json()["group_id"] == graphiti_backend.group_id(uuid.UUID(project))
    assert outsider.client.get(f"/api/v1/projects/{project}/graphiti/status").status_code == 404
    assert viewer.client.get(f"/api/v1/projects/{project}/graphiti/status").status_code == 200

    query = owner.client.post(
        f"/api/v1/projects/{project}/graphiti/query", json={"query": "temporal graph"}
    )
    assert query.status_code == 503
    assert query.json()["error"]["code"] == "graphiti_disabled"
    assert "facts" not in query.json()

    settings.set(graphiti_enabled=True, graphiti_neo4j_uri="")
    assert (
        viewer.client.get(f"/api/v1/projects/{project}/graphiti/status").json()["reason"]
        == "neo4j_not_configured"
    )


def test_episode_specs_are_derived_from_real_project_objects(owner, settings):
    project = owner.new_project()["id"]
    objects = seed_objects(owner, project)
    with session_factory()() as db:
        paper_spec = graphiti_backend.episode_for_object(
            db, uuid.UUID(project), "paper", objects["paper"]
        )
        note_spec = graphiti_backend.episode_for_object(
            db, uuid.UUID(project), "note", objects["note"]
        )
        decision_spec = graphiti_backend.episode_for_object(
            db, uuid.UUID(project), "decision", objects["decision"]
        )
        meeting_spec = graphiti_backend.episode_for_object(
            db, uuid.UUID(project), "meeting", objects["meeting"]
        )

    assert paper_spec.object_type == "paper"
    assert paper_spec.object_id == objects["paper"]
    assert paper_spec.reference_time.tzinfo is not None
    assert "A paper that supports a decision." in paper_spec.body
    assert note_spec.object_type == "note"
    assert "narrower validation scope" in note_spec.body
    assert decision_spec.object_type == "decision"
    assert "Store project episodes in Graphiti" in decision_spec.body
    assert decision_spec.reference_time.tzinfo is not None
    assert meeting_spec.object_type == "meeting"
    assert "Weekly lab meeting" in meeting_spec.body
    assert all(
        spec.metadata["project_id"] == project
        for spec in (paper_spec, note_spec, decision_spec, meeting_spec)
    )


def test_add_episode_enforces_acl_and_explicit_unavailability(owner, settings):
    project = owner.new_project()["id"]
    objects = seed_objects(owner, project)
    viewer = add_member(owner, "viewer")
    outsider = sign_up()
    body = {"object_type": "note", "object_id": str(objects["note"])}

    assert (
        outsider.client.post(f"/api/v1/projects/{project}/graphiti/episodes", json=body).status_code
        == 404
    )
    assert (
        viewer.client.post(f"/api/v1/projects/{project}/graphiti/episodes", json=body).status_code
        == 403
    )
    response = owner.client.post(f"/api/v1/projects/{project}/graphiti/episodes", json=body)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "graphiti_disabled"


class EmptyGraphLLMClient:
    """Graphiti-compatible LLM that returns no extracted entities, edges or duplicates."""

    def __init__(self):
        from graphiti_core.llm_client.client import LLMClient
        from graphiti_core.llm_client.config import LLMConfig

        class Client(LLMClient):
            def __init__(self):
                super().__init__(LLMConfig(model="test-empty"))

            async def _generate_response(
                self,
                messages,
                response_model=None,
                max_tokens=16384,
                model_size=None,
                *,
                model=None,
            ):
                if response_model is None:
                    return {}
                result = {}
                for name, value in response_model.model_fields.items():
                    if not value.is_required():
                        continue
                    annotation = value.annotation
                    if get_origin(annotation) is list:
                        result[name] = []
                    elif annotation is str:
                        result[name] = ""
                    elif annotation is bool:
                        result[name] = False
                    elif annotation is int:
                        result[name] = 0
                    else:
                        result[name] = None
                return result

        self.client = Client()

    def __getattr__(self, name):
        return getattr(self.client, name)


class FixedEmbedder:
    def __init__(self, dimension: int = 8):
        self.dimension = dimension

    async def create(self, input_data):
        if isinstance(input_data, str):
            return [0.05] * self.dimension
        return [[0.05] * self.dimension for _ in input_data]

    async def create_batch(self, input_data_list):
        return [[0.05] * self.dimension for _ in input_data_list]


class OrderedCrossEncoder:
    async def rank(self, query, passages):
        return [(passage, 0.0) for passage in passages]


@pytest.mark.skipif(
    not os.environ.get("GRAPHITI_NEO4J_URI"),
    reason="set GRAPHITI_NEO4J_URI to a disposable Neo4j to run the real Graphiti roundtrip",
)
def test_graphiti_real_neo4j_episode_roundtrip(owner, settings):
    """Uses graphiti-core's real Graphiti + Neo4j; skipped without the env var."""
    project = owner.new_project()["id"]
    objects = seed_objects(owner, project)
    settings.set(
        graphiti_enabled=True,
        graphiti_neo4j_uri=os.environ["GRAPHITI_NEO4J_URI"],
        graphiti_neo4j_user=os.environ.get("GRAPHITI_NEO4J_USER", "neo4j"),
        graphiti_neo4j_password=os.environ.get("GRAPHITI_NEO4J_PASSWORD", "researchos"),
    )
    # GraphitiClients validates isinstance against its own ABCs, not duck typing, so the
    # deterministic fakes must be wrapped in those base classes for the real roundtrip.
    from graphiti_core.cross_encoder.client import CrossEncoderClient
    from graphiti_core.embedder.client import EmbedderClient

    fake_embedder, fake_cross = FixedEmbedder(), OrderedCrossEncoder()

    class EmbedderAdapter(EmbedderClient):
        async def create(self, input_data):
            return await fake_embedder.create(input_data)

        async def create_batch(self, input_data_list):
            return await fake_embedder.create_batch(input_data_list)

    class CrossEncoderAdapter(CrossEncoderClient):
        async def rank(self, query, passages):
            return await fake_cross.rank(query, passages)

    llm_client = EmptyGraphLLMClient().client
    embedder = EmbedderAdapter()
    cross_encoder = CrossEncoderAdapter()
    with session_factory()() as db:
        result = graphiti_backend.add_episode(
            db,
            uuid.UUID(project),
            get_settings(),
            "note",
            objects["note"],
            llm_client=llm_client,
            embedder=embedder,
            cross_encoder=cross_encoder,
        )
    assert result["status"] == "ok"
    assert uuid.UUID(str(result["episode_uuid"]))
    assert result["group_id"] == graphiti_backend.group_id(uuid.UUID(project))

    listed = graphiti_backend.episodes(
        get_settings(),
        uuid.UUID(project),
        limit=5,
        llm_client=llm_client,
        embedder=embedder,
        cross_encoder=cross_encoder,
    )
    assert any(episode["uuid"] == result["episode_uuid"] for episode in listed)

    facts = graphiti_backend.search(
        get_settings(),
        uuid.UUID(project),
        "validation scope",
        5,
        llm_client=llm_client,
        embedder=embedder,
        cross_encoder=cross_encoder,
    )
    assert isinstance(facts, list)
    assert all(fact["group_id"] == result["group_id"] for fact in facts)
