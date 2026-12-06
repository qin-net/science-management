"""Rule-derived next-step suggestions for the home page (specs/home-next-steps.md, HOME-09).

Every suggestion is computed from live workspace data; nothing is stored and no model is called.
The rules, thresholds, caps and ordering are documented in the spec and mirrored by tests.
"""

import uuid
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from researchos import reading, task_dependencies, writing_progress
from researchos.db import get_db
from researchos.models import (
    OPEN_TASK_STATUSES,
    Milestone,
    MilestoneVersion,
    Paper,
    PaperVersion,
    Project,
    SubmissionDeadline,
    Task,
    TaskDependency,
    User,
)
from researchos.schemas import NextStep, NextStepEvidence, NextSteps
from researchos.security import current_user, require_workspace

router = APIRouter(prefix="/workspaces", tags=["next-steps"])

# A panel, not a report: each rule contributes a few rows, in a fixed, explainable order.
TASK_CAP = 5
MILESTONE_CAP = 3
SUBMISSION_CAP = 3
WRITING_CAP = 3
READING_CAP = 2
CAPS = {
    "task": TASK_CAP,
    "milestone": MILESTONE_CAP,
    "submission": SUBMISSION_CAP,
    "writing": WRITING_CAP,
    "reading": READING_CAP,
}
# Open tasks due within this many days (today included) are "due soon"; earlier is overdue.
DUE_SOON_DAYS = 3
# Planned milestones due within this many days (today included) are upcoming; earlier is overdue.
MILESTONE_SOON_DAYS = 14
# Submission priority bands, measured from the server clock at read time.
SUBMISSION_HIGH_DAYS = 14
SUBMISSION_MEDIUM_DAYS = 30

PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}
KIND_RANK = {"task": 0, "milestone": 1, "submission": 2, "writing": 3, "reading": 4}
LATEST = datetime.max.replace(tzinfo=UTC)


@router.get("/{workspace_id}/next-steps", response_model=NextSteps)
def next_steps(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NextSteps:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = "private, no-store"
    now = datetime.now(UTC)
    today = now.date()

    # Archived projects are read-only history; their tasks, documents and papers are work no more.
    projects = list(
        db.scalars(
            select(Project)
            .where(Project.workspace_id == workspace_id)
            .order_by(Project.name, Project.id)
        )
    )
    active = {project.id: project for project in projects if project.status == "active"}
    if not active:
        return NextSteps(generated_at=now, today=today, items=[])

    ranked: list[tuple[NextStep, tuple]] = []
    ranked.extend(_tasks(db, workspace_id, active, today))
    ranked.extend(_milestones(db, workspace_id, active, today))
    ranked.extend(_submissions(db, workspace_id, active, now))
    ranked.extend(_writing(db, workspace_id, active))
    ranked.extend(_reading(db, workspace_id, active, user.id))
    return NextSteps(generated_at=now, today=today, items=_ranked_and_capped(ranked))


def _at(value: date | datetime | None) -> datetime:
    """Sort all anchors on one UTC timeline.

    Undated rows go after dated rows of the same priority.
    """
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=UTC)
    return LATEST


def _order(item: NextStep) -> tuple:
    return (
        PRIORITY_RANK[item.priority],
        _at(item.deadline_at if item.deadline_at is not None else item.due_date),
        KIND_RANK[item.kind],
        str(item.evidence[0].id) if item.evidence else "",
    )


def _ranked_and_capped(ranked: list[tuple[NextStep, tuple]]) -> list[NextStep]:
    """Sort once, then keep at most CAPS[kind] of each kind without disturbing that order."""
    ranked.sort(key=lambda pair: pair[1])
    used: Counter[str] = Counter()
    chosen: list[NextStep] = []
    for item, _ in ranked:
        if used[item.kind] >= CAPS[item.kind]:
            continue
        used[item.kind] += 1
        chosen.append(item)
    return chosen


