"""Read-only project Idea Galaxy graph (specs/idea-galaxy.md, EXTRA-05)."""

import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from researchos.db import get_db
from researchos.idea_galaxy import (
    MAX_EXPAND_DEPTH,
    IdeaGraph,
    build_graph,
    expand_graph,
)
from researchos.models import User
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}/idea-galaxy", tags=["idea galaxy"])
PRIVATE = "private, no-store"


@router.get("", response_model=IdeaGraph)
def read_graph(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> IdeaGraph:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return build_graph(db, project_id)


@router.get("/expand", response_model=IdeaGraph)
def expand(
    project_id: uuid.UUID,
    response: Response,
    node_id: str = Query(min_length=1, max_length=200),
    depth: int = Query(1, ge=1, le=MAX_EXPAND_DEPTH),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> IdeaGraph:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return expand_graph(build_graph(db, project_id), node_id, depth)
