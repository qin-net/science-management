"""A project's fixed wording for terms, used when translating (specs/014)."""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import GlossaryTerm, Project, User, utcnow
from researchos.schemas import GlossaryPage, GlossaryTermCreate, GlossaryTermOut, GlossaryTermPatch
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}", tags=["glossary"])

MAX_TERMS = 500


def _writable_project(db: Session, user: User, project_id: uuid.UUID) -> Project:
    project, _ = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project


def _load(db: Session, project_id: uuid.UUID, term_id: uuid.UUID) -> GlossaryTerm:
    term = db.scalar(
        select(GlossaryTerm)
        .where(GlossaryTerm.id == term_id, GlossaryTerm.project_id == project_id)
        .with_for_update()
    )
    if term is None:
        raise not_found("term")
    return term


def _event(db: Session, kind: str, project: Project, term: GlossaryTerm, user: User) -> None:
    # No wording in the event, as with the other activity events.
    events.record(
        db,
        event_type=f"glossary.{kind}",
        object_type="glossary_term",
        object_id=term.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"language": term.language},
    )


@router.get("/glossary", response_model=GlossaryPage)
def list_terms(
    project_id: uuid.UUID,
    language: Literal["zh", "en"] = Query(default="zh"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GlossaryPage:
    project, _ = require_project(db, user, project_id)
    rows = list(
        db.scalars(
            select(GlossaryTerm)
            .where(GlossaryTerm.project_id == project.id, GlossaryTerm.language == language)
            .order_by(GlossaryTerm.source_key)
        )
    )
    return GlossaryPage(
        items=[GlossaryTermOut.model_validate(row, from_attributes=True) for row in rows],
        total=len(rows),
    )


@router.post("/glossary", response_model=GlossaryTermOut, status_code=201)
def create_term(
    project_id: uuid.UUID,
    payload: GlossaryTermCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GlossaryTerm:
    # The row lock makes the count below safe against concurrent additions.
    project = _writable_project(db, user, project_id)
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    count = db.scalar(
        select(func.count())
        .select_from(GlossaryTerm)
        .where(GlossaryTerm.project_id == project.id, GlossaryTerm.language == payload.language)
    )
    if (count or 0) >= MAX_TERMS:
        raise ApiError(422, "glossary_full", "this glossary is full", {"limit": MAX_TERMS})
    term_id = db.scalar(
        insert(GlossaryTerm)
        .values(
            workspace_id=project.workspace_id,
            project_id=project.id,
            language=payload.language,
            source=payload.source,
            source_key=payload.source.casefold(),
            target=payload.target,
            created_by=user.id,
        )
        .on_conflict_do_nothing(constraint="uq_glossary_project_language_source")
        .returning(GlossaryTerm.id)
    )
    if term_id is None:
        raise ApiError(409, "term_exists", "this term is already in the glossary")
    term = db.get_one(GlossaryTerm, term_id)
    _event(db, "created", project, term, user)
    db.commit()
    return term


@router.patch("/glossary/{term_id}", response_model=GlossaryTermOut)
def update_term(
    project_id: uuid.UUID,
    term_id: uuid.UUID,
    payload: GlossaryTermPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GlossaryTerm:
    project = _writable_project(db, user, project_id)
    term = _load(db, project.id, term_id)
    term.target = payload.target
    term.updated_at = utcnow()
    _event(db, "updated", project, term, user)
    db.commit()
    db.refresh(term)
    return term


@router.delete("/glossary/{term_id}", status_code=204)
def delete_term(
    project_id: uuid.UUID,
    term_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    project = _writable_project(db, user, project_id)
    term = _load(db, project.id, term_id)
    _event(db, "deleted", project, term, user)
    db.delete(term)
    db.commit()
    return Response(status_code=204)
