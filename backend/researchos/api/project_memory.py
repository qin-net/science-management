"""Project-scoped memory entries and decision notes (specs/BRAIN-07, BRAIN-10).

Both are written only by an explicit user action. Reminders are queries over `review_at`;
nothing runs in the background and nothing is sent to the user.
"""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from researchos import events, model
from researchos.api.memories import MEMORY_BLOCK_CHARS, TRUNCATED_MARK, bounded_prompt_lines
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    REMINDER_STATUSES,
    Decision,
    Project,
    ProjectMemory,
    User,
)
from researchos.schemas import (
    DecisionCreate,
    DecisionOut,
    DecisionPatch,
    DecisionsPage,
    MemorySourceRef,
    ProjectMemoriesPage,
    ProjectMemoryContext,
    ProjectMemoryCreate,
    ProjectMemoryOut,
    ProjectMemoryPatch,
    RemindersPage,
    WorkspaceReminderOut,
    WorkspaceRemindersPage,
)
from researchos.security import ROLE_RANK, current_user, require_project, require_workspace

router = APIRouter(prefix="/projects/{project_id}", tags=["project-memory"])
workspace_router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["project-memory"])

MEMORY_FIELDS = ("kind", "title", "body", "source_refs")
DECISION_FIELDS = (
    "title",
    "decision",
    "rationale",
    "alternatives",
    "status",
    "decided_at",
    "review_at",
)
# The AI-context order: the strongest constraints first, free-form context last.
KIND_ORDER = case(
    (ProjectMemory.kind == "constraint", 0),
    (ProjectMemory.kind == "preference", 1),
    (ProjectMemory.kind == "fact", 2),
    else_=3,
)


def _writable(db: Session, user: User, project_id: uuid.UUID) -> tuple[Project, str]:
    project, role = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project, role


def _writable_flags(project: Project, role: str) -> tuple[bool, bool]:
    writable = project.status == "active" and ROLE_RANK[role] >= ROLE_RANK["member"]
    return writable, writable


def _refs_json(refs: list[MemorySourceRef]) -> list[dict]:
    return [
        {
            "object_type": ref.object_type,
            "object_id": str(ref.object_id),
            "label": ref.label,
        }
        for ref in refs
    ]


def _memory_out(project: Project, role: str, item: ProjectMemory) -> ProjectMemoryOut:
    editable, deletable = _writable_flags(project, role)
    return ProjectMemoryOut(
        id=item.id,
        project_id=item.project_id,
        kind=item.kind,
        title=item.title,
        body=item.body,
        source_refs=item.source_refs,
        created_by=item.created_by,
        updated_by=item.updated_by,
        version=item.version,
        editable=editable,
        deletable=deletable,
        created_at=item.created_at.astimezone(UTC),
        updated_at=item.updated_at.astimezone(UTC),
    )


def _decision_out(
    project: Project, role: str, item: Decision, now: datetime
) -> DecisionOut:
    editable, deletable = _writable_flags(project, role)
    return DecisionOut(
        id=item.id,
        project_id=item.project_id,
        title=item.title,
        decision=item.decision,
        rationale=item.rationale,
        alternatives=item.alternatives,
        status=item.status,
        decided_at=item.decided_at.astimezone(UTC),
        review_at=item.review_at.astimezone(UTC) if item.review_at else None,
        due=item.review_at is not None and item.review_at <= now,
        created_by=item.created_by,
        updated_by=item.updated_by,
        version=item.version,
        editable=editable,
        deletable=deletable,
        created_at=item.created_at.astimezone(UTC),
        updated_at=item.updated_at.astimezone(UTC),
    )


def _load_memory(
    db: Session, project_id: uuid.UUID, memory_id: uuid.UUID, *, lock: bool = False
) -> ProjectMemory:
    query = select(ProjectMemory).where(
        ProjectMemory.id == memory_id, ProjectMemory.project_id == project_id
    )
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise not_found("project memory")
    return item


def _load_decision(
    db: Session, project_id: uuid.UUID, decision_id: uuid.UUID, *, lock: bool = False
) -> Decision:
    query = select(Decision).where(
        Decision.id == decision_id, Decision.project_id == project_id
    )
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise not_found("decision")
    return item


def _reminder_conditions(now: datetime, horizon_days: int) -> list:
    """Past-due and near-due active decisions. The cutoff is inclusive (specs section 2.4)."""
    cutoff = now + timedelta(days=horizon_days)
    return [
        Decision.status.in_(REMINDER_STATUSES),
        Decision.review_at.is_not(None),
        Decision.review_at <= cutoff,
    ]


