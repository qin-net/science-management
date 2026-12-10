"""Deterministic branch coverage for the local API modules.

Everything here runs against the real test database and TestClient, but every external seam
(PaperAgent transport, DVC store, health session) is replaced by an in-memory object. No
socket, subprocess, DVC package or real service is touched.
"""

import base64
import uuid

from pydantic import SecretStr
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from researchos import dvc_store, paperagent
from researchos.api import health
from researchos.db import session_factory
from researchos.errors import ApiError
from researchos.models import (
    AgentEvalDataset,
    AgentEvalDatasetRevision,
    ExperimentArtifact,
    ExperimentInputVersion,
    PaperAgentRun,
)
from researchos.paperagent import UPSTREAM_COMMIT

PAPERAGENT = "/api/v1/projects/{pid}/paperagent"
RUN_PAYLOAD = {
    "title": "DVC export run",
    "commit": "b" * 40,
    "seed": 7,
    "outcome": "completed",
    "dataset_version": "v1",
    "environment": "CPU",
    "result": "Reported",
}


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _configure(settings) -> None:
    settings.set(
        paperagent_base_url="http://paperagent.invalid",
        paperagent_token=SecretStr("tok"),
        paperagent_email="",
        paperagent_password=SecretStr(""),
        paperagent_auto_register=False,
        paperagent_attachments_max_files=10,
        paperagent_attachment_max_bytes=1024,
        paperagent_attachments_max_total_bytes=4096,
        paperagent_output_max_bytes=1024,
        paperagent_output_max_files=10,
        paperagent_import_max_total_bytes=4096,
    )


def _unconfigure(settings) -> None:
    settings.set(
        paperagent_base_url="",
        paperagent_token=SecretStr(""),
        paperagent_email="",
        paperagent_password=SecretStr(""),
    )


def _insert_run(
    pid: str,
    uid: str,
    *,
    work_id: str | None = "work-1",
    status: str = "running",
    attachments: list | None = None,
) -> str:
    with session_factory()() as db:
        row = PaperAgentRun(
            project_id=uuid.UUID(pid),
            created_by=uuid.UUID(uid),
            title="Run",
            question="Question",
            external_work_id=work_id,
            status=status,
            upstream_commit=UPSTREAM_COMMIT,
            attachments=attachments or [],
        )
        db.add(row)
        db.commit()
        return str(row.id)


def _raise(code: str, message: str = "down", *, upstream_status: int | None = None):
    def _boom(*args, **kwargs):
        raise paperagent.PaperAgentError(code, message, upstream_status=upstream_status)

    return _boom


# --- PaperAgent API branches -------------------------------------------------------------


def test_unknown_run_and_output_are_not_found(owner, settings):
    _configure(settings)
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)
    missing = uuid.uuid4()

    assert owner.client.get(f"{root}/runs/{missing}").status_code == 404
    assert owner.client.get(f"{root}/runs/{missing}/outputs").status_code == 404
    assert owner.client.get(f"{root}/runs/{missing}/experiments").status_code == 404
    assert owner.client.post(f"{root}/runs/{missing}/import", json={}).status_code == 404
    assert owner.client.post(f"{root}/runs/{missing}/pause").status_code == 404

    run_id = _insert_run(pid, owner.user["id"])
    download = owner.client.get(f"{root}/runs/{run_id}/outputs/{uuid.uuid4()}/download")
    assert download.status_code == 404
    assert download.json()["error"]["code"] == "not_found"


def test_attachment_size_and_count_limits(owner, settings):
    _configure(settings)
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)

    settings.set(paperagent_attachments_max_files=1)
    too_many = owner.client.post(
        f"{root}/runs",
        json={
            "question": "q",
            "attachments": [
                {"filename": "a.txt", "content_base64": _b64(b"a")},
                {"filename": "b.txt", "content_base64": _b64(b"b")},
            ],
        },
    )
    assert too_many.status_code == 422
    assert "at most 1 attachments" in too_many.json()["error"]["message"]

    settings.set(paperagent_attachments_max_files=10, paperagent_attachment_max_bytes=2)
    oversize = owner.client.post(
        f"{root}/runs",
        json={
            "question": "q",
            "attachments": [{"filename": "big", "content_base64": _b64(b"abc")}],
        },
    )
    assert oversize.status_code == 422
    assert "exceeds the per-file size limit" in oversize.json()["error"]["message"]

    settings.set(paperagent_attachment_max_bytes=10, paperagent_attachments_max_total_bytes=5)
    total = owner.client.post(
        f"{root}/runs",
        json={
            "question": "q",
            "attachments": [
                {"filename": "a", "content_base64": _b64(b"abc")},
                {"filename": "b", "content_base64": _b64(b"def")},
            ],
        },
    )
    assert total.status_code == 422
    assert "total size limit" in total.json()["error"]["message"]


