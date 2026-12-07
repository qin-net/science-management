"""Real LightRAG retrieval over parsed paper blocks (specs/lightrag-retrieval).

The backend is the installed ``lightrag-hku`` library with its JSON/NanoVectorDB/NetworkX
storage in a temporary directory. Embedding and LLM functions are deterministic stand-ins
injected through LightRAG's own ``embedding_func`` / ``llm_model_func`` seams, so the test
proves a real LightRAG insert and query without a network model call.
"""

import importlib.util
import uuid

import numpy as np
import pytest
from sqlalchemy import select

from researchos import knowledge, lightrag_backend
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.models import PaperBlock, PaperVersion
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import pdf_with_late_fact
from tests.test_ask import ask, reply_with


def parse(owner: Account, project_id: str) -> dict:
    response = owner.upload(project_id, pdf_with_late_fact())
    assert response.status_code == 202, response.text
    assert Worker().run_once()
    return response.json()


def fact_block(project_id: str) -> tuple[PaperBlock, uuid.UUID]:
    with session_factory()() as db:
        row = db.execute(
            select(PaperBlock, PaperVersion.paper_id)
            .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
            .where(
                PaperBlock.project_id == uuid.UUID(project_id),
                PaperBlock.parse_job_id == PaperVersion.current_parse_job_id,
                PaperBlock.text.contains("Orion"),
            )
        ).one()
        return row[0], row[1]


def vectors(model_dir: str, texts: list[str]) -> list[list[float]]:
    """A deterministic hash-like encoder: the Orion/percentage axis dominates."""
    result: list[list[float]] = []
    for text in texts:
        folded = text.casefold()
        vector = [0.0] * knowledge.DIMENSIONS
        if "orion" in folded:
            vector[0] = 1.0
        if "percent" in folded:
            vector[1] = 1.0
        if "birds" in folded or "wetland" in folded:
            vector[2] = 1.0
        if not any(vector):
            vector[3] = 1.0
        norm = sum(value * value for value in vector) ** 0.5 or 1.0
        result.append([value / norm for value in vector])
    return result


async def fake_embedding(texts: list[str], **_kwargs) -> np.ndarray:
    return np.asarray(vectors("test-model", texts), dtype=np.float32)


async def fake_llm(
    prompt: str, system_prompt: str | None = None, history_messages=None, **_kwargs
) -> str:
    return (
        "entity<|#|>Orion trial<|#|>experiment<|#|>The Orion trial measured a percentage.<|#|>\n"
        "relation<|#|>Orion trial<|#|>ResearchOS<|#|>belongs to<|#|>It is project evidence.<|#|>\n"
        "<|COMPLETE|>"
    )


@pytest.fixture
def lightrag_settings(settings, tmp_path, monkeypatch):
    settings.set(
        lightrag_enabled=True,
        lightrag_working_dir=str(tmp_path / "lightrag"),
        lightrag_mode="naive",
        private_embedding_model_dir="test-model",
    )
    monkeypatch.setattr(knowledge, "embed", vectors)
    monkeypatch.setattr(lightrag_backend, "_embedding_func", lambda settings: fake_embedding)
    monkeypatch.setattr(lightrag_backend, "_llm_func", lambda settings: fake_llm)
    return settings


# The real-insert tests need the optional lightrag-hku extra; without it the backend is
# explicitly unavailable, which is covered by the third test.
requires_lightrag = pytest.mark.skipif(
    importlib.util.find_spec("lightrag") is None, reason="lightrag-hku is not installed"
)


@requires_lightrag
def test_real_lightrag_insert_and_query_returns_seeded_block(owner, lightrag_settings):
    project = owner.new_project()["id"]
    parse(owner, project)
    block, paper_id = fact_block(project)
    assert "Orion" in block.text

    with session_factory()() as db:
        result = lightrag_backend.index_project(
            db,
            uuid.UUID(project),
            get_settings(),
            embedding_func=fake_embedding,
            llm_model_func=fake_llm,
        )
        assert result.inserted >= 1
        assert result.skipped == 0
        assert result.total_blocks >= 1
        hits = lightrag_backend.retrieve(
            db,
            uuid.UUID(project),
            get_settings(),
            "What percentage did the Orion trial achieve?",
            5,
            embedding_func=fake_embedding,
            llm_model_func=fake_llm,
        )

    assert hits
    assert hits[0].block.id == block.id
    assert hits[0].paper_id == paper_id
    assert hits[0].version_id == block.paper_version_id
    assert hits[0].page_no == block.page_no
    assert "Orion" in hits[0].text
    assert hits[0].start < hits[0].end <= len(block.text)
    assert hits[0].score is None  # no score was invented

    # A second index run is idempotent because ids are deterministic.
    with session_factory()() as db:
        again = lightrag_backend.index_project(
            db,
            uuid.UUID(project),
            get_settings(),
            embedding_func=fake_embedding,
            llm_model_func=fake_llm,
        )
    assert again.inserted == 0
    assert again.skipped == result.total_blocks


