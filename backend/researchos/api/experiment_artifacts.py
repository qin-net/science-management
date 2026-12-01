"""Bounded, opaque result attachments. Files are never interpreted by the API."""

import hashlib
import uuid
from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, undefer
from starlette.requests import ClientDisconnect

from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import ExperimentArtifact, ExperimentRun, Project, User
from researchos.security import current_user, require_project, require_writable_project
from researchos.storage import clean_filename

router = APIRouter(
    prefix="/projects/{project_id}/experiment-runs/{run_id}/artifacts",
    tags=["experiment artifacts"],
)
PRIVATE = "private, no-store"
MAX_BYTES = 1024 * 1024
MAX_FILES = 10


class ArtifactOut(BaseModel):
    id: uuid.UUID
    filename: str
    size_bytes: int
    sha256: str
    created_at: datetime


def _output(row: ExperimentArtifact) -> ArtifactOut:
    return ArtifactOut(
        id=row.id,
        filename=row.filename,
        size_bytes=row.size_bytes,
        sha256=row.sha256,
        created_at=row.created_at.astimezone(UTC),
    )


def _run(db: Session, project_id: uuid.UUID, run_id: uuid.UUID) -> None:
    if (
        db.scalar(
            select(ExperimentRun.id).where(
                ExperimentRun.project_id == project_id,
                ExperimentRun.id == run_id,
            )
        )
        is None
    ):
        raise not_found("experiment run")


def _writable(db: Session, user: User, project_id: uuid.UUID, run_id: uuid.UUID) -> None:
    require_writable_project(db, user, project_id)
    _run(db, project_id, run_id)


@router.get("", response_model=list[ArtifactOut])
def list_artifacts(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[ArtifactOut]:
    require_project(db, user, project_id)
    _run(db, project_id, run_id)
    response.headers["Cache-Control"] = PRIVATE
    return artifact_metadata(db, run_id)


def artifact_metadata(db: Session, run_id: uuid.UUID) -> list[ArtifactOut]:
    return [
        _output(row)
        for row in db.scalars(
            select(ExperimentArtifact)
            .where(ExperimentArtifact.run_id == run_id)
            .order_by(ExperimentArtifact.created_at, ExperimentArtifact.id)
        )
    ]


def _insert(
    db: Session, user: User, project_id: uuid.UUID, run_id: uuid.UUID, filename: str, body: bytes
) -> ArtifactOut:
    _writable(db, user, project_id, run_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    count = (
        db.scalar(
            select(func.count())
            .select_from(ExperimentArtifact)
            .where(ExperimentArtifact.run_id == run_id)
        )
        or 0
    )
    if count >= MAX_FILES:
        raise ApiError(409, "experiment_artifact_limit", "at most ten attachments per experiment")
    row = ExperimentArtifact(
        run_id=run_id,
        created_by=user.id,
        filename=filename,
        size_bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
        content=body,
    )
    db.add(row)
    db.flush()
    result = _output(row)
    db.commit()
    return result


@router.post("", response_model=ArtifactOut, status_code=201)
async def upload(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    request: Request,
    response: Response,
    filename: str = Query(min_length=1, max_length=512),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ArtifactOut:
    await run_in_threadpool(_writable, db, user, project_id, run_id)
    await run_in_threadpool(db.rollback)
    declared = request.headers.get("content-length", "")
    if (
        declared.isascii()
        and declared.isdecimal()
        and (len(declared) > 10 or int(declared) > MAX_BYTES)
    ):
        raise ApiError(413, "file_too_large", "attachment exceeds 1 MiB")
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BYTES:
                raise ApiError(413, "file_too_large", "attachment exceeds 1 MiB")
            body.extend(chunk)
    except ClientDisconnect as exc:
        raise ApiError(400, "upload_aborted", "the client disconnected during upload") from exc
    if not body:
        raise ApiError(422, "empty_experiment_artifact", "empty attachment")
    response.headers["Cache-Control"] = PRIVATE
    name = clean_filename(filename)
    if name == "upload.pdf" and not filename.strip():
        name = "attachment.bin"
    return await run_in_threadpool(_insert, db, user, project_id, run_id, name, bytes(body))


@router.get("/{artifact_id}/file")
def download(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    artifact_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    _run(db, project_id, run_id)
    row = db.scalar(
        select(ExperimentArtifact)
        .options(undefer(ExperimentArtifact.content))
        .where(
            ExperimentArtifact.run_id == run_id,
            ExperimentArtifact.id == artifact_id,
        )
    )
    if row is None:
        raise not_found("experiment artifact")
    return Response(
        row.content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row.filename, safe='')}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": PRIVATE,
        },
    )