def test_get_run_applies_statuses_and_tolerates_supplementary_errors(
    owner, settings, monkeypatch
):
    _configure(settings)
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)
    run_id = _insert_run(pid, owner.user["id"])

    monkeypatch.setattr(
        paperagent.PaperAgentClient, "task_status", lambda self, work_id: {"status": "running"}
    )
    monkeypatch.setattr(paperagent.PaperAgentClient, "research", _raise("paperagent_http_error"))
    monkeypatch.setattr(
        paperagent.PaperAgentClient, "history", lambda self, work_id: {"messages": "not-a-list"}
    )
    first = owner.client.get(f"{root}/runs/{run_id}").json()
    assert first["status"] == "running"
    assert first["research"] is None and first["reply"] is None
    assert first["reachable"] is True

    monkeypatch.setattr(
        paperagent.PaperAgentClient, "task_status", lambda self, work_id: {"status": "cancelled"}
    )
    monkeypatch.setattr(paperagent.PaperAgentClient, "history", _raise("paperagent_http_error"))
    second = owner.client.get(f"{root}/runs/{run_id}").json()
    assert second["status"] == "paused"
    assert second["reply"] is None


def test_get_run_offline_states(owner, settings, monkeypatch):
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)
    not_started = _insert_run(pid, owner.user["id"], work_id=None, status="starting")

    _unconfigure(settings)
    offline = owner.client.get(f"{root}/runs/{not_started}")
    assert offline.status_code == 200
    assert offline.json()["reachable"] is False
    assert offline.json()["error_code"] == "paperagent_not_configured"

    _configure(settings)
    idle = owner.client.get(f"{root}/runs/{not_started}").json()
    assert idle["reachable"] is None and idle["external_work_id"] is None

    started = _insert_run(pid, owner.user["id"])
    monkeypatch.setattr(
        paperagent.PaperAgentClient, "task_status", _raise("paperagent_unreachable")
    )
    unreachable = owner.client.get(f"{root}/runs/{started}").json()
    assert unreachable["reachable"] is False
    assert unreachable["error_code"] == "paperagent_unreachable"


def test_run_output_skips_malformed_attachment_metadata(owner):
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)
    run_id = _insert_run(
        pid,
        owner.user["id"],
        attachments=[
            {"filename": "good.txt", "sha256": "a" * 64, "size_bytes": 3},
            "not-a-dict",
            {"filename": "missing-keys"},
            {"filename": "bad-size", "sha256": "b" * 64, "size_bytes": "not-an-int"},
            {"filename": "numeric", "sha256": "c" * 64, "size_bytes": "4"},
        ],
    )
    body = owner.client.get(f"{root}/runs/{run_id}").json()
    assert [item["filename"] for item in body["attachments"]] == ["good.txt", "numeric"]
    assert body["attachments"][1]["size_bytes"] == 4


def test_templates_skip_invalid_entries_and_are_capped(owner, settings, monkeypatch):
    _configure(settings)
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)

    raw = [
        "not-a-dict",
        {"id": "1", "name": "string-id"},
        {"id": True, "name": "bool-id"},
        {"id": 0, "name": "zero-id"},
        {"id": 1, "name": "   "},
        {"id": 2},
        {"id": 3, "name": " Good ", "description": "  ", "category": None, "output_format": "  "},
    ]
    monkeypatch.setattr(paperagent.PaperAgentClient, "templates", lambda self, **kw: list(raw))
    monkeypatch.setattr(paperagent.PaperAgentClient, "public_templates", lambda self, **kw: [])
    body = owner.client.get(f"{root}/templates").json()
    assert body["items"] == [
        {
            "id": 3,
            "name": "Good",
            "description": None,
            "category": None,
            "output_format": "markdown",
            "is_public": False,
        }
    ]

    many = [{"id": number, "name": f"template-{number}"} for number in range(1, 206)]
    monkeypatch.setattr(paperagent.PaperAgentClient, "templates", lambda self, **kw: list(many))
    capped = owner.client.get(f"{root}/templates").json()
    assert len(capped["items"]) == 200


