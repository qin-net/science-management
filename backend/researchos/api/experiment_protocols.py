"""Versioned experiment protocols and fixed sample-array template checks (LAB-04, LAB-05).

Protocols are immutable versions; an edit creates a new version. The evaluation endpoint only
runs whitelisted pure functions over bounded finite arrays: it executes no user code, persists
nothing and never calls a model or the network.
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.experiment_protocols import (
    evaluate_template,
    template_definitions,
    validate_content,
)
from researchos.models import (
    ExperimentProtocol,
    ExperimentProtocolVersion,
    Project,
    User,
)
from researchos.schemas import (
    ProtocolCreate,
    ProtocolEvaluationOut,
    ProtocolEvaluationRequest,
    ProtocolOut,
    ProtocolsPage,
    ProtocolSummaryOut,
    ProtocolTemplateOut,
    ProtocolVersionCreate,
    ProtocolVersionOut,
)
from researchos.security import current_user, require_project

router = APIRouter(
    prefix="/projects/{project_id}/experiment-protocols", tags=["experiment protocols"]
)
PRIVATE = "private, no-store"


def _writable(db: Session, user: User, project_id: uuid.UUID) -> Project:
    project, _ = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _load(
    db: Session, project_id: uuid.UUID, protocol_id: uuid.UUID, *, lock: bool = False
) -> ExperimentProtocol:
    query = select(ExperimentProtocol).where(
        ExperimentProtocol.id == protocol_id,
        ExperimentProtocol.project_id == project_id,
    )
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise not_found("experiment protocol")
    return item


def _versions(
    db: Session, protocol: ExperimentProtocol
) -> tuple[list[ExperimentProtocolVersion], bool]:
    rows = list(
        db.scalars(
            select(ExperimentProtocolVersion)
            .where(ExperimentProtocolVersion.protocol_id == protocol.id)
            .order_by(ExperimentProtocolVersion.version_no.desc())
            .limit(51)
        )
    )
    return rows[:50], len(rows) > 50


def _summary(protocol: ExperimentProtocol) -> ProtocolSummaryOut:
    return ProtocolSummaryOut(
        id=protocol.id,
        project_id=protocol.project_id,
        name=protocol.name,
        latest_version=protocol.latest_version,
        created_by=protocol.created_by,
        created_at=_utc(protocol.created_at),
        updated_at=_utc(protocol.updated_at),
    )


def _detail(db: Session, protocol: ExperimentProtocol) -> ProtocolOut:
    rows, truncated = _versions(db, protocol)
    return ProtocolOut(
        id=protocol.id,
        project_id=protocol.project_id,
        name=protocol.name,
        latest_version=protocol.latest_version,
        created_by=protocol.created_by,
        created_at=_utc(protocol.created_at),
        updated_at=_utc(protocol.updated_at),
        versions=[
            ProtocolVersionOut(
                id=row.id,
                version_no=row.version_no,
                created_by=row.created_by,
                created_at=_utc(row.created_at),
                content=row.content,
            )
            for row in rows
        ],
        versions_truncated=truncated,
    )


def _clean_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise ApiError(422, "invalid_protocol", "协议名称不能为空。")
    if "\x00" in cleaned:
        raise ApiError(422, "invalid_protocol", "协议名称不能包含 NUL 字符。")
    return cleaned


def _content(payload: ProtocolCreate | ProtocolVersionCreate) -> dict:
    content = payload.content.model_dump(mode="json")
    validate_content(content)
    return content


@router.get("", response_model=ProtocolsPage)
def list_protocols(
    project_id: uuid.UUID,
    response: Response,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProtocolsPage:
    project, _ = require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = PRIVATE
    total = (
        db.scalar(
            select(func.count())
            .select_from(ExperimentProtocol)
            .where(ExperimentProtocol.project_id == project.id)
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(ExperimentProtocol)
            .where(ExperimentProtocol.project_id == project.id)
            .order_by(ExperimentProtocol.created_at.desc(), ExperimentProtocol.id)
            .offset(offset)
            .limit(limit)
        )
    )
    return ProtocolsPage(
        items=[_summary(item) for item in rows], total=total, offset=offset, limit=limit
    )


@router.get("/evaluation-templates", response_model=list[ProtocolTemplateOut])
def list_evaluation_templates(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[ProtocolTemplateOut]:
    require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = PRIVATE
    return [ProtocolTemplateOut(**item) for item in template_definitions()]


@router.post("/evaluate", response_model=ProtocolEvaluationOut)
def evaluate_samples(
    project_id: uuid.UUID,
    payload: ProtocolEvaluationRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProtocolEvaluationOut:
    """Effect-free template check: nothing is written and no user code is executed."""
    require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = PRIVATE
    result = evaluate_template(payload.template_id, payload.y_true, payload.y_pred)
    return ProtocolEvaluationOut(**result)


@router.post("", response_model=ProtocolOut, status_code=201)
def create_protocol(
    project_id: uuid.UUID,
    payload: ProtocolCreate,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProtocolOut:
    project = _writable(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    name = _clean_name(payload.name)
    content = _content(payload)
    existing = db.scalar(
        select(ExperimentProtocol.id).where(
            ExperimentProtocol.project_id == project.id,
            func.lower(ExperimentProtocol.name) == name.lower(),
        )
    )
    if existing is not None:
        raise ApiError(409, "protocol_exists", "项目里已有同名实验协议。")
    protocol = ExperimentProtocol(
        project_id=project.id,
        name=name,
        latest_version=1,
        created_by=user.id,
    )
    db.add(protocol)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "protocol_exists", "项目里已有同名实验协议。") from None
    db.add(
        ExperimentProtocolVersion(
            protocol_id=protocol.id,
            version_no=1,
            created_by=user.id,
            content=content,
        )
    )
    events.record(
        db,
        event_type="experiment_protocol.create",
        object_type="experiment_protocol",
        object_id=protocol.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"version": 1},
    )
    db.commit()
    db.refresh(protocol)
    return _detail(db, protocol)


@router.get("/{protocol_id}", response_model=ProtocolOut)
def get_protocol(
    project_id: uuid.UUID,
    protocol_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProtocolOut:
    require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = PRIVATE
    return _detail(db, _load(db, project_id, protocol_id))


@router.post("/{protocol_id}/versions", response_model=ProtocolOut, status_code=201)
def create_protocol_version(
    project_id: uuid.UUID,
    protocol_id: uuid.UUID,
    payload: ProtocolVersionCreate,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProtocolOut:
    project = _writable(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    protocol = _load(db, project_id, protocol_id, lock=True)
    if protocol.latest_version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "实验协议已被他人更新，请刷新后再试。",
            {"current_version": protocol.latest_version},
        )
    content = _content(payload)
    version_no = protocol.latest_version + 1
    db.add(
        ExperimentProtocolVersion(
            protocol_id=protocol.id,
            version_no=version_no,
            created_by=user.id,
            content=content,
        )
    )
    protocol.latest_version = version_no
    protocol.updated_at = datetime.now(UTC)
    events.record(
        db,
        event_type="experiment_protocol.version",
        object_type="experiment_protocol",
        object_id=protocol.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"version": version_no},
    )
    db.commit()
    db.refresh(protocol)
    return _detail(db, protocol)
