"""Team hub, team daily report and collaboration recommendations (TEAM-04/05/06).

All three endpoints are read-only, workspace-scoped and deterministic. They aggregate existing
objects; no table, migration, model call or network request is added.
"""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import Uuid, and_, func, literal, or_, select, union_all
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from researchos import collaboration, team_roles
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import (
    OPEN_TASK_STATUSES,
    Decision,
    DeliveryArchive,
    ExperimentArtifact,
    ExperimentFlowRun,
    ExperimentInputVersion,
    ExperimentRun,
    GlossaryTerm,
    LiteratureMatrixCell,
    Manuscript,
    ManuscriptVersion,
    MatrixDimension,
    Meeting,
    MeetingOccurrence,
    Milestone,
    MilestoneVersion,
    Note,
    Paper,
    PaperVersion,
    Project,
    ProjectMemory,
    ResearchEvent,
    ResearchQuestion,
    SubmissionDeadline,
    Task,
    User,
    WeeklyReportVersion,
    Workspace,
    WorkspaceMember,
)
from researchos.security import current_user, require_workspace

router = APIRouter(prefix="/workspaces", tags=["team"])
PRIVATE = "private, no-store"

DEFAULT_LIMIT = 10
MAX_LIMIT = 50
PROJECT_SCAN_LIMIT = 500
MEMBER_LIMIT = 500
PAPER_SIGNAL_LIMIT = 1000
OBJECT_SIGNAL_LIMIT = 2000
CELL_SIGNAL_LIMIT = 2000
EVENT_LIMIT = 200
FEEDBACK_TEXT_LIMIT = 280
EVIDENCE_LIMIT = 4
OVERLAP_ITEM_LIMIT = 8
METHOD_ITEM_LIMIT = 6
DEFAULT_RECENT_DAYS = 14
MAX_REPORT_DAYS = 31

TEAM_PRIVACY = (
    "只聚合本工作区内共享的项目、组会、稿件、投稿、实验资源和已保存周报栏目；"
    "不读取笔记正文、用户私人记忆或其他工作区。"
)
REPORT_PRIVACY = (
    "只统计本工作区内共享的项目活动。个人阅读标记、私人记忆、其他工作区对象和"
    "未知对象类型不会进入团队日报。"
)
RECOMMENDATION_PRIVACY = {
    "scope": "workspace_shared",
    "uses": [
        "project.name",
        "project.goal",
        "paper.title",
        "matrix.cell",
        "member.display_name",
    ],
    "excludes": [
        "note.body",
        "manuscript.content",
        "project_memory.body",
        "decision.body",
        "experiment_run.record",
        "user_memory",
        "other_workspaces",
    ],
    "note": (
        "推荐只使用工作区内共享字段的确定性关键词交集，不调用模型，不代表对成员的评价，"
        "也不授予任何访问权限。"
    ),
}
RECOMMENDATION_NOTE = (
    "依据工作区内共享的项目名称/目标、文献标题和矩阵单元格；"
    "未使用笔记正文、稿件内容、私人记忆或实验运行记录。"
)
FEEDBACK_NOTE = (
    "当前版本没有独立的反馈表；反馈来自每个项目最新一版已保存周报的"
    "“问题”和“待讨论事项”栏目。完整内容请打开项目周报。"
)

# Only shared project objects may appear in the team report. Anything not listed here stays
# private by default; this is deliberate so a future private object cannot leak by accident.
SHARED_OBJECT_TYPES = frozenset(
    {
        "project",
        "paper",
        "paper_version",
        "note",
        "task",
        "meeting",
        "submission",
        "milestone",
        "glossary_term",
        "memory",
        "decision",
        "experiment_run",
        "experiment_input",
        "experiment_artifact",
    }
)

EVENT_LABELS = {
    "project.created": "创建项目",
    "project.updated": "修改项目",
    "paper.imported": "导入文献",
    "paper.parse_queued": "解析排队",
    "paper.parsed": "解析成功",
    "paper.parse_failed": "解析失败",
    "paper.parse_cancelled": "解析已取消",
    "paper.metadata_updated": "修改文献信息",
    "paper.deleted": "删除文献",
    "note.created": "新建笔记",
    "note.updated": "修改笔记",
    "note.deleted": "删除笔记",
    "task.created": "新建任务",
    "task.updated": "修改任务",
    "task.deleted": "删除任务",
    "meeting.created": "新建组会",
    "meeting.updated": "修改组会",
    "meeting.deleted": "删除组会",
    "meeting.cancelled": "取消组会",
    "meeting.imported": "导入组会",
    "meeting.consent_granted": "记录组会同意",
    "meeting.consent_revoked": "撤销组会同意",
    "meeting.recording_started": "开始录音",
    "meeting.recording_stopped": "停止录音",
    "meeting.speaker_named": "命名发言人",
    "meeting.speaker_unnamed": "恢复匿名发言人",
    "meeting.minutes_drafted": "保存会议纪要草稿",
    "meeting.minutes_finalized": "定稿会议纪要",
    "milestone.created": "新建里程碑",
    "milestone.updated": "修改里程碑",
    "milestone.accept": "验收里程碑",
    "milestone.reopen": "重新打开里程碑",
    "milestone.archive": "归档里程碑",
    "milestone.restore": "恢复里程碑",
    "glossary.created": "添加术语",
    "glossary.updated": "修改术语",
    "glossary.deleted": "删除术语",
    "glossary.imported": "导入术语",
    "submission.create": "登记投稿",
    "submission.update": "修改投稿",
    "submission.delete": "删除投稿",
    "memory.create": "新建项目记忆",
    "memory.update": "修改项目记忆",
    "memory.delete": "删除项目记忆",
    "decision.create": "新建决策",
    "decision.update": "修改决策",
    "decision.delete": "删除决策",
    "experiment.created": "登记实验",
    "experiment.updated": "更新实验",
    "experiment_run.rerun": "重新运行实验",
    "experiment_input.created": "登记实验输入",
    "experiment_input.deleted": "删除实验输入",
    "experiment_artifact.created": "上传结果附件",
    "experiment_artifact.deleted": "删除结果附件",
    "project.update_proposed": "提交项目更新提议",
    "project.update_applied": "应用项目更新",
    "project.update_confirmed": "确认项目更新",
    "project.update_rejected": "拒绝项目更新",
    "project.update_policy_changed": "修改项目更新策略",
    "project.policy_changed": "修改项目更新策略",
}

# Chinese names by event-type prefix, so a known object with an unlisted verb still gets a
# readable label instead of leaking the raw English event type into the team report.
OBJECT_LABELS = {
    "project": "项目",
    "paper": "文献",
    "paper_version": "文献版本",
    "note": "笔记",
    "task": "任务",
    "meeting": "组会",
    "submission": "投稿",
    "milestone": "里程碑",
    "glossary": "术语",
    "glossary_term": "术语",
    "memory": "项目记忆",
    "decision": "决策",
    "experiment": "实验",
    "experiment_run": "实验运行",
    "experiment_input": "实验输入",
    "experiment_artifact": "结果附件",
    "member": "成员",
    "workspace": "工作区",
    "workspace_member": "成员",
    "shared_literature": "共享文献",
    "outcome": "成果",
    "manuscript": "稿件",
    "experiment_protocol": "实验协议",
    "reading": "阅读",
    "user_memory": "个人记忆",
}

TeamStatus = Literal["active", "archived"]
ReportZone = Literal["UTC", "Asia/Shanghai"]


def _event_label(event_type: str) -> str:
    label = EVENT_LABELS.get(event_type)
    if label is not None:
        return label
    prefix = event_type.split(".", 1)[0]
    name = OBJECT_LABELS.get(prefix)
    return f"{name}更新" if name is not None else "活动更新"


