"""Project-scoped browser reads (AUDIT-01, ``browser.read``). Spec: specs/browser-worker.md."""

from __future__ import annotations

import uuid
from datetime import UTC
from typing import Literal, cast
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import browser_worker as worker
from researchos import storage
from researchos.api import papers as papers_api
from researchos.config import get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import BrowserArtifact, BrowserFetch, User
from researchos.schemas import (
    BrowserArtifactOut,
    BrowserFetchOut,
    BrowserImportOut,
    BrowserReadRequest,
    BrowserSourceOut,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(
    prefix="/projects/{project_id}/browser-fetches", tags=["browser worker"]
)
PRIVATE = "private, no-store"


def get_browser_backend() -> worker.BrowserBackend:
    """The only injection point tests replace; no test launches Playwright."""
    return worker.default_backend()


def _load(db: Session, project_id: uuid.UUID, fetch_id: uuid.UUID) -> BrowserFetch:
    row = db.scalar(
        select(BrowserFetch).where(
            BrowserFetch.id == fetch_id, BrowserFetch.project_id == project_id
        )
    )
    if row is None:
        raise not_found("browser fetch")
    return row


def _out(db: Session, row: BrowserFetch) -> BrowserFetchOut:
    screenshot, downloads = worker.fetch_artifacts(db, row.id)
    return BrowserFetchOut(
        id=row.id,
        project_id=row.project_id,
        requested_url=row.requested_url,
        final_url=row.final_url,
        title=row.title,
        text=row.text,
        text_truncated=row.text_truncated,
        status=cast(Literal["succeeded", "failed"], row.status),
        error_code=row.error_code,
        error_message=row.error_message,
        fetched_at=row.fetched_at.astimezone(UTC),
        created_at=row.created_at.astimezone(UTC),
        source=BrowserSourceOut(
            fetch_id=row.id,
            project_id=row.project_id,
            url=row.requested_url,
            final_url=row.final_url,
            title=row.title,
            fetched_at=row.fetched_at.astimezone(UTC),
        ),
        screenshot=BrowserArtifactOut.model_validate(screenshot) if screenshot else None,
        downloads=[BrowserArtifactOut.model_validate(item) for item in downloads],
    )


def _artifact(
    db: Session,
    project_id: uuid.UUID,
    fetch_id: uuid.UUID,
    artifact_id: uuid.UUID,
    *,
    kind: str,
    lock: bool = False,
) -> BrowserArtifact:
    query = select(BrowserArtifact).where(
        BrowserArtifact.id == artifact_id,
        BrowserArtifact.fetch_id == fetch_id,
        BrowserArtifact.project_id == project_id,
        BrowserArtifact.kind == kind,
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise not_found(f"browser {kind}")
    return row


def _read_bytes(artifact: BrowserArtifact, suffix: str) -> bytes:
    target = storage.temp_dir() / f"{uuid.uuid4().hex}{suffix}"
    try:
        return worker.read_artifact_bytes(artifact, target)
    finally:
        target.unlink(missing_ok=True)


@router.post("", response_model=BrowserFetchOut, status_code=201)
def read_page(
    project_id: uuid.UUID,
    body: BrowserReadRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    backend: worker.BrowserBackend = Depends(get_browser_backend),
) -> BrowserFetchOut:
    row = worker.read_page(
        db,
        user,
        project_id,
        body.url,
        timeout_seconds=body.timeout_seconds,
        max_redirects=body.max_redirects,
        backend=backend,
    )
    response.headers["Cache-Control"] = PRIVATE
    return _out(db, row)


@router.get("/{fetch_id}", response_model=BrowserFetchOut)
def get_fetch(
    project_id: uuid.UUID,
    fetch_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> BrowserFetchOut:
    require_project(db, user, project_id)
    row = _load(db, project_id, fetch_id)
    response.headers["Cache-Control"] = PRIVATE
    return _out(db, row)


@router.get("/{fetch_id}/screenshot")
def get_screenshot(
    project_id: uuid.UUID,
    fetch_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    _load(db, project_id, fetch_id)
    artifact = _artifact(db, project_id, fetch_id, _screenshot_id(db, fetch_id), kind="screenshot")
    return Response(
        _read_bytes(artifact, ".png"),
        media_type="image/png",
        headers={
            "Cache-Control": PRIVATE,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": 'inline; filename="screenshot.png"',
        },
    )


def _screenshot_id(db: Session, fetch_id: uuid.UUID) -> uuid.UUID:
    value = db.scalar(
        select(BrowserArtifact.id).where(
            BrowserArtifact.fetch_id == fetch_id, BrowserArtifact.kind == "screenshot"
        )
    )
    if value is None:
        raise not_found("browser screenshot")
    return value


@router.get("/{fetch_id}/downloads/{download_id}/file")
def get_download(
    project_id: uuid.UUID,
    fetch_id: uuid.UUID,
    download_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    _load(db, project_id, fetch_id)
    artifact = _artifact(db, project_id, fetch_id, download_id, kind="download")
    name = quote(artifact.filename or "download.bin", safe="")
    return Response(
        _read_bytes(artifact, ".bin"),
        media_type=artifact.media_type or "application/octet-stream",
        headers={
            "Cache-Control": PRIVATE,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"attachment; filename*=UTF-8''{name}",
        },
    )


@router.post(
    "/{fetch_id}/downloads/{download_id}/import",
    response_model=BrowserImportOut,
    status_code=201,
)
def import_download(
    project_id: uuid.UUID,
    fetch_id: uuid.UUID,
    download_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> BrowserImportOut:
    """Explicitly send a staged download through the existing PDF pipeline.

    Nothing is citable before this call: the read endpoint only stages bytes and records
    ``import_status='staged'``. Importing creates a Paper/PaperVersion and queues parsing;
    it does not create research evidence.
    """
    require_writable_project(db, user, project_id)
    _load(db, project_id, fetch_id)
    artifact = _artifact(
        db, project_id, fetch_id, download_id, kind="download", lock=True
    )
    if artifact.import_status != "staged":
        raise ApiError(
            409, "browser_download_not_staged", "this download is not waiting to be imported"
        )
    data = _read_bytes(artifact, ".bin")
    if not data.startswith(b"%PDF-"):
        artifact.import_status = "rejected"
        db.commit()
        raise ApiError(415, "not_a_pdf", "only PDF downloads can enter the paper library")
    incoming = storage.IncomingFile(get_settings().max_upload_bytes)
    try:
        incoming.write(data)
        paper = papers_api._ingest_new(  # reuse the same import, parse and permission path
            db, project_id, user, incoming, worker._safe_filename(artifact.filename)
        )
    finally:
        incoming.discard()
    artifact.import_status = "imported"
    artifact.paper_id = paper.id
    db.add(artifact)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return BrowserImportOut(
        fetch_id=fetch_id,
        download_id=download_id,
        import_status="imported",
        paper_id=paper.id,
    )
