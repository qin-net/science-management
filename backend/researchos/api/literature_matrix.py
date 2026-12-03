"""Project-scoped, manually maintained literature comparison cells."""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos.agent_records import EvidenceStatus
from researchos.api.matrix_dimensions import DimensionOut, list_for_project, render_dimension
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    LiteratureMatrixCell,
    MatrixDimension,
    Paper,
    PaperBlock,
    PaperVersion,
    User,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/literature-matrix", tags=["literature matrix"])
Dimension = Literal["question", "method", "dataset", "innovation", "limitations"]


class CellInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(max_length=2000)
    expected_version: int = Field(ge=0, strict=True)
    block_id: uuid.UUID | None = None

    @field_validator("text")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("text cannot contain NUL")
        value.encode("utf-8")  # reject lone surrogate code points before reaching PostgreSQL
        return value


class CellSource(BaseModel):
    block_id: uuid.UUID
    version_id: uuid.UUID
    parse_job_id: uuid.UUID
    page_no: int
    content_hash: str
    status: EvidenceStatus


class CellOut(BaseModel):
    # Fixed dimensions keep their key; custom cells use 'custom:<dimension_id>'.
    dimension: str
    text: str
    version: int
    source: CellSource | None


class MatrixRow(BaseModel):
    paper_id: uuid.UUID
    title: str | None
    version_id: uuid.UUID | None
    page_count: int | None
    cells: list[CellOut]


class MatrixPage(BaseModel):
    rows: list[MatrixRow]
    has_more: bool
    dimensions: list[DimensionOut]


def _output(
    cell: LiteratureMatrixCell,
    version_id: uuid.UUID | None,
    parse_job: uuid.UUID | None,
    known: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, str]],
) -> CellOut:
    source = None
    raw = cell.source
    if raw is not None:
        block = known.get(uuid.UUID(raw["block_id"]))
        expected = (
            uuid.UUID(raw["version_id"]),
            uuid.UUID(raw["parse_job_id"]),
            raw["content_hash"],
        )
        state: EvidenceStatus
        if block != expected:
            state = "missing"
        elif raw["version_id"] != str(version_id):
            state = "superseded_version"
        elif raw["parse_job_id"] != str(parse_job):
            state = "superseded_parse"
        else:
            state = "current"
        source = CellSource(**raw, status=state)
    return CellOut(
        dimension=cell.dimension,
        text=cell.text,
        version=cell.version,
        source=source,
    )


@router.get("", response_model=MatrixPage)
def get_matrix(
    project_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MatrixPage:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    rows = db.execute(
        select(
            Paper.id,
            Paper.title,
            Paper.current_version_id,
            PaperVersion.page_count,
            PaperVersion.current_parse_job_id,
        )
        .outerjoin(PaperVersion, PaperVersion.id == Paper.current_version_id)
        .where(Paper.project_id == project_id)
        .order_by(Paper.created_at, Paper.id)
        .offset(offset)
        .limit(limit + 1)
    ).all()
    selected = rows[:limit]
    cells = list(
        db.scalars(
            select(LiteratureMatrixCell)
            .where(LiteratureMatrixCell.paper_id.in_([item[0] for item in selected]))
            .order_by(LiteratureMatrixCell.dimension)
        )
    )
    block_ids = [uuid.UUID(cell.source["block_id"]) for cell in cells if cell.source]
    known = {
        ident: (version, parse, digest)
        for ident, version, parse, digest in db.execute(
            select(
                PaperBlock.id,
                PaperBlock.paper_version_id,
                PaperBlock.parse_job_id,
                PaperBlock.content_hash,
            ).where(PaperBlock.project_id == project_id, PaperBlock.id.in_(block_ids))
        )
    }
    by_paper: dict[uuid.UUID, list[LiteratureMatrixCell]] = {}
    for cell in cells:
        by_paper.setdefault(cell.paper_id, []).append(cell)
    return MatrixPage(
        rows=[
            MatrixRow(
                paper_id=ident,
                title=title,
                version_id=version,
                page_count=pages,
                cells=[_output(cell, version, parse, known) for cell in by_paper.get(ident, [])],
            )
            for ident, title, version, pages, parse in selected
        ],
        has_more=len(rows) > limit,
        dimensions=[
            render_dimension(item) for item in list_for_project(db, project_id)
        ],
    )


def _lock_paper(db: Session, project_id: uuid.UUID, paper_id: uuid.UUID) -> Paper:
    # Serialize first writes as well as updates; paper replacement/deletion takes the same lock.
    paper = db.scalar(
        select(Paper).where(Paper.id == paper_id, Paper.project_id == project_id).with_for_update()
    )
    if paper is None:
        raise not_found("paper")
    return paper


def _save_cell(
    db: Session,
    project_id: uuid.UUID,
    paper: Paper,
    dimension: str,
    dimension_id: uuid.UUID | None,
    payload: CellInput,
) -> CellOut:
    item = db.get(LiteratureMatrixCell, (paper.id, dimension))
    version = item.version if item else 0
    if payload.expected_version != version:
        raise ApiError(409, "version_conflict", "matrix cell changed; refresh before saving")
    snapshot = None
    known = {}
    parse = None
    if payload.block_id is not None:
        if not payload.text:
            raise ApiError(422, "invalid_matrix_cell", "empty cells cannot cite evidence")
        source = db.execute(
            select(PaperBlock, PaperVersion.current_parse_job_id)
            .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
            .where(
                PaperBlock.id == payload.block_id,
                PaperBlock.project_id == project_id,
                PaperVersion.id == paper.current_version_id,
                PaperVersion.paper_id == paper.id,
                PaperBlock.parse_job_id == PaperVersion.current_parse_job_id,
            )
        ).one_or_none()
        if source is None:
            raise not_found("current source block")
        block, parse = source
        snapshot = {
            "block_id": str(block.id),
            "version_id": str(block.paper_version_id),
            "parse_job_id": str(block.parse_job_id),
            "page_no": block.page_no,
            "content_hash": block.content_hash,
        }
        known[block.id] = (block.paper_version_id, block.parse_job_id, block.content_hash)
    if item is None:
        item = LiteratureMatrixCell(
            paper_id=paper.id, dimension=dimension, dimension_id=dimension_id
        )
        db.add(item)
    item.text, item.version, item.source = payload.text, version + 1, snapshot
    response = _output(item, paper.current_version_id, parse, known)
    db.commit()
    return response


@router.put("/{paper_id}/{dimension}", response_model=CellOut)
def put_cell(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    dimension: Dimension,
    payload: CellInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CellOut:
    require_writable_project(db, user, project_id)
    paper = _lock_paper(db, project_id, paper_id)
    return _save_cell(db, project_id, paper, dimension, None, payload)


@router.put("/{paper_id}/custom/{dimension_id}", response_model=CellOut)
def put_custom_cell(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    dimension_id: uuid.UUID,
    payload: CellInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CellOut:
    require_writable_project(db, user, project_id)
    dimension = db.scalar(
        select(MatrixDimension)
        .where(
            MatrixDimension.id == dimension_id,
            MatrixDimension.project_id == project_id,
        )
        .with_for_update()
    )
    if dimension is None:
        raise not_found("matrix dimension")
    paper = _lock_paper(db, project_id, paper_id)
    return _save_cell(
        db, project_id, paper, f"custom:{dimension.id}", dimension.id, payload
    )