def _short(value: str, limit: int) -> tuple[str, bool]:
    text = " ".join(value.split())
    if len(text) <= limit:
        return text, False
    return text[: limit - 1] + "…", True


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _object_href(project_id: uuid.UUID, object_type: str, object_id: uuid.UUID) -> str:
    base = f"/projects/{project_id}"
    if object_type == "paper":
        return f"{base}/papers/{object_id}"
    if object_type == "milestone":
        return f"{base}#milestones"
    if object_type == "meeting":
        return f"{base}#project-meetings"
    if object_type == "submission":
        return f"{base}#project-submissions"
    if object_type in {"experiment_run", "experiment_input", "experiment_artifact"}:
        return f"{base}#project-experiments"
    if object_type == "note":
        return f"{base}#notes"
    if object_type == "memory":
        return f"{base}#project-memory"
    if object_type == "glossary_term":
        return f"{base}#project-information"
    return base


def _titles(
    db: Session, workspace_id: uuid.UUID, wanted: set[tuple[str, uuid.UUID]]
) -> dict[tuple[str, uuid.UUID], str | None]:
    """Human titles for event objects in a fixed number of queries per object type.

    Note bodies are never read: a note event carries no title here, only its label.
    """
    by_type: dict[str, set[uuid.UUID]] = defaultdict(set)
    for object_type, object_id in wanted:
        by_type[object_type].add(object_id)
    titles: dict[tuple[str, uuid.UUID], str | None] = {}

    simple: dict[str, tuple[type[Any], Any, Any]] = {
        "project": (Project, Project.name, Project.workspace_id),
        "paper": (Paper, Paper.title, Paper.workspace_id),
        "task": (Task, Task.title, Task.workspace_id),
        "meeting": (Meeting, Meeting.title, Meeting.workspace_id),
        "submission": (
            SubmissionDeadline,
            SubmissionDeadline.venue,
            SubmissionDeadline.workspace_id,
        ),
        "glossary_term": (GlossaryTerm, GlossaryTerm.source, GlossaryTerm.workspace_id),
        "memory": (ProjectMemory, ProjectMemory.title, ProjectMemory.workspace_id),
        "decision": (Decision, Decision.title, Decision.workspace_id),
    }
    for object_type, (table, column, workspace_column) in simple.items():
        ids = by_type.get(object_type)
        if not ids:
            continue
        rows = db.execute(
            select(table.id, column).where(table.id.in_(ids), workspace_column == workspace_id)
        ).all()
        for object_id, title in rows:
            titles[object_type, object_id] = title

    milestone_ids = by_type.get("milestone")
    if milestone_ids:
        rows = db.execute(
            select(Milestone.id, MilestoneVersion.title)
            .join(
                MilestoneVersion,
                and_(
                    MilestoneVersion.milestone_id == Milestone.id,
                    MilestoneVersion.version == Milestone.current_version,
                ),
            )
            .join(Project, Project.id == Milestone.project_id)
            .where(Milestone.id.in_(milestone_ids), Project.workspace_id == workspace_id)
        ).all()
        for object_id, title in rows:
            titles["milestone", object_id] = title

    version_ids = by_type.get("paper_version")
    if version_ids:
        rows = db.execute(
            select(PaperVersion.id, Paper.title)
            .join(Paper, Paper.id == PaperVersion.paper_id)
            .where(
                PaperVersion.id.in_(version_ids),
                PaperVersion.workspace_id == workspace_id,
            )
        ).all()
        for object_id, title in rows:
            titles["paper_version", object_id] = title

    input_ids = by_type.get("experiment_input")
    if input_ids:
        rows = db.execute(
            select(ExperimentInputVersion.id, ExperimentInputVersion.name)
            .join(Project, Project.id == ExperimentInputVersion.project_id)
            .where(
                ExperimentInputVersion.id.in_(input_ids),
                Project.workspace_id == workspace_id,
            )
        ).all()
        for object_id, title in rows:
            titles["experiment_input", object_id] = title

    artifact_ids = by_type.get("experiment_artifact")
    if artifact_ids:
        rows = db.execute(
            select(ExperimentArtifact.id, ExperimentArtifact.filename)
            .join(ExperimentRun, ExperimentRun.id == ExperimentArtifact.run_id)
            .join(Project, Project.id == ExperimentRun.project_id)
            .where(
                ExperimentArtifact.id.in_(artifact_ids),
                Project.workspace_id == workspace_id,
            )
        ).all()
        for object_id, title in rows:
            titles["experiment_artifact", object_id] = title

    return titles


# ---------------------------------------------------------------------------------------------
# TEAM-04: workspace hub
# ---------------------------------------------------------------------------------------------


class HubProjectItem(BaseModel):
    id: uuid.UUID
    name: str
    status: TeamStatus
    updated_at: datetime
    read_only: bool
    href: str


class HubProjects(BaseModel):
    total: int
    active: int
    archived: int
    items: list[HubProjectItem]
    truncated: bool


class HubMeetingItem(BaseModel):
    meeting_id: uuid.UUID
    occurrence_id: uuid.UUID | None
    title: str
    project_id: uuid.UUID
    project_name: str
    project_status: TeamStatus
    starts_at: datetime
    href: str


class HubMeetings(BaseModel):
    upcoming: list[HubMeetingItem]
    recent: list[HubMeetingItem]
    truncated_upcoming: bool
    truncated_recent: bool


class HubOutcomeItem(BaseModel):
    title: str
    detail: str | None
    project_id: uuid.UUID
    project_name: str
    project_status: TeamStatus
    at: datetime
    version: int | None
    href: str


class HubOutcomes(BaseModel):
    manuscripts: list[HubOutcomeItem]
    deliveries: list[HubOutcomeItem]
    submissions: list[HubOutcomeItem]
    truncated_manuscripts: bool
    truncated_deliveries: bool
    truncated_submissions: bool


class HubResourceItem(BaseModel):
    project_id: uuid.UUID
    project_name: str
    project_status: TeamStatus
    datasets: int
    environments: int
    artifacts: int
    href: str


class HubResources(BaseModel):
    datasets: int
    environments: int
    artifacts: int
    items: list[HubResourceItem]
    truncated: bool


class HubFeedbackItem(BaseModel):
    kind: Literal["problem", "discussion"]
    label: str
    text: str
    text_truncated: bool
    project_id: uuid.UUID
    project_name: str
    project_status: TeamStatus
    report_id: uuid.UUID
    period_start: date
    period_end: date
    version: int
    at: datetime
    href: str


class HubFeedback(BaseModel):
    items: list[HubFeedbackItem]
    truncated: bool
    note: str


class TeamHubOut(BaseModel):
    workspace_id: uuid.UUID
    generated_at: datetime
    project_filter: Literal["active", "archived", "all"]
    limit: int
    recent_days: int
    projects: HubProjects
    meetings: HubMeetings
    outcomes: HubOutcomes
    resources: HubResources
    feedback: HubFeedback
    privacy_note: str


def _project_scope(
    db: Session, workspace_id: uuid.UUID, status: str
) -> tuple[dict[str, int], list[Project], bool]:
    counts = dict(
        db.execute(
            select(Project.status, func.count())
            .where(Project.workspace_id == workspace_id)
            .group_by(Project.status)
        ).all()
    )
    statement = select(Project).where(Project.workspace_id == workspace_id)
    if status != "all":
        statement = statement.where(Project.status == status)
    rows = list(
        db.scalars(
            statement.order_by(Project.created_at.desc(), Project.id).limit(PROJECT_SCAN_LIMIT + 1)
        )
    )
    truncated = len(rows) > PROJECT_SCAN_LIMIT
    return counts, rows[:PROJECT_SCAN_LIMIT], truncated


