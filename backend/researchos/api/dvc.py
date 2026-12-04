"""Optional DVC export/read endpoints (specs/dvc-versioning.md).

Exports are explicit, project-scoped actions. When DVC is disabled or the optional extra is
not installed these endpoints answer 503 and never pretend an export happened.
"""

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import dvc_store
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    AgentEvalDataset,
    AgentEvalDatasetRevision,
    ExperimentArtifact,
    ExperimentInputVersion,
    ExperimentRun,
    User,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/dvc", tags=["dvc"])
PRIVATE = "private, no-store"


class DvcStatusOut(BaseModel):
    enabled: bool
    available: bool
    repository: str
    repo_dir: str
    initialized: bool


class DvcExportOut(BaseModel):
    input_version_id: str | None = None
    version: str | None = None
    backend: str
    hash: str
    hash_name: str
    path: str
    pointer: str
    size_bytes: int
    sha256: str | None = None
    content_sha256: str | None = None
    created: bool | None = None


def _unavailable(error: dvc_store.DvcUnavailable) -> ApiError:
    return ApiError(503, "dvc_unavailable", str(error))


@router.get("/status", response_model=DvcStatusOut)
def status(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DvcStatusOut:
    require_project(db, user, project_id)
    return DvcStatusOut(**dvc_store.status())


@router.post("/experiment-dataset", response_model=DvcExportOut, status_code=201)
def export_experiment_dataset(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DvcExportOut:
    require_writable_project(db, user, project_id)
    try:
        result = dvc_store.export_project_experiment_dataset(db, project_id, user.id)
    except dvc_store.DvcUnavailable as error:
        raise _unavailable(error) from error
    db.commit()
    return DvcExportOut(**result)


@router.get("/experiment-dataset/{input_version_id}")
def read_experiment_dataset(
    project_id: uuid.UUID,
    input_version_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    row = db.scalar(
        select(ExperimentInputVersion).where(
            ExperimentInputVersion.project_id == project_id,
            ExperimentInputVersion.id == input_version_id,
        )
    )
    if row is None or row.dvc_metadata is None:
        raise not_found("DVC dataset export")
    try:
        body = dvc_store.read_metadata(row.dvc_metadata)
    except dvc_store.DvcUnavailable as error:
        raise _unavailable(error) from error
    return Response(
        body,
        media_type="application/json",
        headers={
            "Content-Disposition": (
                f"inline; filename*=UTF-8''{quote(row.version + '.json', safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": PRIVATE,
        },
    )


def _artifact(
    db: Session, project_id: uuid.UUID, run_id: uuid.UUID, artifact_id: uuid.UUID
) -> ExperimentArtifact:
    row = db.scalar(
        select(ExperimentArtifact)
        .join(ExperimentRun, ExperimentRun.id == ExperimentArtifact.run_id)
        .where(
            ExperimentRun.project_id == project_id,
            ExperimentArtifact.run_id == run_id,
            ExperimentArtifact.id == artifact_id,
        )
    )
    if row is None:
        raise not_found("experiment artifact")
    return row


@router.post(
    "/experiment-runs/{run_id}/artifacts/{artifact_id}", response_model=DvcExportOut
)
def export_artifact(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DvcExportOut:
    require_writable_project(db, user, project_id)
    row = _artifact(db, project_id, run_id, artifact_id)
    try:
        result = dvc_store.export_artifact(db, row, project_id)
    except dvc_store.DvcUnavailable as error:
        raise _unavailable(error) from error
    db.commit()
    return DvcExportOut(**result)


@router.get("/experiment-runs/{run_id}/artifacts/{artifact_id}")
def read_artifact(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    row = _artifact(db, project_id, run_id, artifact_id)
    if row.dvc_metadata is None:
        raise not_found("DVC artifact export")
    try:
        body = dvc_store.read_metadata(row.dvc_metadata)
    except dvc_store.DvcUnavailable as error:
        raise _unavailable(error) from error
    return Response(
        body,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{quote(row.filename, safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": PRIVATE,
        },
    )


@router.post("/agent-eval/{revision_id}", response_model=DvcExportOut)
def export_agent_eval(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DvcExportOut:
    require_writable_project(db, user, project_id)
    revision = db.scalar(
        select(AgentEvalDatasetRevision).where(
            AgentEvalDatasetRevision.project_id == project_id,
            AgentEvalDatasetRevision.id == revision_id,
        )
    )
    if revision is None:
        raise not_found("agent evaluation revision")
    dataset = db.get(AgentEvalDataset, revision.dataset_id)
    if dataset is None:
        raise not_found("agent evaluation dataset")
    try:
        result = dvc_store.export_agent_eval_revision(db, revision, dataset)
    except dvc_store.DvcUnavailable as error:
        raise _unavailable(error) from error
    db.commit()
    return DvcExportOut(**result)


@router.get("/agent-eval/{revision_id}")
def read_agent_eval(
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    revision = db.scalar(
        select(AgentEvalDatasetRevision).where(
            AgentEvalDatasetRevision.project_id == project_id,
            AgentEvalDatasetRevision.id == revision_id,
        )
    )
    if revision is None or revision.dvc_metadata is None:
        raise not_found("DVC agent evaluation export")
    try:
        body = dvc_store.read_metadata(revision.dvc_metadata)
    except dvc_store.DvcUnavailable as error:
        raise _unavailable(error) from error
    return Response(
        body,
        media_type="application/json",
        headers={
            "Content-Disposition": (
                f"inline; filename*=UTF-8''r{revision.revision_no}.json"
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": PRIVATE,
        },
    )
