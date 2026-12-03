"""Meeting transcript proposals and answer diagnosis (MEET-10, MEET-13).

Read-style analyses: they cost one model call but write nothing except the model-call ledger.
Meeting writes and applying a proposal go through the existing endpoints, which keep their own
permission and archived-project rules.
"""

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from researchos import meeting_intelligence
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.meeting_intelligence import (
    DiagnosisRequest,
    ExtractionRequest,
    MeetingDiagnosisOut,
    MeetingExtractionOut,
)
from researchos.models import User
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}", tags=["meeting-intelligence"])

PRIVATE = "private, no-store"


@router.post("/meetings/{meeting_id}/extract", response_model=MeetingExtractionOut)
def extract(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    body: ExtractionRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MeetingExtractionOut:
    # A member may run the analysis; viewers cannot spend the project's model allowance.
    project, _ = require_project(db, user, project_id, "member")
    response.headers["Cache-Control"] = PRIVATE
    return meeting_intelligence.extract(db, project, user, meeting_id, body, settings)


@router.post("/meetings/{meeting_id}/diagnose", response_model=MeetingDiagnosisOut)
def diagnose(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    body: DiagnosisRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MeetingDiagnosisOut:
    project, _ = require_project(db, user, project_id, "member")
    response.headers["Cache-Control"] = PRIVATE
    return meeting_intelligence.diagnose(db, project, user, meeting_id, body, settings)