def _meeting_items(
    db: Session,
    workspace_id: uuid.UUID,
    project_ids: set[uuid.UUID],
    *,
    start: datetime | None,
    end: datetime | None,
    limit: int,
    newest_first: bool,
) -> tuple[list[HubMeetingItem], bool]:
    if not project_ids:
        return [], False
    single = select(
        Meeting.id.label("meeting_id"),
        Meeting.title.label("title"),
        Meeting.project_id.label("project_id"),
        Meeting.starts_at.label("starts_at"),
        literal(None, type_=Uuid()).label("occurrence_id"),
    ).where(
        Meeting.workspace_id == workspace_id,
        Meeting.project_id.in_(project_ids),
        Meeting.repeat_weeks.is_(None),
        Meeting.cancelled_at.is_(None),
    )
    recurring = (
        select(
            Meeting.id.label("meeting_id"),
            Meeting.title.label("title"),
            Meeting.project_id.label("project_id"),
            MeetingOccurrence.starts_at.label("starts_at"),
            MeetingOccurrence.id.label("occurrence_id"),
        )
        .join(MeetingOccurrence, MeetingOccurrence.meeting_id == Meeting.id)
        .where(
            Meeting.workspace_id == workspace_id,
            Meeting.project_id.in_(project_ids),
            Meeting.repeat_weeks.is_not(None),
            Meeting.cancelled_at.is_(None),
            MeetingOccurrence.state == "scheduled",
        )
    )
    candidates = union_all(single, recurring).subquery()
    filters = []
    if start is not None:
        filters.append(candidates.c.starts_at >= start)
    if end is not None:
        filters.append(candidates.c.starts_at < end)
    ordering = (
        (candidates.c.starts_at.desc(), candidates.c.meeting_id.desc())
        if newest_first
        else (candidates.c.starts_at.asc(), candidates.c.meeting_id.asc())
    )
    rows = db.execute(
        select(
            candidates.c.meeting_id,
            candidates.c.occurrence_id,
            candidates.c.title,
            candidates.c.project_id,
            candidates.c.starts_at,
            Project.name,
            Project.status,
        )
        .join(Project, Project.id == candidates.c.project_id)
        .where(*filters)
        .order_by(*ordering, candidates.c.occurrence_id.asc().nulls_last())
        .limit(limit + 1)
    ).all()
    truncated = len(rows) > limit
    items = [
        HubMeetingItem(
            meeting_id=meeting_id,
            occurrence_id=occurrence_id,
            title=title,
            project_id=project_id,
            project_name=project_name,
            project_status=cast(TeamStatus, project_status),
            starts_at=_utc(starts_at),
            href=f"/projects/{project_id}#project-meetings",
        )
        for (
            meeting_id,
            occurrence_id,
            title,
            project_id,
            starts_at,
            project_name,
            project_status,
        ) in rows[:limit]
    ]
    return items, truncated


def _manuscript_outcomes(
    db: Session, project_ids: set[uuid.UUID], limit: int
) -> tuple[list[HubOutcomeItem], bool]:
    if not project_ids:
        return [], False
    rows = db.execute(
        select(
            ResearchQuestion.id.label("question_id"),
            ResearchQuestion.question,
            ManuscriptVersion.version_no,
            ManuscriptVersion.created_at,
            ManuscriptVersion.content["title"].as_string().label("title"),
            Project.id.label("project_id"),
            Project.name.label("project_name"),
            Project.status.label("project_status"),
        )
        .select_from(ResearchQuestion)
        .join(Manuscript, Manuscript.question_id == ResearchQuestion.id)
        .join(
            ManuscriptVersion,
            and_(
                ManuscriptVersion.manuscript_id == Manuscript.id,
                ManuscriptVersion.version_no == Manuscript.latest_version,
            ),
        )
        .join(Project, Project.id == ResearchQuestion.project_id)
        .where(ResearchQuestion.project_id.in_(project_ids))
        .order_by(ManuscriptVersion.created_at.desc(), ManuscriptVersion.id.desc())
        .limit(limit + 1)
    ).all()
    truncated = len(rows) > limit
    items = [
        HubOutcomeItem(
            title=title or question,
            detail=None,
            project_id=project_id,
            project_name=project_name,
            project_status=cast(TeamStatus, project_status),
            at=_utc(created_at),
            version=version_no,
            href=f"/projects/{project_id}#project-questions",
        )
        for (
            _question_id,
            question,
            version_no,
            created_at,
            title,
            project_id,
            project_name,
            project_status,
        ) in rows[:limit]
    ]
    return items, truncated


def _delivery_outcomes(
    db: Session, project_ids: set[uuid.UUID], limit: int
) -> tuple[list[HubOutcomeItem], bool]:
    if not project_ids:
        return [], False
    rows = db.execute(
        select(
            DeliveryArchive.report_id,
            DeliveryArchive.created_at,
            WeeklyReportVersion.start_date,
            WeeklyReportVersion.end_date,
            WeeklyReportVersion.timezone,
            WeeklyReportVersion.version,
            Project.id.label("project_id"),
            Project.name.label("project_name"),
            Project.status.label("project_status"),
        )
        .join(WeeklyReportVersion, WeeklyReportVersion.id == DeliveryArchive.report_id)
        .join(Project, Project.id == WeeklyReportVersion.project_id)
        .where(WeeklyReportVersion.project_id.in_(project_ids))
        .order_by(DeliveryArchive.created_at.desc(), DeliveryArchive.report_id.desc())
        .limit(limit + 1)
    ).all()
    truncated = len(rows) > limit
    items = [
        HubOutcomeItem(
            title="组会成果包",
            detail=f"{start_date} 至 {end_date}（{timezone}）",
            project_id=project_id,
            project_name=project_name,
            project_status=cast(TeamStatus, project_status),
            at=_utc(created_at),
            version=version,
            href=f"/projects/{project_id}#project-reports",
        )
        for (
            _report_id,
            created_at,
            start_date,
            end_date,
            timezone,
            version,
            project_id,
            project_name,
            project_status,
        ) in rows[:limit]
    ]
    return items, truncated


def _submission_outcomes(
    db: Session, project_ids: set[uuid.UUID], limit: int
) -> tuple[list[HubOutcomeItem], bool]:
    if not project_ids:
        return [], False
    rows = db.execute(
        select(
            SubmissionDeadline.venue,
            SubmissionDeadline.deadline_at,
            SubmissionDeadline.timezone,
            SubmissionDeadline.created_at,
            Project.id.label("project_id"),
            Project.name.label("project_name"),
            Project.status.label("project_status"),
        )
        .join(Project, Project.id == SubmissionDeadline.project_id)
        .where(SubmissionDeadline.project_id.in_(project_ids))
        .order_by(SubmissionDeadline.deadline_at.asc(), SubmissionDeadline.id)
        .limit(limit + 1)
    ).all()
    truncated = len(rows) > limit
    items = [
        HubOutcomeItem(
            title=venue,
            detail=timezone,
            project_id=project_id,
            project_name=project_name,
            project_status=cast(TeamStatus, project_status),
            at=_utc(deadline_at),
            version=None,
            href=f"/projects/{project_id}#project-submissions",
        )
        for (
            venue,
            deadline_at,
            timezone,
            _created_at,
            project_id,
            project_name,
            project_status,
        ) in rows[:limit]
    ]
    return items, truncated


def _resource_counts(
    db: Session, project_ids: set[uuid.UUID]
) -> tuple[dict[str, int], dict[uuid.UUID, dict[str, int]]]:
    datasets = environments = artifacts = 0
    by_project: dict[uuid.UUID, dict[str, int]] = defaultdict(
        lambda: {"datasets": 0, "environments": 0, "artifacts": 0}
    )
    if not project_ids:
        return {"datasets": 0, "environments": 0, "artifacts": 0}, by_project
    input_rows = db.execute(
        select(
            ExperimentInputVersion.project_id,
            ExperimentInputVersion.kind,
            func.count(),
        )
        .where(ExperimentInputVersion.project_id.in_(project_ids))
        .group_by(ExperimentInputVersion.project_id, ExperimentInputVersion.kind)
    ).all()
    for project_id, kind, count in input_rows:
        if kind == "dataset":
            datasets += count
            by_project[project_id]["datasets"] += count
        else:
            environments += count
            by_project[project_id]["environments"] += count
    artifact_rows = db.execute(
        select(ExperimentRun.project_id, func.count())
        .select_from(ExperimentArtifact)
        .join(ExperimentRun, ExperimentRun.id == ExperimentArtifact.run_id)
        .where(ExperimentRun.project_id.in_(project_ids))
        .group_by(ExperimentRun.project_id)
    ).all()
    for project_id, count in artifact_rows:
        artifacts += count
        by_project[project_id]["artifacts"] += count
    return (
        {"datasets": datasets, "environments": environments, "artifacts": artifacts},
        by_project,
    )