def project_memory_block(
    db: Session, project_id: uuid.UUID, *, cap: int = MEMORY_BLOCK_CHARS
) -> tuple[str, list[str]]:
    """A bounded ``<project_memory>`` block for Q&A, summaries and copilot (BRAIN-07).

    Reads only the named project's memories and decisions. Newest first, then the id as a
    deterministic tie-break. Returns the block and the ids that fit; empty means "send nothing".
    """
    candidates: list[tuple[datetime, str, uuid.UUID]] = []
    memories_query = select(ProjectMemory).where(ProjectMemory.project_id == project_id)
    for item in db.scalars(memories_query):
        candidates.append(
            (
                item.updated_at,
                f"[project-memory:{item.id}] {item.kind}: "
                f"{model.xml_text(item.title)} — {model.xml_text(item.body)}",
                item.id,
            )
        )
    decisions_query = select(Decision).where(Decision.project_id == project_id)
    for decision in db.scalars(decisions_query):
        candidates.append(
            (
                decision.updated_at,
                f"[project-memory:{decision.id}] decision: "
                f"{model.xml_text(decision.title)} — {model.xml_text(decision.decision)}",
                decision.id,
            )
        )
    if not candidates:
        return "", []
    candidates.sort(key=lambda item: (-item[0].timestamp(), str(item[2])))
    kept, truncated = bounded_prompt_lines([line for _at, line, _id in candidates], cap)
    used = [str(candidate[2]) for candidate in candidates[: len(kept)]]
    if truncated:
        kept = [*kept, TRUNCATED_MARK]
    if not kept:
        return "", used
    body = "\n".join(kept)
    return f"<project_memory>\n{body}\n</project_memory>", used


# --- Project memory ----------------------------------------------------------------------------


