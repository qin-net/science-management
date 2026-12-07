"""Optional RAGFlow project sync and retrieval endpoints (BRAIN-08/READ-21).

Behind ``RAGFLOW_ENABLED`` plus URL/API key; otherwise every route answers 503. Sync uploads
the project's current parsed paper blocks and keeps a mapping from RAGFlow document ids back to
``paper_id``/``paper_version_id``/``block_id``. Retrieval only returns chunks that map to a
stored block, so the answer UI can open the original paper.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import ragflow
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import Paper, Project, User
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(
    prefix="/projects/{project_id}/knowledge/ragflow", tags=["ragflow knowledge"]
)
PRIVATE = "private, no-store"
MAX_PAPER_IDS = 50


def _papers(paper_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    return list(dict.fromkeys(paper_ids))


class SyncInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paper_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_PAPER_IDS)

    @field_validator("paper_ids")
    @classmethod
    def unique(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        return _papers(value)


class SyncOut(BaseModel):
    backend: str = "ragflow"
    dataset_id: str
    total_blocks: int
    uploaded: int
    skipped: int
    failed: int
    truncated: bool


class QueryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=5000)
    paper_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_PAPER_IDS)
    # Omitted means the configured RAGFLOW_TOP_K; an explicit value is capped by it.
    limit: int | None = Field(default=None, ge=1, le=64)

    @field_validator("question")
    @classmethod
    def valid_question(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value.strip()

    @field_validator("paper_ids")
    @classmethod
    def unique(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        return _papers(value)


class HitOut(BaseModel):
    content: str
    similarity: float
    paper_id: uuid.UUID
    paper_version_id: uuid.UUID
    block_id: uuid.UUID
    page_no: int
    document_id: str


class QueryOut(BaseModel):
    backend: str = "ragflow"
    synced: bool
    hits: list[HitOut]
    dropped: int


def _require_client(settings: Settings) -> ragflow.RagflowClient:
    client = ragflow.client(settings)
    if client is None:
        raise ApiError(
            503,
            "ragflow_unavailable",
            "RAGFlow is disabled or not configured; no document was sent",
        )
    return client


def _lock_writable_project(db: Session, user: User, project_id: uuid.UUID) -> Project:
    project = require_writable_project(db, user, project_id)
    locked = db.get_one(Project, project.id, with_for_update=True, populate_existing=True)
    if locked.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return locked


def _check_papers(
    db: Session, project_id: uuid.UUID, paper_ids: list[uuid.UUID]
) -> None:
    if not paper_ids:
        return
    found = set(
        db.scalars(
            select(Paper.id).where(
                Paper.project_id == project_id, Paper.id.in_(paper_ids)
            )
        )
    )
    if found != set(paper_ids):
        raise not_found("paper")


def _error(error: ragflow.RagflowError) -> ApiError:
    status = 503 if error.code in {"ragflow_unavailable", "ragflow_auth_failed"} else 502
    return ApiError(status, error.code, error.message, {"provider": "ragflow"})


@router.post("/sync", response_model=SyncOut)
def sync(
    project_id: uuid.UUID,
    response: Response,
    payload: SyncInput | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SyncOut:
    _lock_writable_project(db, user, project_id)
    client = _require_client(settings)
    paper_ids = payload.paper_ids if payload is not None else []
    _check_papers(db, project_id, paper_ids)
    try:
        result = ragflow.sync_project(
            db, project_id, settings, client, paper_ids or None
        )
    except ragflow.RagflowError as error:
        db.rollback()
        raise _error(error) from error
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return SyncOut(
        dataset_id=result.dataset_id,
        total_blocks=result.total_blocks,
        uploaded=result.uploaded,
        skipped=result.skipped,
        failed=result.failed,
        truncated=result.truncated,
    )


@router.post("/query", response_model=QueryOut)
def query(
    project_id: uuid.UUID,
    payload: QueryInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> QueryOut:
    require_project(db, user, project_id)
    client = _require_client(settings)
    _check_papers(db, project_id, payload.paper_ids)
    limit = settings.ragflow_top_k
    if payload.limit is not None:
        limit = min(payload.limit, limit)
    try:
        result = ragflow.retrieve_project(
            db,
            project_id,
            settings,
            client,
            payload.question,
            limit,
            payload.paper_ids or None,
        )
    except ragflow.RagflowError as error:
        raise _error(error) from error
    response.headers["Cache-Control"] = PRIVATE
    return QueryOut(
        synced=result.synced,
        hits=[HitOut(**hit) for hit in result.hits],
        dropped=result.dropped,
    )
