"""Project-defined literature matrix dimensions (specs/matrix-custom-dimensions.md, MATRIX-02)."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import LiteratureMatrixCell, MatrixDimension, Project, User
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(
    prefix="/projects/{project_id}/matrix-dimensions", tags=["matrix dimensions"]
)

MAX_NAME = 40


def _checked_name(value: str) -> str:
    if "\x00" in value:
        raise ValueError("the dimension name cannot contain NUL")
    value.encode("utf-8")  # reject lone surrogate code points before reaching PostgreSQL
    if not 1 <= len(value) <= MAX_NAME:
        raise ValueError(f"the dimension name must be 1-{MAX_NAME} characters")
    return value


class DimensionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return _checked_name(value)


class DimensionRename(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str
    expected_version: int = Field(ge=1, strict=True)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return _checked_name(value)


class DimensionReorder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ordered_ids: list[uuid.UUID]


class DimensionOut(BaseModel):
    id: uuid.UUID
    name: str
    position: int
    version: int
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class DimensionsPage(BaseModel):
    items: list[DimensionOut]
    total: int


def render_dimension(item: MatrixDimension) -> DimensionOut:
    return DimensionOut(
        id=item.id,
        name=item.name,
        position=item.position,
        version=item.version,
        created_by=item.created_by,
        # Instants leave the API in UTC; the display zone is a separate field.
        created_at=item.created_at.astimezone(UTC),
        updated_at=item.updated_at.astimezone(UTC),
    )


def list_for_project(db: Session, project_id: uuid.UUID) -> list[MatrixDimension]:
    return list(
        db.scalars(
            select(MatrixDimension)
            .where(MatrixDimension.project_id == project_id)
            .order_by(MatrixDimension.position, MatrixDimension.id)
        )
    )


def _duplicate(
    db: Session,
    project_id: uuid.UUID,
    normalized: str,
    exclude: uuid.UUID | None = None,
) -> bool:
    query = select(MatrixDimension.id).where(
        MatrixDimension.project_id == project_id,
        MatrixDimension.normalized_name == normalized,
    )
    if exclude is not None:
        query = query.where(MatrixDimension.id != exclude)
    return db.scalar(query) is not None


def _locked_project(db: Session, project_id: uuid.UUID) -> Project:
    project = db.scalar(select(Project).where(Project.id == project_id).with_for_update())
    if project is None:  # require_* already checked; this only pins the row
        raise not_found("project")
    return project


def _load(
    db: Session, project_id: uuid.UUID, dimension_id: uuid.UUID
) -> MatrixDimension:
    item = db.scalar(
        select(MatrixDimension)
        .where(
            MatrixDimension.id == dimension_id,
            MatrixDimension.project_id == project_id,
        )
        .with_for_update()
    )
    if item is None:
        raise not_found("matrix dimension")
    return item


def _conflict(message: str, **details: object) -> ApiError:
    return ApiError(409, "version_conflict", message, details)


@router.get("", response_model=DimensionsPage)
def list_dimensions(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DimensionsPage:
    project, _ = require_project(db, user, project_id, "viewer")
    items = list_for_project(db, project.id)
    return DimensionsPage(items=[render_dimension(item) for item in items], total=len(items))


@router.post("", response_model=DimensionOut, status_code=201)
def create_dimension(
    project_id: uuid.UUID,
    payload: DimensionCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DimensionOut:
    project = require_writable_project(db, user, project_id)
    _locked_project(db, project.id)
    normalized = payload.name.lower()
    if _duplicate(db, project.id, normalized):
        raise ApiError(
            409,
            "matrix_dimension_exists",
            "this project already has a dimension with that name",
        )
    count = db.scalar(
        select(func.count())
        .select_from(MatrixDimension)
        .where(MatrixDimension.project_id == project.id)
    )
    item = MatrixDimension(
        workspace_id=project.workspace_id,
        project_id=project.id,
        name=payload.name,
        normalized_name=normalized,
        position=count or 0,
        version=1,
        created_by=user.id,
    )
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(
            409,
            "matrix_dimension_exists",
            "this project already has a dimension with that name",
        ) from None
    db.refresh(item)
    return render_dimension(item)


@router.patch("/{dimension_id}", response_model=DimensionOut)
def rename_dimension(
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    payload: DimensionRename,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DimensionOut:
    project = require_writable_project(db, user, project_id)
    item = _load(db, project.id, dimension_id)
    if item.version != payload.expected_version:
        raise _conflict(
            "the matrix dimension changed since it was loaded",
            current_version=item.version,
        )
    if payload.name == item.name:
        return render_dimension(item)
    normalized = payload.name.lower()
    if _duplicate(db, project.id, normalized, exclude=item.id):
        raise ApiError(
            409,
            "matrix_dimension_exists",
            "this project already has a dimension with that name",
        )
    item.name = payload.name
    item.normalized_name = normalized
    item.version += 1
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(
            409,
            "matrix_dimension_exists",
            "this project already has a dimension with that name",
        ) from None
    db.refresh(item)
    return render_dimension(item)


@router.put("/order", response_model=DimensionsPage)
def reorder_dimensions(
    project_id: uuid.UUID,
    payload: DimensionReorder,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DimensionsPage:
    project = require_writable_project(db, user, project_id)
    if len(set(payload.ordered_ids)) != len(payload.ordered_ids):
        raise ApiError(
            422, "invalid_dimension_order", "each dimension must appear exactly once"
        )
    _locked_project(db, project.id)
    rows = list(
        db.scalars(
            select(MatrixDimension)
            .where(MatrixDimension.project_id == project.id)
            .order_by(MatrixDimension.position, MatrixDimension.id)
            .with_for_update()
        )
    )
    by_id = {item.id: item for item in rows}
    if len(rows) != len(payload.ordered_ids) or set(by_id) != set(payload.ordered_ids):
        raise _conflict(
            "the dimension list changed; refresh before reordering",
            current_ids=[str(item.id) for item in rows],
        )
    for position, dimension_id in enumerate(payload.ordered_ids):
        by_id[dimension_id].position = position
    db.commit()
    items = list_for_project(db, project.id)
    return DimensionsPage(items=[render_dimension(item) for item in items], total=len(items))


@router.delete("/{dimension_id}", status_code=204)
def delete_dimension(
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    project = require_writable_project(db, user, project_id)
    # The same lock serializes creates and reorderings so positions stay contiguous.
    _locked_project(db, project.id)
    item = _load(db, project.id, dimension_id)
    # Delete the values explicitly in this transaction; the FK cascade is a second guard.
    db.execute(
        delete(LiteratureMatrixCell).where(
            LiteratureMatrixCell.dimension_id == item.id,
            LiteratureMatrixCell.dimension == f"custom:{item.id}",
        )
    )
    db.delete(item)
    db.flush()
    remaining = list(
        db.scalars(
            select(MatrixDimension)
            .where(MatrixDimension.project_id == project.id)
            .order_by(MatrixDimension.position, MatrixDimension.id)
            .with_for_update()
        )
    )
    for position, row in enumerate(remaining):
        row.position = position
    db.commit()
