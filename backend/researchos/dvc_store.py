"""Optional DVC-backed versioning for experiment and agent-eval data (specs/dvc-versioning.md).

The real ``dvc`` package is imported lazily so deployments that do not install the optional
extra keep working. A repository is initialised with ``no_scm=True``: local mode needs neither
a Git server nor a DVC remote. Files are written under ``DVC_REPO_DIR``, hashed by ``dvc add``,
and the resulting pointer/hash is stored back on the existing dataset/artifact row. Reading
uses ``dvc.api.read`` against the same local repository.

Nothing here calls the network. This module never executes user content: artifacts are opaque
bytes and exports are deterministic JSON assembled from database metadata.
"""

import contextlib
import hashlib
import io
import json
import logging
import threading
import uuid
from datetime import UTC
from pathlib import Path
from typing import Any

from researchos.config import Settings, get_settings
from researchos.models import (
    AgentEvalCase,
    AgentEvalDataset,
    AgentEvalDatasetRevision,
    ExperimentArtifact,
    ExperimentInputVersion,
    ExperimentRun,
)

log = logging.getLogger("researchos.dvc")

DATASET_NAME = "dvc-experiment-dataset"
DATASET_SCHEMA = "researchos.experiment-dataset.v1"
AGENT_EVAL_SCHEMA = "researchos.agent-eval-dataset.v1"
_REPO_LOCK = threading.RLock()


class DvcUnavailable(RuntimeError):
    """DVC is disabled, the optional extra is missing, or the repo path cannot be prepared."""


def is_available() -> bool:
    try:
        import dvc.api  # noqa: F401
        from dvc.repo import Repo  # noqa: F401
    except ImportError:
        return False
    return True


