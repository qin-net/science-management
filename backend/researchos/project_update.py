"""Validated `project.update` writes (AUDIT-07, specs/project-update-tool.md).

Direct actions (summary/description, derived statistics, authorized task creation) run in the
caller's transaction. Restricted actions (goal, paid experiment, sharing, archive, delete) never
execute here: they become a pending confirmation proposal. Every applied change writes one
`project.update_applied` event with the operator, optional source event and bounded before/after
values. No request header, cookie or credential is copied into an event or proposal.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import events
from researchos.errors import ApiError
from researchos.models import (
    ExperimentRun,
    Meeting,
    Milestone,
    Paper,
    Project,
    ProjectUpdateProposal,
    ProjectUpdateSettings,
    ProjectUpdateTaskRequest,
    ResearchEvent,
    ResearchQuestion,
    Task,
    User,
    WorkspaceMember,
)
from researchos.schemas import (
    RESTRICTED_POLICY_ACTIONS,
    PaidExperimentIn,
    ProjectUpdateIn,
    ProjectUpdateTaskIn,
)

DIRECT_ACTIONS = {"update_summary", "refresh_statistics", "create_tasks"}
RESTRICTED_ACTIONS = {
    "update_goal",
    "start_paid_experiment",
    "widen_sharing",
    "archive_project",
    "delete_project",
}

# Public action -> policy category. The policy list uses the short names from §20.3.
ACTION_CATEGORY = {
    "update_goal": "goal",
    "start_paid_experiment": "paid_experiment",
    "widen_sharing": "sharing",
    "archive_project": "archive",
    "delete_project": "delete",
}

DEFAULT_POLICY: dict[str, Any] = {
    "auto_summary": True,
    # Conservative: creating tasks from an agent update needs an explicit opt-in. Until then the
    # request becomes a pending proposal instead of silently adding work to the board.
    "auto_tasks": False,
    "require_confirmation": list(RESTRICTED_POLICY_ACTIONS),
}

PROPOSAL_LIFETIME = timedelta(days=7)
MAX_EVENT_VALUE = 500
MAX_EVENT_ITEMS = 20

# Obvious credentials must never be stored in an event, proposal or project field. This is a
# guardrail, not a substitute for a secret scanner.
SECRET_RE = re.compile(
    r"(-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
    r"|\bsk-[A-Za-z0-9_-]{16,}"
    r"|\bghp_[A-Za-z0-9]{20,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bBearer\s+[A-Za-z0-9._~+/-]{20,})"
)

TASK_STATUSES = ("todo", "doing", "blocked", "done", "cancelled")


def now_utc() -> datetime:
    return datetime.now(UTC)


def default_policy() -> dict:
    """A fresh copy, so a caller cannot mutate the module-level default."""
    return {
        "auto_summary": DEFAULT_POLICY["auto_summary"],
        "auto_tasks": DEFAULT_POLICY["auto_tasks"],
        "require_confirmation": list(DEFAULT_POLICY["require_confirmation"]),
    }


def effective_policy(settings: ProjectUpdateSettings | None) -> dict:
    """Merge a stored policy with the conservative defaults.

    A stored list that lost a restricted category is repaired to include it: the API validates
    writes, but old or manually edited rows must still never auto-execute a restricted action.
    """
    policy = default_policy()
    if settings is None or not isinstance(settings.update_policy, dict):
        return policy
    stored = settings.update_policy
    if isinstance(stored.get("auto_summary"), bool):
        policy["auto_summary"] = stored["auto_summary"]
    if isinstance(stored.get("auto_tasks"), bool):
        policy["auto_tasks"] = stored["auto_tasks"]
    stored_confirmation = stored.get("require_confirmation")
    if isinstance(stored_confirmation, list):
        chosen = {item for item in stored_confirmation if isinstance(item, str)}
        policy["require_confirmation"] = [
            name for name in RESTRICTED_POLICY_ACTIONS if name in chosen
        ]
    return policy


def canonical_policy(
    *, auto_summary: bool, auto_tasks: bool, require_confirmation: Sequence[str]
) -> dict:
    chosen = set(require_confirmation) | set(RESTRICTED_POLICY_ACTIONS)
    return {
        "auto_summary": auto_summary,
        "auto_tasks": auto_tasks,
        "require_confirmation": [name for name in RESTRICTED_POLICY_ACTIONS if name in chosen],
    }


def ensure_active(project: Project) -> None:
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")


def check_version(project: Project, expected_version: int) -> None:
    if project.version != expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the project changed since it was loaded",
            {"current_version": project.version},
        )


def assert_safe(field: str, value) -> None:
    if isinstance(value, str) and SECRET_RE.search(value):
        raise ApiError(
            422,
            "restricted_content",
            "the value looks like a credential and was not stored",
            {"field": field},
        )
    if isinstance(value, list):
        for item in value:
            assert_safe(field, item)
    elif isinstance(value, dict):
        for item in value.values():
            assert_safe(field, item)


def bounded(value):
    """Bound event payload values without echoing more than a short excerpt."""
    if isinstance(value, str):
        return value[:MAX_EVENT_VALUE]
    if isinstance(value, list):
        return [bounded(item) for item in value[:MAX_EVENT_ITEMS]]
    if isinstance(value, dict):
        return {
            str(key)[:64]: bounded(item)
            for key, item in list(value.items())[:MAX_EVENT_ITEMS]
        }
    return value


def _change(before: str | None, after: str | None) -> dict:
    return {"before": bounded(before), "after": bounded(after)}


def read_settings(db: Session, project: Project) -> ProjectUpdateSettings | None:
    return db.scalar(
        select(ProjectUpdateSettings).where(ProjectUpdateSettings.project_id == project.id)
    )


def ensure_settings(
    db: Session, project: Project, user: User, *, lock: bool = False
) -> ProjectUpdateSettings:
    query = select(ProjectUpdateSettings).where(
        ProjectUpdateSettings.project_id == project.id
    )
    settings = db.scalar(query.with_for_update() if lock else query)
    if settings is None:
        settings = ProjectUpdateSettings(
            project_id=project.id,
            summary="",
            description="",
            update_policy=default_policy(),
            version=1,
            created_by=user.id,
            updated_by=user.id,
        )
        db.add(settings)
        db.flush()
    return settings


def resolve_source_event(
    db: Session, project: Project, source_event_id: uuid.UUID | None
) -> ResearchEvent | None:
    if source_event_id is None:
        return None
    source = db.get(ResearchEvent, source_event_id)
    if source is None or source.project_id != project.id:
        raise ApiError(
            422,
            "invalid_source_event",
            "the source event is not part of this project",
        )
    return source


def requires_confirmation(action: str, policy: dict) -> bool:
    if action in RESTRICTED_ACTIONS:
        return True
    if action == "update_summary":
        return not policy["auto_summary"]
    if action == "create_tasks":
        return not policy["auto_tasks"]
    return False


def action_fields(request: ProjectUpdateIn) -> dict:
    """The JSON-safe subset a proposal stores and a confirmation replays."""
    if request.action == "update_summary":
        fields = {}
        if request.summary is not None:
            fields["summary"] = request.summary
        if request.description is not None:
            fields["description"] = request.description
        return fields
    if request.action == "create_tasks":
        return {
            "tasks": [
                task.model_dump(mode="json", exclude_none=True) for task in request.tasks
            ]
        }
    if request.action == "update_goal":
        return {"goal": request.goal}
    if request.action == "start_paid_experiment":
        assert request.experiment is not None
        return {"experiment": request.experiment.model_dump(mode="json")}
    if request.action == "widen_sharing":
        return {"sharing_scope": request.sharing_scope}
    return {}


def _proposal_evidence(
    source: ResearchEvent | None, note: str | None, base_version: int
) -> dict:
    evidence: dict = {"base_project_version": base_version}
    if source is not None:
        evidence["source_event_id"] = str(source.id)
        evidence["source_event_type"] = source.event_type
    if note:
        evidence["note"] = note
    return evidence


def create_proposal(
    db: Session,
    project: Project,
    user: User,
    request: ProjectUpdateIn,
    source: ResearchEvent | None,
    at: datetime,
) -> ProjectUpdateProposal:
    fields = action_fields(request)
    assert_safe("proposed_fields", fields)
    assert_safe("note", request.note)
    proposal = ProjectUpdateProposal(
        workspace_id=project.workspace_id,
        project_id=project.id,
        action=request.action,
        status="pending_confirmation",
        proposed_fields=fields,
        evidence=_proposal_evidence(source, request.note, project.version),
        source_event_id=source.id if source is not None else None,
        requested_by=user.id,
        expires_at=at + PROPOSAL_LIFETIME,
    )
    db.add(proposal)
    db.flush()
    _record(
        db,
        project,
        user,
        event_type="project.update_proposed",
        payload={
            "action": request.action,
            "proposal_id": str(proposal.id),
            "source_event_id": str(source.id) if source is not None else None,
            "project_version": project.version,
            "expires_at": proposal.expires_at.isoformat(),
        },
    )
    return proposal


def _record(
    db: Session,
    project: Project,
    user: User,
    *,
    event_type: str,
    payload: dict,
    actor_id: uuid.UUID | None = None,
) -> ResearchEvent:
    return events.record(
        db,
        event_type=event_type,
        object_type="project",
        object_id=project.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id if actor_id is None else actor_id,
        payload=bounded(payload),
    )


def _statistics(db: Session, project: Project) -> dict:
    """Derived counters only; nothing here changes a project field."""
    task_counts = dict(
        db.execute(
            select(Task.status, func.count())
            .where(Task.project_id == project.id)
            .group_by(Task.status)
        ).all()
    )
    return {
        "papers": db.scalar(
            select(func.count()).select_from(Paper).where(Paper.project_id == project.id)
        ),
        "tasks": {status: int(task_counts.get(status, 0)) for status in TASK_STATUSES},
        "milestones": db.scalar(
            select(func.count())
            .select_from(Milestone)
            .where(Milestone.project_id == project.id)
        ),
        "meetings": db.scalar(
            select(func.count()).select_from(Meeting).where(Meeting.project_id == project.id)
        ),
        "experiment_runs": db.scalar(
            select(func.count())
            .select_from(ExperimentRun)
            .where(ExperimentRun.project_id == project.id)
        ),
        "research_questions": db.scalar(
            select(func.count())
            .select_from(ResearchQuestion)
            .where(ResearchQuestion.project_id == project.id)
        ),
    }


def _check_assignee(db: Session, project: Project, user_id: uuid.UUID | None) -> None:
    if user_id is None:
        return
    found = db.scalar(
        select(WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == project.workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    if found is None:
        raise ApiError(422, "invalid_assignee", "the assignee is not a member of this workspace")


def _create_tasks(
    db: Session,
    project: Project,
    user: User,
    raw_tasks: list[dict],
    *,
    source_present: bool,
) -> list[dict]:
    results: list[dict] = []
    for raw in raw_tasks:
        # Revalidate on replay: a proposal's stored JSON is not trusted more than a request.
        try:
            task_in = ProjectUpdateTaskIn.model_validate(raw)
        except ValidationError as exc:
            raise ApiError(
                422,
                "invalid_proposal_fields",
                "the stored task proposal is no longer valid",
                {"errors": exc.error_count()},
            ) from exc
        assert_safe("tasks", task_in.model_dump(mode="json"))
        _check_assignee(db, project, task_in.assignee_id)
        existing = db.scalar(
            select(ProjectUpdateTaskRequest)
            .where(
                ProjectUpdateTaskRequest.project_id == project.id,
                ProjectUpdateTaskRequest.idempotency_key == task_in.idempotency_key,
            )
            .with_for_update()
        )
        if existing is not None:
            task = db.get(Task, existing.task_id)
            if task is not None:
                results.append(
                    {
                        "idempotency_key": task_in.idempotency_key,
                        "task_id": task.id,
                        "title": task.title,
                        "created": False,
                    }
                )
                continue
        task = Task(
            workspace_id=project.workspace_id,
            project_id=project.id,
            title=task_in.title,
            description=task_in.description,
            status="todo",
            priority=task_in.priority,
            start_date=task_in.start_date,
            due_date=task_in.due_date,
            assignee_id=task_in.assignee_id,
            origin="ai_draft" if source_present else "user",
            created_by=user.id,
            version=1,
        )
        db.add(task)
        db.flush()
        db.add(
            ProjectUpdateTaskRequest(
                project_id=project.id,
                idempotency_key=task_in.idempotency_key,
                task_id=task.id,
                created_by=user.id,
            )
        )
        db.flush()
        results.append(
            {
                "idempotency_key": task_in.idempotency_key,
                "task_id": task.id,
                "title": task.title,
                "created": True,
            }
        )
    return results


def _apply(
    db: Session,
    project: Project,
    user: User,
    action: str,
    fields: dict,
    *,
    source_event_id: uuid.UUID | None,
    event_type: str,
    proposal_id: uuid.UUID | None,
    at: datetime,
) -> dict:
    changes: dict[str, dict] = {}
    statistics = None
    task_results: list[dict] = []
    applied = True
    effect_zh: str | None = None

    if action == "update_summary":
        assert_safe("summary", fields.get("summary"))
        assert_safe("description", fields.get("description"))
        settings = ensure_settings(db, project, user, lock=True)
        for name in ("summary", "description"):
            if name in fields:
                before = getattr(settings, name)
                after = fields[name]
                if before != after:
                    setattr(settings, name, after)
                    changes[name] = _change(before, after)
        settings.updated_by = user.id
        settings.version += 1
        project.version += 1
    elif action == "refresh_statistics":
        statistics = _statistics(db, project)
    elif action == "create_tasks":
        existing_count = db.scalar(
            select(func.count()).select_from(Task).where(Task.project_id == project.id)
        )
        assert existing_count is not None
        task_results = _create_tasks(
            db, project, user, fields.get("tasks", []), source_present=source_event_id is not None
        )
        created = sum(1 for item in task_results if item["created"])
        if created:
            project.version += 1
        changes["tasks"] = _change(
            str(int(existing_count)), str(int(existing_count) + created)
        )
    elif action == "update_goal":
        goal = fields.get("goal")
        assert_safe("goal", goal)
        if not isinstance(goal, str) or not goal:
            raise ApiError(422, "invalid_goal", "the goal cannot be empty")
        changes["goal"] = _change(project.goal, goal)
        project.goal = goal
        project.version += 1
    elif action == "archive_project":
        if project.status == "archived":
            raise ApiError(409, "project_archived", "archived projects are read-only")
        changes["status"] = _change(project.status, "archived")
        project.status = "archived"
        project.version += 1
    elif action == "start_paid_experiment":
        try:
            experiment = PaidExperimentIn.model_validate(fields.get("experiment") or {})
        except ValidationError as exc:
            raise ApiError(
                422,
                "invalid_proposal_fields",
                "the stored experiment proposal is no longer valid",
                {"errors": exc.error_count()},
            ) from exc
        assert_safe("experiment", experiment.model_dump(mode="json"))
        applied = False
        effect_zh = (
            "已校验实验参数，但本版本不发起任何付费调用，也未创建实验运行。"
        )
    elif action == "widen_sharing":
        scope = fields.get("sharing_scope")
        if scope not in {"workspace", "project_team"}:
            raise ApiError(422, "invalid_sharing_scope", "the sharing scope is invalid")
        applied = False
        effect_zh = (
            "已记录扩大共享范围的请求，但本版本没有实现对外共享，权限没有改变。"
        )
    elif action == "delete_project":
        applied = False
        effect_zh = (
            "已记录删除请求，但本版本不提供项目删除，项目与资料仍然保留。"
        )
    else:  # pragma: no cover - the request and CHECK constraint already reject this
        raise ApiError(422, "unknown_action", "unknown project update action")

    payload: dict = {
        "action": action,
        "source_event_id": str(source_event_id) if source_event_id is not None else None,
        "proposal_id": str(proposal_id) if proposal_id is not None else None,
        "project_version": project.version,
        "applied": applied,
        "changes": changes,
    }
    if statistics is not None:
        payload["statistics"] = statistics
    if task_results:
        payload["tasks"] = [
            {
                "task_id": str(item["task_id"]),
                "title": item["title"],
                "created": item["created"],
            }
            for item in task_results
        ]
    if effect_zh:
        payload["effect_zh"] = effect_zh
    _record(db, project, user, event_type=event_type, payload=payload)
    return {
        "applied": applied,
        "changes": changes,
        "statistics": statistics,
        "tasks": task_results,
        "effect_zh": effect_zh,
        "now": at,
    }


def apply_direct(
    db: Session,
    project: Project,
    user: User,
    request: ProjectUpdateIn,
    source: ResearchEvent | None,
    at: datetime,
) -> dict:
    return _apply(
        db,
        project,
        user,
        request.action,
        action_fields(request),
        source_event_id=source.id if source is not None else None,
        event_type="project.update_applied",
        proposal_id=None,
        at=at,
    )


def proposal_is_expired(proposal: ProjectUpdateProposal, at: datetime) -> bool:
    return proposal.status == "pending_confirmation" and proposal.expires_at <= at


def confirm_proposal(
    db: Session, project: Project, user: User, proposal: ProjectUpdateProposal, at: datetime
) -> dict:
    if proposal.status != "pending_confirmation":
        raise ApiError(
            409, "proposal_not_pending", "only a pending proposal can be confirmed"
        )
    if proposal_is_expired(proposal, at):
        proposal.status = "expired"
        proposal.decided_at = at
        proposal.decision_reason = "expired before confirmation"
        raise ApiError(409, "proposal_expired", "the proposal expired; request a new one")
    result = _apply(
        db,
        project,
        user,
        proposal.action,
        proposal.proposed_fields or {},
        source_event_id=proposal.source_event_id,
        event_type="project.update_confirmed",
        proposal_id=proposal.id,
        at=at,
    )
    proposal.status = "confirmed"
    proposal.decided_by = user.id
    proposal.decided_at = at
    proposal.result = {
        "applied": result["applied"],
        "changes": result["changes"],
        "tasks": [
            {
                "task_id": str(item["task_id"]),
                "title": item["title"],
                "created": item["created"],
            }
            for item in result["tasks"]
        ],
        "statistics": result["statistics"],
        "effect_zh": result["effect_zh"],
    }
    return result


def reject_proposal(
    db: Session,
    project: Project,
    user: User,
    proposal: ProjectUpdateProposal,
    reason: str | None,
    at: datetime,
) -> None:
    if proposal.status != "pending_confirmation":
        raise ApiError(409, "proposal_not_pending", "only a pending proposal can be rejected")
    if proposal_is_expired(proposal, at):
        proposal.status = "expired"
        proposal.decided_at = at
        proposal.decision_reason = "expired before rejection"
        raise ApiError(409, "proposal_expired", "the proposal already expired")
    proposal.status = "rejected"
    proposal.decided_by = user.id
    proposal.decided_at = at
    proposal.decision_reason = reason
    _record(
        db,
        project,
        user,
        event_type="project.update_rejected",
        payload={
            "action": proposal.action,
            "proposal_id": str(proposal.id),
            "reason": reason,
        },
    )


def update_policy(
    db: Session,
    project: Project,
    user: User,
    *,
    auto_summary: bool,
    auto_tasks: bool,
    require_confirmation: Sequence[str],
    at: datetime,
) -> dict:
    settings = ensure_settings(db, project, user, lock=True)
    before = effective_policy(settings)
    after = canonical_policy(
        auto_summary=auto_summary,
        auto_tasks=auto_tasks,
        require_confirmation=require_confirmation,
    )
    # The endpoint schema already rejects removing a restricted category; this is the server-side
    # invariant for any future caller. A restricted action is never auto-enabled by this API.
    if set(after["require_confirmation"]) != set(RESTRICTED_POLICY_ACTIONS):
        raise ApiError(
            422,
            "policy_widening_denied",
            "restricted actions must always require confirmation",
        )
    settings.update_policy = after
    settings.updated_by = user.id
    settings.version += 1
    project.version += 1
    _record(
        db,
        project,
        user,
        event_type="project.update_policy_changed",
        payload={"before": before, "after": after, "project_version": project.version},
    )
    return after


def proposal_status(proposal: ProjectUpdateProposal, at: datetime) -> str:
    if proposal_is_expired(proposal, at):
        return "expired"
    return proposal.status


def render_proposal(
    proposal: ProjectUpdateProposal,
    at: datetime,
    names: dict[uuid.UUID, str] | None = None,
) -> dict:
    names = names or {}
    result = proposal.result or {}
    applied = bool(result.get("applied")) if proposal.status == "confirmed" else False
    return {
        "id": proposal.id,
        "project_id": proposal.project_id,
        "action": proposal.action,
        "status": proposal_status(proposal, at),
        "proposed_fields": proposal.proposed_fields or {},
        "evidence": proposal.evidence or {},
        "source_event_id": proposal.source_event_id,
        "requested_by": proposal.requested_by,
        "requested_by_name": names.get(proposal.requested_by),
        "expires_at": proposal.expires_at,
        "created_at": proposal.created_at,
        "decided_by": proposal.decided_by,
        "decided_by_name": names.get(proposal.decided_by) if proposal.decided_by else None,
        "decided_at": proposal.decided_at,
        "decision_reason": proposal.decision_reason,
        "result": result,
        "applied": applied,
        "effect_zh": result.get("effect_zh"),
    }
