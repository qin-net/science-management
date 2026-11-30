"""Human-authored project questions and hypotheses; not research conclusions."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import Paper, ResearchHypothesis, ResearchQuestion, User
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/research-questions", tags=["research questions"])
MAX_HYPOTHESES = 20


class TextInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("question", "scope", "statement", "falsification", check_fields=False)
    @classmethod
    def sanitize(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class QuestionInput(TextInput):
    question: str = Field(min_length=1, max_length=500)
    scope: str = Field(max_length=2000, default="")
    status: Literal["open", "closed"] = "open"
    paper_ids: list[uuid.UUID] = Field(max_length=10, default_factory=list)


class QuestionUpdate(QuestionInput):
    expected_version: int = Field(ge=1, strict=True)


class HypothesisInput(TextInput):
    statement: str = Field(min_length=1, max_length=1000)
    falsification: str = Field(min_length=1, max_length=2000)
    status: Literal["draft", "pending", "dropped"] = "draft"


class HypothesisUpdate(HypothesisInput):
    expected_version: int = Field(ge=1, strict=True)


class HypothesisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    question_id: uuid.UUID
    statement: str
    falsification: str
    status: str
    version: int


class QuestionOut(BaseModel):
    id: uuid.UUID
    question: str
    scope: str
    status: str
    version: int
    created_at: datetime
    paper_ids: list[uuid.UUID]
    hypotheses: list[HypothesisOut]


class QuestionPage(BaseModel):
    items: list[QuestionOut]
    has_more: bool


def _question(db: Session, project_id: uuid.UUID, ident: uuid.UUID) -> ResearchQuestion:
    row = db.scalar(
        select(ResearchQuestion)
        .where(
            ResearchQuestion.project_id == project_id,
            ResearchQuestion.id == ident,
        )
        .with_for_update()
    )
    if row is None:
        raise not_found("research question")
    return row


def _papers(db: Session, project_id: uuid.UUID, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    return set(
        db.scalars(select(Paper.id).where(Paper.project_id == project_id, Paper.id.in_(ids)))
    )


def _change_question(db: Session, row: ResearchQuestion, payload: QuestionInput) -> None:
    ids = list(dict.fromkeys(payload.paper_ids))
    if _papers(db, row.project_id, ids) != set(ids):
        raise not_found("paper")
    row.question, row.scope, row.status = payload.question, payload.scope, payload.status
    row.paper_ids = [str(ident) for ident in ids]


def _output(
    row: ResearchQuestion, papers: list[uuid.UUID], hypotheses: list[ResearchHypothesis]
) -> QuestionOut:
    return QuestionOut(
        id=row.id,
        question=row.question,
        scope=row.scope,
        status=row.status,
        version=row.version,
        created_at=row.created_at,
        paper_ids=papers,
        hypotheses=[HypothesisOut.model_validate(h) for h in hypotheses],
    )


def _hypotheses(db: Session, ids: list[uuid.UUID]):
    return db.scalars(
        select(ResearchHypothesis)
        .where(ResearchHypothesis.question_id.in_(ids))
        .order_by(ResearchHypothesis.created_at, ResearchHypothesis.id)
    )


def _check_version(actual: int, expected: int) -> None:
    if actual != expected:
        raise ApiError(409, "version_conflict", "research record changed; refresh before saving")


@router.get("", response_model=QuestionPage)
def list_questions(
    project_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=20),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> QuestionPage:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    found = list(
        db.scalars(
            select(ResearchQuestion)
            .where(ResearchQuestion.project_id == project_id)
            .order_by(ResearchQuestion.created_at.desc(), ResearchQuestion.id.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    )
    rows = found[:limit]
    by_question: dict[uuid.UUID, list[ResearchHypothesis]] = {}
    for hyp in _hypotheses(db, [row.id for row in rows]):
        by_question.setdefault(hyp.question_id, []).append(hyp)
    ids = {row.id: [uuid.UUID(ident) for ident in row.paper_ids] for row in rows}
    existing = _papers(db, project_id, list({ident for group in ids.values() for ident in group}))
    return QuestionPage(
        items=[
            _output(
                row,
                [ident for ident in ids[row.id] if ident in existing],
                by_question.get(row.id, []),
            )
            for row in rows
        ],
        has_more=len(found) > limit,
    )


@router.post("", response_model=QuestionOut, status_code=201)
def create_question(
    project_id: uuid.UUID,
    payload: QuestionInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> QuestionOut:
    require_writable_project(db, user, project_id)
    row = ResearchQuestion(project_id=project_id, created_by=user.id)
    _change_question(db, row, payload)
    db.add(row)
    db.commit()
    return _output(row, [uuid.UUID(ident) for ident in row.paper_ids], [])


@router.put("/{question_id}", response_model=QuestionOut)
def update_question(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: QuestionUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> QuestionOut:
    require_writable_project(db, user, project_id)
    row = _question(db, project_id, question_id)
    _check_version(row.version, payload.expected_version)
    _change_question(db, row, payload)
    row.version += 1
    children = list(_hypotheses(db, [row.id]))
    db.commit()
    return _output(row, [uuid.UUID(ident) for ident in row.paper_ids], children)


@router.post("/{question_id}/hypotheses", response_model=HypothesisOut, status_code=201)
def create_hypothesis(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: HypothesisInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> HypothesisOut:
    require_writable_project(db, user, project_id)
    _question(db, project_id, question_id)
    count = (
        db.scalar(
            select(func.count())
            .select_from(ResearchHypothesis)
            .where(ResearchHypothesis.question_id == question_id)
        )
        or 0
    )
    if count >= MAX_HYPOTHESES:
        raise ApiError(409, "hypothesis_limit", "this question has reached its hypothesis limit")
    row = ResearchHypothesis(question_id=question_id, created_by=user.id, **payload.model_dump())
    db.add(row)
    db.commit()
    return HypothesisOut.model_validate(row)


@router.put("/{question_id}/hypotheses/{hypothesis_id}", response_model=HypothesisOut)
def update_hypothesis(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    payload: HypothesisUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> HypothesisOut:
    require_writable_project(db, user, project_id)
    _question(db, project_id, question_id)
    row = db.scalar(
        select(ResearchHypothesis).where(
            ResearchHypothesis.question_id == question_id, ResearchHypothesis.id == hypothesis_id
        )
    )
    if row is None:
        raise not_found("hypothesis")
    _check_version(row.version, payload.expected_version)
    row.statement, row.falsification, row.status = (
        payload.statement,
        payload.falsification,
        payload.status,
    )
    row.version += 1
    db.commit()
    return HypothesisOut.model_validate(row)
