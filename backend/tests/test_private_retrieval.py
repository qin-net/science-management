"""Private full-text index against real PostgreSQL and parsed PDF source blocks."""

import os
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from researchos import knowledge, knowledge_worker
from researchos.db import session_factory
from researchos.models import PaperChunk, PaperIndex, utcnow
from researchos.worker import Worker
from tests.conftest import add_member, sign_up
from tests.pdf_samples import FACT, pdf_with_late_fact
from tests.test_ask import ask, blocks_of, reply_with, sent_blocks


def parse(owner, project_id, fact=FACT, paper_id=None):
    if paper_id is None:
        response = owner.upload(project_id, pdf_with_late_fact(fact))
    else:
        response = owner.client.post(
            f"/api/v1/projects/{project_id}/papers/{paper_id}/versions",
            params={"filename": "revision.pdf"},
            content=pdf_with_late_fact(fact),
            headers={"Content-Type": "application/pdf"},
        )
    assert response.status_code == 202, response.text
    assert Worker().run_once()
    return response.json()["id"]


def knowledge_query(account, project, question="What percentage did Orion achieve?", **body):
    return account.client.post(
        f"/api/v1/projects/{project}/knowledge/query", json={"question": question, **body}
    )


def index_one(model_dir="test-model"):
    with session_factory()() as db:
        return knowledge_worker.index_one(db, model_dir)


@pytest.fixture
def local_fake(monkeypatch, settings):
    def vectors(model_dir, sentences):
        return [
            [1.0, 0.0] + [0.0] * (knowledge.DIMENSIONS - 2)
            if "Orion" in sentence
            else [0.0, 1.0] + [0.0] * (knowledge.DIMENSIONS - 2)
            for sentence in sentences
        ]

    monkeypatch.setattr(
        knowledge, "passages", lambda model_dir, text: iter([(0, len(text), "passage: " + text)])
    )
    monkeypatch.setattr(knowledge, "embed", vectors)
    settings.set(private_embedding_model_dir="test-model", model_context_chars=95)
    return vectors


def test_private_hits_follow_selected_project_version_and_parse(owner, local_fake, model_api):
    project = owner.new_project()["id"]
    other = owner.new_project("Other")["id"]
    wanted = parse(owner, project)
    sibling = parse(owner, project, "The Orion trial achieved a 33 percent success rate.")
    foreign = parse(owner, other, "The Orion trial achieved a 99 percent success rate.")
    viewer = add_member(owner, "viewer")
    outsider = sign_up()

    assert knowledge_query(outsider, project).status_code == 404
    assert knowledge_query(viewer, project, paper_ids=[wanted, foreign]).status_code == 404
    pending = ask(owner, project, "What percentage did Orion achieve?", paper_ids=[wanted])
    assert pending.status_code == 409
    assert pending.json()["error"]["code"] == "retrieval_not_ready"
    assert model_api.calls == []

    assert [index_one() for _ in range(4)] == [True, True, True, False]
    hits = knowledge_query(viewer, project, paper_ids=[wanted], limit=1)
    assert hits.status_code == 200, hits.text
    hit = hits.json()[0]
    expected_block = next(
        block for block in blocks_of(owner, project, wanted) if FACT in block["text"]
    )
    assert hit["evidence"]["block_id"] == expected_block["id"]
    assert hit["evidence"]["text"] == FACT
    assert hit["evidence"]["page_no"] == 13
    assert hit["evidence"]["range"] == [0, len(FACT)]
    assert hit["evidence"]["range_bbox"] is not None
    assert hit["similarity"] == pytest.approx(1.0)
    assert all(
        item["evidence"]["paper_id"] in (wanted, sibling)
        for item in knowledge_query(viewer, project).json()
    )
    assert model_api.calls == []

    reply_with(model_api, [{"text": "71 percent", "block_numbers": [1]}])
    response = ask(owner, project, "What percentage did Orion achieve?", paper_ids=[wanted])
    assert response.status_code == 200, response.text
    assert response.json()["retrieved"]
    assert [block.text for block in sent_blocks(model_api)] == [FACT]
    assert response.json()["segments"][0]["evidence"][0] == hit["evidence"]

    version = hit["evidence"]["version_id"]
    current = f"/api/v1/projects/{project}/papers/{wanted}/versions/{version}"
    reparsed = owner.client.post(f"{current}/parse")
    assert reparsed.status_code == 202, reparsed.text
    assert Worker().run_once()
    assert knowledge_query(viewer, project, paper_ids=[wanted]).status_code == 409
    assert index_one()
    new_hit = knowledge_query(viewer, project, paper_ids=[wanted], limit=1).json()[0]["evidence"]
    assert new_hit["block_id"] != expected_block["id"]
    assert new_hit["text"] == FACT

    parse(owner, project, "The Orion trial then achieved a 21 percent success rate.", wanted)
    assert index_one()
    assert knowledge_query(viewer, project, paper_ids=[wanted], limit=1).json()[0]["evidence"][
        "version_id"
    ] != version
    reply_with(model_api, [{"text": "71 percent", "block_numbers": [1]}])
    reply = owner.client.post(
        f"{current}/ask", json={"question": "What percentage did Orion achieve?"}
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["segments"][0]["evidence"][0]["version_id"] == version
    assert reply.json()["segments"][0]["evidence"][0]["block_id"] == new_hit["block_id"]

    deletion = owner.client.delete(f"/api/v1/projects/{project}/papers/{wanted}")
    assert deletion.status_code == 204, deletion.text
    assert knowledge_query(viewer, project, paper_ids=[wanted]).status_code == 404
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(PaperIndex)) == 2
        assert db.scalar(select(func.count()).select_from(PaperChunk)) == 26