def _tasks(
    db: Session, workspace_id: uuid.UUID, active: dict[uuid.UUID, Project], today: date
) -> list[tuple[NextStep, tuple]]:
    soon_end = today + timedelta(days=DUE_SOON_DAYS)
    prerequisite = aliased(Task)
    # The overview's "waiting" definition: an open task with at least one prerequisite not done.
    unfinished_prerequisite = (
        select(TaskDependency.task_id)
        .join(
            prerequisite,
            (prerequisite.id == TaskDependency.prerequisite_id)
            & (prerequisite.project_id == TaskDependency.project_id),
        )
        .where(
            TaskDependency.project_id == Task.project_id,
            TaskDependency.task_id == Task.id,
            prerequisite.status != "done",
        )
        .correlate(Task)
        .exists()
    )
    rows = db.execute(
        select(Task, unfinished_prerequisite.label("waiting"))
        .where(
            Task.workspace_id == workspace_id,
            Task.project_id.in_(list(active)),
            Task.status.in_(OPEN_TASK_STATUSES),
            or_(Task.due_date <= soon_end, unfinished_prerequisite),
        )
        .order_by(Task.id)
    ).all()
    dependencies = task_dependencies.references(db, [task for task, _ in rows])
    items: list[tuple[NextStep, tuple]] = []
    for task, waiting in rows:
        signals: list[str] = []
        parts: list[str] = []
        due = task.due_date
        if due is not None and due < today:
            signals.append("task.overdue")
            parts.append(
                f"期限 {due.isoformat()} 早于今天 {today.isoformat()}，已逾期 "
                f"{(today - due).days} 天"
            )
        elif due is not None and due <= soon_end:
            signals.append("task.due_soon")
            parts.append(f"期限 {due.isoformat()}，距今天还有 {(due - today).days} 天")
        evidence = [NextStepEvidence(kind="task", id=task.id, name=task.title, status=task.status)]
        unfinished = [ref for ref in dependencies.get(task.id, []) if ref.status != "done"]
        if waiting:
            signals.append("task.blocked")
            evidence.extend(
                NextStepEvidence(
                    kind="prerequisite", id=ref.id, name=ref.title, status=ref.status
                )
                for ref in unfinished
            )
            parts.append("前置任务尚未完成：" + "、".join(ref.title for ref in unfinished))
        if not signals:
            continue
        priority: Literal["high", "medium", "low"] = (
            "high" if ("task.overdue" in signals or waiting) else "medium"
        )
        item = NextStep(
            kind="task",
            priority=priority,
            signals=signals,
            title=task.title,
            rationale="；".join(parts) + "。",
            project_id=task.project_id,
            project_name=active[task.project_id].name,
            link=f"/projects/{task.project_id}",
            evidence=evidence,
            due_date=due,
        )
        items.append((item, _order(item)))
    return items


def _milestones(
    db: Session, workspace_id: uuid.UUID, active: dict[uuid.UUID, Project], today: date
) -> list[tuple[NextStep, tuple]]:
    soon_end = today + timedelta(days=MILESTONE_SOON_DAYS)
    rows = db.execute(
        select(Milestone, MilestoneVersion)
        .join(
            MilestoneVersion,
            (MilestoneVersion.milestone_id == Milestone.id)
            & (MilestoneVersion.version == Milestone.current_version),
        )
        .where(
            Milestone.project_id.in_(list(active)),
            MilestoneVersion.state == "planned",
            MilestoneVersion.due_date.is_not(None),
            MilestoneVersion.due_date <= soon_end,
        )
        .order_by(MilestoneVersion.due_date, Milestone.id)
    ).all()
    items: list[tuple[NextStep, tuple]] = []
    for milestone, revision in rows:
        overdue = revision.due_date is not None and revision.due_date < today
        signals = ["milestone.overdue" if overdue else "milestone.upcoming"]
        if revision.due_date is None:
            continue
        if overdue:
            rationale = (
                f"待验收里程碑「{revision.title}」目标日期 {revision.due_date.isoformat()} "
                f"早于今天，已逾期 {(today - revision.due_date).days} 天。"
            )
            priority: Literal["high", "medium", "low"] = "high"
        else:
            rationale = (
                f"待验收里程碑「{revision.title}」目标日期 {revision.due_date.isoformat()}，"
                f"距今天还有 {(revision.due_date - today).days} 天。"
            )
            priority = "medium"
        item = NextStep(
            kind="milestone",
            priority=priority,
            signals=signals,
            title=revision.title,
            rationale=rationale,
            project_id=milestone.project_id,
            project_name=active[milestone.project_id].name,
            link=f"/projects/{milestone.project_id}#milestones",
            evidence=[
                NextStepEvidence(
                    kind="milestone", id=milestone.id, name=revision.title, status=revision.state
                ),
                NextStepEvidence(
                    kind="project",
                    id=milestone.project_id,
                    name=active[milestone.project_id].name,
                ),
            ],
            due_date=revision.due_date,
        )
        items.append((item, _order(item)))
    return items