def _feedback_items(
    db: Session, project_ids: set[uuid.UUID], limit: int
) -> tuple[list[HubFeedbackItem], bool]:
    if not project_ids:
        return [], False
    rows = db.execute(
        select(WeeklyReportVersion, Project.name, Project.status)
        .join(Project, Project.id == WeeklyReportVersion.project_id)
        .where(WeeklyReportVersion.project_id.in_(project_ids))
        .ext(distinct_on(WeeklyReportVersion.project_id))
        .order_by(
            WeeklyReportVersion.project_id,
            WeeklyReportVersion.created_at.desc(),
            WeeklyReportVersion.id.desc(),
        )
    ).all()
    collected: list[HubFeedbackItem] = []
    for report, project_name, project_status in rows:
        raw_content = report.content
        content: dict = raw_content if isinstance(raw_content, dict) else {}
        raw_sections = content.get("sections")
        sections: dict = raw_sections if isinstance(raw_sections, dict) else {}
        for kind, label in (("problems", "问题"), ("discussion", "待讨论事项")):
            raw = sections.get(kind)
            if not isinstance(raw, str) or not raw.strip():
                continue
            text, cut = _short(raw, FEEDBACK_TEXT_LIMIT)
            collected.append(
                HubFeedbackItem(
                    kind="problem" if kind == "problems" else "discussion",
                    label=label,
                    text=text,
                    text_truncated=cut,
                    project_id=report.project_id,
                    project_name=project_name,
                    project_status=cast(TeamStatus, project_status),
                    report_id=report.id,
                    period_start=report.start_date,
                    period_end=report.end_date,
                    version=report.version,
                    at=_utc(report.created_at),
                    href=f"/projects/{report.project_id}#project-reports",
                )
            )
    collected.sort(key=lambda item: (-item.at.timestamp(), item.project_name, item.label))
    return collected[:limit], len(collected) > limit


