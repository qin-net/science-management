"""Workspace-wide Research Pulse rules (HOME-13, specs/research-pulse.md).

Every number is computed from rows already in the database using one server clock reading.
The rules are fixed, bounded and ordered; a model is never involved in the facts. The optional
explanation endpoint asks the model for a cautious Chinese reading of one computed item and
falls back to a rule-written sentence when the model is unavailable or its answer adds numbers
that are not in the item. Feedback is deliberately not stored here: the UI keeps it in the
browser session so it can never change a computed fact.
"""

import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, StrictStr
from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from researchos import model
from researchos.api.tasks import overdue_condition
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import (
    OPEN_TASK_STATUSES,
    ExperimentInputVersion,
    ExperimentRun,
    Manuscript,
    ManuscriptVersion,
    Milestone,
    MilestoneVersion,
    Paper,
    PaperVersion,
    Project,
    ResearchEvent,
    ResearchQuestion,
    SubmissionDeadline,
    Task,
    User,
)
from researchos.reading import CLEARED as READING_CLEARED
from researchos.reading import MARKED as READING_MARKED
from researchos.security import current_user, require_workspace

router = APIRouter(prefix="/workspaces", tags=["research pulse"])
PRIVATE = "private, no-store"

# Documented, fixed thresholds. A rule never scales its severity with a count.
FAILURE_WINDOW_DAYS = 14
FAILURE_THRESHOLD = 2
DEADLINE_SOON_DAYS = 14
STALL_DAYS = 14
WORKLOAD_WINDOW_DAYS = 7
WORKLOAD_SPIKE_THRESHOLD = 5
# Opportunity rules: still deterministic counts from existing rows, never model output.
READING_WINDOW_DAYS = 7
READING_MOMENTUM_THRESHOLD = 3
MANUSCRIPT_SUBMISSION_WINDOW_DAYS = 30
REUSABLE_DATASET_WINDOW_DAYS = 30
REUSABLE_DATASET_THRESHOLD = 2
EVIDENCE_LIMIT = 5
PULSE_CAP = 12

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}

Severity = Literal["critical", "warning", "info"]
Kind = Literal["risk", "opportunity"]
RuleId = Literal[
    "overdue_tasks",
    "overdue_milestones",
    "repeated_experiment_failures",
    "stalled_project",
    "submission_due_soon",
    "workload_spike",
    "reading_momentum",
    "manuscript_submission_window",
    "reusable_dataset",
]


@dataclass(frozen=True)
class _ProjectRef:
    id: uuid.UUID
    name: str
    created_at: datetime
    updated_at: datetime


class PulseEvidence(BaseModel):
    kind: Literal[
        "task",
        "milestone",
        "submission",
        "experiment_run",
        "project",
        "paper_version",
        "manuscript",
        "experiment_input",
    ]
    id: uuid.UUID
    name: str
    status: str | None
    link: str
    at: datetime | None


class PulseItem(BaseModel):
    # Stable within a workspace: the rule and the project it belongs to.
    id: str
    rule_id: RuleId
    # Risks and opportunities are computed by the same deterministic pass but shown separately.
    kind: Kind
    severity: Severity
    project_id: uuid.UUID
    project_name: str
    project_link: str
    message_zh: str
    count: int
    window_days: int | None
    threshold: int | None
    today: date
    facts: dict[str, str | int | None]
    evidence: list[PulseEvidence]


class ResearchPulse(BaseModel):
    generated_at: datetime
    today: date
    cap: int
    truncated: bool
    items: list[PulseItem]
    empty_reason: Literal["no_active_projects", "no_signals"] | None


class PulseExplainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: StrictStr


class PulseExplanation(BaseModel):
    item_id: str
    rule_id: str
    explanation: str
    # "model" is labelled AI 解释 in the UI; "fallback" is a sentence written by the rule code.
    source: Literal["model", "fallback"]
    model: str | None = None
    why_fallback: Literal["model_not_configured", "model_failed", "invalid_output"] | None = None


# --- Deterministic rules --------------------------------------------------------------------


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _item(
    *,
    rule_id: RuleId,
    severity: Severity,
    project: _ProjectRef,
    message_zh: str,
    count: int,
    today: date,
    facts: dict[str, str | int | None],
    evidence: list[PulseEvidence],
    window_days: int | None = None,
    threshold: int | None = None,
    kind: Kind = "risk",
) -> PulseItem:
    return PulseItem(
        id=f"{rule_id}:{project.id}",
        rule_id=rule_id,
        kind=kind,
        severity=severity,
        project_id=project.id,
        project_name=project.name,
        project_link=f"/projects/{project.id}",
        message_zh=message_zh,
        count=count,
        window_days=window_days,
        threshold=threshold,
        today=today,
        facts=facts,
        evidence=evidence,
    )


