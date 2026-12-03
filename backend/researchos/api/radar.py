"""Scope-matched literature snapshots; incomplete samples never replace a baseline."""

import hashlib
import json
import uuid
from datetime import UTC
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import radar_schedule
from researchos.api.literature import _validated
from researchos.config import get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.literature import service
from researchos.models import Project, RadarSnapshot, RadarSubscription, RadarWatch, User
from researchos.radar_snapshots import persist_snapshot
from researchos.schemas import SearchIn, Strict
from researchos.security import (
    current_user,
    require_project,
    require_workspace,
    require_writable_project,
)

router = APIRouter(prefix="/projects/{project_id}/radar", tags=["radar"])
home_router = APIRouter(prefix="/workspaces/{workspace_id}/radar", tags=["radar"])


def _serialize(row: RadarSnapshot) -> dict:
    return {
        "id": row.id,
        "created_at": row.created_at.astimezone(UTC),
        "complete": row.complete,
        **row.payload,
    }


def normalized_scope(payload: SearchIn) -> tuple[dict, str]:
    scope = _validated(payload)
    scope["sources"] = sorted(scope["sources"])
    return scope, hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


@router.get("")
def read_radar(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    return [
        _serialize(row)
        for row in db.scalars(
            select(RadarSnapshot)
            .where(RadarSnapshot.project_id == project_id)
            .order_by(RadarSnapshot.created_at.desc(), RadarSnapshot.id.desc())
            .limit(10)
        )
    ]


@router.post("", status_code=201)
def capture_radar(
    project_id: uuid.UUID,
    payload: SearchIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    require_writable_project(db, user, project_id)
    scope, scope_key = normalized_scope(payload)
    settings = get_settings()
    service.charge_user(db, user.id, scope["sources"], settings.search_user_per_minute)
    report = service.search(db, settings, project_id, scope)
    _lock_active_project(db, user, project_id)
    row = persist_snapshot(db, project_id, user.id, scope, scope_key, report)
    result = _serialize(row)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result


MAX_WATCHES = 20


def _watch_query(project_id: uuid.UUID):
    return select(RadarWatch).where(RadarWatch.project_id == project_id)


def _watch_view(
    row: RadarWatch, latest: dict | None = None, subscription: RadarSubscription | None = None
) -> dict:
    return {
        "id": row.id,
        "scope": row.scope,
        "latest": latest,
        "subscription": radar_schedule.subscription_view(subscription),
    }


def _lock_active_project(db: Session, user: User, project_id: uuid.UUID) -> None:
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")


@router.get("/watches")
def list_watches(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    rows = list(
        db.scalars(
            _watch_query(project_id).order_by(RadarWatch.created_at.desc(), RadarWatch.id.desc())
        )
    )
    recent: dict[str, dict] = {}
    subscriptions = {}
    if rows:
        subscriptions = {
            row.watch_id: row
            for row in db.scalars(
                select(RadarSubscription).where(
                    RadarSubscription.watch_id.in_([w.id for w in rows])
                )
            )
        }
        snapshots = db.execute(
            select(
                RadarSnapshot.scope_key,
                RadarSnapshot.id,
                RadarSnapshot.complete,
                RadarSnapshot.created_at,
            )
            .where(RadarSnapshot.project_id == project_id)
            .order_by(RadarSnapshot.created_at.desc(), RadarSnapshot.id.desc())
        )
        for scope_key, ident, complete, created in snapshots:
            recent.setdefault(
                scope_key,
                {"id": ident, "complete": complete, "created_at": created.astimezone(UTC)},
            )
    return [
        _watch_view(row, recent.get(row.scope_key), subscriptions.get(row.id))
        for row in rows
    ]


@router.post("/watches")
def save_watch(
    project_id: uuid.UUID,
    payload: SearchIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    _lock_active_project(db, user, project_id)
    scope, key = normalized_scope(payload)
    response.headers["Cache-Control"] = "private, no-store"
    row = db.scalar(_watch_query(project_id).where(RadarWatch.scope_key == key))
    if row is None:
        count = (
            db.scalar(
                select(func.count())
                .select_from(RadarWatch)
                .where(RadarWatch.project_id == project_id)
            )
            or 0
        )
        if count >= MAX_WATCHES:
            raise ApiError(409, "radar_watch_limit", "at most 20 Radar scopes can be saved")
        row = RadarWatch(project_id=project_id, scope=scope, scope_key=key)
        db.add(row)
        db.commit()
    return _watch_view(row, subscription=db.get(RadarSubscription, row.id))


class SubscriptionInput(Strict):
    enabled: bool = Field(strict=True)
    timezone: Literal["UTC", "Asia/Shanghai"]
    minute_of_day: int = Field(strict=True, ge=0, le=1439)
    allow_public_search: bool = Field(default=False, strict=True)


@router.put("/watches/{watch_id}/subscription")
def update_subscription(
    project_id: uuid.UUID,
    watch_id: uuid.UUID,
    payload: SubscriptionInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict | None:
    _lock_active_project(db, user, project_id)
    if db.scalar(_watch_query(project_id).where(RadarWatch.id == watch_id)) is None:
        raise not_found("radar watch")
    if payload.enabled and not payload.allow_public_search:
        raise ApiError(
            422,
            "radar_public_search_consent",
            "confirm that this scope can be sent to public sources",
        )
    row = radar_schedule.configure(
        db, watch_id, user.id, enabled=payload.enabled,
        timezone=payload.timezone, minute_of_day=payload.minute_of_day,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return radar_schedule.subscription_view(row)


@router.delete("/watches/{watch_id}", status_code=204)
def remove_watch(
    project_id: uuid.UUID,
    watch_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    _lock_active_project(db, user, project_id)
    row = db.scalar(_watch_query(project_id).where(RadarWatch.id == watch_id))
    if row is None:
        raise not_found("radar watch")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@home_router.get("")
def workspace_radar(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = "private, no-store"
    rank = func.row_number().over(
        partition_by=(RadarSnapshot.project_id, RadarSnapshot.scope_key),
        order_by=(RadarSnapshot.created_at.desc(), RadarSnapshot.id.desc()),
    )
    ranked = (
        select(RadarSnapshot.id.label("sample_id"), rank.label("rank"))
        .join(Project, Project.id == RadarSnapshot.project_id)
        .where(Project.workspace_id == workspace_id, Project.status == "active")
        .subquery()
    )
    rows = db.execute(
        select(RadarSnapshot, Project.name)
        .join(ranked, RadarSnapshot.id == ranked.c.sample_id)
        .join(Project, Project.id == RadarSnapshot.project_id)
        .where(ranked.c.rank == 1)
        .order_by(RadarSnapshot.created_at.desc(), RadarSnapshot.id.desc())
        .limit(8)
    )
    return [
        {
            "id": row.id,
            "project_id": row.project_id,
            "project_name": name,
            "created_at": row.created_at.astimezone(UTC),
            "complete": row.complete,
            "scope": row.payload["scope"],
            "sources": row.payload["sources"],
            "schedule": row.payload.get("schedule"),
            "changes": {"added": len(diff["added"]), "removed": len(diff["removed"])}
            if (diff := row.payload["diff"]) is not None
            else None,
        }
        for row, name in rows
    ]
