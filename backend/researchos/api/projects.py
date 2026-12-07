"""Research projects and their activity log."""

import uuid
from datetime import date
from typing import cast

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from researchos import events, project_update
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
    ProjectUpdateProposal,
    ResearchEvent,
    ResearchHypothesis,
    ResearchQuestion,
    User,
    WeeklyReportVersion,
)
from researchos.schemas import (
    EventOut,
    ProjectIn,
    ProjectOut,
    ProjectPatch,
    ProjectUpdateConfirm,
    ProjectUpdateIn,
    ProjectUpdateOut,
    ProjectUpdatePolicyIn,
    ProjectUpdateProposalOut,
    ProjectUpdateProposalsOut,
    ProjectUpdateReject,
    ProjectUpdateSettingsOut,
)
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


# --- project.update (AUDIT-07) -------------------------------------------------------------


def _locked_update_project(
    db: Session, user: User, project_id: uuid.UUID, minimum: str = "member"
) -> tuple[Project, str]:
    project, role = require_project(db, user, project_id, minimum)
    locked = db.get_one(
        Project, project.id, with_for_update=True, populate_existing=True
    )
    return locked, role


def _update_names(db: Session, proposals: list[ProjectUpdateProposal]) -> dict[uuid.UUID, str]:
    ids = {p.requested_by for p in proposals}
    ids |= {p.decided_by for p in proposals if p.decided_by}
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.display_name).where(User.id.in_(ids))).all())


def _update_response(
    project: Project,
    action: str,
    result: dict,
    message_zh: str,
    proposal: ProjectUpdateProposal | None = None,
    names: dict[uuid.UUID, str] | None = None,
) -> ProjectUpdateOut:
    return ProjectUpdateOut(
        applied=result["applied"],
        action=action,
        project_id=project.id,
        project_version=project.version,
        changes=result.get("changes") or {},
        statistics=result.get("statistics"),
        tasks=result.get("tasks") or [],
        proposal=(
            cast(
                ProjectUpdateProposalOut,
                project_update.render_proposal(proposal, result["now"], names),
            )
            if proposal is not None
            else None
        ),
        message_zh=message_zh,
        now=result["now"],
    )