@requires_lightrag
def test_lightrag_endpoints_map_hits_and_enforce_acl(owner, lightrag_settings):
    project = owner.new_project()["id"]
    parse(owner, project)
    block, paper_id = fact_block(project)
    with session_factory()() as db:
        lightrag_backend.index_project(
            db,
            uuid.UUID(project),
            get_settings(),
            embedding_func=fake_embedding,
            llm_model_func=fake_llm,
        )
    viewer = add_member(owner, "viewer")
    outsider = sign_up()

    status = viewer.client.get(f"/api/v1/projects/{project}/knowledge/lightrag/status")
    assert status.status_code == 200, status.text
    assert status.json()["available"] is True
    assert status.json()["indexed_documents"] >= 1
    assert (
        outsider.client.get(f"/api/v1/projects/{project}/knowledge/lightrag/status").status_code
        == 404
    )

    query = viewer.client.post(
        f"/api/v1/projects/{project}/knowledge/lightrag/query",
        json={"question": "What percentage did the Orion trial achieve?", "limit": 3},
    )
    assert query.status_code == 200, query.text
    hit = query.json()["hits"][0]
    assert uuid.UUID(hit["block_id"]) == block.id
    assert uuid.UUID(hit["paper_id"]) == paper_id
    assert uuid.UUID(hit["version_id"]) == block.paper_version_id
    assert "Orion" in hit["text"]
    assert query.json()["mode"] == "naive"

    # Adding/rebuilding an index spends the embedding allowance, so a viewer cannot.
    assert (
        viewer.client.post(f"/api/v1/projects/{project}/knowledge/lightrag/index").status_code
        == 403
    )
    indexed = owner.client.post(f"/api/v1/projects/{project}/knowledge/lightrag/index")
    assert indexed.status_code == 200, indexed.text
    assert indexed.json()["inserted"] == 0


def test_disabled_lightrag_is_explicit_and_keeps_the_old_path(owner, lightrag_settings, model_api):
    project = owner.new_project()["id"]
    parse(owner, project)
    block, _paper_id = fact_block(project)
    # Every change goes through the fixture's monkeypatch: a direct assignment would outlive
    # this test and change later tests in the same process (the full suite runs in one).
    lightrag_settings.set(lightrag_enabled=False)

    status = owner.client.get(f"/api/v1/projects/{project}/knowledge/lightrag/status")
    assert status.status_code == 200
    assert status.json()["enabled"] is False
    assert status.json()["reason"] == "disabled"
    refused = owner.client.post(
        f"/api/v1/projects/{project}/knowledge/lightrag/query",
        json={"question": "Orion?", "limit": 3},
    )
    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "lightrag_disabled"

    # With LightRAG off and an empty index, ask falls back to the existing pgvector path.
    lightrag_settings.set(
        lightrag_enabled=True,
        lightrag_working_dir=str(get_settings().lightrag_working_dir) + "-empty",
        private_embedding_model_dir="test-model",
        model_context_chars=95,
    )

    def old_retrieve(db, project_id, versions, model_dir, question, limit):
        fresh = db.get(PaperBlock, block.id)
        return [knowledge.Hit(fresh, 0, min(len(fresh.text), 60), 0.9)]

    import researchos.knowledge as knowledge_module

    original = knowledge_module.retrieve
    knowledge_module.retrieve = old_retrieve
    try:
        reply_with(model_api, [{"text": "Orion reached 71 percent.", "block_numbers": [1]}])
        response = ask(owner, project, "What percentage did the Orion trial achieve?")
    finally:
        knowledge_module.retrieve = original
    assert response.status_code == 200, response.text
    assert response.json()["retrieved"] is True
    assert model_api.calls
