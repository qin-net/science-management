"""Store a bounded, verified, project-private delivery bundle as an opaque attachment."""

import hashlib
import io
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as InflateError

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos.api.weekly_reports import PRIVATE, Report, ReportPeriod, _read, render_report_file
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import DeliveryArchive, Project, Task, User, WeeklyReportVersion
from researchos.security import current_user, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/weekly-report/archive", tags=["delivery archive"])
Version = Annotated[int, Query(ge=1, le=2147483647)]
MAX_ZIP = 2 * 1024 * 1024
LIMITS = {"weekly-report.txt": 128 * 1024, "meeting.pptx": 1024 * 1024, "manifest.json": 16 * 1024}
SCHEDULE_FILE = "gantt-snapshot.json"
SCHEDULE_LIMIT = 200
V2_LIMITS = {**LIMITS, SCHEDULE_FILE: 384 * 1024}
V2_TOOLS = {
    "report_text": "weekly-report-v1",
    "template": "meeting-gantt-v2",
    "pptxgenjs": "4.0.1",
    "jszip": "3.10.2",
}


@dataclass
class ArchiveSubmission:
    files: dict[str, bytes]
    manifest: dict


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def _utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _schedule(db: Session, project_id: uuid.UUID, report: Report) -> bytes:
    # Keep the ordered sample and its total on the same PostgreSQL statement snapshot.
    statement = (
        select(
            Task.id,
            Task.version,
            Task.title,
            Task.status,
            Task.start_date,
            Task.due_date,
            Task.updated_at,
            func.count().over(),
        )
        .where(Task.project_id == project_id)
        .order_by(Task.created_at.desc(), Task.id)
        .limit(SCHEDULE_LIMIT)
    )
    rows = db.execute(statement).all()
    start, end = report.period.start, report.period.end
    source_updated_at = report.created_at
    scheduled: list[dict] = []
    undated: list[dict] = []
    outside_window = 0
    for ident, version, title, status, task_start, task_due, updated, _ in sorted(
        rows, key=lambda row: row[0]
    ):
        source_updated_at = max(source_updated_at, updated)
        task = {
            "id": str(ident),
            "version": version,
            "title": title,
            "status": status,
            "start_date": task_start.isoformat() if task_start else None,
            "due_date": task_due.isoformat() if task_due else None,
        }
        first, last = task_start or task_due, task_due or task_start
        if first is None or last is None:
            undated.append(task)
        elif first > end or last < start:
            outside_window += 1
        else:
            scheduled.append({
                **task,
                "visible": {
                    "start": max(first, start).isoformat(), "due": min(last, end).isoformat()
                },
                "clippedStart": first < start,
                "clippedDue": last > end,
            })
    total = rows[0][7] if rows else 0
    return _canonical_json({
        "schemaVersion": 1,
        "projectId": str(project_id),
        "reportId": str(report.id),
        "reportVersion": report.version,
        "sourceUpdatedAt": _utc_text(source_updated_at),
        "window": {"start": start.isoformat(), "due": end.isoformat()},
        "scheduled": scheduled,
        "undated": undated,
        "outsideWindow": outside_window,
        "omittedTaskCount": total - len(rows),
    })


def _invalid() -> ApiError:
    return ApiError(422, "invalid_delivery_archive", "bundle does not match this report version")


def _validate(data: bytes, project_id: uuid.UUID, report: Report) -> ArchiveSubmission:
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            filenames = sorted(item.filename for item in members)
            if filenames == sorted(V2_LIMITS):
                limits, version = V2_LIMITS, 2
            elif filenames == sorted(LIMITS):
                limits, version = LIMITS, 1
            else:
                raise _invalid()
            files = {}
            for item in members:
                if (
                    item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or not 0 < item.file_size <= limits[item.filename]
                    or item.flag_bits & 1
                ):
                    raise _invalid()
                with archive.open(item) as stream:
                    content = stream.read(limits[item.filename] + 1)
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
        for name in limits
        if name != "manifest.json"
    ]
    if (
        type(manifest.get("schema_version")) is not int
        or manifest["schema_version"] != version
        or manifest.get("complete") is not True
        or manifest.get("failures") != []
        or manifest.get("input") != expected
        or manifest.get("artifacts") != artifacts
        or not files["meeting.pptx"].startswith(b"PK\x03\x04")
        or files["weekly-report.txt"] != bytes(render_report_file(report).body)
    ):
        raise _invalid()
    if version == 2 and (
        set(manifest) != {"schema_version", "complete", "failures", "input", "tools", "artifacts"}
        or manifest.get("tools") != V2_TOOLS
        or _canonical_json(manifest["input"]) != _canonical_json(expected)
        or _canonical_json(manifest["artifacts"]) != _canonical_json(artifacts)
    ):
        raise _invalid()
    return ArchiveSubmission(files, manifest)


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


@router.get("/schedule")
def schedule(
    project_id: uuid.UUID,
    period: ReportPeriod,
    version: Version,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    report = _read(db, user, project_id, period, version)
    payload = _schedule(db, project_id, report)
    if len(payload) > V2_LIMITS[SCHEDULE_FILE]:
        raise ApiError(413, "file_too_large", "task schedule exceeds the delivery snapshot limit")
    return Response(payload, media_type="application/json", headers={"Cache-Control": PRIVATE})


def _freeze_schedule(
    db: Session, project_id: uuid.UUID, report: Report, submitted: ArchiveSubmission
) -> bytes:
    if _schedule(db, project_id, report) != submitted.files[SCHEDULE_FILE]:
        raise ApiError(
            409, "delivery_schedule_changed", "task schedule differs from the current sample"
        )
    manifest = {
        **submitted.manifest,
        "archive_verified_at": _utc_text(datetime.now(UTC)),
        "presentation_source": "client_attachment",
    }
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for name in V2_LIMITS:
            data = _canonical_json(manifest) if name == "manifest.json" else submitted.files[name]
            if len(data) > V2_LIMITS[name]:
                raise _invalid()
            archive.writestr(name, data)
    return output.getvalue()


def _store(
    db: Session,
    user: User,
    project_id: uuid.UUID,
    report: Report,
    body: bytes,
    submitted: ArchiveSubmission,
) -> dict:
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    db.get_one(WeeklyReportVersion, report.id, with_for_update=True)
    if db.get(DeliveryArchive, report.id) is not None:
        raise ApiError(409, "delivery_archive_exists", "this report version is already archived")
    data = (
        _freeze_schedule(db, project_id, report, submitted)
        if SCHEDULE_FILE in submitted.files
        else body
    )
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
    submitted = await run_in_threadpool(_validate, body, project_id, report)
    response.headers["Cache-Control"] = PRIVATE
    # rollback expires the dependency's ORM user; only touch it in the worker thread.
    return await run_in_threadpool(_store, db, user, project_id, report, body, submitted)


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
