"""Deterministic project progress statistics and risk rules (specs/project-analytics.md).

All numbers come from rows already in the database. The response is computed from one
server clock reading (`generated_at`) and its UTC date; nothing is cached and no model is used.
"""

import re
import uuid
from datetime import UTC, date, datetime
from typing import Literal, NamedTuple

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, aliased

from researchos.db import get_db
from researchos.models import (
    OPEN_TASK_STATUSES,
    TASK_STATUSES,
    ExperimentArtifact,
    ExperimentRun,
    Milestone,
    MilestoneVersion,
    Paper,
    PaperVersion,
    SubmissionDeadline,
    Task,
    TaskDependency,
    User,
)
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}/analytics", tags=["analytics"])

EXAMPLE_LIMIT = 5
DUE_SOON_DAYS = 14
SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}

# PROJ-08: deterministic duplicate-title detection. No embeddings, no external calls.
DUPLICATE_PAPER_LIMIT = 200
DUPLICATE_JACCARD_PERCENT = 80  # Jaccard >= 0.80 means intersection * 100 >= union * 80.
DUPLICATE_MIN_TOKENS = 3

# PROJ-08: documented storage quota for the deterministic resource rule. Paper versions and
# experiment artifacts already carry size_bytes, so the rule uses those real columns.
STORAGE_QUOTA_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
STORAGE_WARNING_PERCENT = 90


class AnalyticsTasks(BaseModel):
    todo: int
    doing: int
    blocked: int
    done: int
    cancelled: int
    open: int
    overdue: int
    blocked_count: int
    waiting_prerequisite: int
    cancelled_prerequisite: int
    completed_tasks: int
    eligible_tasks: int
    percent: int | None
    empty_reason: Literal["no_tasks", "all_cancelled"] | None


class AnalyticsMilestones(BaseModel):
    planned: int
    accepted: int
    archived: int
    overdue: int
    empty_reason: Literal["no_milestones"] | None


class AnalyticsSubmissionItem(BaseModel):
    id: uuid.UUID
    venue: str
    deadline_at: datetime
    days_left: int
    timezone: str
    date_source: str


class AnalyticsSubmission(BaseModel):
    upcoming: AnalyticsSubmissionItem | None
    empty_reason: Literal["no_upcoming_submission"] | None


class AnalyticsRunExample(BaseModel):
    id: uuid.UUID
    name: str
    outcome: Literal["completed", "failed"]
    created_at: datetime


class AnalyticsExperiments(BaseModel):
    completed: int
    failed: int
    total: int
    # Immutable records, no time filter: every run registered for this project.
    window: Literal["all_recorded"]
    example_limit: int
    latest: list[AnalyticsRunExample]
    empty_reason: Literal["no_runs"] | None


class AnalyticsRiskExample(BaseModel):
    id: uuid.UUID
    name: str


class AnalyticsRisk(BaseModel):
    id: str
    severity: Literal["critical", "warning", "info"]
    count: int
    message_zh: str
    examples: list[AnalyticsRiskExample]


class ProjectAnalytics(BaseModel):
    project_id: uuid.UUID
    project_status: str
    read_only: bool
    generated_at: datetime
    today: date
    tasks: AnalyticsTasks
    milestones: AnalyticsMilestones
    submission: AnalyticsSubmission
    experiments: AnalyticsExperiments
    risks: list[AnalyticsRisk]
    risks_empty_reason: Literal["no_risks"] | None


class TaskFacts(NamedTuple):
    stats: AnalyticsTasks
    overdue_examples: list[AnalyticsRiskExample]
    blocked_examples: list[AnalyticsRiskExample]
    cancelled_prerequisite_examples: list[AnalyticsRiskExample]
    cancelled_examples: list[AnalyticsRiskExample]


def _days_left(deadline_at: datetime, today: date) -> int:
    """Whole UTC calendar days until the deadline; the server's date is authoritative."""
    return (deadline_at.astimezone(UTC).date() - today).days


def _task_query(project_id: uuid.UUID):
    """Task rows plus both dependency flags, correlated so one statement answers everything."""
    prerequisite = aliased(Task)

    def prerequisite_exists(condition):
        return (
            select(TaskDependency.task_id)
            .join(
                prerequisite,
                and_(
                    prerequisite.id == TaskDependency.prerequisite_id,
                    prerequisite.project_id == TaskDependency.project_id,
                ),
            )
            .where(
                TaskDependency.project_id == project_id,
                TaskDependency.task_id == Task.id,
                condition,
            )
            .correlate(Task)
            .exists()
        )

    return (
        select(
            Task.id,
            Task.title,
            Task.status,
            Task.due_date,
            Task.created_at,
            prerequisite_exists(prerequisite.status != "done").label(
                "has_unfinished_prerequisite"
            ),
            prerequisite_exists(prerequisite.status == "cancelled").label(
                "has_cancelled_prerequisite"
            ),
        )
        .where(Task.project_id == project_id)
        .order_by(Task.created_at.desc(), Task.id)
    )