def require_enabled(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    if not settings.dvc_enabled:
        raise DvcUnavailable("DVC is disabled; set DVC_ENABLED=true")
    if not is_available():
        raise DvcUnavailable("the dvc package is not installed; install the dvc extra")
    root = Path(settings.dvc_repo_dir).expanduser().resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise DvcUnavailable(f"DVC_REPO_DIR is not writable: {type(error).__name__}") from error
    return root


def init_repo(root: Path | None = None, settings: Settings | None = None):
    """Initialise (once) and open the local repository. ``no_scm`` keeps it remote-free."""
    from dvc.repo import Repo

    root = Path(root) if root is not None else require_enabled(settings)
    with _REPO_LOCK:
        if not (root / ".dvc").is_dir():
            # DVC prints an "Initialized" banner; keep service logs clean.
            with contextlib.redirect_stdout(io.StringIO()):
                Repo.init(str(root), no_scm=True)
        return Repo(str(root))


def _canonical_bytes(payload: Any) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")


def _relative(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root).as_posix()


def add_file(path: Path, root: Path) -> dict:
    """``dvc add`` one file and return its pointer metadata (hash, .dvc path, size)."""
    # ``dvc add`` prints progress bars to stderr.
    with _REPO_LOCK:
        repo = init_repo(root)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            stages = repo.add(str(path))
    if not stages or not stages[0].outs:
        raise DvcUnavailable("dvc add did not produce an output")
    out = stages[0].outs[0]
    pointer = Path(str(path) + ".dvc")
    hash_info = out.hash_info
    return {
        "backend": "dvc",
        "hash": str(hash_info.value),
        "hash_name": str(hash_info.name or "md5"),
        "path": _relative(root, path),
        "pointer": _relative(root, pointer),
        "size_bytes": path.stat().st_size,
    }


def read_text(root: Path, relative_path: str) -> str:
    import dvc.api

    return dvc.api.read(relative_path, repo=str(root), mode="r", encoding="utf-8")


def read_bytes(root: Path, relative_path: str) -> bytes:
    import dvc.api

    return dvc.api.read(relative_path, repo=str(root), mode="rb")


def _write_and_add(root: Path, relative_path: str, data: bytes) -> dict:
    path = (root / relative_path).resolve()
    if root not in path.parents:
        raise DvcUnavailable("refusing to write outside DVC_REPO_DIR")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    metadata = add_file(path, root)
    metadata["sha256"] = hashlib.sha256(data).hexdigest()
    return metadata


def _serialize_run(run: ExperimentRun, artifacts: list[dict]) -> dict:
    record = run.record if isinstance(run.record, dict) else {}
    return {
        "id": str(run.id),
        "created_at": run.created_at.astimezone(UTC).isoformat(),
        "dataset_input_id": str(run.dataset_input_id) if run.dataset_input_id else None,
        "environment_input_id": (
            str(run.environment_input_id) if run.environment_input_id else None
        ),
        "record": record,
        "artifacts": artifacts,
    }


def experiment_dataset_payload(db, project_id: uuid.UUID) -> dict:
    """Deterministic project bundle: run records plus artifact metadata, never file bytes."""
    from sqlalchemy import select

    runs = list(
        db.scalars(
            select(ExperimentRun)
            .where(ExperimentRun.project_id == project_id)
            .order_by(ExperimentRun.created_at, ExperimentRun.id)
        )
    )
    artifact_rows = (
        db.execute(
            select(
                ExperimentArtifact.run_id,
                ExperimentArtifact.id,
                ExperimentArtifact.filename,
                ExperimentArtifact.sha256,
                ExperimentArtifact.size_bytes,
                ExperimentArtifact.created_at,
            )
            .where(ExperimentArtifact.run_id.in_([run.id for run in runs]))
            .order_by(ExperimentArtifact.created_at, ExperimentArtifact.id)
        ).all()
        if runs
        else []
    )
    grouped: dict[uuid.UUID, list[dict]] = {}
    for row in artifact_rows:
        grouped.setdefault(row.run_id, []).append(
            {
                "id": str(row.id),
                "filename": row.filename,
                "sha256": row.sha256,
                "size_bytes": row.size_bytes,
                "created_at": row.created_at.astimezone(UTC).isoformat(),
            }
        )
    return {
        "schema": DATASET_SCHEMA,
        "project_id": str(project_id),
        "runs": [_serialize_run(run, grouped.get(run.id, [])) for run in runs],
    }


def export_project_experiment_dataset(db, project_id: uuid.UUID, actor_id: uuid.UUID) -> dict:
    """Export one project's experiment dataset to DVC and record it as an input version."""
    root = require_enabled()
    payload = experiment_dataset_payload(db, project_id)
    data = _canonical_bytes(payload)
    relative = f"experiment-datasets/{project_id}/dataset.json"
    metadata = _write_and_add(root, relative, data)

    version = metadata["hash"][:12]
    from sqlalchemy import select

    existing = db.scalar(
        select(ExperimentInputVersion).where(
            ExperimentInputVersion.project_id == project_id,
            ExperimentInputVersion.kind == "dataset",
            ExperimentInputVersion.name == DATASET_NAME,
            ExperimentInputVersion.version == version,
        )
    )
    created = existing is None
    row = existing or ExperimentInputVersion(
        project_id=project_id,
        created_by=actor_id,
        kind="dataset",
        name=DATASET_NAME,
        version=version,
        source=metadata["pointer"],
        sha256=metadata["sha256"],
        dvc_metadata=metadata,
    )
    row.sha256 = metadata["sha256"]
    row.source = metadata["pointer"]
    row.dvc_metadata = metadata
    db.add(row)
    db.flush()
    result = dict(metadata)
    result.update(
        {
            "input_version_id": str(row.id),
            "version": version,
            "content_sha256": metadata["sha256"],
            "created": created,
        }
    )
    return result


def export_artifact(db, artifact: ExperimentArtifact, project_id: uuid.UUID) -> dict:
    """Write one already-stored attachment into DVC and update its row metadata."""
    from sqlalchemy.orm import undefer

    root = require_enabled()
    row = db.get(ExperimentArtifact, artifact.id, options=[undefer(ExperimentArtifact.content)])
    if row is None:
        raise DvcUnavailable("artifact no longer exists")
    safe_name = Path(row.filename).name or "artifact.bin"
    relative = (
        f"experiment-artifacts/{project_id}/{row.run_id}/{row.id}-{safe_name}"
    )
    metadata = _write_and_add(root, relative, bytes(row.content))
    metadata["run_id"] = str(row.run_id)
    metadata["artifact_id"] = str(row.id)
    row.dvc_metadata = metadata
    db.add(row)
    db.flush()
    return metadata


def export_agent_eval_revision(
    db, revision: AgentEvalDatasetRevision, dataset: AgentEvalDataset
) -> dict:
    """Write one frozen evaluation revision (cases included) to DVC."""
    from sqlalchemy import select

    root = require_enabled()
    cases = list(
        db.scalars(
            select(AgentEvalCase)
            .where(AgentEvalCase.revision_id == revision.id)
            .order_by(AgentEvalCase.position, AgentEvalCase.case_key)
        )
    )
    payload = {
        "schema": AGENT_EVAL_SCHEMA,
        "project_id": str(revision.project_id),
        "dataset_id": str(dataset.id),
        "dataset_name": dataset.name,
        "task_kind": dataset.task_kind,
        "revision_no": revision.revision_no,
        "input_sha256": revision.input_sha256,
        "cases": [
            {
                "case_key": case.case_key,
                "position": case.position,
                "task_kind": case.task_kind,
                "input": case.input,
                "expected_evidence": case.expected_evidence,
                "expected_numbers": case.expected_numbers,
                "expected_fields": case.expected_fields,
                "limits": case.limits,
                "input_sha256": case.input_sha256,
                "no_answer": case.no_answer,
            }
            for case in cases
        ],
    }
    data = _canonical_bytes(payload)
    relative = (
        f"agent-eval-datasets/{revision.project_id}/{dataset.id}/r{revision.revision_no}.json"
    )
    metadata = _write_and_add(root, relative, data)
    metadata["dataset_id"] = str(dataset.id)
    metadata["revision_id"] = str(revision.id)
    revision.dvc_metadata = metadata
    db.add(revision)
    db.flush()
    return metadata


def read_metadata(metadata: dict) -> bytes:
    """Read a tracked file back through ``dvc.api.read`` using its stored pointer."""
    root = require_enabled()
    relative = metadata.get("path") if isinstance(metadata, dict) else None
    if not relative or not isinstance(relative, str):
        raise DvcUnavailable("this record has no DVC pointer")
    path = (root / relative).resolve()
    if root not in path.parents:
        raise DvcUnavailable("stored pointer escapes DVC_REPO_DIR")
    return read_bytes(root, relative)


def status(settings: Settings | None = None) -> dict:
    settings = settings or get_settings()
    root = Path(settings.dvc_repo_dir).expanduser().resolve()
    return {
        "enabled": bool(settings.dvc_enabled),
        "available": is_available(),
        "repository": "local",
        "repo_dir": str(root),
        "initialized": (root / ".dvc").is_dir(),
    }
