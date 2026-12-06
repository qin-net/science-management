"""Transparent research capability profile (specs/research-capability-profile.md, HOME-12).

Every dimension is computed from stored workspace data and returns its own numerator, denominator,
window, minimum sample and rule. Nothing here is a score: small samples are reported as
"insufficient" with no percentage, and archived projects are excluded from active metrics exactly
as the workspace overview does.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import reading, writing_progress
from researchos.api.tasks import overdue_condition
from researchos.models import (
    OPEN_TASK_STATUSES,
    ExperimentRun,
    Meeting,
    Note,
    Paper,
    Project,
    Task,
    WeeklyReportVersion,
)
from researchos.schemas import (
    CapabilityDimension,
    CapabilityEvidence,
    CapabilityProfile,
    CapabilitySummary,
    CapabilityWindow,
)

ACTIVITY_DAYS = 90
MIN_READING_SAMPLE = 5
MIN_NOTES_SAMPLE = 5
MIN_WRITING_SAMPLE = 3
MIN_TASKS_SAMPLE = 3
MIN_EXPERIMENTS_SAMPLE = 2
MIN_COLLABORATION_SAMPLE = 3

SUMMARY_RULE = (
    "概要先按维度自身状态分类，再只汇总有足够数据的维度；"
    "不使用模型，不计算综合分。"
)


Basis = Literal["current_versions", "current_manuscripts", "current_tasks", "last_90_days"]
DimensionKey = Literal[
    "reading", "notes", "writing", "tasks", "experiments", "collaboration"
]


def _window(basis: Basis, since: datetime | None, until: datetime) -> CapabilityWindow:
    return CapabilityWindow(since=since, until=until, basis=basis)


def _dimension(
    *,
    key: DimensionKey,
    label: str,
    scope: Literal["user", "workspace"],
    numerator: int,
    denominator: int,
    minimum_sample: int,
    unit: str,
    window: CapabilityWindow,
    rule: str,
    evidence: list[CapabilityEvidence],
    empty_reason: str,
) -> CapabilityDimension:
    """Classify one metric without turning a small sample into a misleading percentage."""
    status: Literal["ok", "insufficient"]
    reason: str | None
    if denominator == 0:
        status, reason, percent = "insufficient", empty_reason, None
    elif denominator < minimum_sample:
        status, reason, percent = "insufficient", "small_sample", None
    else:
        status, reason = "ok", None
        percent = numerator * 100 // denominator
    return CapabilityDimension(
        key=key,
        label=label,
        scope=scope,
        status=status,
        reason=reason,
        numerator=numerator,
        denominator=denominator,
        percent=percent,
        sample_size=denominator,
        minimum_sample=minimum_sample,
        unit=unit,
        window=window,
        rule=rule,
        evidence=evidence,
    )


def compute(db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID) -> CapabilityProfile:
    computed_at = datetime.now(UTC)
    activity_since = computed_at - timedelta(days=ACTIVITY_DAYS)
    today = computed_at.date()

    active = set(
        db.scalars(
            select(Project.id).where(
                Project.workspace_id == workspace_id, Project.status == "active"
            )
        )
    )
    current_pdfs = (
        db.scalar(
            select(func.count())
            .select_from(Paper)
            .join(Project, Project.id == Paper.project_id)
            .where(
                Project.workspace_id == workspace_id,
                Project.status == "active",
                Paper.current_version_id.is_not(None),
            )
        )
        or 0
    )
    current_window = _window("current_versions", None, computed_at)
    activity_window = _window("last_90_days", activity_since, computed_at)

    dimensions = [
        _reading(db, workspace_id, user_id, active, current_pdfs, current_window),
        _notes(db, workspace_id, user_id, current_pdfs, activity_since, activity_window),
        _writing(db, workspace_id, active, computed_at),
        _tasks(db, workspace_id, user_id, today, computed_at),
        _experiments(db, workspace_id, user_id, activity_since, activity_window),
        _collaboration(db, workspace_id, user_id, active, activity_since, activity_window),
    ]

    measured = [dimension for dimension in dimensions if dimension.status == "ok"]
    insufficient = len(dimensions) - len(measured)
    parts = [
        f"共 {len(dimensions)} 个维度，{len(measured)} 个有足够数据，"
        f"{insufficient} 个数据不足。"
    ]
    if measured:
        values = "；".join(
            f"{item.label} {item.percent}%（{item.numerator}/{item.denominator} {item.unit}）"
            for item in measured
        )
        parts.append(f"有足够数据：{values}。其余维度未参与任何汇总；本概要不是能力评分。")
    else:
        parts.append("当前没有维度有足够数据，未生成任何百分比；本概要不是能力评分。")
    summary = CapabilitySummary(
        total=len(dimensions),
        measured=len(measured),
        insufficient=insufficient,
        headline="".join(parts),
        rule=SUMMARY_RULE,
    )
    return CapabilityProfile(
        generated_at=computed_at, dimensions=dimensions, summary=summary
    )


def _reading(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    active: set[uuid.UUID],
    current_pdfs: int,
    window: CapabilityWindow,
) -> CapabilityDimension:
    coverage = reading.coverage_by_project(db, workspace_id, user_id)
    read_versions = sum(
        card.read_versions for project_id, card in coverage.items() if project_id in active
    )
    return _dimension(
        key="reading",
        label="阅读覆盖",
        scope="user",
        numerator=read_versions,
        denominator=current_pdfs,
        minimum_sample=MIN_READING_SAMPLE,
        unit="篇当前 PDF",
        window=window,
        rule=(
            "分子：当前 PDF 版本中你标记为读过的数量；分母：活跃项目中当前 PDF 版本总数。"
            "只统计当前版本，换版后旧标记不计入。"
        ),
        evidence=[
            CapabilityEvidence(key="read_versions", label="已读当前 PDF", count=read_versions),
            CapabilityEvidence(key="current_versions", label="当前 PDF", count=current_pdfs),
        ],
        empty_reason="no_current_pdfs",
    )


def _notes(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    current_pdfs: int,
    activity_since: datetime,
    window: CapabilityWindow,
) -> CapabilityDimension:
    notes_authored, annotations_authored = db.execute(
        select(
            func.count(),
            func.count().filter(Note.anchor.is_not(None)),
        )
        .join(Project, Project.id == Note.project_id)
        .where(
            Project.workspace_id == workspace_id,
            Project.status == "active",
            Note.author_id == user_id,
            Note.created_at >= activity_since,
        )
    ).one()
    # A project note has no paper and must not inflate the paper-level numerator.
    papers_with_notes = (
        db.scalar(
            select(func.count(func.distinct(Note.paper_id)))
            .join(Project, Project.id == Note.project_id)
            .join(
                Paper,
                (Paper.id == Note.paper_id) & (Paper.current_version_id.is_not(None)),
            )
            .where(
                Project.workspace_id == workspace_id,
                Project.status == "active",
                Note.author_id == user_id,
                Note.created_at >= activity_since,
                Note.paper_id.is_not(None),
            )
        )
        or 0
    )
    return _dimension(
        key="notes",
        label="笔记与批注",
        scope="user",
        numerator=papers_with_notes,
        denominator=current_pdfs,
        minimum_sample=MIN_NOTES_SAMPLE,
        unit="篇有笔记的文献",
        window=window,
        rule=(
            "分子：近 90 天你在活跃项目中留下笔记或批注的当前 PDF 文献数（按文献去重）；"
            "分母：活跃项目中当前 PDF 版本总数。项目笔记只计入活动条数，不计入覆盖。"
        ),
        evidence=[
            CapabilityEvidence(key="notes_authored", label="笔记", count=notes_authored),
            CapabilityEvidence(
                key="annotations_authored", label="批注", count=annotations_authored
            ),
        ],
        empty_reason="no_current_pdfs",
    )


def _writing(
    db: Session,
    workspace_id: uuid.UUID,
    active: set[uuid.UUID],
    computed_at: datetime,
) -> CapabilityDimension:
    progress = writing_progress.by_project(db, workspace_id)
    manuscripts = sum(
        card.manuscripts for project_id, card in progress.items() if project_id in active
    )
    drafted = sum(card.drafted for project_id, card in progress.items() if project_id in active)
    chapters = sum(card.chapters for project_id, card in progress.items() if project_id in active)
    confirmed = sum(
        card.confirmed_chapters
        for project_id, card in progress.items()
        if project_id in active
    )
    return _dimension(
        key="writing",
        label="写作进度",
        scope="workspace",
        numerator=confirmed,
        denominator=chapters,
        minimum_sample=MIN_WRITING_SAMPLE,
        unit="个章节",
        window=_window("current_manuscripts", None, computed_at),
        rule=(
            "分子：活跃项目当前稿件版本中人工确认的章节数；分母：这些版本记录的章节总数，"
            "仅统计已有草稿或确认过章节的稿件。字数不等于完成度。"
        ),
        evidence=[
            CapabilityEvidence(key="manuscripts", label="稿件", count=manuscripts),
            CapabilityEvidence(key="drafted_manuscripts", label="已有草稿", count=drafted),
            CapabilityEvidence(key="chapters", label="章节", count=chapters),
        ],
        empty_reason="no_tracked_chapters",
    )


def _tasks(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    today: date,
    computed_at: datetime,
) -> CapabilityDimension:
    rows = db.execute(
        select(
            Task.status,
            func.count(),
            func.count().filter(overdue_condition(today)),
        )
        .join(Project, Project.id == Task.project_id)
        .where(
            Project.workspace_id == workspace_id,
            Project.status == "active",
            Task.assignee_id == user_id,
        )
        .group_by(Task.status)
    ).all()
    counts = {status: count for status, count, _ in rows}
    overdue = sum(late for _, _, late in rows)
    done = counts.get("done", 0)
    open_count = sum(counts.get(status, 0) for status in OPEN_TASK_STATUSES)
    eligible = done + open_count
    assigned = sum(counts.values())
    empty_reason = "no_assigned_tasks" if assigned == 0 else "all_tasks_cancelled"
    return _dimension(
        key="tasks",
        label="任务完成",
        scope="user",
        numerator=done,
        denominator=eligible,
        minimum_sample=MIN_TASKS_SAMPLE,
        unit="个任务",
        window=_window("current_tasks", None, computed_at),
        rule=(
            "分子：分给你且在活跃项目中已完成的任务数；分母：分给你的未取消任务数"
            "（待办、进行中、受阻、已完成）。逾期数只作为证据，不进入分子或分母。"
        ),
        evidence=[
            CapabilityEvidence(key="done_tasks", label="已完成", count=done),
            CapabilityEvidence(key="open_tasks", label="未完成", count=open_count),
            CapabilityEvidence(key="overdue_tasks", label="逾期", count=overdue),
        ],
        empty_reason=empty_reason,
    )


def _experiments(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    activity_since: datetime,
    window: CapabilityWindow,
) -> CapabilityDimension:
    outcome = ExperimentRun.record["outcome"].astext
    rows = db.execute(
        select(outcome, func.count())
        .join(Project, Project.id == ExperimentRun.project_id)
        .where(
            Project.workspace_id == workspace_id,
            Project.status == "active",
            ExperimentRun.created_by == user_id,
            ExperimentRun.created_at >= activity_since,
        )
        .group_by(outcome)
    ).all()
    counts = {value: count for value, count in rows}
    completed = counts.get("completed", 0)
    failed = counts.get("failed", 0)
    return _dimension(
        key="experiments",
        label="实验运行",
        scope="user",
        numerator=completed,
        denominator=completed + failed,
        minimum_sample=MIN_EXPERIMENTS_SAMPLE,
        unit="次运行",
        window=window,
        rule=(
            "分子：近 90 天你在活跃项目中登记且结果为 completed 的运行数；"
            "分母：同期你登记的 completed 与 failed 运行数。没有实验记录时标注数据不足，"
            "不推测实验能力。"
        ),
        evidence=[
            CapabilityEvidence(key="completed_runs", label="completed", count=completed),
            CapabilityEvidence(key="failed_runs", label="failed", count=failed),
        ],
        empty_reason="no_experiments",
    )


def _collaboration(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    active: set[uuid.UUID],
    activity_since: datetime,
    window: CapabilityWindow,
) -> CapabilityDimension:
    meeting_scope = (
        Project.workspace_id == workspace_id,
        Project.status == "active",
        Meeting.created_by == user_id,
        Meeting.created_at >= activity_since,
    )
    report_scope = (
        Project.workspace_id == workspace_id,
        Project.status == "active",
        WeeklyReportVersion.created_by == user_id,
        WeeklyReportVersion.created_at >= activity_since,
    )
    meetings_created = (
        db.scalar(
            select(func.count())
            .select_from(Meeting)
            .join(Project, Project.id == Meeting.project_id)
            .where(*meeting_scope)
        )
        or 0
    )
    weekly_reports_saved = (
        db.scalar(
            select(func.count())
            .select_from(WeeklyReportVersion)
            .join(Project, Project.id == WeeklyReportVersion.project_id)
            .where(*report_scope)
        )
        or 0
    )
    meeting_projects = set(
        db.scalars(
            select(Meeting.project_id)
            .join(Project, Project.id == Meeting.project_id)
            .where(*meeting_scope)
            .distinct()
        )
    )
    report_projects = set(
        db.scalars(
            select(WeeklyReportVersion.project_id)
            .join(Project, Project.id == WeeklyReportVersion.project_id)
            .where(*report_scope)
            .distinct()
        )
    )
    participating = len(meeting_projects | report_projects)
    return _dimension(
        key="collaboration",
        label="组会与周报参与",
        scope="user",
        numerator=participating,
        denominator=len(active),
        minimum_sample=MIN_COLLABORATION_SAMPLE,
        unit="个活跃项目",
        window=window,
        rule=(
            "分子：近 90 天你在其中登记过组会或保存过周报版本的活跃项目数；"
            "分母：活跃项目数。系统没有签到或出勤记录，只统计有记录的登记与编写行为。"
        ),
        evidence=[
            CapabilityEvidence(
                key="meetings_created", label="登记组会", count=meetings_created
            ),
            CapabilityEvidence(
                key="weekly_reports_saved", label="保存周报", count=weekly_reports_saved
            ),
            CapabilityEvidence(
                key="active_projects", label="活跃项目", count=len(active)
            ),
        ],
        empty_reason="no_active_projects",
    )
