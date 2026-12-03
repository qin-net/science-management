"""Read-only academic digital twin routes (EXTRA-09, specs/extra-twin.md).

Both routes are viewer-readable, compute on demand from stored rows, and never call a model.
"""

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from researchos import digital_twin
from researchos.db import get_db
from researchos.models import User
from researchos.schemas import DigitalTwin
from researchos.security import current_user, require_project, require_workspace

router = APIRouter(tags=["digital twin"])
PRIVATE = "private, no-store"


@router.get("/workspaces/{workspace_id}/digital-twin", response_model=DigitalTwin)
def workspace_twin(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DigitalTwin:
    """The caller's twin across every project in the workspace, archived projects included."""
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    return digital_twin.compute(
        db,
        scope="workspace",
        scope_id=workspace_id,
        workspace_id=workspace_id,
        user=user,
    )


@router.get("/projects/{project_id}/digital-twin", response_model=DigitalTwin)
def project_twin(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DigitalTwin:
    """The caller's twin inside one project; an archived project stays readable."""
    project, _role = require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return digital_twin.compute(
        db,
        scope="project",
        scope_id=project_id,
        workspace_id=project.workspace_id,
        user=user,
    )
