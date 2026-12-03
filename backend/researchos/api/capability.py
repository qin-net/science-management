"""Read-only research capability profile for the home page (HOME-12)."""

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from researchos import capability_profile
from researchos.db import get_db
from researchos.models import User
from researchos.schemas import CapabilityProfile
from researchos.security import current_user, require_workspace

router = APIRouter(prefix="/workspaces", tags=["capability profile"])
PRIVATE = "private, no-store"


@router.get("/{workspace_id}/capability-profile", response_model=CapabilityProfile)
def capability(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CapabilityProfile:
    """Viewer-readable and personal: only the caller's own marks and activity are counted."""
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    return capability_profile.compute(db, workspace_id, user.id)
