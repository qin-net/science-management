"""Execution provenance, and controls for the local literature analysis workflow."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from researchos import literature_analysis
from researchos.agent_records import EvidenceStatus, get_execution, list_evidence
from researchos.db import get_db
from researchos.errors import not_found
from researchos.models import AgentExecution, AnalysisCheckpoint, ArtifactVersion, User
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}/agent-executions", tags=["agent executions"])
PRIVATE = "private, no-store"


class ExecutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    task_id: uuid.UUID | None
    created_by: uuid.UUID
    workflow: str
    workflow_version: str
    agent_role: str
    input_sha256: str
    step_budget: int
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class EvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    paper_id: uuid.UUID
    paper_version_id: uuid.UUID
    parse_job_id: uuid.UUID
    block_id: uuid.UUID
    page_no: int
    bbox: list[float] | None
    content_hash: str
    status: EvidenceStatus


class ArtifactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    artifact_id: uuid.UUID
    version_no: int
    media_type: str
    sha256: str
    created_at: datetime


class AnalysisStart(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=1, max_length=1000)
    step_budget: int = Field(default=2, ge=1, le=3, strict=True)
    automatic: bool = Field(default=False, strict=True)
    public_keywords: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("public_keywords")
    @classmethod
    def valid_public_keywords(cls, value: str | None) -> str | None:
        if value is not None and not value.isprintable():
            raise ValueError("public keywords must be printable text")
        return value

    @field_validator("question")
    @classmethod
    def valid_question(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("question cannot contain NUL")
        return value


class AnalysisAdvance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_step: int = Field(ge=0, le=3, strict=True)


class ExternalLead(BaseModel):
    source: Literal["crossref"]
    title: str
    doi: str | None
    year: int | None


class AnalysisProgress(BaseModel):
    automatic: bool
    step: int
    phase: Literal["ready", "in_flight", "terminal"]
    reason: str | None
    deadline: datetime | None
    events: list[dict]
    external_in_flight: bool
    external_status: str | None
    external_leads: list[ExternalLead]


class AnalysisRun(BaseModel):
    execution: ExecutionOut
    analysis: AnalysisProgress


def _progress(run: AgentExecution, point: AnalysisCheckpoint) -> AnalysisProgress:
    phase: Literal["ready", "in_flight", "terminal"] = "ready"
    if run.status not in ("queued", "running"):
        phase = "terminal"
    elif point.call_id is not None or point.external_deadline is not None:
        phase = "in_flight"
    return AnalysisProgress(
        automatic=point.automatic,
        step=point.step,
        phase=phase,
        reason=point.reason,
        deadline=point.deadline or point.external_deadline,
        events=point.events,
        external_in_flight=point.external_deadline is not None,
        external_status=point.external_status,
        external_leads=[ExternalLead.model_validate(lead) for lead in point.external_leads],
    )


def _analysis_response(response: Response, run: AgentExecution, point: AnalysisCheckpoint):
    response.headers["Cache-Control"] = PRIVATE
    return AnalysisRun(execution=ExecutionOut.model_validate(run), analysis=_progress(run, point))


@router.post("/analysis", response_model=AnalysisRun, status_code=201)
def start_analysis(
    project_id: uuid.UUID,
    payload: AnalysisStart,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AnalysisRun:
    return _analysis_response(
        response,
        *literature_analysis.start(
            db,
            user,
            project_id,
            payload.question,
            payload.step_budget,
            automatic=payload.automatic,
            public_keywords=payload.public_keywords,
        ),
    )


@router.post("/{execution_id}/advance", response_model=AnalysisRun)
def advance_analysis(
    project_id: uuid.UUID,
    execution_id: uuid.UUID,
    payload: AnalysisAdvance,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AnalysisRun:
    return _analysis_response(
        response,
        *literature_analysis.advance(
            db,
            user,
            project_id,
            execution_id,
            payload.expected_step,
        ),
    )


@router.post("/{execution_id}/cancel", response_model=AnalysisRun)
def cancel_analysis(
    project_id: uuid.UUID,
    execution_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AnalysisRun:
    return _analysis_response(
        response, *literature_analysis.cancel(db, user, project_id, execution_id)
    )


class ExecutionDetail(BaseModel):
    execution: ExecutionOut
    analysis: AnalysisProgress | None
    evidence: list[EvidenceOut]
    artifacts: list[ArtifactOut]


@router.get("", response_model=list[ExecutionOut])
def read_executions(
    project_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=50),
    automatic: bool | None = Query(None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[AgentExecution]:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    query = select(AgentExecution).where(AgentExecution.project_id == project_id)
    if automatic is not None:
        query = query.join(AnalysisCheckpoint).where(AnalysisCheckpoint.automatic.is_(automatic))
    return list(
        db.scalars(
            query.order_by(AgentExecution.created_at.desc(), AgentExecution.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )


@router.get("/{execution_id}", response_model=ExecutionDetail)
def read_execution(
    project_id: uuid.UUID,
    execution_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExecutionDetail:
    require_project(db, user, project_id)
    run = get_execution(db, project_id, execution_id)
    evidence = [
        EvidenceOut(
            id=row.id,
            paper_id=row.paper_id,
            paper_version_id=row.paper_version_id,
            parse_job_id=row.parse_job_id,
            block_id=row.block_id,
            page_no=row.page_no,
            bbox=row.bbox,
            content_hash=row.content_hash,
            status=status,
        )
        for row, status in list_evidence(db, run)
    ]
    artifacts = db.scalars(
        select(ArtifactVersion)
        .where(ArtifactVersion.execution_id == run.id)
        .order_by(ArtifactVersion.created_at, ArtifactVersion.id)
    )
    point = db.get(AnalysisCheckpoint, run.id)
    response.headers["Cache-Control"] = PRIVATE
    return ExecutionDetail(
        analysis=_progress(run, point) if point else None,
        execution=ExecutionOut.model_validate(run),
        evidence=evidence,
        artifacts=[ArtifactOut.model_validate(item) for item in artifacts],
    )


@router.get("/{execution_id}/artifacts/{version_id}/file")
def download_artifact(
    project_id: uuid.UUID,
    execution_id: uuid.UUID,
    version_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    artifact = db.scalar(
        select(ArtifactVersion)
        .options(undefer(ArtifactVersion.content))
        .join(AgentExecution, AgentExecution.id == ArtifactVersion.execution_id)
        .where(
            AgentExecution.project_id == project_id,
            AgentExecution.id == execution_id,
            ArtifactVersion.id == version_id,
        )
    )
    if artifact is None:
        raise not_found("artifact version")
    suffix = "md" if artifact.media_type == "text/markdown" else "txt"
    return Response(
        content=artifact.content,
        media_type=artifact.media_type,
        headers={
            "Cache-Control": PRIVATE,
            "Content-Disposition": f'attachment; filename="{artifact.id}.{suffix}"',
            "Content-Security-Policy": "sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )
