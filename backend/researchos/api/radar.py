"""Scope-matched literature snapshots; incomplete samples never replace a baseline."""

import hashlib
import json
import uuid
from datetime import UTC

from fastapi import APIRouter, Depends, Response
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from researchos.api.literature import _validated
from researchos.config import get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.literature import service
from researchos.literature.ids import arxiv_id_from_doi, normalize_arxiv_id, normalize_doi, safe_url
from researchos.models import Project, RadarSnapshot, RadarWatch, User
from researchos.schemas import SearchIn
from researchos.security import (
    current_user,
    require_project,
    require_workspace,
    require_writable_project,
)

router = APIRouter(prefix="/projects/{project_id}/radar", tags=["radar"])
home_router = APIRouter(prefix="/workspaces/{workspace_id}/radar", tags=["radar"])
MAX_HISTORY = 100


def _project_results(rows: list[dict]) -> list[dict]:
    results = []
    for row in rows:
        doi = normalize_doi(row["doi"])
        arxiv = normalize_arxiv_id(row["arxiv_id"]) or arxiv_id_from_doi(doi)
        results.append(
            {
                "title": (row["title"] or "").replace("\x00", "")[:500] or None,
                "year": row["year"],
                "doi": doi,
                "arxiv_id": arxiv,
                "sources": row["sources"],
                "url": safe_url(row["landing_url"]),
            }
        )
    return results


def _keys(row: dict) -> set[tuple[str, str]]:
    return {(name, row[name]) for name in ("doi", "arxiv_id") if row[name]}


def _unmatched(rows: list[dict], other: list[dict]) -> list[dict]:
    identities = {key for row in other for key in _keys(row)}
    return [row for row in rows if (keys := _keys(row)) and not keys & identities]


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
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    sources = {
        source: {name: info.get(name) for name in ("status", "cached", "fetched_at", "count")}
        for source, info in report["sources"].items()
    }
    complete = all(sources.get(source, {}).get("status") == "ok" for source in scope["sources"])
    results = _project_results(report["results"])
    ordered = (
        select(RadarSnapshot)
        .where(RadarSnapshot.project_id == project_id)
        .order_by(RadarSnapshot.created_at.desc(), RadarSnapshot.id.desc())
    )
    diff = None
    if complete:
        previous = db.scalar(
            ordered.where(
                RadarSnapshot.scope_key == scope_key, RadarSnapshot.complete.is_(True)
            ).limit(1)
        )
        if previous is not None:
            earlier = previous.payload["results"]
            diff = {
                "baseline_id": str(previous.id),
                "baseline_at": previous.created_at.astimezone(UTC).isoformat(),
                "added": _unmatched(results, earlier),
                "removed": _unmatched(earlier, results),
            }
    row = RadarSnapshot(
        project_id=project_id,
        created_by=user.id,
        scope_key=scope_key,
        complete=complete,
        payload={"scope": scope, "sources": sources, "results": results, "diff": diff},
    )
    db.add(row)
    db.flush()
    overflow = ordered.with_only_columns(RadarSnapshot.id).offset(MAX_HISTORY)
    db.execute(delete(RadarSnapshot).where(RadarSnapshot.id.in_(overflow)))
    result = _serialize(row)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result


MAX_WATCHES = 20


def _watch_query(project_id: uuid.UUID):
    return select(RadarWatch).where(RadarWatch.project_id == project_id)


def _watch_view(row: RadarWatch, latest: dict | None = None) -> dict:
    return {"id": row.id, "scope": row.scope, "latest": latest}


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
    if rows:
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
    return [_watch_view(row, recent.get(row.scope_key)) for row in rows]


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
    return _watch_view(row)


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
            "changes": {"added": len(diff["added"]), "removed": len(diff["removed"])}
            if (diff := row.payload["diff"]) is not None
            else None,
        }
        for row, name in rows
    ]
