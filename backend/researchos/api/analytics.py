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
# The scan is bounded so one request cannot walk an unbounded pairwise matrix; the response
# reports ``scanned``/``truncated`` so callers know when the window was exhausted.
DUPLICATE_PAPER_LIMIT = 1000
DUPLICATE_JACCARD_PERCENT = 80  # Jaccard >= 0.80 means intersection * 100 >= union * 80.
DUPLICATE_MIN_TOKENS = 3

# Titles are tokenized locally: Latin/Cyrillic/etc. words stay whole, while CJK runs become
# character bigrams. A single Chinese title otherwise collapses to one token and is dropped by
# the minimum-token rule. Bigrams keep the check lexical and dependency-free.
_CJK_RANGES = "㐀-䶿一-鿿豈-﫿"
_CJK_RUN = re.compile(f"[{_CJK_RANGES}]+")
_TOKEN_RUN = re.compile(f"[{_CJK_RANGES}]+|[^\\W_{_CJK_RANGES}]+", re.UNICODE)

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
    # Additive and only meaningful for rules that compare objects pairwise. ``count`` stays the
    # number of distinct matching pairs; this reports how many distinct papers those pairs touch.
    affected_papers: int | None = None


class ProjectAnalyticsBounds(BaseModel):
    """How much source material each deterministic rule scanned, and whether it was capped.

    Counts are SQL aggregates over every row, so the task/milestone groups are never truncated.
    Example lists and duplicate-title comparison are bounded; their flags say so explicitly.
    """

    tasks_scanned: int
    tasks_truncated: bool
    milestones_scanned: int
    milestones_truncated: bool
    duplicate_papers_scanned: int
    duplicate_papers_truncated: bool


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
    # Additive: existing clients can ignore it, while new ones can warn about a capped scan.
    bounds: ProjectAnalyticsBounds


class TaskFacts(NamedTuple):
    stats: AnalyticsTasks
    overdue_examples: list[AnalyticsRiskExample]
    blocked_examples: list[AnalyticsRiskExample]
    cancelled_prerequisite_examples: list[AnalyticsRiskExample]
    cancelled_examples: list[AnalyticsRiskExample]
    scanned: int


def _days_left(deadline_at: datetime, today: date) -> int:
    """Whole UTC calendar days until the deadline; the server's date is authoritative."""
    return (deadline_at.astimezone(UTC).date() - today).days


def _prerequisite_exists(project_id: uuid.UUID, prerequisite, condition):
    """Correlated EXISTS for tasks that have at least one matching prerequisite."""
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


def _overdue_condition(today: date):
    return and_(
        Task.status.in_(OPEN_TASK_STATUSES),
        Task.due_date.is_not(None),
        Task.due_date < today,
    )


def _task_aggregates(
    project_id: uuid.UUID, today: date, db: Session
) -> tuple[dict[str, int], int, int, int]:
    """Count tasks in SQL instead of loading every row just to count and sort it.

    One grouped statement also returns the overdue, waiting and cancelled-prerequisite totals,
    so the counts describe one server-side snapshot. ``FILTER`` keeps each task counted once.
    """
    unfinished = aliased(Task)
    cancelled = aliased(Task)
    rows = db.execute(
        select(
            Task.status,
            func.count(),
            func.count().filter(_overdue_condition(today)),
            func.count().filter(
                Task.status.in_(OPEN_TASK_STATUSES),
                _prerequisite_exists(project_id, unfinished, unfinished.status != "done"),
            ),
            func.count().filter(
                Task.status.in_(OPEN_TASK_STATUSES),
                _prerequisite_exists(project_id, cancelled, cancelled.status == "cancelled"),
            ),
        )
        .where(Task.project_id == project_id)
        .group_by(Task.status)
    ).all()

    counts = {status: 0 for status in TASK_STATUSES}
    overdue = waiting = cancelled_waiting = 0
    for status, total, overdue_count, waiting_count, cancelled_count in rows:
        counts[status] = int(total)
        overdue += int(overdue_count)
        waiting += int(waiting_count)
        cancelled_waiting += int(cancelled_count)
    return counts, overdue, waiting, cancelled_waiting


