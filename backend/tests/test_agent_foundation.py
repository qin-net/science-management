"""S019: run state, artifact versions, scope and original-source provenance."""

import hashlib
import os
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from researchos import agent_records as records
from researchos.db import get_engine, session_factory
from researchos.errors import ApiError
from researchos.main import app
from researchos.models import User
from researchos.worker import Worker
from tests.conftest import BACKEND_DIR, SERVER_URL, Account, _database_url, _recreate, add_member
from tests.pdf_samples import text_pdf


def create_run(db, owner: Account, project_id: uuid.UUID, **overrides):
    user = db.get_one(User, uuid.UUID(owner.user["id"]))
    args = {
        "workflow": "literature_analysis",
        "workflow_version": "test-v1",
        "agent_role": "researcher",
        "input_bytes": b"a private question",
        "step_budget": 4,
        **overrides,
    }
    return user, records.create_execution(db, user, project_id, **args)


def upload(owner: Account, project_id: uuid.UUID):
    response = owner.upload(str(project_id), text_pdf(), "source.pdf")
    assert response.status_code == 202, response.text
    assert Worker().run_once()
    paper = response.json()
    path = f"/api/v1/projects/{project_id}/papers/{paper['id']}"
    source = f"{path}/versions/{paper['current_version']['id']}"
    response = owner.client.get(f"{source}/blocks")
    assert response.status_code == 200 and response.json()["parsed"] is True
    return path, source, response.json()["items"][0]


def test_run_artifacts_are_immutable_scoped_and_durably_readable(owner, outsider):
    pid = uuid.UUID(owner.new_project()["id"])
    another = uuid.UUID(owner.new_project()["id"])
    url = f"/api/v1/projects/{pid}/agent-executions"
    task_url = f"/api/v1/projects/{pid}/tasks"
    task = owner.client.post(task_url, json={"title": "Read sources"})
    assert task.status_code == 201, task.text
    task_id = uuid.UUID(task.json()["id"])
    viewer = add_member(owner, "viewer")
    member = add_member(owner, "member")
    with session_factory()() as db:
        with pytest.raises(ApiError, match="task not found"):
            create_run(db, owner, another, task_id=task_id)
        with pytest.raises(ApiError, match="step budget"):
            create_run(db, owner, pid, step_budget=0)
        with pytest.raises(ApiError, match="run capability"):
            create_run(db, viewer, pid)
        user, run = create_run(db, owner, pid, task_id=task_id)
        _, sibling = create_run(db, owner, pid)
        assert run.status == "queued" and run.started_at is None
        with pytest.raises(ApiError, match="invalid execution state"):
            records.transition(db, user, pid, run.id, "succeeded")
        with pytest.raises(ApiError, match="not running"):
            records.publish_artifact(db, user, pid, run.id, text="Not yet")
        other_user = db.get_one(User, uuid.UUID(member.user["id"]))
        with pytest.raises(ApiError, match="only the execution creator"):
            records.transition(db, other_user, pid, run.id, "running")
        records.transition(db, user, pid, run.id, "running")
        with pytest.raises(ApiError, match="artifact type or size"):
            records.publish_artifact(db, user, pid, run.id, text="中" * 50000)
        first = records.publish_artifact(
            db, user, pid, run.id, text="First", media_type="text/markdown"
        )
        records.transition(db, user, pid, sibling.id, "running")
        with pytest.raises(ApiError, match="artifact not found"):
            records.publish_artifact(
                db, user, pid, sibling.id, text="X", artifact_id=first.artifact_id
            )
        second = records.publish_artifact(
            db, user, pid, run.id, text="第二版", artifact_id=first.artifact_id
        )
        records.transition(db, user, pid, run.id, "succeeded")
        for action in (
            lambda: records.transition(db, user, pid, run.id, "running"),
            lambda: records.publish_artifact(db, user, pid, run.id, text="Too late"),
        ):
            with pytest.raises(ApiError) as error:
                action()
            assert error.value.code == "execution_state_conflict"
        db.commit()

    get_engine().dispose()  # a new connection must see the same state and bytes
    detail_url = f"{url}/{run.id}"
    response = viewer.client.get(detail_url)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    detail = response.json()
    assert detail["execution"]["status"] == "succeeded"
    assert detail["execution"]["task_id"] == str(task_id)
    assert detail["execution"]["input_sha256"] == hashlib.sha256(b"a private question").hexdigest()
    assert detail["execution"]["started_at"] and detail["execution"]["finished_at"]
    assert b"a private question" not in response.content
    artifacts = detail["artifacts"]
    assert [item["id"] for item in artifacts] == [str(first.id), str(second.id)]
    assert [item["version_no"] for item in artifacts] == [1, 2]
    assert {item["artifact_id"] for item in artifacts} == {str(first.artifact_id)}
    assert len(viewer.client.get(url).json()) == 2
    assert len(viewer.client.get(url, params={"limit": 1, "offset": 1}).json()) == 1
    assert owner.client.post(url, json={}).status_code == 405
    assert TestClient(app).get(detail_url).status_code == 401
    assert outsider.client.get(detail_url).status_code == 404
    assert (
        owner.client.get(f"/api/v1/projects/{another}/agent-executions/{run.id}").status_code == 404
    )
    for row, text in ((first, "First"), (second, "第二版")):
        file_url = f"{detail_url}/artifacts/{row.id}/file"
        result = viewer.client.get(file_url)
        assert result.status_code == 200 and result.content == text.encode()
        assert result.headers["content-disposition"].startswith("attachment;")
        assert result.headers["cache-control"] == "private, no-store"
        assert hashlib.sha256(result.content).hexdigest() == row.sha256
        assert outsider.client.get(file_url).status_code == 404
        assert viewer.client.get(f"{url}/{sibling.id}/artifacts/{row.id}/file").status_code == 404

    assert owner.client.delete(f"{task_url}/{task_id}").status_code == 204
    assert viewer.client.get(detail_url).json()["execution"]["task_id"] is None
    archived = owner.client.patch(
        f"/api/v1/projects/{pid}", json={"expected_version": 1, "status": "archived"}
    )
    assert archived.status_code == 200
    assert viewer.client.get(detail_url).status_code == 200
    with session_factory()() as db, pytest.raises(ApiError, match="archived projects"):
        create_run(db, owner, pid)


def test_evidence_keeps_original_identifiers_across_reparse_replacement_and_deletion(owner):
    pid = uuid.UUID(owner.new_project()["id"])
    other = uuid.UUID(owner.new_project()["id"])
    path, source, block = upload(owner, pid)
    _, _, foreign = upload(owner, other)
    with session_factory()() as db:
        user, run = create_run(db, owner, pid)
        records.transition(db, user, pid, run.id, "running")
        with pytest.raises(ApiError, match="current source block not found"):
            records.record_evidence(db, user, pid, run.id, uuid.UUID(foreign["id"]))
        captured = records.record_evidence(db, user, pid, run.id, uuid.UUID(block["id"]))
        assert (
            records.record_evidence(db, user, pid, run.id, uuid.UUID(block["id"])).id == captured.id
        )
        db.commit()

    def evidence():
        response = owner.client.get(f"/api/v1/projects/{pid}/agent-executions/{run.id}")
        assert response.status_code == 200, response.text
        return response.json()["evidence"]

    (original,) = evidence()
    assert original["status"] == "current"
    assert original["block_id"] == block["id"] and original["bbox"] == block["bbox"]
    assert original["content_hash"] == block["content_hash"] and "text" not in original
    assert owner.client.post(f"{source}/parse").status_code == 202
    failed_worker = Worker(commands={"pdfium": ["/nonexistent-test-parser"]})
    while failed_worker.run_once():
        pass
    assert owner.client.get(path).json()["parse_job"]["status"] == "failed"
    assert evidence() == [original]
    assert owner.client.post(f"{source}/parse").status_code == 202
    assert Worker().run_once()
    assert evidence() == [{**original, "status": "superseded_parse"}]
    assert (
        owner.client.post(
            f"{path}/versions",
            content=text_pdf(),
            params={"filename": "new.pdf"},
            headers={"Content-Type": "application/pdf"},
        ).status_code
        == 202
    )
    assert Worker().run_once()
    assert evidence() == [{**original, "status": "superseded_version"}]
    assert owner.client.delete(path).status_code == 204
    assert evidence() == [{**original, "status": "missing"}]