@router.get("/{workspace_id}/team-hub", response_model=TeamHubOut)
def team_hub(
    workspace_id: uuid.UUID,
    response: Response,
    project_status: Literal["active", "archived", "all"] = "all",
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    recent_days: int = Query(DEFAULT_RECENT_DAYS, ge=0, le=90),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TeamHubOut:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    now = datetime.now(UTC)
    counts, projects, scan_truncated = _project_scope(db, workspace_id, project_status)
    project_ids = {project.id for project in projects}
    project_map = {project.id: project for project in projects}
    limit_projects = projects[:limit]

    upcoming, truncated_upcoming = _meeting_items(
        db,
        workspace_id,
        project_ids,
        start=now,
        end=None,
        limit=limit,
        newest_first=False,
    )
    recent, truncated_recent = _meeting_items(
        db,
        workspace_id,
        project_ids,
        start=now - timedelta(days=recent_days),
        end=now,
        limit=limit,
        newest_first=True,
    )

    manuscripts, truncated_manuscripts = _manuscript_outcomes(db, project_ids, limit)
    deliveries, truncated_deliveries = _delivery_outcomes(db, project_ids, limit)
    submissions, truncated_submissions = _submission_outcomes(db, project_ids, limit)

    totals, resource_counts = _resource_counts(db, project_ids)
    resource_items = sorted(
        (
            HubResourceItem(
                project_id=project_id,
                project_name=project_map[project_id].name,
                project_status=cast(TeamStatus, project_map[project_id].status),
                datasets=counts_for_project["datasets"],
                environments=counts_for_project["environments"],
                artifacts=counts_for_project["artifacts"],
                href=f"/projects/{project_id}#project-experiments",
            )
            for project_id, counts_for_project in resource_counts.items()
            if project_id in project_map
        ),
        key=lambda item: (
            -(item.datasets + item.environments + item.artifacts),
            item.project_name,
            str(item.project_id),
        ),
    )
    resource_truncated = len(resource_items) > limit
    resource_items = resource_items[:limit]

    feedback, feedback_truncated = _feedback_items(db, project_ids, limit)

    return TeamHubOut(
        workspace_id=workspace_id,
        generated_at=now,
        project_filter=project_status,
        limit=limit,
        recent_days=recent_days,
        projects=HubProjects(
            total=sum(counts.values()),
            active=counts.get("active", 0),
            archived=counts.get("archived", 0),
            items=[
                HubProjectItem(
                    id=project.id,
                    name=project.name,
                    status=cast(TeamStatus, project.status),
                    updated_at=_utc(project.updated_at),
                    read_only=project.status == "archived",
                    href=f"/projects/{project.id}",
                )
                for project in limit_projects
            ],
            truncated=len(projects) > limit or scan_truncated,
        ),
        meetings=HubMeetings(
            upcoming=upcoming,
            recent=recent,
            truncated_upcoming=truncated_upcoming,
            truncated_recent=truncated_recent,
        ),
        outcomes=HubOutcomes(
            manuscripts=manuscripts,
            deliveries=deliveries,
            submissions=submissions,
            truncated_manuscripts=truncated_manuscripts,
            truncated_deliveries=truncated_deliveries,
            truncated_submissions=truncated_submissions,
        ),
        resources=HubResources(
            datasets=totals["datasets"],
            environments=totals["environments"],
            artifacts=totals["artifacts"],
            items=resource_items,
            truncated=resource_truncated,
        ),
        feedback=HubFeedback(
            items=feedback,
            truncated=feedback_truncated,
            note=FEEDBACK_NOTE,
        ),
        privacy_note=TEAM_PRIVACY,
    )


# ---------------------------------------------------------------------------------------------
# TEAM-05: team daily report
# ---------------------------------------------------------------------------------------------


class ReportWindow(BaseModel):
    start: date
    end: date
    timezone: ReportZone
    start_at: datetime
    end_at: datetime
    days: int


class TeamReportItem(BaseModel):
    event_id: uuid.UUID
    event_type: str
    label: str
    title: str | None
    project_id: uuid.UUID
    project_name: str
    project_status: TeamStatus
    actor_id: uuid.UUID | None
    actor_name: str
    object_type: str
    object_id: uuid.UUID
    href: str
    created_at: datetime


class TeamReportMember(BaseModel):
    actor_id: uuid.UUID | None
    actor_name: str
    event_count: int
    event_ids: list[uuid.UUID]


class TeamReportProject(BaseModel):
    project_id: uuid.UUID
    project_name: str
    project_status: TeamStatus
    event_count: int
    event_ids: list[uuid.UUID]


class TeamReportTotals(BaseModel):
    events: int
    members: int
    projects: int
    days: int
    truncated: bool
    note: str


class TeamDailyReportOut(BaseModel):
    workspace_id: uuid.UUID
    generated_at: datetime
    status: Literal["ok", "empty"]
    reason: Literal["no_activity"] | None
    window: ReportWindow
    totals: TeamReportTotals
    items: list[TeamReportItem]
    by_member: list[TeamReportMember]
    by_project: list[TeamReportProject]
    privacy_note: str


def _report_window(
    start: date | None, end: date | None, timezone: ReportZone
) -> tuple[date, date, datetime, datetime]:
    zone = ZoneInfo(timezone)
    first = start or datetime.now(UTC).astimezone(zone).date()
    last = end or first
    if not date(1970, 1, 1) <= first <= last <= date(2099, 12, 31):
        raise ApiError(422, "invalid_report_window", "choose dates from 1970 to 2099")
    if (last - first).days > MAX_REPORT_DAYS:
        raise ApiError(422, "invalid_report_window", "choose at most 32 consecutive days")
    start_at = datetime.combine(first, time.min, zone).astimezone(UTC)
    end_at = datetime.combine(last + timedelta(days=1), time.min, zone).astimezone(UTC)
    return first, last, start_at, end_at


@router.get("/{workspace_id}/team-daily-report", response_model=TeamDailyReportOut)
def team_daily_report(
    workspace_id: uuid.UUID,
    response: Response,
    start: date | None = None,
    end: date | None = None,
    timezone: ReportZone = "Asia/Shanghai",
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TeamDailyReportOut:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    first, last, start_at, end_at = _report_window(start, end, timezone)
    rows = db.execute(
        select(
            ResearchEvent,
            User.display_name,
            Project.name,
            Project.status,
        )
        .join(
            Project,
            and_(
                Project.id == ResearchEvent.project_id,
                Project.workspace_id == workspace_id,
            ),
        )
        .outerjoin(User, User.id == ResearchEvent.actor_id)
        .where(
            ResearchEvent.workspace_id == workspace_id,
            ResearchEvent.project_id.is_not(None),
            ResearchEvent.created_at >= start_at,
            ResearchEvent.created_at < end_at,
            ResearchEvent.object_type.in_(SHARED_OBJECT_TYPES),
        )
        .order_by(ResearchEvent.created_at, ResearchEvent.id)
        .limit(EVENT_LIMIT + 1)
    ).all()
    truncated = len(rows) > EVENT_LIMIT
    rows = rows[:EVENT_LIMIT]

    titles = _titles(
        db,
        workspace_id,
        {(event.object_type, event.object_id) for event, _actor, _name, _status in rows},
    )
    items: list[TeamReportItem] = []
    member_groups: dict[uuid.UUID | None, list[TeamReportItem]] = defaultdict(list)
    project_groups: dict[uuid.UUID, list[TeamReportItem]] = defaultdict(list)
    member_names: dict[uuid.UUID | None, str] = {}
    project_meta: dict[uuid.UUID, tuple[str, TeamStatus]] = {}
    for event, actor_name, project_name, project_status in rows:
        name = actor_name or "未知成员"
        event_project_id = cast(uuid.UUID, event.project_id)
        status = cast(TeamStatus, project_status)
        item = TeamReportItem(
            event_id=event.id,
            event_type=event.event_type,
            label=_event_label(event.event_type),
            title=titles.get((event.object_type, event.object_id)),
            project_id=event_project_id,
            project_name=project_name,
            project_status=status,
            actor_id=event.actor_id,
            actor_name=name,
            object_type=event.object_type,
            object_id=event.object_id,
            href=_object_href(event_project_id, event.object_type, event.object_id),
            created_at=_utc(event.created_at),
        )
        items.append(item)
        member_groups[event.actor_id].append(item)
        member_names[event.actor_id] = name
        project_groups[event_project_id].append(item)
        project_meta[event_project_id] = (project_name, status)

    by_member = sorted(
        (
            TeamReportMember(
                actor_id=actor_id,
                actor_name=member_names[actor_id],
                event_count=len(group),
                event_ids=[item.event_id for item in group],
            )
            for actor_id, group in member_groups.items()
        ),
        key=lambda group: (
            -group.event_count,
            group.actor_name.casefold(),
            str(group.actor_id or ""),
        ),
    )
    by_project = sorted(
        (
            TeamReportProject(
                project_id=project_id,
                project_name=project_meta[project_id][0],
                project_status=project_meta[project_id][1],
                event_count=len(group),
                event_ids=[item.event_id for item in group],
            )
            for project_id, group in project_groups.items()
        ),
        key=lambda group: (
            -group.event_count,
            group.project_name.casefold(),
            str(group.project_id),
        ),
    )

    days = (last - first).days + 1
    totals = TeamReportTotals(
        events=len(items),
        members=len(by_member),
        projects=len(by_project),
        days=days,
        truncated=truncated,
        note=(
            "活动超过 200 条，总计只统计本次返回的前 200 条。"
            if truncated
            else "总计统计该窗口内请求者可读的全部项目活动。"
        ),
    )
    return TeamDailyReportOut(
        workspace_id=workspace_id,
        generated_at=datetime.now(UTC),
        status="ok" if items else "empty",
        reason=None if items else "no_activity",
        window=ReportWindow(
            start=first,
            end=last,
            timezone=timezone,
            start_at=start_at,
            end_at=end_at,
            days=days,
        ),
        totals=totals,
        items=items,
        by_member=by_member,
        by_project=by_project,
        privacy_note=REPORT_PRIVACY,
    )


# ---------------------------------------------------------------------------------------------
# TEAM-01: dedicated lab view
# ---------------------------------------------------------------------------------------------

LAB_PRIVACY = (
    "只聚合本工作区内的成员、项目、共享资源与最近活动；项目归档后仍然可见但为只读。"
    "不读取笔记正文、私人记忆或其他工作区，也不调用模型。"
)
LAB_PROJECT_ITEM_LIMIT = 50
LAB_MEMBER_SCAN_LIMIT = 500
DEFAULT_LAB_ACTIVITY = 20
MAX_LAB_ACTIVITY = 50
LAB_OPEN_EXPERIMENT_STATUSES = ("queued", "running")


class LabWorkspace(BaseModel):
    id: uuid.UUID
    name: str


class LabMember(BaseModel):
    user_id: uuid.UUID
    display_name: str
    email: str
    role: str
    research_role: str
    capabilities: list[str]
    expires_at: datetime | None
    expired: bool
    is_active: bool
    open_tasks: int
    open_experiments: int


class LabSummary(BaseModel):
    members: int
    active_members: int
    external_members: int
    expired_members: int
    projects: int
    active_projects: int
    archived_projects: int
    open_tasks: int
    open_experiments: int


class LabProjectItem(BaseModel):
    id: uuid.UUID
    name: str
    status: TeamStatus
    updated_at: datetime
    read_only: bool
    href: str


class LabProjects(BaseModel):
    total: int
    active: int
    archived: int
    items: list[LabProjectItem]
    truncated: bool


class LabSharedResources(BaseModel):
    papers: int
    datasets: int
    environments: int
    artifacts: int
    manuscripts: int
    meetings: int


class LabActivityItem(BaseModel):
    event_id: uuid.UUID
    event_type: str
    label: str
    title: str | None
    project_id: uuid.UUID
    project_name: str
    project_status: TeamStatus
    actor_id: uuid.UUID | None
    actor_name: str
    object_type: str
    object_id: uuid.UUID
    href: str
    created_at: datetime


class LabViewOut(BaseModel):
    workspace: LabWorkspace
    generated_at: datetime
    summary: LabSummary
    members: list[LabMember]
    members_truncated: bool
    projects: LabProjects
    shared_resources: LabSharedResources
    recent_activity: list[LabActivityItem]
    recent_activity_limit: int
    recent_activity_truncated: bool
    privacy_note: str


def _lab_shared_resources(db: Session, project_ids: set[uuid.UUID]) -> LabSharedResources:
    empty = LabSharedResources(
        papers=0, datasets=0, environments=0, artifacts=0, manuscripts=0, meetings=0
    )
    if not project_ids:
        return empty
    papers = (
        db.scalar(select(func.count()).select_from(Paper).where(Paper.project_id.in_(project_ids)))
        or 0
    )
    datasets = environments = 0
    for kind, count in db.execute(
        select(ExperimentInputVersion.kind, func.count())
        .where(ExperimentInputVersion.project_id.in_(project_ids))
        .group_by(ExperimentInputVersion.kind)
    ).all():
        if kind == "dataset":
            datasets = count
        else:
            environments = count
    artifacts = (
        db.scalar(
            select(func.count())
            .select_from(ExperimentArtifact)
            .join(ExperimentRun, ExperimentRun.id == ExperimentArtifact.run_id)
            .where(ExperimentRun.project_id.in_(project_ids))
        )
        or 0
    )
    manuscripts = (
        db.scalar(
            select(func.count())
            .select_from(Manuscript)
            .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
            .where(ResearchQuestion.project_id.in_(project_ids))
        )
        or 0
    )
    meetings = (
        db.scalar(
            select(func.count()).select_from(Meeting).where(Meeting.project_id.in_(project_ids))
        )
        or 0
    )
    return LabSharedResources(
        papers=papers,
        datasets=datasets,
        environments=environments,
        artifacts=artifacts,
        manuscripts=manuscripts,
        meetings=meetings,
    )


def _lab_member_load(
    db: Session, active_project_ids: set[uuid.UUID]
) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, int]]:
    """Open work per member from stored rows, not from estimates.

    Tasks use the documented open statuses. ExperimentRun is a terminal record and has no
    open state, so "open experiment" means an ExperimentFlowRun still queued or running.
    Archived projects are excluded: they are read-only and cannot add new open work.
    """
    if not active_project_ids:
        return {}, {}
    tasks = dict(
        db.execute(
            select(Task.assignee_id, func.count())
            .where(
                Task.project_id.in_(active_project_ids),
                Task.assignee_id.is_not(None),
                Task.status.in_(OPEN_TASK_STATUSES),
            )
            .group_by(Task.assignee_id)
        ).all()
    )
    experiments = dict(
        db.execute(
            select(ExperimentFlowRun.created_by, func.count())
            .where(
                ExperimentFlowRun.project_id.in_(active_project_ids),
                ExperimentFlowRun.status.in_(LAB_OPEN_EXPERIMENT_STATUSES),
            )
            .group_by(ExperimentFlowRun.created_by)
        ).all()
    )
    # assignee_id is filtered as NOT NULL above, but the aggregate key stays optional.
    return cast("dict[uuid.UUID, int]", tasks), experiments