def _submissions(
    db: Session, workspace_id: uuid.UUID, active: dict[uuid.UUID, Project], now: datetime
) -> list[tuple[NextStep, tuple]]:
    # The nearest future submission per project: later ones are not the next step yet.
    rows = db.scalars(
        select(SubmissionDeadline)
        .where(
            SubmissionDeadline.workspace_id == workspace_id,
            SubmissionDeadline.project_id.in_(list(active)),
            SubmissionDeadline.deadline_at >= now,
        )
        .order_by(
            SubmissionDeadline.deadline_at,
            SubmissionDeadline.created_at,
            SubmissionDeadline.id,
        )
    ).all()
    nearest: dict[uuid.UUID, SubmissionDeadline] = {}
    for row in rows:
        nearest.setdefault(row.project_id, row)
    items: list[tuple[NextStep, tuple]] = []
    for project_id, submission in nearest.items():
        days = int((submission.deadline_at - now).total_seconds() // 86400)
        if days <= SUBMISSION_HIGH_DAYS:
            priority: Literal["high", "medium", "low"] = "high"
        elif days <= SUBMISSION_MEDIUM_DAYS:
            priority = "medium"
        else:
            priority = "low"
        item = NextStep(
            kind="submission",
            priority=priority,
            signals=["submission.nearest"],
            title=submission.venue,
            rationale=(
                f"项目最近的投稿目标「{submission.venue}」截止于 "
                f"{submission.deadline_at.astimezone(UTC).isoformat()}，还有约 {days} 天；"
                f"日期来源：{submission.date_source}。"
            ),
            project_id=project_id,
            project_name=active[project_id].name,
            link=f"/projects/{project_id}",
            evidence=[
                NextStepEvidence(
                    kind="submission", id=submission.id, name=submission.venue
                ),
                NextStepEvidence(kind="project", id=project_id, name=active[project_id].name),
            ],
            deadline_at=submission.deadline_at.astimezone(UTC),
        )
        items.append((item, _order(item)))
    return items


def _writing(
    db: Session, workspace_id: uuid.UUID, active: dict[uuid.UUID, Project]
) -> list[tuple[NextStep, tuple]]:
    progress = writing_progress.by_project(db, workspace_id)
    items: list[tuple[NextStep, tuple]] = []
    for project_id, project in active.items():
        card = progress.get(project_id)
        if card is None or card.manuscripts == 0:
            continue
        unconfirmed = max(0, card.chapters - card.confirmed_chapters)
        signals: list[str] = []
        parts: list[str] = []
        if unconfirmed:
            signals.append("writing.unconfirmed_chapters")
            parts.append(
                f"已确认章节 {card.confirmed_chapters} / {card.chapters}，"
                f"{unconfirmed} 章仍待确认"
            )
        if card.outline_only:
            signals.append("writing.outline_only")
            parts.append(f"{card.outline_only} 份稿件只有大纲，还没有正文")
        if card.unknown:
            signals.append("writing.unknown_version")
            parts.append(f"{card.unknown} 份稿件版本无法识别写作进度")
        if not signals:
            continue
        priority: Literal["high", "medium", "low"] = (
            "medium" if (unconfirmed or card.outline_only) else "low"
        )
        item = NextStep(
            kind="writing",
            priority=priority,
            signals=signals,
            title=f"{project.name}：写作进度待推进",
            rationale="；".join(parts) + "。",
            project_id=project_id,
            project_name=project.name,
            link=f"/projects/{project_id}#project-questions",
            evidence=[NextStepEvidence(kind="project", id=project_id, name=project.name)],
        )
        items.append((item, _order(item)))
    return items


def _reading(
    db: Session, workspace_id: uuid.UUID, active: dict[uuid.UUID, Project], user_id: uuid.UUID
) -> list[tuple[NextStep, tuple]]:
    coverage = reading.coverage_by_project(db, workspace_id, user_id)
    unparsed = dict(
        db.execute(
            select(Paper.project_id, func.count())
            .join(PaperVersion, PaperVersion.id == Paper.current_version_id)
            .where(
                Paper.workspace_id == workspace_id,
                PaperVersion.workspace_id == workspace_id,
                Paper.project_id.in_(list(active)),
                PaperVersion.current_parse_job_id.is_(None),
            )
            .group_by(Paper.project_id)
        ).all()
    )
    items: list[tuple[NextStep, tuple]] = []
    for project_id, project in active.items():
        current = coverage.get(project_id)
        unread = (
            max(0, current.current_versions - current.read_versions) if current is not None else 0
        )
        unparsed_count = unparsed.get(project_id, 0)
        if not unread and not unparsed_count:
            continue
        signals: list[str] = []
        parts: list[str] = []
        if unread:
            signals.append("reading.unread")
            parts.append(f"当前 PDF 中还有 {unread} 个版本没有标记为已读")
        if unparsed_count:
            signals.append("reading.unparsed")
            parts.append(f"{unparsed_count} 篇文献的当前版本尚未完成解析")
        item = NextStep(
            kind="reading",
            priority="medium" if unparsed_count else "low",
            signals=signals,
            title=f"{project.name}：文献待读或待解析",
            rationale="；".join(parts) + "。",
            project_id=project_id,
            project_name=project.name,
            link=f"/projects/{project_id}#project-papers",
            evidence=[NextStepEvidence(kind="project", id=project_id, name=project.name)],
        )
        items.append((item, _order(item)))
    return items
