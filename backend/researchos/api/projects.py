"""Research projects and their activity log."""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import (
    DeliveryArchive,
    ExperimentRun,
    Manuscript,
    ManuscriptVersion,
    Meeting,
    Paper,
    Project,
    ResearchEvent,
    ResearchHypothesis,
    ResearchQuestion,
    User,
    WeeklyReportVersion,
)
from researchos.schemas import EventOut, ProjectIn, ProjectOut, ProjectPatch
from researchos.security import current_user, require_project, require_workspace

router = APIRouter(tags=["projects"])


@router.get("/workspaces/{workspace_id}/projects", response_model=list[ProjectOut])
def list_projects(
    workspace_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[Project]:
    require_workspace(db, user, workspace_id)
    return list(
        db.scalars(
            select(Project)
            .where(Project.workspace_id == workspace_id)
            .order_by(Project.created_at.desc())
        )
    )


@router.post("/workspaces/{workspace_id}/projects", status_code=201, response_model=ProjectOut)
def create_project(
    workspace_id: uuid.UUID,
    payload: ProjectIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Project:
    require_workspace(db, user, workspace_id, "member")
    project = Project(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        goal=payload.goal,
        background=payload.background,
        created_by=user.id,
    )
    db.add(project)
    db.flush()
    events.record(
        db,
        event_type="project.created",
        object_type="project",
        object_id=project.id,
        workspace_id=workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"name": project.name},
    )
    db.commit()
    return project


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Project:
    project, _ = require_project(db, user, project_id)
    return project


class ManuscriptReference(BaseModel):
    question_id: uuid.UUID
    question: str
    title: str
    version: int


class DeliveryReference(BaseModel):
    report_id: uuid.UUID
    start_date: date
    end_date: date
    timezone: str
    version: int


class ProjectMaterials(BaseModel):
    papers: int
    hypotheses: int
    experiments: int
    meetings: int
    manuscript_count: int
    delivery_count: int
    manuscripts: list[ManuscriptReference]
    deliveries: list[DeliveryReference]


MATERIALS_PAGE_SIZE = 10


@router.get("/projects/{project_id}/materials", response_model=ProjectMaterials)
def project_materials(
    project_id: uuid.UUID,
    response: Response,
    manuscript_offset: int = Query(default=0, ge=0, le=2147483647),
    delivery_offset: int = Query(default=0, ge=0, le=2147483647),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectMaterials:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    project_questions = ResearchQuestion.project_id == project_id
    project_reports = WeeklyReportVersion.project_id == project_id
    totals = db.execute(
        select(
            select(func.count()).where(Paper.project_id == project_id).scalar_subquery(),
            select(func.count())
            .select_from(ResearchHypothesis)
            .join(ResearchQuestion)
            .where(project_questions)
            .scalar_subquery(),
            select(func.count()).where(ExperimentRun.project_id == project_id).scalar_subquery(),
            select(func.count()).where(Meeting.project_id == project_id).scalar_subquery(),
            select(func.count())
            .select_from(Manuscript)
            .join(ResearchQuestion)
            .where(project_questions)
            .scalar_subquery(),
            select(func.count())
            .select_from(DeliveryArchive)
            .join(WeeklyReportVersion)
            .where(project_reports)
            .scalar_subquery(),
        )
    ).one()
    manuscripts = db.execute(
        select(
            ResearchQuestion.id.label("question_id"),
            ResearchQuestion.question,
            ManuscriptVersion.content["title"].as_string().label("title"),
            ManuscriptVersion.version_no.label("version"),
        )
        .select_from(ResearchQuestion)
        .join(Manuscript)
        .join(
            ManuscriptVersion,
            (ManuscriptVersion.manuscript_id == Manuscript.id)
            & (ManuscriptVersion.version_no == Manuscript.latest_version),
        )
        .where(project_questions)
        .order_by(ManuscriptVersion.created_at.desc(), ManuscriptVersion.id.desc())
        .limit(MATERIALS_PAGE_SIZE)
        .offset(manuscript_offset)
    ).mappings()
    deliveries = db.execute(
        select(
            DeliveryArchive.report_id,
            WeeklyReportVersion.start_date,
            WeeklyReportVersion.end_date,
            WeeklyReportVersion.timezone,
            WeeklyReportVersion.version,
        )
        .select_from(DeliveryArchive)
        .join(WeeklyReportVersion)
        .where(project_reports)
        .order_by(DeliveryArchive.created_at.desc(), DeliveryArchive.report_id.desc())
        .limit(MATERIALS_PAGE_SIZE)
        .offset(delivery_offset)
    ).mappings()
    papers, hypotheses, experiments, meetings, manuscript_count, delivery_count = totals
    return ProjectMaterials(
        papers=papers,
        hypotheses=hypotheses,
        experiments=experiments,
        meetings=meetings,
        manuscript_count=manuscript_count,
        delivery_count=delivery_count,
        manuscripts=[ManuscriptReference.model_validate(row) for row in manuscripts],
        deliveries=[DeliveryReference.model_validate(row) for row in deliveries],
    )


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def patch_project(
    project_id: uuid.UUID,
    payload: ProjectPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Project:
    require_project(db, user, project_id, "member")
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the project changed since it was loaded",
            {"current_version": project.version},
        )
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    if project.status == "archived" and set(changes) - {"status"}:
        raise ApiError(409, "project_archived", "archived projects are read-only")
    for field, value in changes.items():
        if value is not None:
            setattr(project, field, value)
    project.version += 1
    events.record(
        db,
        event_type="project.updated",
        object_type="project",
        object_id=project.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"fields": sorted(changes)},
    )
    db.commit()
    return project


@router.get("/projects/{project_id}/events", response_model=list[EventOut])
def list_events(
    project_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[ResearchEvent]:
    require_project(db, user, project_id)
    return list(
        db.scalars(
            select(ResearchEvent)
            .where(ResearchEvent.project_id == project_id)
            .order_by(ResearchEvent.created_at.desc())
            .limit(limit)
        )
    )