def test_list_outputs_states_and_unsafe_paths(owner, settings, monkeypatch):
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)
    run_id = _insert_run(pid, owner.user["id"])

    _unconfigure(settings)
    offline = owner.client.get(f"{root}/runs/{run_id}/outputs").json()
    assert offline["upstream_available"] is False
    assert offline["error_code"] == "paperagent_not_configured"

    _configure(settings)
    monkeypatch.setattr(paperagent.PaperAgentClient, "list_files", _raise("paperagent_http_error"))
    failed = owner.client.get(f"{root}/runs/{run_id}/outputs").json()
    assert failed["upstream_available"] is False
    assert failed["error_code"] == "paperagent_http_error"

    files = [
        {"path": 123},
        {"path": "/absolute.txt"},
        {"path": "a/../b.txt"},
        {"path": "attachment/input.csv"},
        {"path": "a\\b.txt"},
        {"path": "outputs/ok.txt", "name": "ok.txt", "size_bytes": 2, "modified": 1.5,
         "category": "outputs"},
    ]
    monkeypatch.setattr(
        paperagent.PaperAgentClient, "list_files", lambda self, work_id: list(files)
    )
    body = owner.client.get(f"{root}/runs/{run_id}/outputs").json()
    assert [item["path"] for item in body["files"]] == ["outputs/ok.txt"]
    assert body["files"][0]["modified"] == 1.5


def test_import_selection_unavailable_and_transport_failures(owner, settings, monkeypatch):
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)
    run_id = _insert_run(pid, owner.user["id"])

    _unconfigure(settings)
    offline = owner.client.post(f"{root}/runs/{run_id}/import", json={})
    assert offline.status_code == 503
    assert offline.json()["error"]["code"] == "paperagent_not_configured"

    _configure(settings)
    monkeypatch.setattr(paperagent.PaperAgentClient, "list_files", _raise("paperagent_http_error"))
    listing_failed = owner.client.post(f"{root}/runs/{run_id}/import", json={})
    assert listing_failed.status_code == 502
    assert listing_failed.json()["error"]["code"] == "paperagent_http_error"

    files = [{"path": "a.txt", "category": "outputs"}, {"path": "b.txt", "category": "outputs"}]
    monkeypatch.setattr(
        paperagent.PaperAgentClient, "list_files", lambda self, work_id: list(files)
    )
    missing = owner.client.post(f"{root}/runs/{run_id}/import", json={"paths": ["nope.txt"]})
    assert missing.status_code == 404
    assert missing.json()["error"]["details"] == {"paths": ["nope.txt"]}

    monkeypatch.setattr(paperagent.PaperAgentClient, "download", lambda self, *args: b"data")
    selected = owner.client.post(f"{root}/runs/{run_id}/import", json={"paths": ["a.txt"]})
    assert selected.status_code == 200
    assert [item["path"] for item in selected.json()["imported"]] == ["a.txt"]

    settings.set(paperagent_output_max_files=1)
    too_many = owner.client.post(f"{root}/runs/{run_id}/import", json={})
    assert too_many.status_code == 413
    assert too_many.json()["error"]["code"] == "paperagent_import_too_large"

    settings.set(paperagent_output_max_files=10)
    monkeypatch.setattr(
        paperagent.PaperAgentClient,
        "download",
        _raise("paperagent_unreachable", upstream_status=None),
    )
    download_failed = owner.client.post(f"{root}/runs/{run_id}/import", json={"paths": ["b.txt"]})
    assert download_failed.status_code == 503
    assert download_failed.json()["error"]["code"] == "paperagent_unreachable"


