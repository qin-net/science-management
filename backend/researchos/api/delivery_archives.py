"""Store a bounded, verified, project-private delivery bundle as an opaque attachment."""

import hashlib
import io
import json
import uuid
from datetime import UTC
from typing import Annotated
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as InflateError

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from researchos.api.weekly_reports import PRIVATE, Report, ReportPeriod, _read, render_report_file
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import DeliveryArchive, Project, User, WeeklyReportVersion
from researchos.security import current_user, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/weekly-report/archive", tags=["delivery archive"])
Version = Annotated[int, Query(ge=1, le=2147483647)]
MAX_ZIP = 2 * 1024 * 1024
LIMITS = {"weekly-report.txt": 128 * 1024, "meeting.pptx": 1024 * 1024, "manifest.json": 16 * 1024}


def _invalid() -> ApiError:
    return ApiError(422, "invalid_delivery_archive", "bundle does not match this report version")


def _validate(data: bytes, project_id: uuid.UUID, report: Report) -> None:
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if sorted(item.filename for item in members) != sorted(LIMITS):
                raise _invalid()
            files = {}
            for item in members:
                if (
                    item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or not 0 < item.file_size <= LIMITS[item.filename]
                    or item.flag_bits & 1
                ):
                    raise _invalid()
                with archive.open(item) as stream:
                    content = stream.read(LIMITS[item.filename] + 1)
                if len(content) != item.file_size:
                    raise _invalid()
                files[item.filename] = content
        manifest = json.loads(files["manifest.json"])
        if not isinstance(manifest, dict):
            raise _invalid()
    except (BadZipFile, InflateError, ValueError, RuntimeError, RecursionError, EOFError) as exc:
        raise _invalid() from exc
    expected = {
        "project_id": str(project_id),
        "report_id": str(report.id),
        "report_version": report.version,
        "period": report.period.model_dump(mode="json"),
        "source_count": len(report.sources),
        "sources_truncated": report.truncated,
    }
    artifacts = [
        {"path": name, "bytes": len(files[name]), "sha256": hashlib.sha256(files[name]).hexdigest()}
        for name in ("weekly-report.txt", "meeting.pptx")
    ]
    if (
        manifest.get("schema_version") != 1
        or manifest.get("complete") is not True
        or manifest.get("failures") != []
        or manifest.get("input") != expected
        or manifest.get("artifacts") != artifacts
        or not files["meeting.pptx"].startswith(b"PK\x03\x04")
        or files["weekly-report.txt"] != bytes(render_report_file(report).body)
    ):
        raise _invalid()


def _row(db: Session, report: Report) -> DeliveryArchive:
    result = db.get(DeliveryArchive, report.id)
    if result is None:
        raise ApiError(404, "delivery_archive_missing", "no bundle has been archived")
    return result


def _summary(archive: DeliveryArchive) -> dict:
    return {
        "sha256": archive.sha256,
        "size_bytes": archive.size_bytes,
        "created_at": archive.created_at.astimezone(UTC),
    }


@router.get("")
def status(
    project_id: uuid.UUID,
    period: ReportPeriod,
    version: Version,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    report = _read(db, user, project_id, period, version)
    response.headers["Cache-Control"] = PRIVATE
    return _summary(_row(db, report))


def _store(db: Session, user: User, project_id: uuid.UUID, report: Report, data: bytes) -> dict:
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    db.get_one(WeeklyReportVersion, report.id, with_for_update=True)
    if db.get(DeliveryArchive, report.id) is not None:
        raise ApiError(409, "delivery_archive_exists", "this report version is already archived")
    row = DeliveryArchive(
        report_id=report.id,
        created_by=user.id,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        content=data,
    )
    db.add(row)
    db.flush()
    result = _summary(row)
    db.commit()
    return result


@router.post("", status_code=201)
async def save(
    project_id: uuid.UUID,
    period: ReportPeriod,
    version: Version,
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    await run_in_threadpool(require_writable_project, db, user, project_id)
    report = await run_in_threadpool(_read, db, user, project_id, period, version)
    await run_in_threadpool(db.rollback)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_ZIP:
            raise ApiError(413, "file_too_large", "delivery ZIP exceeds 2 MiB")
        data.extend(chunk)
    body = bytes(data)
    await run_in_threadpool(_validate, body, project_id, report)
    response.headers["Cache-Control"] = PRIVATE
    # rollback expires the dependency's ORM user; only touch it in the worker thread.
    return await run_in_threadpool(_store, db, user, project_id, report, body)


@router.get("/file")
def download(
    project_id: uuid.UUID,
    period: ReportPeriod,
    version: Version,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    report = _read(db, user, project_id, period, version)
    archive = _row(db, report)
    filename = f"meeting-{period.start}-{period.end}-v{version}.zip"
    return Response(
        archive.content,
        media_type="application/zip",
        headers={
            "Cache-Control": PRIVATE,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
