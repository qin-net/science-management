"""Experiment memory: what was tried, the outcome, lessons and decisions (specs BRAIN-09).

The records reuse the existing `project_memories` rows and the existing `source_refs` JSONB from
migration 0044. No table, column or migration is added. `category` is a bijective view over the
four stored `kind` values, and the run/input links live in `source_refs`.

Long-term review reminders are computed when queried. A memory's `updated_at` is its explicit
review clock (the "still applies" action bumps it); nothing runs in the background.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    ExperimentInputVersion,
    ExperimentRun,
    Project,
    ProjectMemory,
    User,
)
from researchos.schemas import (
    EXPERIMENT_CATEGORY_KIND,
    EXPERIMENT_KIND_CATEGORY,
    ExperimentInputRef,
    ExperimentMemoriesPage,
    ExperimentMemoryCreate,
    ExperimentMemoryLink,
    ExperimentMemoryOut,
    ExperimentMemoryPatch,
    ExperimentMemoryReminderOut,
    ExperimentMemoryRemindersPage,
    ExperimentRunRef,
    MemorySourceRefOut,
)
from researchos.security import ROLE_RANK, current_user, require_project

router = APIRouter(
    prefix="/projects/{project_id}/experiment-memories", tags=["experiment memory"]
)
PRIVATE = "private, no-store"
RUN_REF = "experiment_run"
DATASET_REF = "experiment_dataset_input"
ENVIRONMENT_REF = "experiment_environment_input"
LINK_TYPES = {
    "paper",
    "note",
    "task",
    "meeting",
    "submission",
    "milestone",
    "decision",
}
DEFAULT_STALE_DAYS = 180
FIELDS = (
    "category",
    "title",
    "body",
    "run_id",
    "dataset_input_id",
    "environment_input_id",
    "links",
)

def _writable(db: Session, user: User, project_id: uuid.UUID) -> tuple[Project, str]:
    project, role = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project, role


def _writable_flags(project: Project, role: str) -> tuple[bool, bool]:
    writable = project.status == "active" and ROLE_RANK[role] >= ROLE_RANK["member"]
    return writable, writable


def _scope(project_id: uuid.UUID):
    """Rows that carry a run ref are experiment memory; other project memories are not."""
    return select(ProjectMemory).where(
        ProjectMemory.project_id == project_id,
        ProjectMemory.source_refs.contains([{"object_type": RUN_REF}]),
    )


def _run(db: Session, project_id: uuid.UUID, run_id: uuid.UUID) -> ExperimentRun:
    row = db.scalar(
        select(ExperimentRun).where(
            ExperimentRun.id == run_id, ExperimentRun.project_id == project_id
        )
    )
    if row is None:
        raise not_found("experiment run")
    return row


def _input(
    db: Session, project_id: uuid.UUID, input_id: uuid.UUID, kind: str
) -> ExperimentInputVersion:
    row = db.scalar(
        select(ExperimentInputVersion).where(
            ExperimentInputVersion.id == input_id,
            ExperimentInputVersion.project_id == project_id,
            ExperimentInputVersion.kind == kind,
        )
    )
    if row is None:
        raise not_found("experiment input version")
    return row


def _run_dict(row: ExperimentRun) -> dict:
    return {
        "object_type": RUN_REF,
        "object_id": str(row.id),
        "label": row.record.get("title") or "实验运行",
    }


def _input_dict(kind: str, row: ExperimentInputVersion) -> dict:
    return {
        "object_type": kind,
        "object_id": str(row.id),
        "label": f"{row.name} · {row.version}",
    }


def _link_dict(link: ExperimentMemoryLink) -> dict:
    return {
        "object_type": link.object_type,
        "object_id": str(link.object_id),
        "label": link.label,
    }


def _source_parts(
    refs: list | None,
) -> tuple[dict | None, dict | None, dict | None, list[dict]]:
    run = dataset = environment = None
    links: list[dict] = []
    for ref in refs or []:
        if not isinstance(ref, dict):
            continue
        object_type = ref.get("object_type")
        if not isinstance(object_type, str):
            continue
        try:
            object_id = uuid.UUID(str(ref.get("object_id")))
        except (TypeError, ValueError):
            continue
        item = {
            "object_type": object_type,
            "object_id": str(object_id),
            "label": ref.get("label"),
        }
        if object_type == RUN_REF and run is None:
            run = item
        elif object_type == DATASET_REF and dataset is None:
            dataset = item
        elif object_type == ENVIRONMENT_REF and environment is None:
            environment = item
        elif object_type in LINK_TYPES:
            links.append(item)
    return run, dataset, environment, links


def _load(
    db: Session, project_id: uuid.UUID, memory_id: uuid.UUID, *, lock: bool = False
) -> ProjectMemory:
    query = _scope(project_id).where(ProjectMemory.id == memory_id)
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None or _source_parts(item.source_refs)[0] is None:
        raise not_found("experiment memory")
    return item


def _input_ref(rec: dict | None, rows: dict[uuid.UUID, ExperimentInputVersion]):
    if rec is None:
        return None
    row = rows.get(uuid.UUID(rec["object_id"]))
    return ExperimentInputRef(
        id=uuid.UUID(rec["object_id"]),
        label=(
            f"{row.name} · {row.version}"
            if row is not None
            else (rec["label"] or "版本记录不可用")
        ),
        available=row is not None,
    )


def _views(
    db: Session,
    project: Project,
    role: str,
    items: list[ProjectMemory],
    *,
    stale_after_days: int | None = None,
    now: datetime | None = None,
) -> list[ExperimentMemoryOut | ExperimentMemoryReminderOut]:
    parsed = []
    run_ids: set[uuid.UUID] = set()
    input_ids: set[uuid.UUID] = set()
    for item in items:
        run, dataset, environment, links = _source_parts(item.source_refs)
        if run is None:
            continue
        parsed.append((item, run, dataset, environment, links))
        run_ids.add(uuid.UUID(run["object_id"]))
        for rec in (dataset, environment):
            if rec is not None:
                input_ids.add(uuid.UUID(rec["object_id"]))
    runs = {
        row.id: row
        for row in db.scalars(
            select(ExperimentRun).where(
                ExperimentRun.project_id == project.id,
                ExperimentRun.id.in_(tuple(run_ids)),
            )
        )
    } if run_ids else {}
    inputs = {
        row.id: row
        for row in db.scalars(
            select(ExperimentInputVersion).where(
                ExperimentInputVersion.project_id == project.id,
                ExperimentInputVersion.id.in_(tuple(input_ids)),
            )
        )
    } if input_ids else {}
    editable, deletable = _writable_flags(project, role)

    result: list[ExperimentMemoryOut | ExperimentMemoryReminderOut] = []
    for item, run, dataset, environment, links in parsed:
        run_row = runs.get(uuid.UUID(run["object_id"]))
        base = ExperimentMemoryOut(
            id=item.id,
            project_id=item.project_id,
            category=EXPERIMENT_KIND_CATEGORY.get(item.kind, "outcome"),
            title=item.title,
            body=item.body,
            run=ExperimentRunRef(
                id=uuid.UUID(run["object_id"]),
                title=(
                    cast(str, run_row.record.get("title"))
                    if run_row is not None
                    else (run["label"] or "运行记录不可用")
                ),
                outcome=run_row.record.get("outcome") if run_row is not None else None,
                available=run_row is not None,
            ),
            dataset_input=_input_ref(dataset, inputs),
            environment_input=_input_ref(environment, inputs),
            links=[
                MemorySourceRefOut(
                    object_type=str(link["object_type"]),
                    object_id=uuid.UUID(link["object_id"]),
                    label=link["label"],
                )
                for link in links
            ],
            created_by=item.created_by,
            updated_by=item.updated_by,
            version=item.version,
            editable=editable,
            deletable=deletable,
            created_at=item.created_at.astimezone(UTC),
            updated_at=item.updated_at.astimezone(UTC),
            last_confirmed_at=item.updated_at.astimezone(UTC),
        )
        if stale_after_days is None:
            result.append(base)
            continue
        next_review_at = (
            item.updated_at.astimezone(UTC) + timedelta(days=stale_after_days)
        )
        result.append(
            ExperimentMemoryReminderOut(
                **base.model_dump(),
                next_review_at=next_review_at,
                due=now is not None and next_review_at <= now,
            )
        )
    return result


def _one(
    db: Session,
    project: Project,
    role: str,
    item: ProjectMemory,
    *,
    stale_after_days: int | None = None,
    now: datetime | None = None,
) -> ExperimentMemoryOut | ExperimentMemoryReminderOut:
    return _views(
        db, project, role, [item], stale_after_days=stale_after_days, now=now
    )[0]


@router.get("", response_model=ExperimentMemoriesPage)
def list_experiment_memories(
    project_id: uuid.UUID,
    response: Response,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExperimentMemoriesPage:
    project, role = require_project(db, user, project_id, "viewer")
    conditions = (
        ProjectMemory.project_id == project.id,
        ProjectMemory.source_refs.contains([{"object_type": RUN_REF}]),
    )
    total = (
        db.scalar(select(func.count()).select_from(ProjectMemory).where(*conditions)) or 0
    )
    rows = list(
        db.scalars(
            select(ProjectMemory)
            .where(*conditions)
            .order_by(ProjectMemory.created_at.desc(), ProjectMemory.id)
            .offset(offset)
            .limit(limit)
        )
    )
    response.headers["Cache-Control"] = PRIVATE
    return ExperimentMemoriesPage(
        items=_views(db, project, role, rows),
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/reminders", response_model=ExperimentMemoryRemindersPage)
def experiment_memory_reminders(
    project_id: uuid.UUID,
    response: Response,
    stale_after_days: int = Query(DEFAULT_STALE_DAYS, ge=1, le=3650),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExperimentMemoryRemindersPage:
    """Entries whose review clock has aged past the threshold; the cutoff is inclusive."""
    project, role = require_project(db, user, project_id, "viewer")
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=stale_after_days)
    conditions = (
        ProjectMemory.project_id == project.id,
        ProjectMemory.source_refs.contains([{"object_type": RUN_REF}]),
        ProjectMemory.updated_at <= cutoff,
    )
    total = (
        db.scalar(select(func.count()).select_from(ProjectMemory).where(*conditions)) or 0
    )
    rows = list(
        db.scalars(
            select(ProjectMemory)
            .where(*conditions)
            .order_by(ProjectMemory.updated_at, ProjectMemory.id)
            .limit(limit)
        )
    )
    response.headers["Cache-Control"] = PRIVATE
    return ExperimentMemoryRemindersPage(
        items=cast(
            "list[ExperimentMemoryReminderOut]",
            _views(
                db,
                project,
                role,
                rows,
                stale_after_days=stale_after_days,
                now=now,
            ),
        ),
        total=total,
        now=now,
        stale_after_days=stale_after_days,
    )


@router.post("", response_model=ExperimentMemoryOut, status_code=201)
def create_experiment_memory(
    project_id: uuid.UUID,
    payload: ExperimentMemoryCreate,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExperimentMemoryOut:
    project, role = _writable(db, user, project_id)
    run = _run(db, project.id, payload.run_id)
    dataset = (
        _input(db, project.id, payload.dataset_input_id, "dataset")
        if payload.dataset_input_id
        else None
    )
    environment = (
        _input(db, project.id, payload.environment_input_id, "environment")
        if payload.environment_input_id
        else None
    )
    refs = [_run_dict(run)]
    if dataset is not None:
        refs.append(_input_dict(DATASET_REF, dataset))
    if environment is not None:
        refs.append(_input_dict(ENVIRONMENT_REF, environment))
    refs.extend(_link_dict(link) for link in payload.links)
    if len(refs) > 20:
        raise ApiError(
            422, "experiment_memory_links", "at most 20 provenance links are allowed"
        )
    item = ProjectMemory(
        workspace_id=project.workspace_id,
        project_id=project.id,
        kind=EXPERIMENT_CATEGORY_KIND[payload.category],
        title=payload.title,
        body=payload.body,
        source_refs=refs,
        version=1,
        created_by=user.id,
        updated_by=user.id,
    )
    db.add(item)
    db.flush()
    sent = [name for name in FIELDS if name in payload.model_fields_set]
    events.record(
        db,
        event_type="memory.create",
        object_type="memory",
        object_id=item.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"changed": sent},
    )
    db.commit()
    db.refresh(item)
    response.headers["Cache-Control"] = PRIVATE
    return _one(db, project, role, item)


@router.get("/{memory_id}", response_model=ExperimentMemoryOut)
def read_experiment_memory(
    project_id: uuid.UUID,
    memory_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExperimentMemoryOut:
    project, role = require_project(db, user, project_id, "viewer")
    item = _load(db, project.id, memory_id)
    response.headers["Cache-Control"] = PRIVATE
    return _one(db, project, role, item)


@router.patch("/{memory_id}", response_model=ExperimentMemoryOut)
def update_experiment_memory(
    project_id: uuid.UUID,
    memory_id: uuid.UUID,
    payload: ExperimentMemoryPatch,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExperimentMemoryOut:
    project, role = _writable(db, user, project_id)
    item = _load(db, project.id, memory_id, lock=True)
    if item.version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the experiment memory changed since it was loaded",
            {"current_version": item.version},
        )
    current_run, current_dataset, current_environment, current_links = _source_parts(
        item.source_refs
    )
    assert current_run is not None  # _load guarantees it

    fields = payload.model_fields_set
    category = (
        payload.category
        if "category" in fields
        else EXPERIMENT_KIND_CATEGORY.get(item.kind, "outcome")
    )
    title = payload.title if "title" in fields else item.title
    body = payload.body if "body" in fields else item.body
    assert category is not None and title is not None and body is not None
    run_id = payload.run_id if "run_id" in fields else uuid.UUID(current_run["object_id"])
    assert run_id is not None
    run = _run(db, project.id, run_id)

    if "dataset_input_id" in fields:
        dataset_rec = (
            _input_dict(
                DATASET_REF,
                _input(db, project.id, payload.dataset_input_id, "dataset"),
            )
            if payload.dataset_input_id
            else None
        )
    else:
        dataset_rec = current_dataset
    if "environment_input_id" in fields:
        environment_rec = (
            _input_dict(
                ENVIRONMENT_REF,
                _input(db, project.id, payload.environment_input_id, "environment"),
            )
            if payload.environment_input_id
            else None
        )
    else:
        environment_rec = current_environment
    links = (
        [_link_dict(link) for link in payload.links or []]
        if "links" in fields
        else current_links
    )

    refs = [_run_dict(run)]
    if dataset_rec is not None:
        refs.append(dataset_rec)
    if environment_rec is not None:
        refs.append(environment_rec)
    refs.extend(links)
    if len(refs) > 20:
        raise ApiError(
            422, "experiment_memory_links", "at most 20 provenance links are allowed"
        )

    changed: list[str] = []
    new_kind = EXPERIMENT_CATEGORY_KIND[category]
    if new_kind != item.kind:
        item.kind = new_kind
        changed.append("category")
    if title != item.title:
        item.title = title
        changed.append("title")
    if body != item.body:
        item.body = body
        changed.append("body")
    if run.id != uuid.UUID(current_run["object_id"]):
        changed.append("run_id")
    if (dataset_rec or {}).get("object_id") != (current_dataset or {}).get("object_id"):
        changed.append("dataset_input_id")
    if (environment_rec or {}).get("object_id") != (
        current_environment or {}
    ).get("object_id"):
        changed.append("environment_input_id")
    if links != current_links:
        changed.append("links")
    if refs != item.source_refs:
        item.source_refs = refs
        link_fields = ("run_id", "dataset_input_id", "environment_input_id", "links")
        if not any(name in changed for name in link_fields):
            changed.append("links")
    if not changed:
        response.headers["Cache-Control"] = PRIVATE
        return _one(db, project, role, item)
    item.version += 1
    item.updated_by = user.id
    events.record(
        db,
        event_type="memory.update",
        object_type="memory",
        object_id=item.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"changed": changed},
    )
    db.commit()
    db.refresh(item)
    response.headers["Cache-Control"] = PRIVATE
    return _one(db, project, role, item)


@router.post("/{memory_id}/review", response_model=ExperimentMemoryOut)
def review_experiment_memory(
    project_id: uuid.UUID,
    memory_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExperimentMemoryOut:
    """Explicit "still applies": bump the review clock without changing any content."""
    project, role = _writable(db, user, project_id)
    item = _load(db, project.id, memory_id, lock=True)
    item.version += 1
    item.updated_by = user.id
    item.updated_at = datetime.now(UTC)
    events.record(
        db,
        event_type="memory.update",
        object_type="memory",
        object_id=item.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"changed": ["reviewed"]},
    )
    db.commit()
    db.refresh(item)
    response.headers["Cache-Control"] = PRIVATE
    return _one(db, project, role, item)


@router.delete("/{memory_id}", status_code=204)
def delete_experiment_memory(
    project_id: uuid.UUID,
    memory_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    project, _ = _writable(db, user, project_id)
    item = _load(db, project.id, memory_id, lock=True)
    events.record(
        db,
        event_type="memory.delete",
        object_type="memory",
        object_id=item.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
    )
    db.delete(item)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
