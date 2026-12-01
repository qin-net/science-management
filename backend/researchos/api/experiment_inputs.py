"""Project-private, immutable dataset and environment descriptors."""

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import ExperimentInputVersion, ExperimentRun, Project, User
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(
    prefix="/projects/{project_id}/experiment-input-versions", tags=["experiment inputs"]
)
Kind = Literal["dataset", "environment"]
PRIVATE = "private, no-store"


class InputVersion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Kind
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=100)
    source: str = Field(default="", max_length=2000)
    sha256: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{64}$")

    @field_validator("name", "version", "source")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class InputOut(InputVersion):
    id: uuid.UUID
    created_at: datetime


def view_input(row: ExperimentInputVersion) -> InputOut:
    return InputOut.model_validate(
        {
            "id": row.id,
            "created_at": row.created_at.astimezone(UTC),
            "kind": row.kind,
            "name": row.name,
            "version": row.version,
            "source": row.source,
            "sha256": row.sha256,
        }
    )


def scoped_input(
    db: Session, project_id: uuid.UUID, ident: uuid.UUID, kind: Kind
) -> ExperimentInputVersion:
    row = db.scalar(
        select(ExperimentInputVersion).where(
            ExperimentInputVersion.id == ident,
            ExperimentInputVersion.project_id == project_id,
            ExperimentInputVersion.kind == kind,
        )
    )
    if row is None:
        raise not_found("experiment input version")
    return row


@router.get("", response_model=list[InputOut])
def list_inputs(
    project_id: uuid.UUID,
    kind: Kind,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[InputOut]:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return [
        view_input(row)
        for row in db.scalars(
            select(ExperimentInputVersion)
            .where(
                ExperimentInputVersion.project_id == project_id,
                ExperimentInputVersion.kind == kind,
            )
            .order_by(ExperimentInputVersion.created_at.desc(), ExperimentInputVersion.id.desc())
            .limit(50)
        )
    ]


@router.post("", response_model=InputOut, status_code=201)
def create_input(
    project_id: uuid.UUID,
    payload: InputVersion,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> InputOut:
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    row = ExperimentInputVersion(
        project_id=project_id,
        created_by=user.id,
        **{
            **payload.model_dump(),
            "sha256": payload.sha256.lower() if payload.sha256 else None,
        },
    )
    db.add(row)
    try:
        db.flush()
        result = view_input(row)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            != "uq_experiment_input_version"
        ):
            raise
        raise ApiError(
            409, "input_version_exists", "this name and version are already registered"
        ) from exc
    response.headers["Cache-Control"] = PRIVATE
    return result


@router.delete("/{input_id}", status_code=204)
def delete_input(
    project_id: uuid.UUID,
    input_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    row = db.scalar(
        select(ExperimentInputVersion)
        .where(
            ExperimentInputVersion.id == input_id,
            ExperimentInputVersion.project_id == project_id,
        )
        .with_for_update()
    )
    if row is None:
        raise not_found("experiment input version")
    in_use = db.scalar(
        select(
            exists().where(
                or_(
                    ExperimentRun.dataset_input_id == row.id,
                    ExperimentRun.environment_input_id == row.id,
                )
            )
        )
    )
    if in_use:
        raise ApiError(409, "input_version_in_use", "this input version is linked to a run")
    db.delete(row)
    db.commit()
    return Response(status_code=204)