@router.get("/{workspace_id}/lab-view", response_model=LabViewOut)
def lab_view(
    workspace_id: uuid.UUID,
    response: Response,
    recent_limit: int = Query(DEFAULT_LAB_ACTIVITY, ge=1, le=MAX_LAB_ACTIVITY),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> LabViewOut:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    workspace = db.get(Workspace, workspace_id)
    assert workspace is not None  # require_workspace already proved it exists
    now = datetime.now(UTC)

    member_rows = list(
        db.execute(
            select(WorkspaceMember, User)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(func.lower(User.display_name), User.id)
            .limit(LAB_MEMBER_SCAN_LIMIT + 1)
        ).all()
    )
    members_truncated = len(member_rows) > LAB_MEMBER_SCAN_LIMIT
    member_rows = member_rows[:LAB_MEMBER_SCAN_LIMIT]
    member_rows.sort(key=lambda row: (row[1].display_name.casefold(), str(row[1].id)))

    counts, projects, scan_truncated = _project_scope(db, workspace_id, "all")
    project_ids = {project.id for project in projects}
    active_project_ids = {project.id for project in projects if project.status == "active"}
    task_load, experiment_load = _lab_member_load(db, active_project_ids)

    members = [
        LabMember(
            user_id=member_user.id,
            display_name=member_user.display_name,
            email=member_user.email,
            role=member.role,
            research_role=member.research_role,
            capabilities=team_roles.ordered(member.capabilities),
            expires_at=_utc(member.expires_at) if member.expires_at else None,
            expired=team_roles.is_expired(member, now),
            is_active=member_user.is_active,
            open_tasks=task_load.get(member_user.id, 0),
            open_experiments=experiment_load.get(member_user.id, 0),
        )
        for member, member_user in member_rows
    ]
    active_members = [item for item in members if not item.expired]
    external_members = [item for item in active_members if item.research_role == "external"]

    project_items = [
        LabProjectItem(
            id=project.id,
            name=project.name,
            status=cast(TeamStatus, project.status),
            updated_at=_utc(project.updated_at),
            read_only=project.status == "archived",
            href=f"/projects/{project.id}",
        )
        for project in projects[:LAB_PROJECT_ITEM_LIMIT]
    ]

    activity_rows = db.execute(
        select(ResearchEvent, User.display_name, Project.name, Project.status)
        .join(Project, Project.id == ResearchEvent.project_id)
        .outerjoin(User, User.id == ResearchEvent.actor_id)
        .where(
            ResearchEvent.workspace_id == workspace_id,
            ResearchEvent.object_type.in_(SHARED_OBJECT_TYPES),
        )
        .order_by(ResearchEvent.created_at.desc(), ResearchEvent.id.desc())
        .limit(recent_limit + 1)
    ).all()
    activity_truncated = len(activity_rows) > recent_limit
    activity_rows = activity_rows[:recent_limit]
    titles = _titles(
        db,
        workspace_id,
        {(event.object_type, event.object_id) for event, _actor, _name, _status in activity_rows},
    )
    recent_activity = [
        LabActivityItem(
            event_id=event.id,
            event_type=event.event_type,
            label=_event_label(event.event_type),
            title=titles.get((event.object_type, event.object_id)),
            project_id=cast(uuid.UUID, event.project_id),
            project_name=project_name,
            project_status=cast(TeamStatus, project_status),
            actor_id=event.actor_id,
            actor_name=actor_name or "未知成员",
            object_type=event.object_type,
            object_id=event.object_id,
            href=_object_href(
                cast(uuid.UUID, event.project_id), event.object_type, event.object_id
            ),
            created_at=_utc(event.created_at),
        )
        for event, actor_name, project_name, project_status in activity_rows
    ]

    return LabViewOut(
        workspace=LabWorkspace(id=workspace.id, name=workspace.name),
        generated_at=now,
        summary=LabSummary(
            members=len(members),
            active_members=len(active_members),
            external_members=len(external_members),
            expired_members=len(members) - len(active_members),
            projects=sum(counts.values()),
            active_projects=counts.get("active", 0),
            archived_projects=counts.get("archived", 0),
            open_tasks=sum(task_load.values()),
            open_experiments=sum(experiment_load.values()),
        ),
        members=members,
        members_truncated=members_truncated,
        projects=LabProjects(
            total=sum(counts.values()),
            active=counts.get("active", 0),
            archived=counts.get("archived", 0),
            items=project_items,
            truncated=scan_truncated or len(projects) > LAB_PROJECT_ITEM_LIMIT,
        ),
        shared_resources=_lab_shared_resources(db, project_ids),
        recent_activity=recent_activity,
        recent_activity_limit=recent_limit,
        recent_activity_truncated=activity_truncated,
        privacy_note=LAB_PRIVACY,
    )


# ---------------------------------------------------------------------------------------------
# TEAM-06: collaboration recommendations
# ---------------------------------------------------------------------------------------------


class RecommendationPrivacy(BaseModel):
    scope: Literal["workspace_shared"]
    uses: list[str]
    excludes: list[str]
    note: str


class OverlapEvidence(BaseModel):
    kind: Literal["project", "paper", "method"]
    id: uuid.UUID
    label: str
    project_id: uuid.UUID
    project_name: str
    href: str


class OverlapProject(BaseModel):
    id: uuid.UUID
    name: str
    status: TeamStatus
    href: str


class OverlapTopic(BaseModel):
    label: str
    mine: list[OverlapEvidence]
    theirs: list[OverlapEvidence]


class OverlapPaper(BaseModel):
    title: str
    mine: list[OverlapEvidence]
    theirs: list[OverlapEvidence]


class OverlapMethod(BaseModel):
    dimension: str
    term: str
    mine: list[OverlapEvidence]
    theirs: list[OverlapEvidence]


class RecommendationOverlap(BaseModel):
    projects: list[OverlapProject]
    topics: list[OverlapTopic]
    papers: list[OverlapPaper]
    methods: list[OverlapMethod]
    dimensions: list[str]


class RecommendationMember(BaseModel):
    user_id: uuid.UUID
    display_name: str


class CollaborationCandidate(BaseModel):
    viewer_id: uuid.UUID
    member_id: uuid.UUID
    member: RecommendationMember
    score: int
    overlap: RecommendationOverlap
    reason: str
    privacy_note: str


class CollaborationOut(BaseModel):
    workspace_id: uuid.UUID
    viewer: RecommendationMember
    generated_at: datetime
    status: Literal["ok", "empty"]
    reason: Literal["no_members", "no_overlap"] | None
    items: list[CollaborationCandidate]
    limit: int
    truncated: bool
    signals_truncated: bool
    privacy: RecommendationPrivacy


@dataclass(frozen=True)
class _Signals:
    members: dict[uuid.UUID, str]
    projects: dict[uuid.UUID, tuple[str, TeamStatus]]
    involved: dict[uuid.UUID, set[uuid.UUID]]
    topics: dict[uuid.UUID, dict[str, list[OverlapEvidence]]]
    paper_titles: dict[uuid.UUID, dict[str, list[OverlapEvidence]]]
    methods: dict[uuid.UUID, dict[tuple[str, str], list[OverlapEvidence]]]
    truncated: bool


def _evidence(
    *,
    kind: Literal["project", "paper", "method"],
    object_id: uuid.UUID,
    label: str,
    project_id: uuid.UUID,
    project_name: str,
) -> OverlapEvidence:
    if kind == "project":
        href = f"/projects/{project_id}"
    else:
        href = f"/projects/{project_id}/papers/{object_id}"
    text, _ = _short(label, 120)
    return OverlapEvidence(
        kind=kind,
        id=object_id,
        label=text,
        project_id=project_id,
        project_name=project_name,
        href=href,
    )


def _add_member_project(
    involved: dict[uuid.UUID, set[uuid.UUID]],
    member_ids: set[uuid.UUID],
    member_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> None:
    if member_id is not None and member_id in member_ids:
        involved[member_id].add(project_id)


def _recommendation_signals(db: Session, workspace_id: uuid.UUID) -> _Signals:
    member_rows = db.execute(
        select(WorkspaceMember.user_id, User.display_name)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.created_at, WorkspaceMember.user_id)
        .limit(MEMBER_LIMIT + 1)
    ).all()
    truncated = len(member_rows) > MEMBER_LIMIT
    members = {user_id: display_name for user_id, display_name in member_rows[:MEMBER_LIMIT]}
    member_ids = set(members)
    involved: dict[uuid.UUID, set[uuid.UUID]] = {member_id: set() for member_id in member_ids}
    topics: dict[uuid.UUID, dict[str, list[OverlapEvidence]]] = {
        member_id: defaultdict(list) for member_id in member_ids
    }
    paper_titles: dict[uuid.UUID, dict[str, list[OverlapEvidence]]] = {
        member_id: defaultdict(list) for member_id in member_ids
    }
    methods: dict[uuid.UUID, dict[tuple[str, str], list[OverlapEvidence]]] = {
        member_id: defaultdict(list) for member_id in member_ids
    }

    project_rows = list(
        db.scalars(
            select(Project)
            .where(Project.workspace_id == workspace_id)
            .order_by(Project.created_at, Project.id)
            .limit(PROJECT_SCAN_LIMIT + 1)
        )
    )
    truncated = truncated or len(project_rows) > PROJECT_SCAN_LIMIT
    projects = project_rows[:PROJECT_SCAN_LIMIT]
    project_map = {
        project.id: (project.name, cast(TeamStatus, project.status)) for project in projects
    }
    project_ids = set(project_map)
    for project in projects:
        _add_member_project(involved, member_ids, project.created_by, project.id)

    paper_rows: Sequence[Any] = []
    if project_ids:
        paper_rows = db.execute(
            select(Paper.id, Paper.project_id, Paper.title, Paper.created_by)
            .where(Paper.workspace_id == workspace_id, Paper.project_id.in_(project_ids))
            .order_by(Paper.created_at.desc(), Paper.id)
            .limit(PAPER_SIGNAL_LIMIT + 1)
        ).all()
    truncated = truncated or len(paper_rows) > PAPER_SIGNAL_LIMIT
    paper_rows = paper_rows[:PAPER_SIGNAL_LIMIT]
    for paper_id, project_id, title, created_by in paper_rows:
        _add_member_project(involved, member_ids, created_by, project_id)
        if created_by not in member_ids or not title:
            continue
        project_name = project_map[project_id][0]
        evidence = _evidence(
            kind="paper",
            object_id=paper_id,
            label=title,
            project_id=project_id,
            project_name=project_name,
        )
        key = collaboration.normalize(title)
        if key:
            paper_titles[created_by][key].append(evidence)
        for term in collaboration.terms(title):
            topics[created_by][term].append(evidence)

    if project_ids:
        for project_id, created_by, assignee_id in db.execute(
            select(Task.project_id, Task.created_by, Task.assignee_id)
            .where(Task.workspace_id == workspace_id, Task.project_id.in_(project_ids))
            .order_by(Task.created_at.desc(), Task.id)
            .limit(OBJECT_SIGNAL_LIMIT + 1)
        ).all():
            _add_member_project(involved, member_ids, created_by, project_id)
            _add_member_project(involved, member_ids, assignee_id, project_id)

        for project_id, author_id in db.execute(
            select(Note.project_id, Note.author_id)
            .where(Note.workspace_id == workspace_id, Note.project_id.in_(project_ids))
            .order_by(Note.created_at.desc(), Note.id)
            .limit(OBJECT_SIGNAL_LIMIT + 1)
        ).all():
            _add_member_project(involved, member_ids, author_id, project_id)

        for project_id, created_by in db.execute(
            select(Meeting.project_id, Meeting.created_by)
            .where(Meeting.workspace_id == workspace_id, Meeting.project_id.in_(project_ids))
            .order_by(Meeting.created_at.desc(), Meeting.id)
            .limit(OBJECT_SIGNAL_LIMIT + 1)
        ).all():
            _add_member_project(involved, member_ids, created_by, project_id)

        for project_id, created_by in db.execute(
            select(ExperimentRun.project_id, ExperimentRun.created_by)
            .where(ExperimentRun.project_id.in_(project_ids))
            .order_by(ExperimentRun.created_at.desc(), ExperimentRun.id)
            .limit(OBJECT_SIGNAL_LIMIT + 1)
        ).all():
            _add_member_project(involved, member_ids, created_by, project_id)

        for project_id, created_by in db.execute(
            select(ExperimentInputVersion.project_id, ExperimentInputVersion.created_by)
            .where(ExperimentInputVersion.project_id.in_(project_ids))
            .order_by(ExperimentInputVersion.created_at.desc(), ExperimentInputVersion.id)
            .limit(OBJECT_SIGNAL_LIMIT + 1)
        ).all():
            _add_member_project(involved, member_ids, created_by, project_id)

        for project_id, created_by in db.execute(
            select(ResearchQuestion.project_id, ManuscriptVersion.created_by)
            .select_from(ManuscriptVersion)
            .join(Manuscript, Manuscript.id == ManuscriptVersion.manuscript_id)
            .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
            .where(ResearchQuestion.project_id.in_(project_ids))
            .order_by(ManuscriptVersion.created_at.desc(), ManuscriptVersion.id)
            .limit(OBJECT_SIGNAL_LIMIT + 1)
        ).all():
            _add_member_project(involved, member_ids, created_by, project_id)

        dimension_rows = db.execute(
            select(
                MatrixDimension.id,
                MatrixDimension.project_id,
                MatrixDimension.name,
                MatrixDimension.created_by,
            )
            .where(MatrixDimension.project_id.in_(project_ids))
            .order_by(MatrixDimension.project_id, MatrixDimension.position, MatrixDimension.id)
            .limit(OBJECT_SIGNAL_LIMIT + 1)
        ).all()
        for project_id, created_by in ((row[1], row[3]) for row in dimension_rows):
            _add_member_project(involved, member_ids, created_by, project_id)

        cell_rows = db.execute(
            select(
                Paper.project_id,
                Paper.created_by,
                Paper.id,
                MatrixDimension.name,
                LiteratureMatrixCell.dimension,
                LiteratureMatrixCell.text,
            )
            .select_from(LiteratureMatrixCell)
            .join(Paper, Paper.id == LiteratureMatrixCell.paper_id)
            .outerjoin(MatrixDimension, MatrixDimension.id == LiteratureMatrixCell.dimension_id)
            .where(
                Paper.workspace_id == workspace_id,
                Paper.project_id.in_(project_ids),
                or_(
                    LiteratureMatrixCell.dimension.in_(("method", "dataset")),
                    LiteratureMatrixCell.dimension.like("custom:%"),
                ),
            )
            .order_by(Paper.created_at.desc(), Paper.id, LiteratureMatrixCell.dimension)
            .limit(CELL_SIGNAL_LIMIT + 1)
        ).all()
        truncated = truncated or len(cell_rows) > CELL_SIGNAL_LIMIT
        for (
            project_id,
            created_by,
            paper_id,
            custom_name,
            dimension,
            text,
        ) in cell_rows[:CELL_SIGNAL_LIMIT]:
            _add_member_project(involved, member_ids, created_by, project_id)
            if created_by not in member_ids or not text:
                continue
            if dimension == "method":
                label = "方法"
            elif dimension == "dataset":
                label = "数据集"
            else:
                label = custom_name or "自定义维度"
            project_name = project_map[project_id][0]
            evidence = _evidence(
                kind="method",
                object_id=paper_id,
                label=text,
                project_id=project_id,
                project_name=project_name,
            )
            for term in collaboration.terms(text):
                methods[created_by][(label, term)].append(evidence)

    project_evidence: dict[uuid.UUID, OverlapEvidence] = {}
    project_terms: dict[uuid.UUID, tuple[str, ...]] = {}
    for project in projects:
        project_evidence[project.id] = _evidence(
            kind="project",
            object_id=project.id,
            label=project.name,
            project_id=project.id,
            project_name=project.name,
        )
        project_terms[project.id] = collaboration.terms(f"{project.name} {project.goal}")
    for project in projects:
        evidence = project_evidence[project.id]
        for member_id in involved:
            if project.id in involved[member_id]:
                for term in project_terms[project.id]:
                    topics[member_id][term].append(evidence)

    return _Signals(
        members=members,
        projects=project_map,
        involved=involved,
        topics=topics,
        paper_titles=paper_titles,
        methods=methods,
        truncated=truncated,
    )


def _unique_evidence(items: list[OverlapEvidence]) -> list[OverlapEvidence]:
    seen: dict[tuple[str, uuid.UUID, uuid.UUID, str], OverlapEvidence] = {}
    for item in items:
        seen[item.kind, item.id, item.project_id, item.label] = item
    ordered = sorted(
        seen.values(),
        key=lambda item: (
            item.project_name.casefold(),
            item.label.casefold(),
            str(item.id),
        ),
    )
    return ordered[:EVIDENCE_LIMIT]


def _shared_topics(
    viewer: uuid.UUID,
    member: uuid.UUID,
    signals: _Signals,
) -> list[OverlapTopic]:
    mine, theirs = signals.topics.get(viewer, {}), signals.topics.get(member, {})
    items: list[OverlapTopic] = []
    for term in sorted(set(mine) & set(theirs)):
        mine_items, their_items = _unique_evidence(mine[term]), _unique_evidence(theirs[term])
        if mine_items and their_items:
            items.append(OverlapTopic(label=term, mine=mine_items, theirs=their_items))
        if len(items) >= OVERLAP_ITEM_LIMIT:
            break
    return items


def _shared_papers(
    viewer: uuid.UUID,
    member: uuid.UUID,
    signals: _Signals,
) -> list[OverlapPaper]:
    mine, theirs = signals.paper_titles.get(viewer, {}), signals.paper_titles.get(member, {})
    items: list[OverlapPaper] = []
    for key in sorted(set(mine) & set(theirs)):
        mine_items, their_items = _unique_evidence(mine[key]), _unique_evidence(theirs[key])
        if mine_items and their_items:
            items.append(
                OverlapPaper(
                    title=mine_items[0].label,
                    mine=mine_items,
                    theirs=their_items,
                )
            )
        if len(items) >= OVERLAP_ITEM_LIMIT:
            break
    return items


def _shared_methods(
    viewer: uuid.UUID,
    member: uuid.UUID,
    signals: _Signals,
) -> list[OverlapMethod]:
    mine, theirs = signals.methods.get(viewer, {}), signals.methods.get(member, {})
    items: list[OverlapMethod] = []
    for dimension, term in sorted(set(mine) & set(theirs)):
        mine_items, their_items = (
            _unique_evidence(mine[(dimension, term)]),
            _unique_evidence(theirs[(dimension, term)]),
        )
        if mine_items and their_items:
            items.append(
                OverlapMethod(
                    dimension=dimension,
                    term=term,
                    mine=mine_items,
                    theirs=their_items,
                )
            )
        if len(items) >= METHOD_ITEM_LIMIT:
            break
    return items


def _shared_projects(
    viewer: uuid.UUID,
    member: uuid.UUID,
    signals: _Signals,
) -> list[OverlapProject]:
    shared = signals.involved.get(viewer, set()) & signals.involved.get(member, set())
    return sorted(
        (
            OverlapProject(
                id=project_id,
                name=signals.projects[project_id][0],
                status=signals.projects[project_id][1],
                href=f"/projects/{project_id}",
            )
            for project_id in shared
            if project_id in signals.projects
        ),
        key=lambda item: (item.name.casefold(), str(item.id)),
    )


def _reason(
    projects: list[OverlapProject],
    topics: list[OverlapTopic],
    papers: list[OverlapPaper],
    methods: list[OverlapMethod],
) -> str:
    parts: list[str] = []
    if topics:
        parts.append("共同主题「" + "」「".join(item.label for item in topics[:3]) + "」")
    if papers:
        parts.append(f"共同文献《{papers[0].title}》")
    if methods:
        parts.append(
            "相近方法："
            + "、".join(f"{item.dimension} · {item.mine[0].label}" for item in methods[:3])
        )
    if projects:
        names = "」「".join(item.name for item in projects[:2])
        parts.append(f"同在项目「{names}」")
    if not parts:
        return ""
    return "；".join(parts) + "，可围绕这些交集交流。"


@router.get(
    "/{workspace_id}/collaboration-recommendations",
    response_model=CollaborationOut,
)
def collaboration_recommendations(
    workspace_id: uuid.UUID,
    response: Response,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CollaborationOut:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    signals = _recommendation_signals(db, workspace_id)
    viewer_name = signals.members.get(user.id, user.display_name)

    candidates: list[CollaborationCandidate] = []
    for member_id, member_name in signals.members.items():
        if member_id == user.id:
            continue
        projects = _shared_projects(user.id, member_id, signals)
        topics = _shared_topics(user.id, member_id, signals)
        papers = _shared_papers(user.id, member_id, signals)
        methods = _shared_methods(user.id, member_id, signals)
        # Score the full key-set intersection, not the display lists: those are truncated to
        # 8 topics/papers and 6 methods for the response, which would flatten the ranking.
        shared_projects = len(
            signals.involved.get(user.id, set()) & signals.involved.get(member_id, set())
        )
        shared_topics = len(
            set(signals.topics.get(user.id, {})) & set(signals.topics.get(member_id, {}))
        )
        shared_papers = len(
            set(signals.paper_titles.get(user.id, {}))
            & set(signals.paper_titles.get(member_id, {}))
        )
        shared_methods = len(
            set(signals.methods.get(user.id, {})) & set(signals.methods.get(member_id, {}))
        )
        total_shared = shared_projects + shared_topics + shared_papers + shared_methods
        if total_shared == 0:
            continue
        dimensions = sorted({item.dimension for item in methods})
        reason = _reason(projects, topics, papers, methods)
        if not reason:
            continue
        score = 3 * shared_topics + 3 * shared_papers + 2 * shared_methods + shared_projects
        candidates.append(
            CollaborationCandidate(
                viewer_id=user.id,
                member_id=member_id,
                member=RecommendationMember(user_id=member_id, display_name=member_name),
                score=score,
                overlap=RecommendationOverlap(
                    projects=projects,
                    topics=topics,
                    papers=papers,
                    methods=methods,
                    dimensions=dimensions,
                ),
                reason=reason,
                privacy_note=RECOMMENDATION_NOTE,
            )
        )

    candidates.sort(
        key=lambda item: (
            -item.score,
            item.member.display_name.casefold(),
            str(item.member.user_id),
        )
    )
    truncated = len(candidates) > limit
    items = candidates[:limit]
    if len(signals.members) < 2:
        empty_reason: Literal["no_members", "no_overlap"] | None = "no_members"
    elif not items:
        empty_reason = "no_overlap"
    else:
        empty_reason = None
    return CollaborationOut(
        workspace_id=workspace_id,
        viewer=RecommendationMember(user_id=user.id, display_name=viewer_name),
        generated_at=datetime.now(UTC),
        status="ok" if items else "empty",
        reason=empty_reason,
        items=items,
        limit=limit,
        truncated=truncated,
        signals_truncated=signals.truncated,
        privacy=RecommendationPrivacy(**cast("dict[str, Any]", RECOMMENDATION_PRIVACY)),
    )
