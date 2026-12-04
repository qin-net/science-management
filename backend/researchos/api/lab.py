"""Read-only corpus readiness and on-demand opportunity reports (specs/047)."""

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from researchos import lab_direction
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.lab_direction import CorpusOut, ReportOut
from researchos.models import User
from researchos.security import current_user

router = APIRouter(prefix="/projects/{project_id}/lab", tags=["lab"])


@router.get("/corpus", response_model=CorpusOut)
def get_corpus(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CorpusOut:
    response.headers["Cache-Control"] = "private, no-store"
    return lab_direction.readiness(db, user, project_id)


@router.post("/opportunity-report", response_model=ReportOut)
def create_report(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ReportOut:
    response.headers["Cache-Control"] = "private, no-store"
    return lab_direction.generate(db, user, project_id, settings)