def test_concurrent_publishes_get_distinct_versions(owner):
    pid = uuid.UUID(owner.new_project()["id"])
    with session_factory()() as db:
        user, run = create_run(db, owner, pid)
        records.transition(db, user, pid, run.id, "running")
        first = records.publish_artifact(db, user, pid, run.id, text="first")
        db.commit()

    def publish(text: str) -> int:
        with session_factory()() as db:
            actor = db.get_one(User, user.id)
            row = records.publish_artifact(
                db, actor, pid, run.id, text=text, artifact_id=first.artifact_id
            )
            db.commit()
            return row.version_no

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(publish, ["second writer", "third writer"])) == [2, 3]


def test_limits_cancellation_and_uncommitted_records(owner, monkeypatch):
    pid = uuid.UUID(owner.new_project()["id"])
    _, source, first = upload(owner, pid)
    response = owner.client.get(f"{source}/blocks")
    second = response.json()["items"][1]
    monkeypatch.setattr(records, "MAX_EVIDENCE", 1)
    monkeypatch.setattr(records, "MAX_ARTIFACTS", 1)
    with session_factory()() as db:
        user, run = create_run(db, owner, pid)
        records.transition(db, user, pid, run.id, "running")
        first_id = uuid.UUID(first["id"])
        saved = records.record_evidence(db, user, pid, run.id, first_id)
        assert records.record_evidence(db, user, pid, run.id, first_id).id == saved.id
        with pytest.raises(ApiError, match="evidence limit"):
            records.record_evidence(db, user, pid, run.id, uuid.UUID(second["id"]))
        records.publish_artifact(db, user, pid, run.id, text="first")
        with pytest.raises(ApiError, match="artifact version limit"):
            records.publish_artifact(db, user, pid, run.id, text="second")
        _, queued = create_run(db, owner, pid)
        cancelled = records.transition(db, user, pid, queued.id, "cancelled")
        assert cancelled.finished_at and cancelled.started_at is None
        db.commit()

    with session_factory()() as db:
        user, transient = create_run(db, owner, pid)
        records.transition(db, user, pid, transient.id, "running")
        records.publish_artifact(db, user, pid, transient.id, text="never committed")
        rolled_back_id = transient.id
        db.rollback()
    base = f"/api/v1/projects/{pid}/agent-executions"
    assert owner.client.get(f"{base}/{rolled_back_id}").status_code == 404
    assert len(owner.client.get(base).json()) == 2


def test_migration_0015_roundtrip():
    test_db = "researchos_test_agent_migration"
    _recreate(SERVER_URL, test_db)
    url = _database_url(SERVER_URL, test_db)
    engine = create_engine(url)

    def alembic(*args):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=BACKEND_DIR,
            env={**os.environ, "DATABASE_URL": url},
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    tables = {"agent_executions", "research_evidence", "artifact_versions"}
    try:
        alembic("upgrade", "0014")
        assert tables.isdisjoint(inspect(engine).get_table_names())
        alembic("upgrade", "0015")
        assert tables.issubset(inspect(engine).get_table_names())
        alembic("downgrade", "0014")
        assert tables.isdisjoint(inspect(engine).get_table_names())
        assert "figures" in {c["name"] for c in inspect(engine).get_columns("paper_versions")}
        alembic("upgrade", "0015")
        assert tables.issubset(inspect(engine).get_table_names())
    finally:
        engine.dispose()