@router.post("/projects/{project_id}/updates", response_model=ProjectUpdateOut)
def apply_project_update(
    project_id: uuid.UUID,
    payload: ProjectUpdateIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectUpdateOut:
    """Apply a validated update or store a pending proposal for a restricted action."""
    project, _ = _locked_update_project(db, user, project_id)
    project_update.ensure_active(project)
    project_update.check_version(project, payload.expected_version)
    source = project_update.resolve_source_event(db, project, payload.source_event_id)
    at = project_update.now_utc()
    settings = project_update.read_settings(db, project)
    policy = project_update.effective_policy(settings)

    if project_update.requires_confirmation(payload.action, policy):
        proposal = project_update.create_proposal(db, project, user, payload, source, at)
        db.commit()
        response.headers["Cache-Control"] = "private, no-store"
        return _update_response(
            project,
            payload.action,
            {"applied": False, "changes": {}, "now": at},
            "该动作需要确认，已生成待确认提议；未修改项目内容。",
            proposal,
            {user.id: user.display_name},
        )

    result = project_update.apply_direct(db, project, user, payload, source, at)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    created = sum(1 for item in result["tasks"] if item["created"])
    reused = len(result["tasks"]) - created
    if payload.action == "create_tasks":
        message = f"已创建 {created} 个任务；{reused} 个因幂等键已存在而复用。"
    elif payload.action == "refresh_statistics":
        message = "已刷新统计；只包含派生计数。"
    else:
        message = "已更新项目摘要。"
    return _update_response(project, payload.action, result, message)


@router.post(
    "/projects/{project_id}/update-proposals",
    status_code=201,
    response_model=ProjectUpdateProposalOut,
)
def create_update_proposal(
    project_id: uuid.UUID,
    payload: ProjectUpdateIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectUpdateProposalOut:
    project, _ = _locked_update_project(db, user, project_id)
    project_update.ensure_active(project)
    project_update.check_version(project, payload.expected_version)
    source = project_update.resolve_source_event(db, project, payload.source_event_id)
    at = project_update.now_utc()
    proposal = project_update.create_proposal(db, project, user, payload, source, at)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return cast(
        ProjectUpdateProposalOut,
        project_update.render_proposal(proposal, at, {user.id: user.display_name}),
    )


@router.get(
    "/projects/{project_id}/update-proposals", response_model=ProjectUpdateProposalsOut
)
def list_update_proposals(
    project_id: uuid.UUID,
    response: Response,
    status: str | None = Query(
        default=None,
        pattern="^(pending_confirmation|confirmed|rejected|expired)$",
    ),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectUpdateProposalsOut:
    project, _ = require_project(db, user, project_id, "viewer")
    at = project_update.now_utc()
    query = select(ProjectUpdateProposal).where(
        ProjectUpdateProposal.project_id == project.id
    )
    # A stored pending row past expires_at is rendered as expired. Filter in SQL so a page of
    # older pending rows can never starve the status filter or make total lie.
    if status == "pending_confirmation":
        query = query.where(
            ProjectUpdateProposal.status == "pending_confirmation",
            ProjectUpdateProposal.expires_at > at,
        )
    elif status == "expired":
        query = query.where(
            or_(
                ProjectUpdateProposal.status == "expired",
                and_(
                    ProjectUpdateProposal.status == "pending_confirmation",
                    ProjectUpdateProposal.expires_at <= at,
                ),
            )
        )
    elif status is not None:
        query = query.where(ProjectUpdateProposal.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    proposals = list(
        db.scalars(
            query.order_by(
                ProjectUpdateProposal.created_at.desc(), ProjectUpdateProposal.id
            )
            .offset(offset)
            .limit(limit)
        )
    )
    names = _update_names(db, proposals)
    items = [project_update.render_proposal(item, at, names) for item in proposals]
    response.headers["Cache-Control"] = "private, no-store"
    return ProjectUpdateProposalsOut(
        items=cast(list[ProjectUpdateProposalOut], items), total=total, now=at
    )


@router.post(
    "/projects/{project_id}/update-proposals/{proposal_id}/confirm",
    response_model=ProjectUpdateOut,
)
def confirm_update_proposal(
    project_id: uuid.UUID,
    proposal_id: uuid.UUID,
    payload: ProjectUpdateConfirm,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectUpdateOut:
    project, _ = _locked_update_project(db, user, project_id)
    project_update.ensure_active(project)
    project_update.check_version(project, payload.expected_version)
    proposal = db.scalar(
        select(ProjectUpdateProposal)
        .where(
            ProjectUpdateProposal.id == proposal_id,
            ProjectUpdateProposal.project_id == project.id,
        )
        .with_for_update()
    )
    if proposal is None:
        raise ApiError(404, "not_found", "proposal not found")
    at = project_update.now_utc()
    if payload.reason:
        proposal.decision_reason = payload.reason
    result = project_update.confirm_proposal(db, project, user, proposal, at)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return _update_response(
        project,
        proposal.action,
        result,
        "提议已确认并执行复核；实际效果见 changes 与 effect_zh。",
        proposal,
        {user.id: user.display_name},
    )


@router.post(
    "/projects/{project_id}/update-proposals/{proposal_id}/reject",
    response_model=ProjectUpdateProposalOut,
)
def reject_update_proposal(
    project_id: uuid.UUID,
    proposal_id: uuid.UUID,
    payload: ProjectUpdateReject,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectUpdateProposalOut:
    project, _ = _locked_update_project(db, user, project_id)
    project_update.ensure_active(project)
    proposal = db.scalar(
        select(ProjectUpdateProposal)
        .where(
            ProjectUpdateProposal.id == proposal_id,
            ProjectUpdateProposal.project_id == project.id,
        )
        .with_for_update()
    )
    if proposal is None:
        raise ApiError(404, "not_found", "proposal not found")
    at = project_update.now_utc()
    project_update.reject_proposal(db, project, user, proposal, payload.reason, at)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return cast(
        ProjectUpdateProposalOut,
        project_update.render_proposal(proposal, at, {user.id: user.display_name}),
    )


@router.get(
    "/projects/{project_id}/update-settings", response_model=ProjectUpdateSettingsOut
)
def get_update_settings(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectUpdateSettingsOut:
    project, _ = require_project(db, user, project_id, "viewer")
    settings = project_update.read_settings(db, project)
    response.headers["Cache-Control"] = "private, no-store"
    return ProjectUpdateSettingsOut(
        project_id=project.id,
        summary=settings.summary if settings is not None else "",
        description=settings.description if settings is not None else "",
        update_policy=project_update.effective_policy(settings),
        policy_default=settings is None,
        project_version=project.version,
        read_only=project.status != "active",
        updated_at=settings.updated_at if settings is not None else None,
    )


@router.put(
    "/projects/{project_id}/update-policy", response_model=ProjectUpdateSettingsOut
)
def put_update_policy(
    project_id: uuid.UUID,
    payload: ProjectUpdatePolicyIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectUpdateSettingsOut:
    project, _ = _locked_update_project(db, user, project_id)
    project_update.ensure_active(project)
    project_update.check_version(project, payload.expected_version)
    at = project_update.now_utc()
    policy = project_update.update_policy(
        db,
        project,
        user,
        auto_summary=payload.auto_summary,
        auto_tasks=payload.auto_tasks,
        require_confirmation=payload.require_confirmation,
        at=at,
    )
    db.commit()
    settings = project_update.read_settings(db, project)
    response.headers["Cache-Control"] = "private, no-store"
    return ProjectUpdateSettingsOut(
        project_id=project.id,
        summary=settings.summary if settings is not None else "",
        description=settings.description if settings is not None else "",
        update_policy=policy,
        policy_default=False,
        project_version=project.version,
        read_only=project.status != "active",
        updated_at=settings.updated_at if settings is not None else None,
    )