def _overdue_tasks(
    db: Session,
    workspace_id: uuid.UUID,
    projects: dict[uuid.UUID, _ProjectRef],
    today: date,
) -> list[PulseItem]:
    """Open tasks whose UTC due date is before today; at most five examples per project."""
    ids = list(projects)
    ranked = (
        select(
            Task.project_id.label("project_id"),
            Task.id.label("id"),
            Task.title.label("name"),
            Task.status.label("status"),
            Task.due_date.label("due_date"),
            Task.created_at.label("created_at"),
            func.count().over(partition_by=Task.project_id).label("total"),
            func.row_number()
            .over(
                partition_by=Task.project_id,
                order_by=[Task.due_date.asc(), Task.id.asc()],
            )
            .label("rank"),
        )
        .where(
            Task.workspace_id == workspace_id,
            Task.project_id.in_(ids),
            overdue_condition(today),
        )
        .subquery()
    )
    rows = db.execute(
        select(ranked).where(ranked.c.rank <= EVIDENCE_LIMIT).order_by(ranked.c.project_id)
    ).all()
    grouped: dict[uuid.UUID, list] = {}
    for row in rows:
        grouped.setdefault(row.project_id, []).append(row)
    items: list[PulseItem] = []
    for project_id, project_rows in grouped.items():
        project = projects[project_id]
        ordered = sorted(project_rows, key=lambda row: row.rank)
        total = int(ordered[0].total)
        earliest = ordered[0].due_date
        items.append(
            _item(
                rule_id="overdue_tasks",
                severity="warning",
                project=project,
                message_zh=(
                    f"有 {total} 个未完成任务已逾期（期限早于 {today.isoformat()} UTC）。"
                ),
                count=total,
                today=today,
                facts={
                    "overdue_tasks": total,
                    "earliest_due_date": earliest.isoformat() if earliest else None,
                    "today": today.isoformat(),
                },
                evidence=[
                    PulseEvidence(
                        kind="task",
                        id=row.id,
                        name=row.name,
                        status=row.status,
                        link=f"/projects/{project.id}#tasks",
                        at=_utc(row.created_at),
                    )
                    for row in ordered
                ],
            )
        )
    return items


def _overdue_milestones(
    db: Session,
    projects: dict[uuid.UUID, _ProjectRef],
    today: date,
) -> list[PulseItem]:
    """Current milestone versions that are still planned past their UTC target date."""
    ids = list(projects)
    ranked = (
        select(
            Milestone.project_id.label("project_id"),
            Milestone.id.label("id"),
            MilestoneVersion.title.label("name"),
            MilestoneVersion.due_date.label("due_date"),
            MilestoneVersion.updated_at.label("updated_at"),
            func.count().over(partition_by=Milestone.project_id).label("total"),
            func.row_number()
            .over(
                partition_by=Milestone.project_id,
                order_by=[MilestoneVersion.due_date.asc(), Milestone.id.asc()],
            )
            .label("rank"),
        )
        .join(
            MilestoneVersion,
            and_(
                MilestoneVersion.milestone_id == Milestone.id,
                MilestoneVersion.version == Milestone.current_version,
            ),
        )
        .where(
            Milestone.project_id.in_(ids),
            MilestoneVersion.state == "planned",
            MilestoneVersion.due_date.is_not(None),
            MilestoneVersion.due_date < today,
        )
        .subquery()
    )
    rows = db.execute(
        select(ranked).where(ranked.c.rank <= EVIDENCE_LIMIT).order_by(ranked.c.project_id)
    ).all()
    grouped: dict[uuid.UUID, list] = {}
    for row in rows:
        grouped.setdefault(row.project_id, []).append(row)
    items: list[PulseItem] = []
    for project_id, project_rows in grouped.items():
        project = projects[project_id]
        ordered = sorted(project_rows, key=lambda row: row.rank)
        total = int(ordered[0].total)
        items.append(
            _item(
                rule_id="overdue_milestones",
                severity="warning",
                project=project,
                message_zh=f"有 {total} 个待验收里程碑已超过目标日期。",
                count=total,
                today=today,
                facts={
                    "overdue_milestones": total,
                    "earliest_due_date": ordered[0].due_date.isoformat(),
                    "today": today.isoformat(),
                },
                evidence=[
                    PulseEvidence(
                        kind="milestone",
                        id=row.id,
                        name=row.name,
                        status="planned",
                        link=f"/projects/{project.id}#milestones",
                        at=_utc(row.updated_at),
                    )
                    for row in ordered
                ],
            )
        )
    return items


