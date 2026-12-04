"""Workspace shared-literature views (TEAM-03).

A shared view stores only references to existing papers. Every query is scoped by the
workspace and by the caller's capabilities, so unrelated projects, expired external
collaborators and other workspaces never enter the result set or the search index.
"""

import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import Paper, SharedLiteratureItem, SharedLiteratureList, User
from researchos.schemas import (
    SharedLiteratureIn,
    SharedLiteratureItemIn,
    SharedLiteratureItemOut,
    SharedLiteratureOut,
    SharedLiteraturePage,
    SharedLiteraturePatch,
)
from researchos.security import current_user, require_capability, require_workspace

router = APIRouter(
    prefix="/workspaces/{workspace_id}/shared-literature", tags=["shared literature"]
)

PRIVATE = "private, no-store"
LIST_LIMIT = 100
ITEM_LIMIT = 200
SEARCH_LIMIT = 100


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = PRIVATE


def _load_list(
    db: Session, workspace_id: uuid.UUID, list_id: uuid.UUID
) -> SharedLiteratureList:
    row = db.get(SharedLiteratureList, list_id)
    if row is None or row.workspace_id != workspace_id:
        raise not_found("shared literature list")
    return row


def _list_out(row: SharedLiteratureList, count: int) -> SharedLiteratureOut:
    return SharedLiteratureOut(
        id=row.id,
        name=row.name,
        description=row.description,
        version=row.version,
        item_count=count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("", response_model=list[SharedLiteratureOut])
def list_views(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[SharedLiteratureOut]:
    _private(response)
    require_workspace(db, user, workspace_id)
    count = (
        select(func.count())
        .select_from(SharedLiteratureItem)
        .where(SharedLiteratureItem.list_id == SharedLiteratureList.id)
        .correlate(SharedLiteratureList)
        .scalar_subquery()
    )
    rows = db.execute(
        select(SharedLiteratureList, count)
        .where(SharedLiteratureList.workspace_id == workspace_id)
        .order_by(SharedLiteratureList.created_at.desc(), SharedLiteratureList.id)
        .limit(LIST_LIMIT)
    )
    return [_list_out(row, item_count) for row, item_count in rows]


@router.post("", status_code=201, response_model=SharedLiteratureOut)
def create_view(
    workspace_id: uuid.UUID,
    payload: SharedLiteratureIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SharedLiteratureOut:
    _private(response)
    require_capability(db, user, workspace_id, "share")
    row = SharedLiteratureList(
        workspace_id=workspace_id,
        name=payload.name,
        description=payload.description,
        created_by=user.id,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(
            409, "shared_list_exists", "a shared list with this name already exists"
        ) from exc
    events.record(
        db,
        event_type="shared_literature.created",
        object_type="shared_literature_list",
        object_id=row.id,
        workspace_id=workspace_id,
        project_id=None,
        actor_id=user.id,
        payload={"name": row.name},
    )
    db.commit()
    return _list_out(row, 0)


@router.patch("/{list_id}", response_model=SharedLiteratureOut)
def update_view(
    workspace_id: uuid.UUID,
    list_id: uuid.UUID,
    payload: SharedLiteraturePatch,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SharedLiteratureOut:
    _private(response)
    require_capability(db, user, workspace_id, "share")
    row = db.get(SharedLiteratureList, list_id, with_for_update=True)
    if row is None or row.workspace_id != workspace_id:
        raise not_found("shared literature list")
    if row.version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the shared list changed since it was loaded",
            {"current_version": row.version},
        )
    if payload.name is not None:
        row.name = payload.name
    if payload.description is not None:
        row.description = payload.description
    row.version += 1
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(
            409, "shared_list_exists", "a shared list with this name already exists"
        ) from exc
    count = db.scalar(
        select(func.count())
        .select_from(SharedLiteratureItem)
        .where(SharedLiteratureItem.list_id == row.id)
    ) or 0
    db.commit()
    return _list_out(row, count)


@router.delete("/{list_id}", status_code=204)
def delete_view(
    workspace_id: uuid.UUID,
    list_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    _private(response)
    require_capability(db, user, workspace_id, "share")
    row = _load_list(db, workspace_id, list_id)
    db.delete(row)
    events.record(
        db,
        event_type="shared_literature.deleted",
        object_type="shared_literature_list",
        object_id=row.id,
        workspace_id=workspace_id,
        project_id=None,
        actor_id=user.id,
        payload={"name": row.name},
    )
    db.commit()


@router.get("/{list_id}", response_model=SharedLiteraturePage)
def list_items(
    workspace_id: uuid.UUID,
    list_id: uuid.UUID,
    response: Response,
    offset: int = Query(default=0, ge=0, le=2147483647),
    limit: int = Query(default=50, ge=1, le=ITEM_LIMIT),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SharedLiteraturePage:
    _private(response)
    require_workspace(db, user, workspace_id)
    row = _load_list(db, workspace_id, list_id)
    condition = (
        SharedLiteratureItem.list_id == row.id,
        Paper.workspace_id == workspace_id,
    )
    total = (
        db.scalar(
            select(func.count())
            .select_from(SharedLiteratureItem)
            .join(Paper, Paper.id == SharedLiteratureItem.paper_id)
            .where(*condition)
        )
        or 0
    )
    rows = db.execute(
        select(Paper, SharedLiteratureItem.added_by, SharedLiteratureItem.created_at)
        .join(SharedLiteratureItem, SharedLiteratureItem.paper_id == Paper.id)
        .where(*condition)
        .order_by(SharedLiteratureItem.created_at.desc(), Paper.id)
        .limit(limit)
        .offset(offset)
    )
    return SharedLiteraturePage(
        items=[
            SharedLiteratureItemOut(
                paper_id=paper.id,
                project_id=paper.project_id,
                title=paper.title,
                authors=paper.authors or [],
                year=paper.year,
                doi=paper.doi,
                arxiv_id=paper.arxiv_id,
                venue=paper.venue,
                citation_key=paper.citation_key,
                added_by=added_by,
                added_at=added_at,
            )
            for paper, added_by, added_at in rows
        ],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/{list_id}/search", response_model=SharedLiteraturePage)
def search_items(
    workspace_id: uuid.UUID,
    list_id: uuid.UUID,
    response: Response,
    q: str = Query(min_length=1, max_length=200),
    offset: int = Query(default=0, ge=0, le=2147483647),
    limit: int = Query(default=20, ge=1, le=SEARCH_LIMIT),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SharedLiteraturePage:
    """Search only the authorized items of this shared view, never the full corpus."""
    _private(response)
    require_workspace(db, user, workspace_id)
    row = _load_list(db, workspace_id, list_id)
    term = q.strip()
    if not term:
        raise ApiError(422, "validation_error", "search text must not be blank")
    pattern = f"%{_escape_like(term)}%"
    matches = or_(
        Paper.title.ilike(pattern, escape="\\"),
        Paper.abstract.ilike(pattern, escape="\\"),
    )
    condition = (
        SharedLiteratureItem.list_id == row.id,
        Paper.workspace_id == workspace_id,
        matches,
    )
    total = (
        db.scalar(
            select(func.count())
            .select_from(SharedLiteratureItem)
            .join(Paper, Paper.id == SharedLiteratureItem.paper_id)
            .where(*condition)
        )
        or 0
    )
    rows = db.execute(
        select(Paper, SharedLiteratureItem.added_by, SharedLiteratureItem.created_at)
        .join(SharedLiteratureItem, SharedLiteratureItem.paper_id == Paper.id)
        .where(*condition)
        .order_by(SharedLiteratureItem.created_at.desc(), Paper.id)
        .limit(limit)
        .offset(offset)
    )
    return SharedLiteraturePage(
        items=[
            SharedLiteratureItemOut(
                paper_id=paper.id,
                project_id=paper.project_id,
                title=paper.title,
                authors=paper.authors or [],
                year=paper.year,
                doi=paper.doi,
                arxiv_id=paper.arxiv_id,
                venue=paper.venue,
                citation_key=paper.citation_key,
                added_by=added_by,
                added_at=added_at,
            )
            for paper, added_by, added_at in rows
        ],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post("/{list_id}/items", status_code=201, response_model=SharedLiteratureItemOut)
def add_item(
    workspace_id: uuid.UUID,
    list_id: uuid.UUID,
    payload: SharedLiteratureItemIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SharedLiteratureItemOut:
    _private(response)
    require_capability(db, user, workspace_id, "share")
    require_capability(db, user, workspace_id, "edit")
    row = _load_list(db, workspace_id, list_id)
    paper = db.scalar(
        select(Paper).where(
            Paper.id == payload.paper_id, Paper.workspace_id == workspace_id
        )
    )
    if paper is None:
        raise not_found("paper")
    item = SharedLiteratureItem(
        list_id=row.id, paper_id=paper.id, added_by=user.id
    )
    db.add(item)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "already_shared", "this paper is already in the shared list") from exc
    events.record(
        db,
        event_type="shared_literature.paper_added",
        object_type="shared_literature_list",
        object_id=row.id,
        workspace_id=workspace_id,
        project_id=paper.project_id,
        actor_id=user.id,
        payload={"paper_id": str(paper.id)},
    )
    db.commit()
    return SharedLiteratureItemOut(
        paper_id=paper.id,
        project_id=paper.project_id,
        title=paper.title,
        authors=paper.authors or [],
        year=paper.year,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        venue=paper.venue,
        citation_key=paper.citation_key,
        added_by=user.id,
        added_at=item.created_at,
    )


@router.delete("/{list_id}/items/{paper_id}", status_code=204)
def remove_item(
    workspace_id: uuid.UUID,
    list_id: uuid.UUID,
    paper_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    _private(response)
    require_capability(db, user, workspace_id, "share")
    row = _load_list(db, workspace_id, list_id)
    item = db.get(SharedLiteratureItem, (row.id, paper_id), with_for_update=True)
    if item is None:
        raise not_found("shared literature item")
    db.delete(item)
    events.record(
        db,
        event_type="shared_literature.paper_removed",
        object_type="shared_literature_list",
        object_id=row.id,
        workspace_id=workspace_id,
        project_id=None,
        actor_id=user.id,
        payload={"paper_id": str(paper_id)},
    )
    db.commit()
