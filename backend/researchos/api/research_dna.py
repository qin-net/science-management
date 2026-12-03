"""Read-only Research DNA and response-only self-assessment (EXTRA-04)."""

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from researchos import research_dna
from researchos.db import get_db
from researchos.models import User
from researchos.schemas import (
    DnaSelfAssessmentInput,
    DnaSelfAssessmentResult,
    ResearchDna,
)
from researchos.security import current_user, require_project, require_workspace

router = APIRouter(tags=["research dna"])
PRIVATE = "private, no-store"


@router.get("/workspaces/{workspace_id}/research-dna", response_model=ResearchDna)
def workspace_dna(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ResearchDna:
    """Viewer-readable. Personal dimensions count only the caller's own records."""
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    return research_dna.compute(db, workspace_id, user.id)


@router.get("/projects/{project_id}/research-dna", response_model=ResearchDna)
def project_dna(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ResearchDna:
    """Project-scoped DNA; archived projects remain readable, but workspace DNA omits them."""
    project, _ = require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return research_dna.compute(db, project.workspace_id, user.id, project_id=project.id)


def _echo(payload: DnaSelfAssessmentInput) -> DnaSelfAssessmentResult:
    # No existing table has a constrained "self-assessment" kind. Echoing the validated values
    # makes the response-only contract explicit; nothing is written and nothing enters metrics.
    return DnaSelfAssessmentResult(
        persisted=False,
        range_min=0,
        range_max=5,
        note=research_dna.SELF_ASSESSMENT_NOTE,
        assessments=payload.assessments,
    )


@router.post(
    "/workspaces/{workspace_id}/research-dna/self-assessment",
    response_model=DnaSelfAssessmentResult,
)
def workspace_self_assessment(
    workspace_id: uuid.UUID,
    payload: DnaSelfAssessmentInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DnaSelfAssessmentResult:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    return _echo(payload)


@router.post(
    "/projects/{project_id}/research-dna/self-assessment",
    response_model=DnaSelfAssessmentResult,
)
def project_self_assessment(
    project_id: uuid.UUID,
    payload: DnaSelfAssessmentInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DnaSelfAssessmentResult:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return _echo(payload)
