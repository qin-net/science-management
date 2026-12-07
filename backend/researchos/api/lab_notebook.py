"""Notebook documents, external runner requests and GPU resource records.

The API stores notebook snapshots and forwards one bounded cell to an external runner
bridge. It never evaluates user code. GPU allocation is a project-level record with
deterministic capacity, FIFO queue and deny rules; it is not a cluster scheduler.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos import runner
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    GpuAllocation,
    GpuResource,
    Notebook,
    NotebookExecution,
    NotebookVersion,
    Project,
    User,
    utcnow,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/notebooks", tags=["notebooks"])
gpu_router = APIRouter(prefix="/projects/{project_id}", tags=["gpu resources"])

PRIVATE = "private, no-store"
MAX_CELLS = 100
MAX_CELL_CHARS = 20_000
MAX_TOTAL_CELL_CHARS = 200_000
MAX_EXECUTION_OUTPUT = 20_000
UNAVAILABLE_CODE = "runner_unavailable"
UNAVAILABLE_MESSAGE = "No notebook runner endpoint is configured; code was not executed."
CellType = Literal["code", "markdown"]
GpuStatus = Literal["active", "disabled"]


def _clean(value: str) -> str:
    if "\x00" in value:
        raise ValueError("NUL is not allowed")
    value.encode("utf-8")
    return value


class CellIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: CellType
    content: str = Field(default="", max_length=MAX_CELL_CHARS)

    @field_validator("content")
    @classmethod
    def valid_content(cls, value: str) -> str:
        return _clean(value)


class NotebookInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    cells: list[CellIn] = Field(default_factory=list, max_length=MAX_CELLS)

    @field_validator("name", "description")
    @classmethod
    def valid_text(cls, value: str) -> str:
        return _clean(value.strip())

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("name must not be blank")
        return value

    @field_validator("cells")
    @classmethod
    def bounded_cells(cls, cells: list[CellIn]) -> list[CellIn]:
        if len(cells) > MAX_CELLS:
            raise ValueError(f"at most {MAX_CELLS} cells")
        if sum(len(cell.content) for cell in cells) > MAX_TOTAL_CELL_CHARS:
            raise ValueError(f"cell contents exceed {MAX_TOTAL_CELL_CHARS} characters")
        return cells


class NotebookUpdate(NotebookInput):
    expected_version: int = Field(strict=True, ge=1, le=1_000_000)


class CellOut(BaseModel):
    id: str
    index: int
    type: CellType
    content: str


class NotebookSummary(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    current_version: int
    cell_count: int
    created_at: datetime
    updated_at: datetime


class NotebookDetail(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str
    current_version: int
    version_id: uuid.UUID
    cells: list[CellOut]
    created_at: datetime
    updated_at: datetime
    created_by: uuid.UUID


class VersionSummary(BaseModel):
    version_no: int
    version_id: uuid.UUID
    created_at: datetime
    created_by: uuid.UUID
    cell_count: int


class VersionDetail(BaseModel):
    version_no: int
    version_id: uuid.UUID
    notebook_id: uuid.UUID
    created_at: datetime
    created_by: uuid.UUID
    cells: list[CellOut]


class ExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: uuid.UUID
    cell_id: str = Field(min_length=1, max_length=64)


class RunnerStatus(BaseModel):
    backend: Literal["bridge", "jupyterhub"]
    configured: bool
    name: str


class ExecutionOut(BaseModel):
    id: uuid.UUID
    notebook_id: uuid.UUID
    version_id: uuid.UUID
    version_no: int
    cell_id: str
    status: Literal["unavailable", "running", "succeeded", "failed"]
    runner_name: str | None
    runner_job_id: str | None
    output: str | None
    error_code: str | None
    error_message: str | None
    duration_ms: int | None
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _stored_cells(cells: list[CellIn]) -> list[dict]:
    return [
        {"id": str(uuid.uuid4()), "type": cell.type, "content": cell.content} for cell in cells
    ]


def _cell_views(cells: list[dict]) -> list[CellOut]:
    return [
        CellOut(id=str(cell["id"]), index=index, type=cell["type"], content=cell["content"])
        for index, cell in enumerate(cells)
    ]


def _notebook(
    db: Session, project_id: uuid.UUID, notebook_id: uuid.UUID, *, lock: bool = False
) -> Notebook:
    query = select(Notebook).where(
        Notebook.id == notebook_id, Notebook.project_id == project_id
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise not_found("notebook")
    return row


def _version(db: Session, notebook: Notebook, version_no: int) -> NotebookVersion:
    row = db.scalar(
        select(NotebookVersion).where(
            NotebookVersion.notebook_id == notebook.id,
            NotebookVersion.version_no == version_no,
        )
    )
    if row is None:
        raise ApiError(404, "notebook_version_not_found", "notebook version not found")
    return row


def _detail(db: Session, notebook: Notebook) -> NotebookDetail:
    version = _version(db, notebook, notebook.current_version)
    return NotebookDetail(
        id=notebook.id,
        project_id=notebook.project_id,
        name=notebook.name,
        description=notebook.description,
        current_version=notebook.current_version,
        version_id=version.id,
        cells=_cell_views(version.cells),
        created_at=_utc(notebook.created_at),
        updated_at=_utc(notebook.updated_at),
        created_by=notebook.created_by,
    )


def _execution_out(row: NotebookExecution) -> ExecutionOut:
    return ExecutionOut(
        id=row.id,
        notebook_id=row.notebook_id,
        version_id=row.version_id,
        version_no=row.version_no,
        cell_id=row.cell_id,
        status=cast(
            "Literal['unavailable', 'running', 'succeeded', 'failed']", row.status
        ),
        runner_name=row.runner_name,
        runner_job_id=row.runner_job_id,
        output=row.output,
        error_code=row.error_code,
        error_message=row.error_message,
        duration_ms=row.duration_ms,
        requested_at=_utc(row.requested_at),
        started_at=_utc(row.started_at) if row.started_at else None,
        finished_at=_utc(row.finished_at) if row.finished_at else None,
    )


def _lock_writable_project(db: Session, user: User, project_id: uuid.UUID) -> Project:
    project = require_writable_project(db, user, project_id)
    locked = db.get_one(Project, project.id, with_for_update=True, populate_existing=True)
    if locked.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return locked


@router.get("", response_model=list[NotebookSummary])
def list_notebooks(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[NotebookSummary]:
    require_project(db, user, project_id)
    rows = list(
        db.scalars(
            select(Notebook)
            .where(Notebook.project_id == project_id)
            .order_by(Notebook.updated_at.desc(), Notebook.id.desc())
            .limit(50)
        )
    )
    response.headers["Cache-Control"] = PRIVATE
    result = []
    for row in rows:
        version = _version(db, row, row.current_version)
        result.append(
            NotebookSummary(
                id=row.id,
                name=row.name,
                description=row.description,
                current_version=row.current_version,
                cell_count=len(version.cells),
                created_at=_utc(row.created_at),
                updated_at=_utc(row.updated_at),
            )
        )
    return result


@router.post("", response_model=NotebookDetail, status_code=201)
def create_notebook(
    project_id: uuid.UUID,
    payload: NotebookInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NotebookDetail:
    _lock_writable_project(db, user, project_id)
    notebook = Notebook(
        project_id=project_id,
        created_by=user.id,
        name=payload.name,
        description=payload.description,
        current_version=1,
    )
    db.add(notebook)
    try:
        db.flush()
        db.add(
            NotebookVersion(
                notebook_id=notebook.id,
                version_no=1,
                created_by=user.id,
                cells=_stored_cells(payload.cells),
            )
        )
        db.flush()
        result = _detail(db, notebook)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            != "uq_notebook_name"
        ):
            raise
        raise ApiError(409, "notebook_name_exists", "a notebook with this name exists") from exc
    response.headers["Cache-Control"] = PRIVATE
    return result


@router.get("/runner-status", response_model=RunnerStatus)
def runner_status(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RunnerStatus:
    """Expose whether a real execution backend is configured; never a success placeholder."""

    require_project(db, user, project_id)
    adapter = runner.get_adapter(settings)
    if adapter is None:
        raise ApiError(
            503,
            "runner_unavailable",
            "no notebook runner is configured; code cannot be executed",
            {"backend": settings.notebook_runner_backend},
        )
    response.headers["Cache-Control"] = PRIVATE
    return RunnerStatus(
        backend=settings.notebook_runner_backend,
        configured=True,
        name=adapter.name,
    )


@router.get("/{notebook_id}", response_model=NotebookDetail)
def get_notebook(
    project_id: uuid.UUID,
    notebook_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NotebookDetail:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return _detail(db, _notebook(db, project_id, notebook_id))


@router.put("/{notebook_id}", response_model=NotebookDetail)
def update_notebook(
    project_id: uuid.UUID,
    notebook_id: uuid.UUID,
    payload: NotebookUpdate,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NotebookDetail:
    _lock_writable_project(db, user, project_id)
    notebook = _notebook(db, project_id, notebook_id, lock=True)
    if payload.expected_version != notebook.current_version:
        raise ApiError(
            409,
            "notebook_version_conflict",
            "the notebook changed; reload before saving",
            {"current_version": notebook.current_version},
        )
    notebook.name = payload.name
    notebook.description = payload.description
    notebook.current_version += 1
    notebook.updated_at = utcnow()
    db.add(
        NotebookVersion(
            notebook_id=notebook.id,
            version_no=notebook.current_version,
            created_by=user.id,
            cells=_stored_cells(payload.cells),
        )
    )
    try:
        db.flush()
        result = _detail(db, notebook)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            != "uq_notebook_name"
        ):
            raise
        raise ApiError(409, "notebook_name_exists", "a notebook with this name exists") from exc
    response.headers["Cache-Control"] = PRIVATE
    return result


@router.get("/{notebook_id}/versions", response_model=list[VersionSummary])
def list_versions(
    project_id: uuid.UUID,
    notebook_id: uuid.UUID,
    response: Response,
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[VersionSummary]:
    require_project(db, user, project_id)
    notebook = _notebook(db, project_id, notebook_id)
    rows = list(
        db.scalars(
            select(NotebookVersion)
            .where(NotebookVersion.notebook_id == notebook.id)
            .order_by(NotebookVersion.version_no.desc())
            .limit(limit)
        )
    )
    response.headers["Cache-Control"] = PRIVATE
    return [
        VersionSummary(
            version_no=row.version_no,
            version_id=row.id,
            created_at=_utc(row.created_at),
            created_by=row.created_by,
            cell_count=len(row.cells),
        )
        for row in rows
    ]


@router.get("/{notebook_id}/versions/{version_no}", response_model=VersionDetail)
def get_version(
    project_id: uuid.UUID,
    notebook_id: uuid.UUID,
    version_no: int,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> VersionDetail:
    require_project(db, user, project_id)
    notebook = _notebook(db, project_id, notebook_id)
    row = _version(db, notebook, version_no)
    response.headers["Cache-Control"] = PRIVATE
    return VersionDetail(
        version_no=row.version_no,
        version_id=row.id,
        notebook_id=row.notebook_id,
        created_at=_utc(row.created_at),
        created_by=row.created_by,
        cells=_cell_views(row.cells),
    )


def _start_execution(
    db: Session,
    user: User,
    project_id: uuid.UUID,
    notebook: Notebook,
    version: NotebookVersion,
    cell: dict,
    settings: Settings,
) -> NotebookExecution:
    row = NotebookExecution(
        project_id=project_id,
        notebook_id=notebook.id,
        version_id=version.id,
        version_no=version.version_no,
        cell_id=str(cell["id"]),
        code=cell["content"],
        status="unavailable",
        requested_by=user.id,
        error_code=UNAVAILABLE_CODE,
        error_message=UNAVAILABLE_MESSAGE,
    )
    adapter = runner.get_adapter(settings)
    if adapter is not None:
        job = runner.RunnerJob(
            project_id=project_id,
            notebook_id=notebook.id,
            version_id=version.id,
            cell_id=str(cell["id"]),
            code=cell["content"],
            timeout_seconds=max(1, int(settings.notebook_runner_timeout_seconds)),
        )
        try:
            job_id = adapter.submit(job)
        except runner.RunnerError:
            row.runner_name = adapter.name
        else:
            row.status = "running"
            row.runner_name = adapter.name
            row.runner_job_id = job_id
            row.error_code = None
            row.error_message = None
            row.started_at = utcnow()
    return row


@router.post("/{notebook_id}/executions", response_model=ExecutionOut, status_code=201)
def create_execution(
    project_id: uuid.UUID,
    notebook_id: uuid.UUID,
    payload: ExecutionRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ExecutionOut:
    _lock_writable_project(db, user, project_id)
    notebook = _notebook(db, project_id, notebook_id)
    version = db.scalar(
        select(NotebookVersion).where(
            NotebookVersion.id == payload.version_id,
            NotebookVersion.notebook_id == notebook.id,
        )
    )
    if version is None:
        raise ApiError(404, "notebook_version_not_found", "notebook version not found")
    cell = next((item for item in version.cells if str(item["id"]) == payload.cell_id), None)
    if cell is None:
        raise ApiError(422, "notebook_cell_not_found", "cell is not in this version")
    if cell["type"] != "code":
        raise ApiError(422, "notebook_cell_not_code", "only code cells can run")
    if not cell["content"].strip():
        raise ApiError(422, "notebook_cell_empty", "the code cell is empty")
    row = _start_execution(db, user, project_id, notebook, version, cell, settings)
    db.add(row)
    db.flush()
    result = _execution_out(row)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return result


@router.get("/{notebook_id}/executions", response_model=list[ExecutionOut])
def list_executions(
    project_id: uuid.UUID,
    notebook_id: uuid.UUID,
    response: Response,
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[ExecutionOut]:
    require_project(db, user, project_id)
    notebook = _notebook(db, project_id, notebook_id)
    rows = db.scalars(
        select(NotebookExecution)
        .where(NotebookExecution.notebook_id == notebook.id)
        .order_by(NotebookExecution.requested_at.desc(), NotebookExecution.id.desc())
        .limit(limit)
    )
    response.headers["Cache-Control"] = PRIVATE
    return [_execution_out(row) for row in rows]


@router.get("/{notebook_id}/executions/{execution_id}", response_model=ExecutionOut)
def get_execution(
    project_id: uuid.UUID,
    notebook_id: uuid.UUID,
    execution_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ExecutionOut:
    require_project(db, user, project_id)
    notebook = _notebook(db, project_id, notebook_id)
    row = db.scalar(
        select(NotebookExecution)
        .where(
            NotebookExecution.id == execution_id,
            NotebookExecution.notebook_id == notebook.id,
        )
        .with_for_update()
    )
    if row is None:
        raise not_found("notebook execution")
    if row.status == "running" and row.runner_job_id:
        adapter = runner.get_adapter(settings)
        if adapter is not None:
            try:
                outcome = adapter.poll(row.runner_job_id)
            except runner.RunnerError:
                outcome = None
            if outcome is not None and outcome.status != "running":
                # Terminal state is applied at most once: an out-of-order or repeated poll
                # cannot regress a finished execution back to running. Output is sanitized
                # to valid UTF-8 and bounded with an explicit truncation marker.
                row.status = outcome.status
                row.output = runner.bound_output(outcome.output, MAX_EXECUTION_OUTPUT)
                row.error_code = runner.bound_error_code(outcome.error_code)
                row.error_message = runner.bound_error_message(outcome.error_message)
                row.duration_ms = (
                    max(0, outcome.duration_ms)
                    if isinstance(outcome.duration_ms, int)
                    and not isinstance(outcome.duration_ms, bool)
                    else None
                )
                row.finished_at = utcnow()
                db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return _execution_out(row)


class GpuResourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    gpu_model: str = Field(min_length=1, max_length=100)
    memory_gb: int = Field(strict=True, ge=1, le=1024)
    total_count: int = Field(strict=True, ge=1, le=64)

    @field_validator("name", "gpu_model")
    @classmethod
    def valid_text(cls, value: str) -> str:
        cleaned = _clean(value.strip())
        if not cleaned:
            raise ValueError("value must not be blank")
        return cleaned


class GpuResourcePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: GpuStatus


class GpuResourceOut(BaseModel):
    id: uuid.UUID
    name: str
    gpu_model: str
    memory_gb: int
    total_count: int
    status: GpuStatus
    active_grants: int
    queued_requests: int
    available: int
    created_at: datetime
    updated_at: datetime


class GpuAllocationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource_id: uuid.UUID
    gpu_count: int = Field(strict=True, ge=1, le=64)
    duration_minutes: int = Field(strict=True, ge=1, le=1440)
    purpose: str = Field(default="", max_length=200)

    @field_validator("purpose")
    @classmethod
    def valid_purpose(cls, value: str) -> str:
        return _clean(value.strip())


class GpuAllocationOut(BaseModel):
    id: uuid.UUID
    resource_id: uuid.UUID
    resource_name: str
    gpu_count: int
    duration_minutes: int
    purpose: str
    status: Literal["queued", "granted", "denied", "cancelled", "expired"]
    reason: str | None
    created_at: datetime
    granted_at: datetime | None
    expires_at: datetime | None


def _allocations(db: Session, resource_id: uuid.UUID) -> list[GpuAllocation]:
    return list(
        db.scalars(
            select(GpuAllocation)
            .where(GpuAllocation.resource_id == resource_id)
            .order_by(GpuAllocation.created_at, GpuAllocation.id)
        )
    )


def _lease_expired(expires_at: datetime | None, now: datetime) -> bool:
    """A lease is expired at its exact boundary: ``expires_at == now`` is no longer valid.

    SQLAlchemy/psycopg normally return timezone-aware datetimes for ``DateTime(timezone=True)``
    but a driver returning a naive value would make the comparison raise; treat such a value
    as UTC instead of skipping expiry forever.
    """

    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return expires_at <= now


def _sweep_resource(db: Session, resource: GpuResource, now: datetime) -> None:
    """Expire timed-out grants and promote the FIFO queue into free capacity."""

    rows = _allocations(db, resource.id)
    for row in rows:
        if row.status == "granted" and _lease_expired(row.expires_at, now):
            row.status = "expired"
    free = resource.total_count - sum(
        row.gpu_count for row in rows if row.status == "granted"
    )
    if resource.status != "active":
        # A disabled resource denies queued work. Expiry above still runs, but no queued
        # request is promoted until the resource is active again.
        return
    for row in rows:
        if row.status != "queued":
            continue
        if row.gpu_count <= free:
            row.status = "granted"
            row.granted_at = now
            row.expires_at = now + timedelta(minutes=row.duration_minutes)
            free -= row.gpu_count


def _capacity(db: Session, resource: GpuResource) -> tuple[int, int, int]:
    rows = _allocations(db, resource.id)
    active = sum(row.gpu_count for row in rows if row.status == "granted")
    queued = sum(1 for row in rows if row.status == "queued")
    return active, queued, resource.total_count - active


def _resource_out(db: Session, resource: GpuResource) -> GpuResourceOut:
    active, queued, available = _capacity(db, resource)
    return GpuResourceOut(
        id=resource.id,
        name=resource.name,
        gpu_model=resource.gpu_model,
        memory_gb=resource.memory_gb,
        total_count=resource.total_count,
        status=cast("Literal['active', 'disabled']", resource.status),
        active_grants=active,
        queued_requests=queued,
        available=available,
        created_at=_utc(resource.created_at),
        updated_at=_utc(resource.updated_at),
    )


def _allocation_out(row: GpuAllocation, resource_name: str) -> GpuAllocationOut:
    return GpuAllocationOut(
        id=row.id,
        resource_id=row.resource_id,
        resource_name=resource_name,
        gpu_count=row.gpu_count,
        duration_minutes=row.duration_minutes,
        purpose=row.purpose,
        status=cast(
            "Literal['queued', 'granted', 'denied', 'cancelled', 'expired']",
            row.status,
        ),
        reason=row.reason,
        created_at=_utc(row.created_at),
        granted_at=_utc(row.granted_at) if row.granted_at else None,
        expires_at=_utc(row.expires_at) if row.expires_at else None,
    )


def _gpu_resource(
    db: Session, project_id: uuid.UUID, resource_id: uuid.UUID, *, lock: bool = False
) -> GpuResource:
    query = select(GpuResource).where(
        GpuResource.id == resource_id, GpuResource.project_id == project_id
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise not_found("gpu resource")
    return row


@gpu_router.get("/gpu-resources", response_model=list[GpuResourceOut])
def list_gpu_resources(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[GpuResourceOut]:
    require_project(db, user, project_id)
    rows = list(
        db.scalars(
            select(GpuResource)
            .where(GpuResource.project_id == project_id)
            .order_by(GpuResource.created_at, GpuResource.id)
        )
    )
    now = utcnow()
    for row in rows:
        _sweep_resource(db, row, now)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return [_resource_out(db, row) for row in rows]


@gpu_router.post("/gpu-resources", response_model=GpuResourceOut, status_code=201)
def create_gpu_resource(
    project_id: uuid.UUID,
    payload: GpuResourceInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GpuResourceOut:
    _lock_writable_project(db, user, project_id)
    row = GpuResource(
        project_id=project_id,
        created_by=user.id,
        name=payload.name,
        gpu_model=payload.gpu_model,
        memory_gb=payload.memory_gb,
        total_count=payload.total_count,
        status="active",
    )
    db.add(row)
    try:
        db.flush()
        result = _resource_out(db, row)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            != "uq_gpu_resource_name"
        ):
            raise
        raise ApiError(409, "gpu_resource_exists", "GPU resource name already exists") from exc
    response.headers["Cache-Control"] = PRIVATE
    return result


@gpu_router.patch("/gpu-resources/{resource_id}", response_model=GpuResourceOut)
def update_gpu_resource(
    project_id: uuid.UUID,
    resource_id: uuid.UUID,
    payload: GpuResourcePatch,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GpuResourceOut:
    _lock_writable_project(db, user, project_id)
    row = _gpu_resource(db, project_id, resource_id, lock=True)
    row.status = payload.status
    row.updated_at = utcnow()
    if payload.status == "active":
        _sweep_resource(db, row, utcnow())
    db.flush()
    result = _resource_out(db, row)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return result


@gpu_router.post("/gpu-allocations", response_model=GpuAllocationOut, status_code=201)
def create_gpu_allocation(
    project_id: uuid.UUID,
    payload: GpuAllocationInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GpuAllocationOut:
    _lock_writable_project(db, user, project_id)
    resource = _gpu_resource(db, project_id, payload.resource_id, lock=True)
    now = utcnow()
    _sweep_resource(db, resource, now)
    row = GpuAllocation(
        project_id=project_id,
        resource_id=resource.id,
        requested_by=user.id,
        gpu_count=payload.gpu_count,
        duration_minutes=payload.duration_minutes,
        purpose=payload.purpose,
        status="queued",
    )
    active, queued, available = _capacity(db, resource)
    if resource.status != "active":
        row.status = "denied"
        row.reason = "gpu_resource_disabled"
    elif payload.gpu_count > resource.total_count:
        row.status = "denied"
        row.reason = "gpu_capacity_exceeded"
    elif queued == 0 and payload.gpu_count <= available:
        row.status = "granted"
        row.granted_at = now
        row.expires_at = now + timedelta(minutes=payload.duration_minutes)
    db.add(row)
    db.flush()
    result = _allocation_out(row, resource.name)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return result


@gpu_router.get("/gpu-allocations", response_model=list[GpuAllocationOut])
def list_gpu_allocations(
    project_id: uuid.UUID,
    response: Response,
    resource_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[GpuAllocationOut]:
    require_project(db, user, project_id)
    query = (
        select(GpuAllocation)
        .where(GpuAllocation.project_id == project_id)
        .order_by(GpuAllocation.created_at.desc(), GpuAllocation.id.desc())
        .limit(limit)
    )
    if resource_id is not None:
        _gpu_resource(db, project_id, resource_id)
        query = query.where(GpuAllocation.resource_id == resource_id)
    rows = list(db.scalars(query))
    resources = {
        item.id: item
        for item in db.scalars(
            select(GpuResource).where(GpuResource.project_id == project_id)
        )
    }
    now = utcnow()
    for resource in resources.values():
        _sweep_resource(db, resource, now)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return [
        _allocation_out(row, resources[row.resource_id].name)
        for row in rows
        if row.resource_id in resources
    ]


@gpu_router.post("/gpu-allocations/{allocation_id}/cancel", response_model=GpuAllocationOut)
def cancel_gpu_allocation(
    project_id: uuid.UUID,
    allocation_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GpuAllocationOut:
    _lock_writable_project(db, user, project_id)
    row = db.scalar(
        select(GpuAllocation)
        .where(GpuAllocation.id == allocation_id, GpuAllocation.project_id == project_id)
        .with_for_update()
    )
    if row is None:
        raise not_found("gpu allocation")
    resource = _gpu_resource(db, project_id, row.resource_id, lock=True)
    if row.status not in {"queued", "granted"}:
        raise ApiError(409, "gpu_allocation_closed", "allocation is already closed")
    was_granted = row.status == "granted"
    row.status = "cancelled"
    if was_granted:
        _sweep_resource(db, resource, utcnow())
    db.flush()
    result = _allocation_out(row, resource.name)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return result