def _repeated_failures(
    db: Session,
    projects: dict[uuid.UUID, _ProjectRef],
    now: datetime,
    today: date,
) -> list[PulseItem]:
    """At least two failed runs registered within the documented window, per project."""
    ids = list(projects)
    start = now - timedelta(days=FAILURE_WINDOW_DAYS)
    outcome = ExperimentRun.record["outcome"].astext
    ranked = (
        select(
            ExperimentRun.project_id.label("project_id"),
            ExperimentRun.id.label("id"),
            ExperimentRun.record["title"].astext.label("name"),
            ExperimentRun.created_at.label("created_at"),
            func.count().over(partition_by=ExperimentRun.project_id).label("total"),
            func.row_number()
            .over(
                partition_by=ExperimentRun.project_id,
                order_by=[ExperimentRun.created_at.desc(), ExperimentRun.id.desc()],
            )
            .label("rank"),
        )
        .where(
            ExperimentRun.project_id.in_(ids),
            outcome == "failed",
            ExperimentRun.created_at >= start,
        )
        .subquery()
    )
    rows = db.execute(
        select(ranked).where(ranked.c.rank <= EVIDENCE_LIMIT).order_by(ranked.c.project_id)
    ).all()
    grouped: dict[uuid.UUID, list] = {}
    for row in rows:
        grouped.setdefault(row.project_id, []).append(row)
    items: list[PulseItem] = []
    for project_id, project_rows in grouped.items():
        ordered = sorted(project_rows, key=lambda row: row.rank)
        total = int(ordered[0].total)
        if total < FAILURE_THRESHOLD:
            continue
        project = projects[project_id]
        latest = _utc(ordered[0].created_at)
        items.append(
            _item(
                rule_id="repeated_experiment_failures",
                severity="warning",
                project=project,
                message_zh=(
                    f"项目在最近 {FAILURE_WINDOW_DAYS} 天记录了 {total} 次失败实验运行"
                    f"（阈值 {FAILURE_THRESHOLD}）。"
                ),
                count=total,
                today=today,
                window_days=FAILURE_WINDOW_DAYS,
                threshold=FAILURE_THRESHOLD,
                facts={
                    "failed_runs": total,
                    "window_days": FAILURE_WINDOW_DAYS,
                    "threshold": FAILURE_THRESHOLD,
                    "latest_failed_at": latest.isoformat(),
                },
                evidence=[
                    PulseEvidence(
                        kind="experiment_run",
                        id=row.id,
                        name=row.name,
                        status="failed",
                        link=f"/projects/{project.id}#project-experiments",
                        at=_utc(row.created_at),
                    )
                    for row in ordered
                ],
            )
        )
    return items


def _due_soon_submissions(
    db: Session,
    workspace_id: uuid.UUID,
    projects: dict[uuid.UUID, _ProjectRef],
    now: datetime,
    today: date,
) -> list[PulseItem]:
    """Unexpired deadlines whose UTC date is at most fourteen days after today."""
    ids = list(projects)
    end = datetime.combine(today + timedelta(days=DEADLINE_SOON_DAYS + 1), time.min, tzinfo=UTC)
    ranked = (
        select(
            SubmissionDeadline.project_id.label("project_id"),
            SubmissionDeadline.id.label("id"),
            SubmissionDeadline.venue.label("name"),
            SubmissionDeadline.deadline_at.label("deadline_at"),
            func.count().over(partition_by=SubmissionDeadline.project_id).label("total"),
            func.row_number()
            .over(
                partition_by=SubmissionDeadline.project_id,
                order_by=[SubmissionDeadline.deadline_at.asc(), SubmissionDeadline.id.asc()],
            )
            .label("rank"),
        )
        .where(
            SubmissionDeadline.workspace_id == workspace_id,
            SubmissionDeadline.project_id.in_(ids),
            SubmissionDeadline.deadline_at >= now,
            SubmissionDeadline.deadline_at < end,
        )
        .subquery()
    )
    rows = db.execute(
        select(ranked).where(ranked.c.rank <= EVIDENCE_LIMIT).order_by(ranked.c.project_id)
    ).all()
    grouped: dict[uuid.UUID, list] = {}
    for row in rows:
        grouped.setdefault(row.project_id, []).append(row)
    items: list[PulseItem] = []
    for project_id, project_rows in grouped.items():
        ordered = sorted(project_rows, key=lambda row: row.rank)
        total = int(ordered[0].total)
        project = projects[project_id]
        earliest = _utc(ordered[0].deadline_at)
        days_left = (earliest.date() - today).days
        items.append(
            _item(
                rule_id="submission_due_soon",
                severity="warning",
                project=project,
                message_zh=(
                    f"有 {total} 个投稿截止时间在 {DEADLINE_SOON_DAYS} 天内"
                    f"（最早还有 {days_left} 天）。"
                ),
                count=total,
                today=today,
                window_days=DEADLINE_SOON_DAYS,
                facts={
                    "due_soon_submissions": total,
                    "days_left": days_left,
                    "earliest_deadline_at": earliest.isoformat(),
                    "window_days": DEADLINE_SOON_DAYS,
                },
                evidence=[
                    PulseEvidence(
                        kind="submission",
                        id=row.id,
                        name=row.name,
                        status=None,
                        link=f"/projects/{project.id}#project-submissions",
                        at=_utc(row.deadline_at),
                    )
                    for row in ordered
                ],
            )
        )
    return items