def _task_examples(
    project_id: uuid.UUID, db: Session, *conditions, order_by
) -> list[AnalyticsRiskExample]:
    """Only the five examples are ever read; ordering and the LIMIT happen in SQL."""
    return [
        AnalyticsRiskExample(id=row.id, name=row.title)
        for row in db.execute(
            select(Task.id, Task.title)
            .where(Task.project_id == project_id, *conditions)
            .order_by(*order_by)
            .limit(EXAMPLE_LIMIT)
        ).all()
    ]


def _task_facts(project_id: uuid.UUID, today: date, db: Session) -> TaskFacts:
    """SQL aggregates for counts and bounded SQL reads for examples."""
    counts, overdue_count, waiting_count, cancelled_waiting_count = _task_aggregates(
        project_id, today, db
    )
    open_count = sum(counts[status] for status in OPEN_TASK_STATUSES)
    overdue_conditions = _overdue_condition(today)
    created_order = (Task.created_at.desc(), Task.id)

    done = counts["done"]
    eligible = done + open_count
    stats = AnalyticsTasks(
        **counts,
        open=open_count,
        overdue=overdue_count,
        blocked_count=counts["blocked"],
        waiting_prerequisite=waiting_count,
        cancelled_prerequisite=cancelled_waiting_count,
        completed_tasks=done,
        eligible_tasks=eligible,
        percent=done * 100 // eligible if eligible else None,
        empty_reason=(
            None if eligible else ("all_cancelled" if counts["cancelled"] else "no_tasks")
        ),
    )
    cancelled = aliased(Task)
    return TaskFacts(
        stats=stats,
        overdue_examples=_task_examples(
            project_id, db, overdue_conditions, order_by=(Task.due_date, Task.id)
        ),
        blocked_examples=_task_examples(
            project_id, db, Task.status == "blocked", order_by=created_order
        ),
        cancelled_prerequisite_examples=_task_examples(
            project_id,
            db,
            Task.status.in_(OPEN_TASK_STATUSES),
            _prerequisite_exists(project_id, cancelled, cancelled.status == "cancelled"),
            order_by=created_order,
        ),
        cancelled_examples=_task_examples(
            project_id, db, Task.status == "cancelled", order_by=created_order
        ),
        scanned=sum(counts.values()),
    )


def _title_tokens(title: str) -> set[str]:
    """Lowercased lexical tokens; CJK runs expand to character bigrams.

    A plain ``\\w+`` match treats an entire Chinese title as one token, which the minimum-token
    rule then discards. Bigrams give CJK titles a comparable token set while Latin words stay
    whole. Punctuation and spacing still do not create matches by themselves.
    """
    tokens: set[str] = set()
    for match in _TOKEN_RUN.finditer(title.casefold()):
        text = match.group()
        if _CJK_RUN.fullmatch(text):
            if len(text) == 1:
                tokens.add(text)
            else:
                tokens.update(text[index : index + 2] for index in range(len(text) - 1))
        else:
            tokens.add(text)
    return tokens


class DuplicateFindings(NamedTuple):
    risk: AnalyticsRisk | None
    scanned: int
    truncated: bool