def _task_facts(project_id: uuid.UUID, today: date, db: Session) -> TaskFacts:
    """One read of the project's task rows, so counts and examples describe one snapshot."""
    rows = db.execute(_task_query(project_id)).all()

    counts = {status: 0 for status in TASK_STATUSES}
    for row in rows:
        counts[row.status] += 1
    open_count = sum(counts[status] for status in OPEN_TASK_STATUSES)
    # The overview treats every prerequisite that is not done as still unmet, so a task with
    # one done and one unfinished prerequisite is still waiting.
    waiting = [
        row
        for row in rows
        if row.status in OPEN_TASK_STATUSES and row.has_unfinished_prerequisite
    ]
    cancelled_waiting = [
        row
        for row in rows
        if row.status in OPEN_TASK_STATUSES and row.has_cancelled_prerequisite
    ]
    overdue = [
        row
        for row in rows
        if row.status in OPEN_TASK_STATUSES
        and row.due_date is not None
        and row.due_date < today
    ]
    overdue.sort(key=lambda row: (row.due_date, str(row.id)))
    blocked = [row for row in rows if row.status == "blocked"]
    cancelled = [row for row in rows if row.status == "cancelled"]

    done = counts["done"]
    eligible = done + open_count
    stats = AnalyticsTasks(
        **counts,
        open=open_count,
        overdue=len(overdue),
        blocked_count=counts["blocked"],
        waiting_prerequisite=len(waiting),
        cancelled_prerequisite=len(cancelled_waiting),
        completed_tasks=done,
        eligible_tasks=eligible,
        percent=done * 100 // eligible if eligible else None,
        empty_reason=(
            None if eligible else ("all_cancelled" if counts["cancelled"] else "no_tasks")
        ),
    )
    return TaskFacts(
        stats=stats,
        overdue_examples=_examples(overdue),
        blocked_examples=_examples(blocked),
        cancelled_prerequisite_examples=_examples(cancelled_waiting),
        cancelled_examples=_examples(cancelled),
    )


def _examples(rows: list) -> list[AnalyticsRiskExample]:
    return [
        AnalyticsRiskExample(id=row.id, name=row.title)
        for row in rows[:EXAMPLE_LIMIT]
    ]


def _title_tokens(title: str) -> set[str]:
    """Lowercased word tokens; punctuation and spacing do not create a match by themselves."""
    return set(re.findall(r"\w+", title.casefold()))


def _duplicate_research(db: Session, project_id: uuid.UUID) -> AnalyticsRisk | None:
    """Pairwise normalized-title Jaccard over at most the documented number of papers.

    This is a lexical fact, not a semantic judgement: it only says that two stored titles share
    enough normalized tokens that a person may want to check whether they are duplicates.
    """
    papers = db.execute(
        select(Paper.id, Paper.title)
        .where(
            Paper.project_id == project_id,
            Paper.title.is_not(None),
        )
        .order_by(Paper.created_at, Paper.id)
        .limit(DUPLICATE_PAPER_LIMIT)
    ).all()
    tokenized = [
        (row.id, row.title.strip(), _title_tokens(row.title))
        for row in papers
        if row.title and row.title.strip() and len(_title_tokens(row.title)) >= DUPLICATE_MIN_TOKENS
    ]
    pairs: list[tuple] = []
    for left in range(len(tokenized)):
        for right in range(left + 1, len(tokenized)):
            left_paper, right_paper = tokenized[left], tokenized[right]
            intersection = left_paper[2] & right_paper[2]
            union = left_paper[2] | right_paper[2]
            if union and len(intersection) * 100 >= len(union) * DUPLICATE_JACCARD_PERCENT:
                pairs.append((left_paper, right_paper))
    if not pairs:
        return None
    return AnalyticsRisk(
        id="duplicate_research",
        severity="warning",
        count=len(pairs),
        message_zh=(
            f"发现 {len(pairs)} 对标题高度相似的论文"
            f"（Jaccard ≥ 0.{DUPLICATE_JACCARD_PERCENT}，至少 {DUPLICATE_MIN_TOKENS} 个词元），"
            "请人工确认是否为重复研究。"
        ),
        examples=[
            AnalyticsRiskExample(
                id=left[0],
                name=f"{left[1]} ↔ {right[1]}",
            )
            for left, right in pairs[:EXAMPLE_LIMIT]
        ],
    )