def _stalled_projects(
    db: Session,
    workspace_id: uuid.UUID,
    projects: dict[uuid.UUID, _ProjectRef],
    now: datetime,
    today: date,
) -> list[PulseItem]:
    """Active projects with no event or row update in the documented window.

    Events are not written for every kind of work (experiment runs are a counter-example), so
    the newest row timestamp of tasks, runs, submissions and milestone revisions is included.
    A project that is itself younger than the window is not called stalled.
    """
    ids = list(projects)
    cutoff = now - timedelta(days=STALL_DAYS)

    def latest(table, column):
        return dict(
            db.execute(
                select(table.project_id, func.max(column))
                .where(
                    *(
                        [table.workspace_id == workspace_id]
                        if hasattr(table, "workspace_id")
                        else []
                    ),
                    table.project_id.in_(ids),
                )
                .group_by(table.project_id)
            ).all()
        )

    event_last = latest(ResearchEvent, ResearchEvent.created_at)
    task_last = latest(Task, Task.updated_at)
    run_last = dict(
        db.execute(
            select(ExperimentRun.project_id, func.max(ExperimentRun.created_at))
            .where(ExperimentRun.project_id.in_(ids))
            .group_by(ExperimentRun.project_id)
        ).all()
    )
    submission_last = latest(SubmissionDeadline, SubmissionDeadline.updated_at)
    milestone_last = dict(
        db.execute(
            select(Milestone.project_id, func.max(MilestoneVersion.updated_at))
            .join(
                MilestoneVersion,
                and_(
                    MilestoneVersion.milestone_id == Milestone.id,
                    MilestoneVersion.version == Milestone.current_version,
                ),
            )
            .where(Milestone.project_id.in_(ids))
            .group_by(Milestone.project_id)
        ).all()
    )

    items: list[PulseItem] = []
    for project in projects.values():
        created = _utc(project.created_at)
        if created >= cutoff:
            continue
        stamps = [
            _utc(project.updated_at),
            *(
                _utc(value)
                for value in (
                    event_last.get(project.id),
                    task_last.get(project.id),
                    run_last.get(project.id),
                    submission_last.get(project.id),
                    milestone_last.get(project.id),
                )
                if value is not None
            ),
        ]
        last = max(stamps)
        if last >= cutoff:
            continue
        days = max(0, int((now - last).total_seconds() // 86400))
        items.append(
            _item(
                rule_id="stalled_project",
                severity="warning",
                project=project,
                message_zh=(
                    f"项目已有约 {days} 天没有记录到事件或更新时间"
                    f"（窗口 {STALL_DAYS} 天）。"
                ),
                count=1,
                today=today,
                window_days=STALL_DAYS,
                facts={
                    "last_activity_at": last.isoformat(),
                    "days_since_activity": days,
                    "window_days": STALL_DAYS,
                },
                evidence=[
                    PulseEvidence(
                        kind="project",
                        id=project.id,
                        name=project.name,
                        status="active",
                        link=f"/projects/{project.id}",
                        at=last,
                    )
                ],
            )
        )
    return items


def _workload_spikes(
    db: Session,
    workspace_id: uuid.UUID,
    projects: dict[uuid.UUID, _ProjectRef],
    now: datetime,
    today: date,
) -> list[PulseItem]:
    """Open tasks created inside the documented window, when the count reaches the threshold."""
    ids = list(projects)
    start = now - timedelta(days=WORKLOAD_WINDOW_DAYS)
    ranked = (
        select(
            Task.project_id.label("project_id"),
            Task.id.label("id"),
            Task.title.label("name"),
            Task.status.label("status"),
            Task.created_at.label("created_at"),
            func.count().over(partition_by=Task.project_id).label("total"),
            func.row_number()
            .over(
                partition_by=Task.project_id,
                order_by=[Task.created_at.desc(), Task.id.desc()],
            )
            .label("rank"),
        )
        .where(
            Task.workspace_id == workspace_id,
            Task.project_id.in_(ids),
            Task.status.in_(OPEN_TASK_STATUSES),
            Task.created_at >= start,
        )
        .subquery()
    )
    rows = db.execute(
        select(ranked).where(ranked.c.rank <= EVIDENCE_LIMIT).order_by(ranked.c.project_id)
    ).all()
    grouped: dict[uuid.UUID, list] = {}
    for row in rows:
        grouped.setdefault(row.project_id, []).append(row)
    items: list[PulseItem] = []
    for project_id, project_rows in grouped.items():
        ordered = sorted(project_rows, key=lambda row: row.rank)
        total = int(ordered[0].total)
        if total < WORKLOAD_SPIKE_THRESHOLD:
            continue
        project = projects[project_id]
        items.append(
            _item(
                rule_id="workload_spike",
                severity="info",
                project=project,
                message_zh=(
                    f"最近 {WORKLOAD_WINDOW_DAYS} 天新建了 {total} 个未完成任务"
                    f"（阈值 {WORKLOAD_SPIKE_THRESHOLD}），工作量可能集中。"
                ),
                count=total,
                today=today,
                window_days=WORKLOAD_WINDOW_DAYS,
                threshold=WORKLOAD_SPIKE_THRESHOLD,
                facts={
                    "open_tasks_created": total,
                    "window_days": WORKLOAD_WINDOW_DAYS,
                    "threshold": WORKLOAD_SPIKE_THRESHOLD,
                },
                evidence=[
                    PulseEvidence(
                        kind="task",
                        id=row.id,
                        name=row.name,
                        status=row.status,
                        link=f"/projects/{project.id}#tasks",
                        at=_utc(row.created_at),
                    )
                    for row in ordered
                ],
            )
        )
    return items


# --- Deterministic opportunity rules ---------------------------------------------------------
#
# Opportunities are deliberately kept next to the risk rules: same clock, same evidence limit,
# same cap. A rule only fires on counts that can be read back from the database, and an empty
# result is never turned into speculation.


def _reading_momentum(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    projects: dict[uuid.UUID, _ProjectRef],
    now: datetime,
    today: date,
) -> list[PulseItem]:
    """The requester personally marked at least three current PDFs read in the window.

    Reading marks are personal events with ``project_id`` NULL, so the project is derived from
    the paper version. Only the requester's own marks count; another member's reading pace is
    not visible here.
    """
    ids = list(projects)
    if not ids:
        return []
    start = now - timedelta(days=READING_WINDOW_DAYS)
    latest = (
        select(
            ResearchEvent.object_id.label("version_id"),
            ResearchEvent.event_type.label("event_type"),
            ResearchEvent.created_at.label("at"),
        )
        .ext(distinct_on(ResearchEvent.object_id))
        .where(
            ResearchEvent.workspace_id == workspace_id,
            ResearchEvent.actor_id == user_id,
            ResearchEvent.project_id.is_(None),
            ResearchEvent.object_type == "paper_version",
            ResearchEvent.event_type.in_((READING_MARKED, READING_CLEARED)),
        )
        .order_by(
            ResearchEvent.object_id,
            ResearchEvent.created_at.desc(),
            ResearchEvent.id.desc(),
        )
        .subquery()
    )
    ranked = (
        select(
            PaperVersion.project_id.label("project_id"),
            PaperVersion.id.label("version_id"),
            Paper.id.label("paper_id"),
            Paper.title.label("name"),
            latest.c.at.label("at"),
            # The current-version join leaves one row per paper, so this counts papers.
            func.count().over(partition_by=PaperVersion.project_id).label("total"),
            func.row_number()
            .over(
                partition_by=PaperVersion.project_id,
                order_by=[latest.c.at.desc(), PaperVersion.id.desc()],
            )
            .label("rank"),
        )
        .join(latest, latest.c.version_id == PaperVersion.id)
        .join(
            Paper,
            and_(
                Paper.id == PaperVersion.paper_id,
                Paper.project_id == PaperVersion.project_id,
                # Only the PDF that is current now counts: a mark left on a superseded
                # version must not keep the paper in the reading pace.
                Paper.current_version_id == PaperVersion.id,
            ),
        )
        .where(
            PaperVersion.project_id.in_(ids),
            Paper.workspace_id == workspace_id,
            latest.c.event_type == READING_MARKED,
            latest.c.at >= start,
        )
        .subquery()
    )
    rows = db.execute(
        select(ranked).where(ranked.c.rank <= EVIDENCE_LIMIT).order_by(ranked.c.project_id)
    ).all()
    grouped: dict[uuid.UUID, list] = {}
    for row in rows:
        grouped.setdefault(row.project_id, []).append(row)
    items: list[PulseItem] = []
    for project_id, project_rows in grouped.items():
        ordered = sorted(project_rows, key=lambda row: row.rank)
        total = int(ordered[0].total)
        if total < READING_MOMENTUM_THRESHOLD:
            continue
        project = projects[project_id]
        items.append(
            _item(
                rule_id="reading_momentum",
                kind="opportunity",
                severity="info",
                project=project,
                message_zh=(
                    f"最近 {READING_WINDOW_DAYS} 天内有 {total} 篇论文被标记为已读，"
                    "阅读节奏在推进。"
                ),
                count=total,
                today=today,
                window_days=READING_WINDOW_DAYS,
                threshold=READING_MOMENTUM_THRESHOLD,
                facts={
                    "read_versions": total,
                    "window_days": READING_WINDOW_DAYS,
                    "threshold": READING_MOMENTUM_THRESHOLD,
                    "latest_read_at": _utc(ordered[0].at).isoformat(),
                },
                evidence=[
                    PulseEvidence(
                        kind="paper_version",
                        id=row.version_id,
                        name=row.name or "未命名论文",
                        status="read",
                        link=f"/projects/{project.id}/papers/{row.paper_id}",
                        at=_utc(row.at),
                    )
                    for row in ordered
                ],
            )
        )
    return items


def _manuscript_submission_window(
    db: Session,
    workspace_id: uuid.UUID,
    projects: dict[uuid.UUID, _ProjectRef],
    now: datetime,
    today: date,
) -> list[PulseItem]:
    """A project has a drafted manuscript and an unexpired deadline within the window.

    An outline-only manuscript does not count: the opportunity is about having text worth
    submitting, mirroring the dashboard's drafted/outline-only split (writing_progress).
    """
    ids = list(projects)
    if not ids:
        return []
    end = now + timedelta(days=MANUSCRIPT_SUBMISSION_WINDOW_DAYS)
    content = ManuscriptVersion.content
    draft_present = and_(
        func.jsonb_typeof(content["draft"]) == "string",
        content["draft"].astext.regexp_match(r"[^[:space:]]"),
    )

    manuscript_ranked = (
        select(
            ResearchQuestion.project_id.label("project_id"),
            Manuscript.id.label("id"),
            func.count().over(partition_by=ResearchQuestion.project_id).label("total"),
            func.row_number()
            .over(
                partition_by=ResearchQuestion.project_id,
                order_by=[Manuscript.id.asc()],
            )
            .label("rank"),
        )
        .join(Manuscript, Manuscript.question_id == ResearchQuestion.id)
        .join(
            ManuscriptVersion,
            and_(
                ManuscriptVersion.manuscript_id == Manuscript.id,
                ManuscriptVersion.version_no == Manuscript.latest_version,
            ),
        )
        .where(ResearchQuestion.project_id.in_(ids), draft_present)
        .subquery()
    )
    manuscript_rows = db.execute(
        select(manuscript_ranked)
        .where(manuscript_ranked.c.rank <= EVIDENCE_LIMIT)
        .order_by(manuscript_ranked.c.project_id)
    ).all()
    manuscripts: dict[uuid.UUID, list] = {}
    for row in manuscript_rows:
        manuscripts.setdefault(row.project_id, []).append(row)

    submission_ranked = (
        select(
            SubmissionDeadline.project_id.label("project_id"),
            SubmissionDeadline.id.label("id"),
            SubmissionDeadline.venue.label("name"),
            SubmissionDeadline.deadline_at.label("deadline_at"),
            func.count().over(partition_by=SubmissionDeadline.project_id).label("total"),
            func.row_number()
            .over(
                partition_by=SubmissionDeadline.project_id,
                order_by=[SubmissionDeadline.deadline_at.asc(), SubmissionDeadline.id.asc()],
            )
            .label("rank"),
        )
        .where(
            SubmissionDeadline.workspace_id == workspace_id,
            SubmissionDeadline.project_id.in_(ids),
            SubmissionDeadline.deadline_at >= now,
            SubmissionDeadline.deadline_at < end,
        )
        .subquery()
    )
    submission_rows = db.execute(
        select(submission_ranked)
        .where(submission_ranked.c.rank <= EVIDENCE_LIMIT)
        .order_by(submission_ranked.c.project_id)
    ).all()
    submissions: dict[uuid.UUID, list] = {}
    for row in submission_rows:
        submissions.setdefault(row.project_id, []).append(row)

    items: list[PulseItem] = []
    for project_id, project_manuscripts in manuscripts.items():
        project_submissions = submissions.get(project_id)
        if not project_submissions:
            continue
        project = projects[project_id]
        ordered = sorted(project_submissions, key=lambda row: row.rank)
        total = int(ordered[0].total)
        earliest = _utc(ordered[0].deadline_at)
        days_left = (earliest.date() - today).days
        manuscript_total = int(project_manuscripts[0].total)
        evidence = [
            PulseEvidence(
                kind="submission",
                id=row.id,
                name=row.name,
                status=None,
                link=f"/projects/{project.id}#project-submissions",
                at=_utc(row.deadline_at),
            )
            for row in ordered
        ]
        for row in sorted(project_manuscripts, key=lambda row: row.rank):
            if len(evidence) >= EVIDENCE_LIMIT:
                break
            evidence.append(
                PulseEvidence(
                    kind="manuscript",
                    id=row.id,
                    name="稿件",
                    status=None,
                    link=f"/projects/{project.id}#manuscripts",
                    at=None,
                )
            )
        items.append(
            _item(
                rule_id="manuscript_submission_window",
                kind="opportunity",
                severity="info",
                project=project,
                message_zh=(
                    f"项目已有 {manuscript_total} 份含正文草稿的稿件，且有 {total} 个投稿"
                    f"截止时间在 {MANUSCRIPT_SUBMISSION_WINDOW_DAYS} 天内"
                    f"（最早还有 {days_left} 天），可考虑准备投稿。"
                ),
                count=total,
                today=today,
                window_days=MANUSCRIPT_SUBMISSION_WINDOW_DAYS,
                facts={
                    "manuscripts": manuscript_total,
                    "due_submissions": total,
                    "days_left": days_left,
                    "window_days": MANUSCRIPT_SUBMISSION_WINDOW_DAYS,
                },
                evidence=evidence[:EVIDENCE_LIMIT],
            )
        )
    return items


def _reusable_datasets(
    db: Session,
    projects: dict[uuid.UUID, _ProjectRef],
    now: datetime,
    today: date,
) -> list[PulseItem]:
    """A dataset input referenced by at least two runs inside the window, per project."""
    ids = list(projects)
    if not ids:
        return []
    start = now - timedelta(days=REUSABLE_DATASET_WINDOW_DAYS)
    grouped = (
        select(
            ExperimentRun.project_id.label("project_id"),
            ExperimentInputVersion.id.label("input_id"),
            ExperimentInputVersion.name.label("name"),
            ExperimentInputVersion.version.label("version"),
            func.count(ExperimentRun.id).label("run_count"),
            func.max(ExperimentRun.created_at).label("latest_run_at"),
        )
        .join(
            ExperimentInputVersion,
            and_(
                ExperimentInputVersion.id == ExperimentRun.dataset_input_id,
                ExperimentInputVersion.project_id == ExperimentRun.project_id,
                ExperimentInputVersion.kind == "dataset",
            ),
        )
        .where(
            ExperimentRun.project_id.in_(ids),
            ExperimentRun.dataset_input_id.is_not(None),
            ExperimentRun.created_at >= start,
        )
        .group_by(
            ExperimentRun.project_id,
            ExperimentInputVersion.id,
            ExperimentInputVersion.name,
            ExperimentInputVersion.version,
        )
        .subquery()
    )
    rows = db.execute(
        select(grouped)
        .where(grouped.c.run_count >= REUSABLE_DATASET_THRESHOLD)
        .order_by(
            grouped.c.project_id,
            grouped.c.run_count.desc(),
            grouped.c.input_id.asc(),
        )
    ).all()
    by_project: dict[uuid.UUID, list] = {}
    for row in rows:
        by_project.setdefault(row.project_id, []).append(row)
    items: list[PulseItem] = []
    for project_id, project_rows in by_project.items():
        project = projects[project_id]
        total = len(project_rows)
        items.append(
            _item(
                rule_id="reusable_dataset",
                kind="opportunity",
                severity="info",
                project=project,
                message_zh=(
                    f"最近 {REUSABLE_DATASET_WINDOW_DAYS} 天有 {total} 个数据集被至少 "
                    f"{REUSABLE_DATASET_THRESHOLD} 次实验运行复用，可能可整理为可复用数据集。"
                ),
                count=total,
                today=today,
                window_days=REUSABLE_DATASET_WINDOW_DAYS,
                threshold=REUSABLE_DATASET_THRESHOLD,
                facts={
                    "reusable_datasets": total,
                    "window_days": REUSABLE_DATASET_WINDOW_DAYS,
                    "threshold": REUSABLE_DATASET_THRESHOLD,
                },
                evidence=[
                    PulseEvidence(
                        kind="experiment_input",
                        id=row.input_id,
                        name=f"{row.name} · {row.version}",
                        status="dataset",
                        link=f"/projects/{project.id}#project-experiments",
                        at=_utc(row.latest_run_at),
                    )
                    for row in project_rows[:EVIDENCE_LIMIT]
                ],
            )
        )
    return items


def _compute(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    now: datetime,
) -> ResearchPulse:
    today = now.date()
    rows = db.execute(
        select(Project.id, Project.name, Project.status, Project.created_at, Project.updated_at)
        .where(Project.workspace_id == workspace_id, Project.status == "active")
        .order_by(Project.name, Project.id)
    ).all()
    projects = {
        row.id: _ProjectRef(
            id=row.id, name=row.name, created_at=row.created_at, updated_at=row.updated_at
        )
        for row in rows
    }
    if not projects:
        return ResearchPulse(
            generated_at=now,
            today=today,
            cap=PULSE_CAP,
            truncated=False,
            items=[],
            empty_reason="no_active_projects",
        )

    risks: list[PulseItem] = []
    risks.extend(_overdue_tasks(db, workspace_id, projects, today))
    risks.extend(_overdue_milestones(db, projects, today))
    risks.extend(_repeated_failures(db, projects, now, today))
    risks.extend(_stalled_projects(db, workspace_id, projects, now, today))
    risks.extend(_due_soon_submissions(db, workspace_id, projects, now, today))
    risks.extend(_workload_spikes(db, workspace_id, projects, now, today))
    # Keep the established risk ordering exactly as it was.
    risks.sort(
        key=lambda item: (
            SEVERITY_ORDER[item.severity],
            item.rule_id,
            item.project_name,
            str(item.project_id),
        )
    )

    opportunities: list[PulseItem] = []
    opportunities.extend(_reading_momentum(db, workspace_id, user_id, projects, now, today))
    opportunities.extend(_manuscript_submission_window(db, workspace_id, projects, now, today))
    opportunities.extend(_reusable_datasets(db, projects, now, today))
    # Opportunities always follow risks and are grouped by project first, then rule.
    opportunities.sort(
        key=lambda item: (item.project_name, item.rule_id, str(item.project_id))
    )

    candidates = risks + opportunities
    truncated = len(candidates) > PULSE_CAP
    items = candidates[:PULSE_CAP]
    return ResearchPulse(
        generated_at=now,
        today=today,
        cap=PULSE_CAP,
        truncated=truncated,
        items=items,
        empty_reason=None if items else "no_signals",
    )


@router.get("/{workspace_id}/research-pulse", response_model=ResearchPulse)
def research_pulse(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ResearchPulse:
    """Viewer-readable: the same facts for every workspace member, archived projects excluded."""
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    return _compute(db, workspace_id, user.id, datetime.now(UTC))


# --- Optional model explanation -------------------------------------------------------------

PULSE_SYSTEM_PROMPT = (
    "你在解释一个由确定性规则从数据库计算出的科研提醒（<item>）。只使用 <item> 中给出的事实。"
    "不得新增数字、日期、项目名、对象或事件。不要断言原因；如需提出可能的原因，必须使用"
    "「可能与……有关」这样的假设措辞，并说明这是待验证的猜测。不要估计概率、百分比、置信度"
    "或评分。用简体中文写不超过 120 字的一段话。只返回一个 JSON 对象，不要周围文字或 Markdown，"
    '格式为 {"explanation":"..."}。'
)

EXPLAIN_SCHEMA = {
    "type": "object",
    "properties": {"explanation": {"type": "string"}},
    "required": ["explanation"],
    "additionalProperties": False,
}


class RawExplanation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    explanation: StrictStr


# Words that would turn a rule finding into a probability estimate or a stated cause.
BANNED = re.compile(r"[%％]|概率|可能性|置信|百分比|评分|大概率|小概率|很有可能|原因是")


def _fact_lines(item: PulseItem) -> list[str]:
    return [
        f'<item id="{model.xml_attr(item.id)}" rule="{item.rule_id}" '
        f'severity="{item.severity}" project="{model.xml_attr(item.project_name)}" '
        f'project_id="{item.project_id}" count="{item.count}" '
        f'window_days="{item.window_days if item.window_days is not None else ""}" '
        f'threshold="{item.threshold if item.threshold is not None else ""}" '
        f'today="{item.today.isoformat()}">',
        f"<message>{model.xml_text(item.message_zh)}</message>",
        "<facts>",
        model.xml_text(json.dumps(item.facts, ensure_ascii=False, sort_keys=True)),
        "</facts>",
        "<evidence>",
    ]


def _prompt(item: PulseItem) -> str:
    lines = _fact_lines(item)
    for ref in item.evidence:
        lines.append(
            f'<ref kind="{ref.kind}" status="{model.xml_attr(ref.status or "")}" '
            f'at="{ref.at.isoformat() if ref.at else ""}">{model.xml_text(ref.name)}</ref>'
        )
    lines.extend(["</evidence>", "</item>"])
    return "\n".join(lines)


def _allowed_digits(item: PulseItem) -> set[str]:
    """Numbers the model may repeat: those already in the item's message, facts and dates."""
    texts = [item.message_zh, item.today.isoformat()]
    texts.append(json.dumps(item.facts, ensure_ascii=False, sort_keys=True))
    for value in (item.count, item.window_days, item.threshold):
        if value is not None:
            texts.append(str(value))
    for ref in item.evidence:
        if ref.at is not None:
            texts.append(ref.at.isoformat())
    allowed: set[str] = set()
    for text in texts:
        allowed.update(re.findall(r"\d+", text))
    return allowed


def _valid_explanation(text: str, item: PulseItem) -> bool:
    if not text or len(text) > 500 or BANNED.search(text):
        return False
    allowed = _allowed_digits(item)
    return all(token in allowed for token in re.findall(r"\d+", text))


def _fallback(item: PulseItem) -> str:
    return f"{item.message_zh} 这是按已存数据计算的规则提示；原因仍需人工核实。"


@router.post("/{workspace_id}/research-pulse/explain", response_model=PulseExplanation)
def explain_pulse(
    workspace_id: uuid.UUID,
    body: PulseExplainRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PulseExplanation:
    """Explain one currently displayed item. The item is recomputed, never trusted from input.

    Missing model configuration, an upstream failure or an answer with unsupported numbers all
    return a rule-written Chinese sentence instead; the facts are not altered either way.
    """
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    pulse = _compute(db, workspace_id, user.id, datetime.now(UTC))
    item = next((candidate for candidate in pulse.items if candidate.id == body.item_id), None)
    if item is None:
        raise ApiError(
            404,
            "pulse_item_not_found",
            "this pulse item is not in the current result; reload first",
        )

    fallback = _fallback(item)
    if not settings.anthropic_api_key:
        return PulseExplanation(
            item_id=item.id,
            rule_id=item.rule_id,
            explanation=fallback,
            source="fallback",
            why_fallback="model_not_configured",
        )

    call = model.charge(
        db,
        settings,
        user_id=user.id,
        workspace_id=workspace_id,
        project_id=item.project_id,
        # No new model_call kind can be added without a migration; "summary" is the existing
        # kind for a generated reading and is recorded honestly for limits and audit.
        kind="summary",
    )
    try:
        result = model.call(
            settings,
            system=PULSE_SYSTEM_PROMPT,
            user_message=_prompt(item),
            schema=EXPLAIN_SCHEMA,
            parse=RawExplanation,
        )
    except model.ModelFailure as failure:
        model.finish(db, call, result=None, failure=failure)
        return PulseExplanation(
            item_id=item.id,
            rule_id=item.rule_id,
            explanation=fallback,
            source="fallback",
            why_fallback="model_failed",
        )

    text = result.answer.explanation.strip()
    if not _valid_explanation(text, item):
        # The upstream call succeeded; only its content is unusable. Keep the ledger truthful.
        model.finish(db, call, result=result)
        return PulseExplanation(
            item_id=item.id,
            rule_id=item.rule_id,
            explanation=fallback,
            source="fallback",
            why_fallback="invalid_output",
        )
    model.finish(db, call, result=result)
    return PulseExplanation(
        item_id=item.id,
        rule_id=item.rule_id,
        explanation=text,
        source="model",
        model=result.model,
    )
