"""Optional Graphiti temporal knowledge graph endpoints (specs/graphiti-temporal-graph).

Episodes are derived from real project objects and handed to Graphiti; results come
from Graphiti's own Neo4j/FalkorDB queries. When the adapter is disabled or the
database is not configured, the status endpoint says so and the other endpoints
answer 503 with a stable code. No result is synthesized.
"""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from researchos import graphiti_backend
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.models import User
from researchos.schemas import (
    GraphitiEpisodeIn,
    GraphitiEpisodeListOut,
    GraphitiEpisodeOut,
    GraphitiFactOut,
    GraphitiQueryIn,
    GraphitiQueryOut,
    GraphitiStatusOut,
)
from researchos.security import current_user, require_capability_project, require_project

router = APIRouter(prefix="/projects/{project_id}/graphiti", tags=["graphiti"])


@router.get("/status", response_model=GraphitiStatusOut)
def graphiti_status(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> GraphitiStatusOut:
    require_project(db, user, project_id)
    return GraphitiStatusOut(**graphiti_backend.availability(settings, project_id))


@router.post("/episodes", response_model=GraphitiEpisodeOut)
def graphiti_add_episode(
    project_id: uuid.UUID,
    body: GraphitiEpisodeIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> GraphitiEpisodeOut:
    require_capability_project(db, user, project_id, "run")
    result = graphiti_backend.add_episode(
        db, project_id, settings, body.object_type, body.object_id
    )
    return GraphitiEpisodeOut(**result)


@router.post("/query", response_model=GraphitiQueryOut)
def graphiti_query(
    project_id: uuid.UUID,
    body: GraphitiQueryIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> GraphitiQueryOut:
    require_project(db, user, project_id)
    facts = graphiti_backend.search(settings, project_id, body.query, body.limit)
    return GraphitiQueryOut(
        status="ok",
        group_id=graphiti_backend.group_id(project_id),
        facts=[GraphitiFactOut(**fact) for fact in facts],
    )


@router.get("/episodes", response_model=GraphitiEpisodeListOut)
def graphiti_episodes(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> GraphitiEpisodeListOut:
    require_project(db, user, project_id)
    return GraphitiEpisodeListOut(
        status="ok",
        group_id=graphiti_backend.group_id(project_id),
        episodes=graphiti_backend.episodes(settings, project_id),
    )