@router.get("/memories", response_model=ProjectMemoriesPage)
def list_memories(
    project_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectMemoriesPage:
    project, role = require_project(db, user, project_id, "viewer")
    total = (
        db.scalar(
            select(func.count())
            .select_from(ProjectMemory)
            .where(ProjectMemory.project_id == project.id)
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(ProjectMemory)
            .where(ProjectMemory.project_id == project.id)
            .order_by(ProjectMemory.created_at.desc(), ProjectMemory.id)
            .offset(offset)
            .limit(limit)
        )
    )
    return ProjectMemoriesPage(
        items=[_memory_out(project, role, item) for item in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/memories/context", response_model=ProjectMemoryContext)
def memory_context(
    project_id: uuid.UUID,
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectMemoryContext:
    """Bounded, ordered entries for an AI context.

    Deletion is hard, so every stored row is active; the only filter is the project scope.
    Prompt injection itself uses ``project_memory_block`` below."""
    project, role = require_project(db, user, project_id, "viewer")
    total = (
        db.scalar(
            select(func.count())
            .select_from(ProjectMemory)
            .where(ProjectMemory.project_id == project.id)
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(ProjectMemory)
            .where(ProjectMemory.project_id == project.id)
            .order_by(KIND_ORDER, ProjectMemory.updated_at.desc(), ProjectMemory.id)
            .limit(limit)
        )
    )
    return ProjectMemoryContext(
        items=[_memory_out(project, role, item) for item in rows],
        total=total,
        limit=limit,
    )


@router.post("/memories", response_model=ProjectMemoryOut, status_code=201)
def create_memory(
    project_id: uuid.UUID,
    payload: ProjectMemoryCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectMemoryOut:
    project, role = _writable(db, user, project_id)
    item = ProjectMemory(
        workspace_id=project.workspace_id,
        project_id=project.id,
        kind=payload.kind,
        title=payload.title,
        body=payload.body,
        source_refs=_refs_json(payload.source_refs),
        version=1,
        created_by=user.id,
        updated_by=user.id,
    )
    db.add(item)
    db.flush()
    sent = [name for name in MEMORY_FIELDS if name in payload.model_fields_set]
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
    return _memory_out(project, role, item)


@router.patch("/memories/{memory_id}", response_model=ProjectMemoryOut)
def update_memory(
    project_id: uuid.UUID,
    memory_id: uuid.UUID,
    payload: ProjectMemoryPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectMemoryOut:
    project, role = _writable(db, user, project_id)
    item = _load_memory(db, project_id, memory_id, lock=True)
    if item.version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the project memory changed since it was loaded",
            {"current_version": item.version},
        )
    values = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    changed: list[str] = []
    for name in MEMORY_FIELDS:
        if name not in values:
            continue
        if name == "source_refs":
            new_refs = _refs_json(payload.source_refs or [])
            if item.source_refs != new_refs:
                item.source_refs = new_refs
                changed.append(name)
            continue
        if getattr(item, name) != values[name]:
            setattr(item, name, values[name])
            changed.append(name)
    if not changed:
        return _memory_out(project, role, item)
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
    return _memory_out(project, role, item)


@router.delete("/memories/{memory_id}", status_code=204)
def delete_memory(
    project_id: uuid.UUID,
    memory_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    project, _ = _writable(db, user, project_id)
    item = _load_memory(db, project_id, memory_id, lock=True)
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


# --- Decisions and reminders -------------------------------------------------------------------


@router.get("/decisions", response_model=DecisionsPage)
def list_decisions(
    project_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DecisionsPage:
    project, role = require_project(db, user, project_id, "viewer")
    total = (
        db.scalar(
            select(func.count())
            .select_from(Decision)
            .where(Decision.project_id == project.id)
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(Decision)
            .where(Decision.project_id == project.id)
            .order_by(Decision.decided_at.desc(), Decision.created_at.desc(), Decision.id)
            .offset(offset)
            .limit(limit)
        )
    )
    now = datetime.now(UTC)
    return DecisionsPage(
        items=[_decision_out(project, role, item, now) for item in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/decisions/reminders", response_model=RemindersPage)
def project_reminders(
    project_id: uuid.UUID,
    horizon_days: int = Query(30, ge=0, le=365),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RemindersPage:
    project, role = require_project(db, user, project_id, "viewer")
    now = datetime.now(UTC)
    conditions = _reminder_conditions(now, horizon_days)
    conditions.append(Decision.project_id == project.id)
    total = (
        db.scalar(select(func.count()).select_from(Decision).where(*conditions)) or 0
    )
    rows = list(
        db.scalars(
            select(Decision)
            .where(*conditions)
            .order_by(Decision.review_at, Decision.created_at, Decision.id)
            .limit(limit)
        )
    )
    return RemindersPage(
        items=[_decision_out(project, role, item, now) for item in rows],
        total=total,
        now=now.astimezone(UTC),
        horizon_days=horizon_days,
    )


@router.post("/decisions", response_model=DecisionOut, status_code=201)
def create_decision(
    project_id: uuid.UUID,
    payload: DecisionCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DecisionOut:
    project, role = _writable(db, user, project_id)
    item = Decision(
        workspace_id=project.workspace_id,
        project_id=project.id,
        title=payload.title,
        decision=payload.decision,
        rationale=payload.rationale,
        alternatives=payload.alternatives,
        status=payload.status,
        decided_at=payload.decided_at or datetime.now(UTC),
        review_at=payload.review_at,
        version=1,
        created_by=user.id,
        updated_by=user.id,
    )
    db.add(item)
    db.flush()
    sent = [name for name in DECISION_FIELDS if name in payload.model_fields_set]
    events.record(
        db,
        event_type="decision.create",
        object_type="decision",
        object_id=item.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"changed": sent},
    )
    db.commit()
    db.refresh(item)
    return _decision_out(project, role, item, datetime.now(UTC))


@router.patch("/decisions/{decision_id}", response_model=DecisionOut)
def update_decision(
    project_id: uuid.UUID,
    decision_id: uuid.UUID,
    payload: DecisionPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DecisionOut:
    project, role = _writable(db, user, project_id)
    item = _load_decision(db, project_id, decision_id, lock=True)
    if item.version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the decision changed since it was loaded",
            {"current_version": item.version},
        )
    values = payload.model_dump(exclude_unset=True, exclude={"expected_version"})
    changed: list[str] = []
    for name in DECISION_FIELDS:
        if name not in values:
            continue
        if getattr(item, name) != values[name]:
            setattr(item, name, values[name])
            changed.append(name)
    now = datetime.now(UTC)
    if not changed:
        return _decision_out(project, role, item, now)
    item.version += 1
    item.updated_by = user.id
    events.record(
        db,
        event_type="decision.update",
        object_type="decision",
        object_id=item.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"changed": changed},
    )
    db.commit()
    db.refresh(item)
    return _decision_out(project, role, item, datetime.now(UTC))


@router.delete("/decisions/{decision_id}", status_code=204)
def delete_decision(
    project_id: uuid.UUID,
    decision_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    project, _ = _writable(db, user, project_id)
    item = _load_decision(db, project_id, decision_id, lock=True)
    events.record(
        db,
        event_type="decision.delete",
        object_type="decision",
        object_id=item.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
    )
    db.delete(item)
    db.commit()


@workspace_router.get("/reminders", response_model=WorkspaceRemindersPage)
def workspace_reminders(
    workspace_id: uuid.UUID,
    horizon_days: int = Query(30, ge=0, le=365),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> WorkspaceRemindersPage:
    role = require_workspace(db, user, workspace_id, "viewer")
    now = datetime.now(UTC)
    conditions = _reminder_conditions(now, horizon_days)
    conditions.extend(
        [Project.workspace_id == workspace_id, Project.status == "active"]
    )
    rows = list(
        db.execute(
            select(Decision, Project)
            .join(Project, Project.id == Decision.project_id)
            .where(*conditions)
            .order_by(Decision.review_at, Decision.created_at, Decision.id)
            .limit(limit)
        )
    )
    total = (
        db.scalar(
            select(func.count())
            .select_from(Decision)
            .join(Project, Project.id == Decision.project_id)
            .where(*conditions)
        )
        or 0
    )
    return WorkspaceRemindersPage(
        items=[
            WorkspaceReminderOut(
                **_decision_out(project, role, decision, now).model_dump(),
                project_name=project.name,
            )
            for decision, project in rows
        ],
        total=total,
        now=now.astimezone(UTC),
        horizon_days=horizon_days,
    )
