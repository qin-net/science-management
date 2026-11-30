"""Versioned, manually authored plans with source snapshots."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    Paper,
    ResearchHypothesis,
    ResearchPlan,
    ResearchPlanVersion,
    ResearchQuestion,
    User,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(
    prefix="/projects/{project_id}/research-questions/{question_id}/plan", tags=["research plans"]
)


class PlanFields(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    method: str = Field(min_length=1, max_length=4000)
    validation: str = Field(min_length=1, max_length=4000)
    search_scope: str = Field(default="", max_length=2000)
    unknowns: str = Field(default="", max_length=2000)


class PlanInput(PlanFields):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_version: int = Field(ge=0, strict=True)
    paper_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    hypothesis_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)

    @field_validator("title", "method", "validation", "search_scope", "unknowns")
    @classmethod
    def safe_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class HypothesisSnapshot(BaseModel):
    id: uuid.UUID
    version: int
    statement: str
    falsification: str


class PaperSnapshot(BaseModel):
    id: uuid.UUID
    title: str | None
    version_id: uuid.UUID | None
    status: Literal["current", "superseded", "missing", "metadata_only"]


class VersionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    version_no: int
    created_at: datetime


class PlanVersionOut(PlanFields, VersionSummary):
    plan_id: uuid.UUID
    question: str
    question_version: int
    hypotheses: list[HypothesisSnapshot]
    papers: list[PaperSnapshot]


class PlanPage(BaseModel):
    plan_id: uuid.UUID | None
    latest: PlanVersionOut | None
    versions: list[VersionSummary]
    has_more: bool


def _question(db: Session, project: uuid.UUID, question: uuid.UUID, *, lock: bool = False):
    query = select(ResearchQuestion).where(
        ResearchQuestion.id == question, ResearchQuestion.project_id == project
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise not_found("research question")
    return row


def _sources(db: Session, project_id: uuid.UUID, ids: list[uuid.UUID]) -> dict[uuid.UUID, Paper]:
    return {
        paper.id: paper
        for paper in db.scalars(
            select(Paper).where(Paper.project_id == project_id, Paper.id.in_(ids))
        )
    }


def _version(db: Session, plan_id: uuid.UUID, number: int) -> ResearchPlanVersion:
    row = db.scalar(
        select(ResearchPlanVersion)
        .options(undefer(ResearchPlanVersion.content))
        .where(
            ResearchPlanVersion.plan_id == plan_id,
            ResearchPlanVersion.version_no == number,
        )
    )
    if row is None:
        raise not_found("plan version")
    return row


def _show(db: Session, project: uuid.UUID, row: ResearchPlanVersion) -> PlanVersionOut:
    inputs = row.content
    current = _sources(db, project, [uuid.UUID(p["id"]) for p in inputs["papers"]])
    papers = []
    for item in inputs["papers"]:
        live = current.get(uuid.UUID(item["id"]))
        snapshot = uuid.UUID(item["version_id"]) if item["version_id"] else None
        status: Literal["current", "superseded", "missing", "metadata_only"]
        if live is None:
            status = "missing"
        elif snapshot != live.current_version_id:
            status = "superseded"
        elif snapshot is None:
            status = "metadata_only"
        else:
            status = "current"
        papers.append({**item, "status": status})
    return PlanVersionOut.model_validate(
        {
            **inputs,
            "papers": papers,
            "id": row.id,
            "version_no": row.version_no,
            "plan_id": row.plan_id,
            "created_at": row.created_at,
        }
    )


@router.get("", response_model=PlanPage)
def read_plan(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=30),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PlanPage:
    require_project(db, user, project_id)
    _question(db, project_id, question_id)
    response.headers["Cache-Control"] = "private, no-store"
    plan = db.scalar(select(ResearchPlan).where(ResearchPlan.question_id == question_id))
    if plan is None:
        return PlanPage(plan_id=None, latest=None, versions=[], has_more=False)
    rows = list(
        db.scalars(
            select(ResearchPlanVersion)
            .where(
                ResearchPlanVersion.plan_id == plan.id,
                ResearchPlanVersion.version_no <= plan.latest_version,
            )
            .order_by(ResearchPlanVersion.version_no.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    )
    return PlanPage(
        plan_id=plan.id,
        latest=_show(db, project_id, _version(db, plan.id, plan.latest_version)),
        versions=[VersionSummary.model_validate(row) for row in rows[:limit]],
        has_more=len(rows) > limit,
    )


@router.get("/versions/{version_no}", response_model=PlanVersionOut)
def read_version(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    response: Response,
    version_no: int = Path(ge=1, le=2147483647),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PlanVersionOut:
    require_project(db, user, project_id)
    _question(db, project_id, question_id)
    plan = db.scalar(select(ResearchPlan).where(ResearchPlan.question_id == question_id))
    if plan is None:
        raise not_found("research plan")
    response.headers["Cache-Control"] = "private, no-store"
    return _show(db, project_id, _version(db, plan.id, version_no))


@router.put("", response_model=PlanVersionOut)
def save_version(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: PlanInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PlanVersionOut:
    require_writable_project(db, user, project_id)
    question = _question(db, project_id, question_id, lock=True)
    plan = db.scalar(select(ResearchPlan).where(ResearchPlan.question_id == question_id))
    latest = plan.latest_version if plan else 0
    if latest != payload.expected_version:
        raise ApiError(409, "version_conflict", "research plan changed; refresh before saving")
    hypothesis_ids = list(dict.fromkeys(payload.hypothesis_ids))
    hypotheses = {
        row.id: row
        for row in db.scalars(
            select(ResearchHypothesis).where(
                ResearchHypothesis.question_id == question.id,
                ResearchHypothesis.id.in_(hypothesis_ids),
            )
        )
    }
    paper_ids = list(dict.fromkeys(payload.paper_ids))
    papers = _sources(db, project_id, paper_ids)
    if set(hypotheses) != set(hypothesis_ids) or set(papers) != set(paper_ids):
        raise not_found("plan input")
    if plan is None:
        plan = ResearchPlan(question_id=question.id, latest_version=1)
        db.add(plan)
        db.flush()
    else:
        plan.latest_version = latest + 1
    item = ResearchPlanVersion(
        plan_id=plan.id,
        version_no=latest + 1,
        created_by=user.id,
        content={
            **payload.model_dump(exclude={"expected_version", "hypothesis_ids", "paper_ids"}),
            "question": question.question,
            "question_version": question.version,
            "hypotheses": [
                {
                    "id": str(h.id),
                    "statement": h.statement,
                    "falsification": h.falsification,
                    "version": h.version,
                }
                for h in (hypotheses[ident] for ident in hypothesis_ids)
            ],
            "papers": [
                {
                    "id": str(p.id),
                    "title": p.title,
                    "version_id": str(p.current_version_id) if p.current_version_id else None,
                }
                for p in (papers[ident] for ident in paper_ids)
            ],
        },
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return _show(db, project_id, item)