def _duplicate_research(db: Session, project_id: uuid.UUID) -> DuplicateFindings:
    """Pairwise normalized-title Jaccard over a bounded, deterministically ordered window.

    This is a lexical fact, not a semantic judgement: it only says that two stored titles share
    enough normalized tokens that a person may want to check whether they are duplicates.
    ``count`` is the number of distinct matching pairs; ``affected_papers`` is the number of
    distinct papers those pairs touch.
    """
    total = int(
        db.scalar(
            select(func.count())
            .select_from(Paper)
            .where(Paper.project_id == project_id, Paper.title.is_not(None))
        )
        or 0
    )
    papers = db.execute(
        select(Paper.id, Paper.title)
        .where(
            Paper.project_id == project_id,
            Paper.title.is_not(None),
        )
        .order_by(Paper.created_at, Paper.id)
        .limit(DUPLICATE_PAPER_LIMIT)
    ).all()

    tokenized: list[tuple] = []
    for row in papers:
        title = (row.title or "").strip()
        if not title:
            continue
        tokens = _title_tokens(title)
        # CJK-only titles become character bigrams; a two- or three-character title yields
        # fewer than the minimum token count but can still be an exact duplicate. Keep it.
        cjk_only = bool(tokens) and all(_CJK_RUN.fullmatch(token) for token in tokens)
        if len(tokens) >= DUPLICATE_MIN_TOKENS or cjk_only:
            tokenized.append((row.id, title, tokens))

    # A pair below the threshold cannot share no tokens, so only same-token candidates need a
    # Jaccard check. A set of index pairs deduplicates the report: each distinct pair appears
    # once regardless of how many tokens it shares.
    by_token: dict[str, list[int]] = {}
    for position, (_, _, tokens) in enumerate(tokenized):
        for token in tokens:
            by_token.setdefault(token, []).append(position)
    candidates: set[tuple[int, int]] = set()
    for positions in by_token.values():
        for left in range(len(positions)):
            for right in range(left + 1, len(positions)):
                candidates.add((positions[left], positions[right]))

    pairs: list[tuple] = []
    for left_index, right_index in sorted(candidates):
        left_paper, right_paper = tokenized[left_index], tokenized[right_index]
        intersection = left_paper[2] & right_paper[2]
        union = left_paper[2] | right_paper[2]
        if union and len(intersection) * 100 >= len(union) * DUPLICATE_JACCARD_PERCENT:
            pairs.append((left_paper, right_paper))

    scanned = len(papers)
    truncated = total > scanned
    if not pairs:
        return DuplicateFindings(risk=None, scanned=scanned, truncated=truncated)

    affected = {paper[0] for pair in pairs for paper in pair}
    return DuplicateFindings(
        risk=AnalyticsRisk(
            id="duplicate_research",
            severity="warning",
            count=len(pairs),
            message_zh=(
                f"发现 {len(pairs)} 对标题高度相似的论文，涉及 {len(affected)} 篇不同论文"
                f"（Jaccard ≥ 0.{DUPLICATE_JACCARD_PERCENT}，"
                f"至少 {DUPLICATE_MIN_TOKENS} 个词元），请人工确认是否为重复研究。"
            ),
            examples=[
                AnalyticsRiskExample(
                    id=left[0],
                    name=f"{left[1]} ↔ {right[1]}",
                )
                for left, right in pairs[:EXAMPLE_LIMIT]
            ],
            affected_papers=len(affected),
        ),
        scanned=scanned,
        truncated=truncated,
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
    # Pending reruns have an outcome but no observation; analytics only reports recorded
    # trials, so they must not appear as the latest completed/failed example.
    latest_runs = list(
        db.scalars(
            select(ExperimentRun)
            .where(
                ExperimentRun.project_id == project.id,
                outcome.in_(["completed", "failed"]),
            )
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
    # PROJ-08 rules are added to the same list, then the whole list is sorted once so the
    # documented order holds for every rule: severity first, then rule ID.
    duplicate = _duplicate_research(db, project.id)
    if duplicate.risk is not None:
        risks.append(duplicate.risk)
    resource = _resource_insufficiency(db, project.id)
    if resource is not None:
        risks.append(resource)
    risks.sort(key=lambda risk: (SEVERITY_ORDER[risk.severity], risk.id))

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
        bounds=ProjectAnalyticsBounds(
            tasks_scanned=facts.scanned,
            # Counts come from SQL aggregates over every task, so nothing is truncated here.
            tasks_truncated=False,
            milestones_scanned=len(milestone_rows),
            milestones_truncated=False,
            duplicate_papers_scanned=duplicate.scanned,
            duplicate_papers_truncated=duplicate.truncated,
        ),
    )