def test_import_size_and_paper_branches(owner, settings, monkeypatch):
    _configure(settings)
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)
    run_id = _insert_run(pid, owner.user["id"])

    settings.set(paperagent_import_max_total_bytes=3)
    files = [{"path": "a.txt"}, {"path": "b.txt"}]
    monkeypatch.setattr(
        paperagent.PaperAgentClient, "list_files", lambda self, work_id: list(files)
    )
    monkeypatch.setattr(paperagent.PaperAgentClient, "download", lambda self, *args: b"12")
    too_big = owner.client.post(f"{root}/runs/{run_id}/import", json={})
    assert too_big.status_code == 413
    assert "total import size limit" in too_big.json()["error"]["message"]

    settings.set(paperagent_import_max_total_bytes=100)
    monkeypatch.setattr(paperagent.PaperAgentClient, "list_files", lambda self, work_id: [])
    monkeypatch.setattr(paperagent.PaperAgentClient, "paper", _raise("paperagent_http_error"))
    paper_failed = owner.client.post(f"{root}/runs/{run_id}/import", json={"include_paper": True})
    assert paper_failed.status_code == 502
    assert paper_failed.json()["error"]["code"] == "paperagent_http_error"

    monkeypatch.setattr(
        paperagent.PaperAgentClient, "paper", lambda self, work_id: {"sections": ["junk"]}
    )
    no_content = owner.client.post(f"{root}/runs/{run_id}/import", json={"include_paper": True})
    assert no_content.status_code == 409
    assert no_content.json()["error"]["code"] == "paperagent_no_outputs"

    settings.set(paperagent_output_max_bytes=5)
    monkeypatch.setattr(
        paperagent.PaperAgentClient,
        "paper",
        lambda self, work_id: {"sections": [{"text": "a real generated abstract"}]},
    )
    oversized_paper = owner.client.post(
        f"{root}/runs/{run_id}/import", json={"include_paper": True}
    )
    assert oversized_paper.status_code == 413
    assert "generated paper document exceeds" in oversized_paper.json()["error"]["message"]


def test_start_run_error_mapping_and_unknown_task_status(owner, settings, monkeypatch):
    _configure(settings)
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)

    monkeypatch.setattr(
        paperagent.PaperAgentClient, "create_work", lambda self, *a, **k: {"work_id": "work-1"}
    )
    monkeypatch.setattr(paperagent.PaperAgentClient, "send_problem", lambda self, *a, **k: None)
    monkeypatch.setattr(
        paperagent.PaperAgentClient, "poll_started", lambda self, *a, **k: {"status": "unknown"}
    )
    accepted = owner.client.post(f"{root}/runs", json={"question": "q"})
    assert accepted.status_code == 201
    assert accepted.json()["status"] == "running"

    monkeypatch.setattr(
        paperagent.PaperAgentClient,
        "upload_attachment",
        _raise("paperagent_attachment_exists", "already there", upstream_status=409),
    )
    conflict = owner.client.post(
        f"{root}/runs",
        json={
            "question": "q",
            "attachments": [{"filename": "a.txt", "content_base64": _b64(b"a")}],
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "paperagent_attachment_exists"

    monkeypatch.setattr(
        paperagent.PaperAgentClient,
        "create_work",
        _raise("paperagent_http_error", "conflict", upstream_status=409),
    )
    upstream_conflict = owner.client.post(f"{root}/runs", json={"question": "q"})
    assert upstream_conflict.status_code == 409
    assert upstream_conflict.json()["error"]["code"] == "paperagent_http_error"

    def _bug(self, *args, **kwargs):
        raise RuntimeError("client bug")

    monkeypatch.setattr(paperagent.PaperAgentClient, "create_work", _bug)
    internal = owner.client.post(f"{root}/runs", json={"question": "q"})
    assert internal.status_code == 502
    assert internal.json()["error"]["code"] == "paperagent_internal_error"
    run_id = internal.json()["error"]["details"]["run_id"]
    stored = owner.client.get(f"{root}/runs/{run_id}").json()
    assert stored["status"] == "failed"
    assert stored["error_code"] == "paperagent_internal_error"


def test_pause_unconfigured_finished_not_started_and_upstream_error(owner, settings, monkeypatch):
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)
    running = _insert_run(pid, owner.user["id"])
    finished = _insert_run(pid, owner.user["id"], status="completed")
    not_started = _insert_run(pid, owner.user["id"], work_id=None)

    _unconfigure(settings)
    assert owner.client.post(f"{root}/runs/{running}/pause").status_code == 503

    _configure(settings)
    finished_response = owner.client.post(f"{root}/runs/{finished}/pause")
    assert finished_response.status_code == 409
    assert finished_response.json()["error"]["code"] == "paperagent_run_finished"

    not_started_response = owner.client.post(f"{root}/runs/{not_started}/pause")
    assert not_started_response.status_code == 409
    assert not_started_response.json()["error"]["code"] == "paperagent_not_started"

    monkeypatch.setattr(paperagent.PaperAgentClient, "pause", _raise("paperagent_unreachable"))
    failed = owner.client.post(f"{root}/runs/{running}/pause")
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "paperagent_unreachable"


def test_experiments_unconfigured_and_upstream_failure(owner, settings, monkeypatch):
    pid = owner.new_project()["id"]
    root = PAPERAGENT.format(pid=pid)
    run_id = _insert_run(pid, owner.user["id"])

    _unconfigure(settings)
    offline = owner.client.get(f"{root}/runs/{run_id}/experiments").json()
    assert offline["upstream_available"] is False
    assert offline["error_code"] == "paperagent_not_configured"

    _configure(settings)
    monkeypatch.setattr(paperagent.PaperAgentClient, "experiments", _raise("paperagent_http_error"))
    failed = owner.client.get(f"{root}/runs/{run_id}/experiments").json()
    assert failed["upstream_available"] is False
    assert failed["error_code"] == "paperagent_http_error"


# --- DVC API branches --------------------------------------------------------------------


def _run_and_artifact(owner, pid: str) -> tuple[str, str]:
    run = owner.client.post(f"/api/v1/projects/{pid}/experiment-runs", json=RUN_PAYLOAD)
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]
    artifact = owner.client.post(
        f"/api/v1/projects/{pid}/experiment-runs/{run_id}/artifacts",
        params={"filename": "result.bin"},
        content=b"opaque",
    )
    assert artifact.status_code == 201, artifact.text
    return run_id, artifact.json()["id"]