def _stored_bytes(db: Session, project_id: uuid.UUID) -> int:
    """Bytes already recorded for the project's paper versions and experiment artifacts."""
    paper_bytes = db.scalar(
        select(func.coalesce(func.sum(PaperVersion.size_bytes), 0)).where(
            PaperVersion.project_id == project_id
        )
    )
    artifact_bytes = db.scalar(
        select(func.coalesce(func.sum(ExperimentArtifact.size_bytes), 0))
        .join(ExperimentRun, ExperimentRun.id == ExperimentArtifact.run_id)
        .where(ExperimentRun.project_id == project_id)
    )
    return int(paper_bytes or 0) + int(artifact_bytes or 0)


def _resource_insufficiency(db: Session, project_id: uuid.UUID) -> AnalyticsRisk | None:
    """A documented quota compared with the bytes the database already records.

    No database column is invented: paper versions and experiment artifacts both have
    ``size_bytes``. There is no example list because the finding is an aggregate, not one object.
    """
    used = _stored_bytes(db, project_id)
    if used * 100 < STORAGE_QUOTA_BYTES * STORAGE_WARNING_PERCENT:
        return None
    at_or_over_quota = used >= STORAGE_QUOTA_BYTES
    percent = used * 100 // STORAGE_QUOTA_BYTES
    message = (
        f"项目已使用 {used} 字节存储（配额 {STORAGE_QUOTA_BYTES} 字节，约 {percent}%），"
        + ("已达到或超过配额。" if at_or_over_quota else "已接近配额，请整理历史版本与产物。")
    )
    return AnalyticsRisk(
        id="resource_insufficiency",
        severity="critical" if at_or_over_quota else "warning",
        count=used,
        message_zh=message,
        examples=[],
    )