def test_incomplete_index_is_hidden_and_retried(owner, local_fake, monkeypatch):
    project = owner.new_project()["id"]
    parse(owner, project)
    monkeypatch.setattr(knowledge_worker, "BATCH_SIZE", 1)
    calls = 0

    def broken(model_dir, sentences):
        nonlocal calls
        calls += 1
        if calls > 1:
            raise ValueError("private text should never appear in the error")
        return local_fake(model_dir, sentences)

    monkeypatch.setattr(knowledge, "embed", broken)
    with session_factory().begin() as lock:
        assert lock.scalar(select(func.pg_try_advisory_xact_lock(knowledge_worker.ADVISORY_LOCK)))
        assert not index_one()
    assert calls == 0
    assert index_one()
    assert not index_one()
    with session_factory().begin() as db:
        assert db.scalar(select(PaperIndex.status)) == "retry"
        assert db.scalar(select(func.count()).select_from(PaperChunk)) == 0
        db.execute(update(PaperIndex).values(next_attempt_at=utcnow() - timedelta(seconds=1)))
    failure = knowledge_query(owner, project)
    assert failure.status_code == 409
    assert "private text" not in failure.text
    monkeypatch.setattr(knowledge, "embed", local_fake)
    assert index_one()
    assert not index_one()
    assert knowledge_query(owner, project, limit=1).json()[0]["evidence"]["text"] == FACT


def test_real_e5_returns_late_fact_in_english_and_chinese(owner, settings):
    model_dir = os.environ.get("TEST_E5_MODEL_DIR")
    if not model_dir:
        pytest.skip("set TEST_E5_MODEL_DIR to verified E5 files")
    settings.set(private_embedding_model_dir=model_dir)
    project = owner.new_project()["id"]
    wanted = parse(owner, project)
    assert index_one(model_dir)
    for question in (
        "What proportion of the Orion validation attempts worked?",
        "Orion 试验的验证成功率是多少？",
    ):
        hits = knowledge_query(owner, project, question, paper_ids=[wanted], limit=2)
        assert hits.status_code == 200, hits.text
        assert hits.json()[0]["evidence"]["text"] == FACT
        assert hits.json()[0]["similarity"] > hits.json()[1]["similarity"]

    content = ("艰难𠮷的文本中含有数字和非BMP字符。" * 150) + "End of text."
    spans = list(knowledge.passages(model_dir, content))
    assert spans[0][0] == 0 and spans[-1][1] == len(content)
    for i, (start, end, passage) in enumerate(spans):
        assert passage == f"passage: {content[start:end]}"
        assert i == 0 or start <= spans[i - 1][1]