def _agent_eval_revision(owner, pid: str) -> str:
    created = owner.client.post(
        f"/api/v1/projects/{pid}/agent-evaluation/datasets",
        json={
            "name": "Frozen retrieval",
            "task_kind": "retrieval_qa",
            "description": "",
            "cases": [{"case_key": "q1", "question": "Unanswered?", "no_answer": True}],
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["revision"]["id"]


def _insert_input_version(pid: str, uid: str, metadata: dict | None) -> str:
    with session_factory()() as db:
        row = ExperimentInputVersion(
            project_id=uuid.UUID(pid),
            created_by=uuid.UUID(uid),
            kind="dataset",
            name="dvc-experiment-dataset",
            version=uuid.uuid4().hex[:12],
            source="experiment-datasets/x/dataset.json",
            sha256=None,
            dvc_metadata=metadata,
        )
        db.add(row)
        db.commit()
        return str(row.id)


def _set_artifact_metadata(artifact_id: str, metadata: dict | None) -> None:
    with session_factory()() as db:
        row = db.get(ExperimentArtifact, uuid.UUID(artifact_id))
        row.dvc_metadata = metadata
        db.commit()


def _set_revision_metadata(revision_id: str, metadata: dict | None) -> None:
    with session_factory()() as db:
        row = db.get(AgentEvalDatasetRevision, uuid.UUID(revision_id))
        row.dvc_metadata = metadata
        db.commit()


def test_dvc_exports_map_unavailable(owner, monkeypatch):
    pid = owner.new_project()["id"]
    run_id, artifact_id = _run_and_artifact(owner, pid)
    revision_id = _agent_eval_revision(owner, pid)

    def unavailable(*args, **kwargs):
        raise dvc_store.DvcUnavailable("DVC is disabled; set DVC_ENABLED=true")

    for name in (
        "export_project_experiment_dataset",
        "export_artifact",
        "export_agent_eval_revision",
    ):
        monkeypatch.setattr(dvc_store, name, unavailable)

    dataset = owner.client.post(f"/api/v1/projects/{pid}/dvc/experiment-dataset")
    artifact = owner.client.post(
        f"/api/v1/projects/{pid}/dvc/experiment-runs/{run_id}/artifacts/{artifact_id}"
    )
    revision = owner.client.post(f"/api/v1/projects/{pid}/dvc/agent-eval/{revision_id}")

    for response in (dataset, artifact, revision):
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "dvc_unavailable"


def test_dvc_experiment_dataset_read_missing_and_unavailable(owner, monkeypatch):
    pid = owner.new_project()["id"]
    missing = owner.client.get(f"/api/v1/projects/{pid}/dvc/experiment-dataset/{uuid.uuid4()}")
    assert missing.status_code == 404

    no_metadata = _insert_input_version(pid, owner.user["id"], None)
    assert (
        owner.client.get(
            f"/api/v1/projects/{pid}/dvc/experiment-dataset/{no_metadata}"
        ).status_code
        == 404
    )

    stored = _insert_input_version(pid, owner.user["id"], {"path": "experiment-datasets/x.json"})
    monkeypatch.setattr(
        dvc_store,
        "read_metadata",
        lambda metadata: (_ for _ in ()).throw(dvc_store.DvcUnavailable("no package")),
    )
    unavailable = owner.client.get(f"/api/v1/projects/{pid}/dvc/experiment-dataset/{stored}")
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "dvc_unavailable"


def test_dvc_artifact_read_missing_pointer_and_unavailable(owner, monkeypatch):
    pid = owner.new_project()["id"]
    run_id, artifact_id = _run_and_artifact(owner, pid)
    root = f"/api/v1/projects/{pid}/dvc/experiment-runs/{run_id}/artifacts"

    assert owner.client.get(f"{root}/{uuid.uuid4()}").status_code == 404

    assert owner.client.get(f"{root}/{artifact_id}").status_code == 404

    _set_artifact_metadata(artifact_id, {"path": "experiment-artifacts/x.bin"})
    monkeypatch.setattr(
        dvc_store,
        "read_metadata",
        lambda metadata: (_ for _ in ()).throw(dvc_store.DvcUnavailable("no package")),
    )
    unavailable = owner.client.get(f"{root}/{artifact_id}")
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "dvc_unavailable"


def test_dvc_agent_eval_missing_revision_dataset_and_unavailable(owner, monkeypatch):
    pid = owner.new_project()["id"]
    root = f"/api/v1/projects/{pid}/dvc/agent-eval"

    assert owner.client.get(f"{root}/{uuid.uuid4()}").status_code == 404

    revision_id = _agent_eval_revision(owner, pid)
    assert owner.client.get(f"{root}/{revision_id}").status_code == 404

    _set_revision_metadata(revision_id, {"path": "agent-eval-datasets/x.json"})
    monkeypatch.setattr(
        dvc_store,
        "read_metadata",
        lambda metadata: (_ for _ in ()).throw(dvc_store.DvcUnavailable("no package")),
    )
    unavailable = owner.client.get(f"{root}/{revision_id}")
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "dvc_unavailable"

    original_get = Session.get

    def _no_dataset(self, entity, ident, *args, **kwargs):
        if entity is AgentEvalDataset:
            return None
        return original_get(self, entity, ident, *args, **kwargs)

    monkeypatch.setattr(Session, "get", _no_dataset)
    orphan = owner.client.post(f"{root}/{revision_id}")
    assert orphan.status_code == 404
    assert "agent evaluation dataset" in orphan.json()["error"]["message"]


# --- Health branches ----------------------------------------------------------------------


class _FakeSession:
    def __init__(self, *, version=None, version_error=None, execute_error=None):
        self.version = version
        self.version_error = version_error
        self.execute_error = execute_error
        self.rolled_back = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement):
        if self.execute_error is not None:
            raise self.execute_error
        return None

    def rollback(self):
        self.rolled_back = True

    def scalar(self, statement):
        if "alembic_version" in str(statement):
            if self.version_error is not None:
                raise self.version_error
            return self.version
        return 1


def _patch_health_session(monkeypatch, session) -> None:
    monkeypatch.setattr(health, "session_factory", lambda: (lambda: session))
    monkeypatch.setattr(health, "migration_head", lambda: "head")


def test_health_migration_mismatch_and_unreadable_version(monkeypatch):
    session = _FakeSession(version_error=SQLAlchemyError("missing table"))
    _patch_health_session(monkeypatch, session)
    checks = health.run_checks()
    assert session.rolled_back is True
    assert checks["database"] == {"status": "ok"}
    assert checks["migrations"] == {
        "status": "failed",
        "detail": "schema is behind; run scripts/migrate.sh",
    }
    assert checks["worker"] == {"status": "failed", "detail": "schema is behind"}

    matching = _FakeSession(version="head")
    _patch_health_session(monkeypatch, matching)
    checks = health.run_checks()
    assert checks["migrations"] == {"status": "ok"}
    assert checks["worker"] == {"status": "ok", "detail": "1 online"}


def test_health_database_errors_are_reported_without_details(monkeypatch):
    api_error = _FakeSession(execute_error=ApiError(503, "x", "database is not ready"))
    _patch_health_session(monkeypatch, api_error)
    checks = health.run_checks()
    assert checks["database"] == {"status": "failed", "detail": "database is not ready"}

    sql_error = _FakeSession(execute_error=SQLAlchemyError("connection refused"))
    _patch_health_session(monkeypatch, sql_error)
    checks = health.run_checks()
    assert checks["database"] == {
        "status": "failed",
        "detail": "database unreachable (SQLAlchemyError)",
    }
