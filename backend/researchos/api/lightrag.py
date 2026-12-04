"""Optional LightRAG retrieval endpoints (specs/lightrag-retrieval).

All endpoints reject outsiders with 404 through the project ACL. Query and status
are read-only; indexing needs the project ``run`` capability because it spends the
configured embedding/model allowance. A disabled backend answers 503 with a stable
code instead of falling back silently to a different retrieval engine.
"""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from researchos import lightrag_backend
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.models import User
from researchos.schemas import (
    LightRAGHitOut,
    LightRAGIndexOut,
    LightRAGQuery,
    LightRAGQueryOut,
    LightRAGStatusOut,
)
from researchos.security import current_user, require_capability_project, require_project

router = APIRouter(prefix="/projects/{project_id}/knowledge/lightrag", tags=["lightrag"])


@router.get("/status", response_model=LightRAGStatusOut)
def lightrag_status(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LightRAGStatusOut:
    require_project(db, user, project_id)
    return LightRAGStatusOut(**lightrag_backend.status(settings, project_id))


@router.post("/query", response_model=LightRAGQueryOut)
def lightrag_query(
    project_id: uuid.UUID,
    body: LightRAGQuery,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LightRAGQueryOut:
    require_project(db, user, project_id)
    hits = lightrag_backend.retrieve(
        db,
        project_id,
        settings,
        body.question,
        body.limit,
        mode=body.mode,
    )
    return LightRAGQueryOut(
        status="ok",
        mode=body.mode or settings.lightrag_mode,
        hits=[
            LightRAGHitOut(
                paper_id=hit.paper_id,
                version_id=hit.version_id,
                block_id=hit.block.id,
                page_no=hit.page_no,
                seq=hit.seq,
                text=hit.text,
                range=(hit.start, hit.end),
                rank=hit.rank,
                score=hit.score,
            )
            for hit in hits
        ],
    )


@router.post("/index", response_model=LightRAGIndexOut)
def lightrag_index(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> LightRAGIndexOut:
    require_capability_project(db, user, project_id, "run")
    result = lightrag_backend.index_project(db, project_id, settings)
    return LightRAGIndexOut(
        status="ok",
        total_blocks=result.total_blocks,
        inserted=result.inserted,
        skipped=result.skipped,
        working_dir=result.working_dir,
        mode=result.mode,
    )