@router.get("", response_model=ProjectAnalytics)
def project_analytics(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectAnalytics:
    project, _ = require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = "private, no-store"
    generated_at = datetime.now(UTC)
    today = generated_at.date()

    facts = _task_facts(project.id, today, db)
    tasks = facts.stats

    milestone_rows = db.execute(
        select(
            Milestone.id,
            MilestoneVersion.title,
            MilestoneVersion.state,
            MilestoneVersion.due_date,
        )
        .join(
            MilestoneVersion,
            and_(
                MilestoneVersion.milestone_id == Milestone.id,
                MilestoneVersion.version == Milestone.current_version,
            ),
        )
        .where(Milestone.project_id == project.id)
    ).all()
    milestone_counts = {"planned": 0, "accepted": 0, "archived": 0}
    for row in milestone_rows:
        milestone_counts[row.state] += 1
    overdue_milestones = [
        row
        for row in milestone_rows
        if row.state == "planned" and row.due_date is not None and row.due_date < today
    ]
    overdue_milestones.sort(key=lambda row: (row.due_date, str(row.id)))
    milestones = AnalyticsMilestones(
        **milestone_counts,
        overdue=len(overdue_milestones),
        empty_reason=(
            "no_milestones"
            if milestone_counts["planned"] + milestone_counts["accepted"] == 0
            else None
        ),
    )

    upcoming_submissions = list(
        db.scalars(
            select(SubmissionDeadline)
            .where(
                SubmissionDeadline.project_id == project.id,
                SubmissionDeadline.deadline_at >= generated_at,
            )
            .order_by(
                SubmissionDeadline.deadline_at,
                SubmissionDeadline.created_at,
                SubmissionDeadline.id,
            )
        )
    )
    due_soon = [
        item
        for item in upcoming_submissions
        if _days_left(item.deadline_at, today) <= DUE_SOON_DAYS
    ]
    earliest = upcoming_submissions[0] if upcoming_submissions else None
    submission = AnalyticsSubmission(
        upcoming=(
            AnalyticsSubmissionItem(
                id=earliest.id,
                venue=earliest.venue,
                deadline_at=earliest.deadline_at.astimezone(UTC),
                days_left=_days_left(earliest.deadline_at, today),
                timezone=earliest.timezone,
                date_source=earliest.date_source,
            )
            if earliest
            else None
        ),
        empty_reason=None if earliest else "no_upcoming_submission",
    )

    outcome = ExperimentRun.record["outcome"].astext
    outcome_counts: dict[str, int] = dict(
        db.execute(
            select(outcome, func.count())
            .where(ExperimentRun.project_id == project.id)
            .group_by(outcome)
        ).all()
    )
    completed_runs = outcome_counts.get("completed", 0)
    failed_runs = outcome_counts.get("failed", 0)
    latest_runs = list(
        db.scalars(
            select(ExperimentRun)
            .where(ExperimentRun.project_id == project.id)
            .order_by(ExperimentRun.created_at.desc(), ExperimentRun.id.desc())
            .limit(EXAMPLE_LIMIT)
        )
    )
    failed_examples = [
        AnalyticsRiskExample(id=row.id, name=row.record["title"])
        for row in db.scalars(
            select(ExperimentRun)
            .where(ExperimentRun.project_id == project.id, outcome == "failed")
            .order_by(ExperimentRun.created_at.desc(), ExperimentRun.id.desc())
            .limit(EXAMPLE_LIMIT)
        )
    ]
    experiments = AnalyticsExperiments(
        completed=completed_runs,
        failed=failed_runs,
        total=completed_runs + failed_runs,
        window="all_recorded",
        example_limit=EXAMPLE_LIMIT,
        latest=[
            AnalyticsRunExample(
                id=row.id,
                name=row.record["title"],
                outcome=row.record["outcome"],
                created_at=row.created_at.astimezone(UTC),
            )
            for row in latest_runs
        ],
        empty_reason="no_runs" if completed_runs + failed_runs == 0 else None,
    )

    risks: list[AnalyticsRisk] = []
    if tasks.overdue:
        risks.append(
            AnalyticsRisk(
                id="overdue_tasks",
                severity="warning",
                count=tasks.overdue,
                message_zh=f"有 {tasks.overdue} 个未完成任务已逾期（期限早于 UTC 今天）。",
                examples=facts.overdue_examples,
            )
        )
    if tasks.blocked_count:
        risks.append(
            AnalyticsRisk(
                id="blocked_tasks",
                severity="warning",
                count=tasks.blocked_count,
                message_zh=f"有 {tasks.blocked_count} 个任务处于受阻状态。",
                examples=facts.blocked_examples,
            )
        )
    if tasks.cancelled_prerequisite:
        risks.append(
            AnalyticsRisk(
                id="waiting_on_cancelled_prerequisite",
                severity="critical",
                count=tasks.cancelled_prerequisite,
                message_zh=(
                    f"有 {tasks.cancelled_prerequisite} 个未完成任务的前置任务已取消，"
                    "依赖仍不满足。"
                ),
                examples=facts.cancelled_prerequisite_examples,
            )
        )
    if milestones.overdue:
        risks.append(
            AnalyticsRisk(
                id="milestone_overdue",
                severity="warning",
                count=milestones.overdue,
                message_zh=f"有 {milestones.overdue} 个待验收里程碑已超过目标日期。",
                examples=[
                    AnalyticsRiskExample(id=row.id, name=row.title)
                    for row in overdue_milestones[:EXAMPLE_LIMIT]
                ],
            )
        )
    if due_soon:
        risks.append(
            AnalyticsRisk(
                id="submission_due_soon",
                severity="warning",
                count=len(due_soon),
                message_zh=f"有 {len(due_soon)} 个投稿截止时间在未来 {DUE_SOON_DAYS} 天内。",
                examples=[
                    AnalyticsRiskExample(id=item.id, name=item.venue)
                    for item in due_soon[:EXAMPLE_LIMIT]
                ],
            )
        )
    if failed_runs:
        risks.append(
            AnalyticsRisk(
                id="experiment_failures",
                severity="warning",
                count=failed_runs,
                message_zh=f"已记录 {failed_runs} 次失败的实验运行。",
                examples=failed_examples,
            )
        )
    total_tasks = tasks.todo + tasks.doing + tasks.blocked + tasks.done + tasks.cancelled
    if total_tasks and tasks.cancelled == total_tasks:
        risks.append(
            AnalyticsRisk(
                id="all_tasks_cancelled",
                severity="info",
                count=tasks.cancelled,
                message_zh=f"项目的 {tasks.cancelled} 个任务全部已取消。",
                examples=facts.cancelled_examples,
            )
        )
    risks.sort(key=lambda risk: (SEVERITY_ORDER[risk.severity], risk.id))

    # PROJ-08 risks are appended after the established rules, never woven into their order.
    duplicate = _duplicate_research(db, project.id)
    if duplicate is not None:
        risks.append(duplicate)
    resource = _resource_insufficiency(db, project.id)
    if resource is not None:
        risks.append(resource)

    return ProjectAnalytics(
        project_id=project.id,
        project_status=project.status,
        read_only=project.status != "active",
        generated_at=generated_at,
        today=today,
        tasks=tasks,
        milestones=milestones,
        submission=submission,
        experiments=experiments,
        risks=risks,
        risks_empty_reason=None if risks else "no_risks",
    )
