"""Read-only academic digital twin (EXTRA-09, specs/extra-twin.md).

Every number is derived from rows already in the database. The twin is descriptive, not a score:
fixed formulas, explicit windows and minimum samples, bounded evidence ids and no model call.
Activity and rhythm are personal to the caller; coverage is shared project paper metadata.
Archived projects stay readable because the twin describes what was recorded, not what is active.
"""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal, NamedTuple

from sqlalchemy import Row, func, select
from sqlalchemy.orm import Session

from researchos.models import (
    ExperimentRun,
    Manuscript,
    ManuscriptVersion,
    Meeting,
    Note,
    Paper,
    PaperVersion,
    Project,
    ResearchEvent,
    ResearchQuestion,
    Task,
    User,
    Workspace,
)
from researchos.schemas import (
    DigitalTwin,
    DigitalTwinActivity,
    DigitalTwinCoverage,
    DigitalTwinCoverageGroup,
    DigitalTwinEvidenceRef,
    DigitalTwinLimits,
    DigitalTwinProjects,
    DigitalTwinRhythm,
    DigitalTwinRhythmBucket,
    DigitalTwinSource,
    DigitalTwinWindow,
)

WINDOW_DAYS = 90
MIN_ACTIVITY = 5
MIN_PAPERS = 5
MIN_RHYTHM_EVENTS = 5
EVIDENCE_PER_SOURCE = 5
MAX_EVIDENCE_TOTAL = 30
MAX_GROUPS = 8
PAPER_SCAN_LIMIT = 1000
EVENT_SCAN_LIMIT = 2000

DISCLAIMER = (
    "这是根据已记录活动生成的只读描述，不是能力评分、排名或预测；"
    "不调用模型，不推断没有记录的信息。"
)
ACTIVITY_RULE = (
    "分母：近 90 天你创建或署名的六类记录总数；每类占比 = 该类计数 * 100 // 总数，"
    "仅当总数不少于 5 时返回，否则为 null。记录来自文献版本、笔记、实验运行、任务、"
    "稿件版本与组会，不推断未记录的活动。"
)
COVERAGE_RULE = (
    "扫描作用域内全部文献（最多 1000 行），按来源与年份分组；每组占比 = 组计数 * 100 // "
    "文献总数，仅当文献总数不少于 5 时返回。未记录的来源与年份归入 unknown，不推断主题。"
)
RHYTHM_RULE = (
    "扫描近 90 天你作为操作者的项目事件（最多 2000 行），按 UTC 星期与小时分组；"
    "占比 = 桶计数 * 100 // 事件总数，仅当事件总数不少于 5 时返回。"
    "事件落库时间不是在线时长、考勤或工作强度。"
)

ScopeKind = Literal["workspace", "project"]
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


class _Scope(NamedTuple):
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None


def _window(since: datetime, until: datetime) -> DigitalTwinWindow:
    return DigitalTwinWindow(
        since=since, until=until, days=WINDOW_DAYS, basis="last_90_days"
    )


def _percent(count: int, total: int, minimum: int) -> int | None:
    if total == 0 or total < minimum:
        return None
    return count * 100 // total


def _paper_route(project_id: uuid.UUID | None, paper_id: uuid.UUID | None) -> str | None:
    if project_id is None or paper_id is None:
        return None
    return f"/projects/{project_id}/papers/{paper_id}"


def _at(value: datetime) -> datetime:
    return value.astimezone(UTC)


# --- activity: the six recorded source types ---------------------------------------------------


def _paper_activity(
    db: Session, scope: _Scope, user_id: uuid.UUID, since: datetime, until: datetime
) -> tuple[int, list[DigitalTwinEvidenceRef]]:
    conditions = [
        PaperVersion.workspace_id == scope.workspace_id,
        PaperVersion.created_by == user_id,
        PaperVersion.created_at >= since,
        PaperVersion.created_at <= until,
    ]
    if scope.project_id is not None:
        conditions.append(PaperVersion.project_id == scope.project_id)
    count = (
        db.scalar(select(func.count()).select_from(PaperVersion).where(*conditions)) or 0
    )
    rows = db.execute(
        select(
            PaperVersion.id,
            PaperVersion.paper_id,
            PaperVersion.project_id,
            PaperVersion.created_at,
            Paper.title,
        )
        .join(Paper, Paper.id == PaperVersion.paper_id)
        .where(*conditions)
        .order_by(PaperVersion.created_at.desc(), PaperVersion.id.desc())
        .limit(EVIDENCE_PER_SOURCE)
    ).all()
    refs = [
        DigitalTwinEvidenceRef(
            kind="paper_version",
            id=ident,
            label=title or "文献版本",
            occurred_at=_at(created_at),
            project_id=project_id,
            route=_paper_route(project_id, paper_id),
        )
        for ident, paper_id, project_id, created_at, title in rows
    ]
    return count, refs


def _note_activity(
    db: Session, scope: _Scope, user_id: uuid.UUID, since: datetime, until: datetime
) -> tuple[int, list[DigitalTwinEvidenceRef]]:
    conditions = [
        Note.workspace_id == scope.workspace_id,
        Note.author_id == user_id,
        Note.created_at >= since,
        Note.created_at <= until,
    ]
    if scope.project_id is not None:
        conditions.append(Note.project_id == scope.project_id)
    count = db.scalar(select(func.count()).select_from(Note).where(*conditions)) or 0
    rows = db.execute(
        select(Note.id, Note.project_id, Note.paper_id, Note.created_at)
        .where(*conditions)
        .order_by(Note.created_at.desc(), Note.id.desc())
        .limit(EVIDENCE_PER_SOURCE)
    ).all()
    refs = [
        DigitalTwinEvidenceRef(
            kind="note",
            id=ident,
            label="笔记",
            occurred_at=_at(created_at),
            project_id=project_id,
            route=(
                _paper_route(project_id, paper_id)
                if paper_id is not None
                else (f"/projects/{project_id}#notes" if project_id else None)
            ),
        )
        for ident, project_id, paper_id, created_at in rows
    ]
    return count, refs


def _experiment_activity(
    db: Session, scope: _Scope, user_id: uuid.UUID, since: datetime, until: datetime
) -> tuple[int, list[DigitalTwinEvidenceRef]]:
    conditions = [
        Project.workspace_id == scope.workspace_id,
        ExperimentRun.created_by == user_id,
        ExperimentRun.created_at >= since,
        ExperimentRun.created_at <= until,
    ]
    if scope.project_id is not None:
        conditions.append(ExperimentRun.project_id == scope.project_id)
    count = (
        db.scalar(
            select(func.count())
            .select_from(ExperimentRun)
            .join(Project, Project.id == ExperimentRun.project_id)
            .where(*conditions)
        )
        or 0
    )
    rows = db.execute(
        select(
            ExperimentRun.id,
            ExperimentRun.project_id,
            ExperimentRun.created_at,
            ExperimentRun.record,
        )
        .join(Project, Project.id == ExperimentRun.project_id)
        .where(*conditions)
        .order_by(ExperimentRun.created_at.desc(), ExperimentRun.id.desc())
        .limit(EVIDENCE_PER_SOURCE)
    ).all()
    refs = [
        DigitalTwinEvidenceRef(
            kind="experiment_run",
            id=ident,
            label=str(record.get("title") or "实验运行"),
            occurred_at=_at(created_at),
            project_id=project_id,
            route=f"/projects/{project_id}#project-experiments" if project_id else None,
        )
        for ident, project_id, created_at, record in rows
    ]
    return count, refs


def _task_activity(
    db: Session, scope: _Scope, user_id: uuid.UUID, since: datetime, until: datetime
) -> tuple[int, list[DigitalTwinEvidenceRef]]:
    conditions = [
        Task.workspace_id == scope.workspace_id,
        Task.created_by == user_id,
        Task.created_at >= since,
        Task.created_at <= until,
    ]
    if scope.project_id is not None:
        conditions.append(Task.project_id == scope.project_id)
    count = db.scalar(select(func.count()).select_from(Task).where(*conditions)) or 0
    rows = db.execute(
        select(Task.id, Task.project_id, Task.title, Task.created_at)
        .where(*conditions)
        .order_by(Task.created_at.desc(), Task.id.desc())
        .limit(EVIDENCE_PER_SOURCE)
    ).all()
    refs = [
        DigitalTwinEvidenceRef(
            kind="task",
            id=ident,
            label=title,
            occurred_at=_at(created_at),
            project_id=project_id,
            route=f"/projects/{project_id}#tasks" if project_id else None,
        )
        for ident, project_id, title, created_at in rows
    ]
    return count, refs


def _manuscript_activity(
    db: Session, scope: _Scope, user_id: uuid.UUID, since: datetime, until: datetime
) -> tuple[int, list[DigitalTwinEvidenceRef]]:
    conditions = [
        Project.workspace_id == scope.workspace_id,
        ManuscriptVersion.created_by == user_id,
        ManuscriptVersion.created_at >= since,
        ManuscriptVersion.created_at <= until,
    ]
    if scope.project_id is not None:
        conditions.append(ResearchQuestion.project_id == scope.project_id)
    count = (
        db.scalar(
            select(func.count())
            .select_from(ManuscriptVersion)
            .join(Manuscript, Manuscript.id == ManuscriptVersion.manuscript_id)
            .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
            .join(Project, Project.id == ResearchQuestion.project_id)
            .where(*conditions)
        )
        or 0
    )
    rows = db.execute(
        select(
            ManuscriptVersion.id,
            ResearchQuestion.project_id,
            ManuscriptVersion.version_no,
            ManuscriptVersion.created_at,
        )
        .join(Manuscript, Manuscript.id == ManuscriptVersion.manuscript_id)
        .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
        .join(Project, Project.id == ResearchQuestion.project_id)
        .where(*conditions)
        .order_by(ManuscriptVersion.created_at.desc(), ManuscriptVersion.id.desc())
        .limit(EVIDENCE_PER_SOURCE)
    ).all()
    refs = [
        DigitalTwinEvidenceRef(
            kind="manuscript_version",
            id=ident,
            label=f"稿件 v{version_no}",
            occurred_at=_at(created_at),
            project_id=project_id,
            route=f"/projects/{project_id}" if project_id else None,
        )
        for ident, project_id, version_no, created_at in rows
    ]
    return count, refs


def _meeting_activity(
    db: Session, scope: _Scope, user_id: uuid.UUID, since: datetime, until: datetime
) -> tuple[int, list[DigitalTwinEvidenceRef]]:
    conditions = [
        Meeting.workspace_id == scope.workspace_id,
        Meeting.created_by == user_id,
        Meeting.created_at >= since,
        Meeting.created_at <= until,
    ]
    if scope.project_id is not None:
        conditions.append(Meeting.project_id == scope.project_id)
    count = db.scalar(select(func.count()).select_from(Meeting).where(*conditions)) or 0
    rows = db.execute(
        select(Meeting.id, Meeting.project_id, Meeting.title, Meeting.created_at)
        .where(*conditions)
        .order_by(Meeting.created_at.desc(), Meeting.id.desc())
        .limit(EVIDENCE_PER_SOURCE)
    ).all()
    refs = [
        DigitalTwinEvidenceRef(
            kind="meeting",
            id=ident,
            label=title,
            occurred_at=_at(created_at),
            project_id=project_id,
            route=f"/projects/{project_id}#project-meetings" if project_id else None,
        )
        for ident, project_id, title, created_at in rows
    ]
    return count, refs


ACTIVITY_BUILDERS = (
    ("papers", "文献导入", _paper_activity),
    ("notes", "笔记与批注", _note_activity),
    ("experiments", "实验运行", _experiment_activity),
    ("tasks", "任务", _task_activity),
    ("manuscripts", "稿件版本", _manuscript_activity),
    ("meetings", "组会", _meeting_activity),
)


def _activity(
    db: Session, scope: _Scope, user_id: uuid.UUID, since: datetime, until: datetime
) -> tuple[DigitalTwinActivity, list[DigitalTwinEvidenceRef], int]:
    raw: list[tuple[str, str, int, list[DigitalTwinEvidenceRef]]] = []
    for key, label, builder in ACTIVITY_BUILDERS:
        count, refs = builder(db, scope, user_id, since, until)
        raw.append((key, label, count, refs))
    total = sum(count for _, _, count, _ in raw)
    status: Literal["ok", "insufficient"]
    reason: Literal["no_recorded_activity", "insufficient_activity"] | None
    if total == 0:
        status, reason = "insufficient", "no_recorded_activity"
    elif total < MIN_ACTIVITY:
        status, reason = "insufficient", "insufficient_activity"
    else:
        status, reason = "ok", None
    sources = [
        DigitalTwinSource(
            key=key,  # type: ignore[arg-type]
            label=label,
            count=count,
            percent=_percent(count, total, MIN_ACTIVITY),
            evidence_ids=[ref.id for ref in refs],
        )
        for key, label, count, refs in raw
    ]
    activity = DigitalTwinActivity(
        status=status,
        reason=reason,
        total=total,
        minimum_sample=MIN_ACTIVITY,
        window=_window(since, until),
        rule=ACTIVITY_RULE,
        sources=sources,
    )
    evidence = [ref for _, _, _, refs in raw for ref in refs]
    return activity, evidence, total


# --- coverage: paper venues and years ----------------------------------------------------------


def _coverage_groups(
    rows: Sequence[Row[uuid.UUID, uuid.UUID, str | None, str | None, int | None, datetime]],
    total: int,
    kind: str,
) -> list[DigitalTwinCoverageGroup]:
    counts: dict[str, int] = defaultdict(int)
    labels: dict[str, str] = {}
    refs: dict[str, list[uuid.UUID]] = defaultdict(list)
    for paper_id, _project_id, _title, venue, year, _created_at in rows:
        if kind == "venue":
            key = venue.strip() if venue and venue.strip() else "unknown"
            label = key if key != "unknown" else "未记录来源"
        else:
            key = str(year) if year is not None else "unknown"
            label = f"{year} 年" if year is not None else "未记录年份"
        counts[key] += 1
        labels[key] = label
        if len(refs[key]) < EVIDENCE_PER_SOURCE:
            refs[key].append(paper_id)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:MAX_GROUPS]
    return [
        DigitalTwinCoverageGroup(
            key=key,
            label=labels[key],
            count=count,
            percent=_percent(count, total, MIN_PAPERS),
            evidence_ids=refs[key],
        )
        for key, count in ordered
    ]


def _coverage(
    db: Session, scope: _Scope
) -> tuple[DigitalTwinCoverage, list[DigitalTwinEvidenceRef]]:
    conditions = [Paper.workspace_id == scope.workspace_id]
    if scope.project_id is not None:
        conditions.append(Paper.project_id == scope.project_id)
    rows = db.execute(
        select(
            Paper.id,
            Paper.project_id,
            Paper.title,
            Paper.venue,
            Paper.year,
            Paper.created_at,
        )
        .where(*conditions)
        .order_by(Paper.created_at.desc(), Paper.id.desc())
        .limit(PAPER_SCAN_LIMIT + 1)
    ).all()
    truncated = len(rows) > PAPER_SCAN_LIMIT
    scanned = list(rows[:PAPER_SCAN_LIMIT])
    total = len(scanned)
    status: Literal["ok", "insufficient"]
    reason: Literal["no_papers", "small_sample"] | None
    if total == 0:
        status, reason = "insufficient", "no_papers"
    elif total < MIN_PAPERS:
        status, reason = "insufficient", "small_sample"
    else:
        status, reason = "ok", None
    coverage = DigitalTwinCoverage(
        status=status,
        reason=reason,
        total_papers=total,
        minimum_sample=MIN_PAPERS,
        truncated=truncated,
        rule=COVERAGE_RULE,
        by_venue=_coverage_groups(scanned, total, "venue"),
        by_year=_coverage_groups(scanned, total, "year"),
    )
    refs = [
        DigitalTwinEvidenceRef(
            kind="paper",
            id=paper_id,
            label=title or "文献",
            occurred_at=_at(created_at),
            project_id=project_id,
            route=_paper_route(project_id, paper_id),
        )
        for paper_id, project_id, title, _venue, _year, created_at in scanned[
            :EVIDENCE_PER_SOURCE
        ]
    ]
    return coverage, refs


# --- rhythm: UTC weekday and hour of recorded events -------------------------------------------


def _rhythm(
    db: Session, scope: _Scope, user_id: uuid.UUID, since: datetime, until: datetime
) -> tuple[DigitalTwinRhythm, list[DigitalTwinEvidenceRef]]:
    conditions = [
        ResearchEvent.workspace_id == scope.workspace_id,
        ResearchEvent.project_id.is_not(None),
        ResearchEvent.actor_id == user_id,
        ResearchEvent.created_at >= since,
        ResearchEvent.created_at <= until,
    ]
    if scope.project_id is not None:
        conditions.append(ResearchEvent.project_id == scope.project_id)
    rows = db.execute(
        select(
            ResearchEvent.id,
            ResearchEvent.project_id,
            ResearchEvent.event_type,
            ResearchEvent.created_at,
        )
        .where(*conditions)
        .order_by(ResearchEvent.created_at.asc(), ResearchEvent.id.asc())
        .limit(EVENT_SCAN_LIMIT + 1)
    ).all()
    truncated = len(rows) > EVENT_SCAN_LIMIT
    scanned = list(rows[:EVENT_SCAN_LIMIT])
    total = len(scanned)

    weekday_counts = [0] * 7
    hour_counts = [0] * 24
    days: set[object] = set()
    weeks: set[tuple[int, int]] = set()
    for _ident, _project_id, _event_type, created_at in scanned:
        moment = _at(created_at)
        weekday_counts[moment.weekday()] += 1
        hour_counts[moment.hour] += 1
        days.add(moment.date())
        weeks.add(moment.isocalendar()[:2])

    def peak(values: list[int]) -> int | None:
        if total == 0:
            return None
        best = 0
        for index, value in enumerate(values):
            if value > values[best]:
                best = index
        return best

    status: Literal["ok", "insufficient"]
    reason: Literal["no_events", "small_sample"] | None
    if total == 0:
        status, reason = "insufficient", "no_events"
    elif total < MIN_RHYTHM_EVENTS:
        status, reason = "insufficient", "small_sample"
    else:
        status, reason = "ok", None
    weekday_index = peak(weekday_counts)
    hour_index = peak(hour_counts)
    rhythm = DigitalTwinRhythm(
        status=status,
        reason=reason,
        total_events=total,
        minimum_sample=MIN_RHYTHM_EVENTS,
        active_days=len(days),
        active_weeks=len(weeks),
        truncated=truncated,
        peak_weekday=WEEKDAY_KEYS[weekday_index] if weekday_index is not None else None,
        peak_hour=f"{hour_index:02d}" if hour_index is not None else None,
        rule=RHYTHM_RULE,
        weekday=[
            DigitalTwinRhythmBucket(
                key=WEEKDAY_KEYS[index],
                label=WEEKDAY_LABELS[index],
                count=count,
                percent=_percent(count, total, MIN_RHYTHM_EVENTS),
            )
            for index, count in enumerate(weekday_counts)
        ],
        hour=[
            DigitalTwinRhythmBucket(
                key=f"{hour:02d}",
                label=f"{hour:02d} 时",
                count=count,
                percent=_percent(count, total, MIN_RHYTHM_EVENTS),
            )
            for hour, count in enumerate(hour_counts)
        ],
        evidence_ids=[row[0] for row in scanned[-EVIDENCE_PER_SOURCE:][::-1]],
    )
    refs = [
        DigitalTwinEvidenceRef(
            kind="research_event",
            id=ident,
            label=event_type,
            occurred_at=_at(created_at),
            project_id=project_id,
            route=f"/projects/{project_id}" if project_id else None,
        )
        for ident, project_id, event_type, created_at in scanned[
            -EVIDENCE_PER_SOURCE:
        ][::-1]
    ]
    return rhythm, refs


# --- assembly ----------------------------------------------------------------------------------


def _projects(db: Session, scope: _Scope) -> DigitalTwinProjects:
    if scope.project_id is not None:
        status = db.scalar(select(Project.status).where(Project.id == scope.project_id))
        return DigitalTwinProjects(
            active=1 if status == "active" else 0,
            archived=1 if status == "archived" else 0,
        )
    rows = db.execute(
        select(Project.status, func.count())
        .where(Project.workspace_id == scope.workspace_id)
        .group_by(Project.status)
    ).all()
    counts = {status: count for status, count in rows}
    return DigitalTwinProjects(
        active=counts.get("active", 0), archived=counts.get("archived", 0)
    )


def _merge_evidence(refs: list[DigitalTwinEvidenceRef]) -> list[DigitalTwinEvidenceRef]:
    seen: set[tuple[str, uuid.UUID]] = set()
    unique: list[DigitalTwinEvidenceRef] = []
    for ref in refs:
        key = (ref.kind, ref.id)
        if key in seen:
            continue
        seen.add(key)
        unique.append(ref)
    unique.sort(key=lambda ref: (-ref.occurred_at.timestamp(), ref.kind, str(ref.id)))
    return unique[:MAX_EVIDENCE_TOTAL]


def compute(
    db: Session,
    *,
    scope: ScopeKind,
    scope_id: uuid.UUID,
    workspace_id: uuid.UUID,
    user: User,
) -> DigitalTwin:
    """Compute one caller's twin inside a workspace or a single project."""
    generated_at = datetime.now(UTC)
    since = generated_at - timedelta(days=WINDOW_DAYS)
    bounds = _Scope(workspace_id=workspace_id, project_id=scope_id if scope == "project" else None)

    if scope == "project":
        project = db.get(Project, scope_id)
        scope_name = project.name if project is not None else ""
    else:
        workspace = db.get(Workspace, workspace_id)
        scope_name = workspace.name if workspace is not None else ""

    activity, activity_refs, _total = _activity(db, bounds, user.id, since, generated_at)
    coverage, coverage_refs = _coverage(db, bounds)
    rhythm, rhythm_refs = _rhythm(db, bounds, user.id, since, generated_at)
    evidence = _merge_evidence(activity_refs + coverage_refs + rhythm_refs)

    return DigitalTwin(
        scope=scope,
        scope_id=scope_id,
        scope_name=scope_name,
        generated_at=generated_at,
        researcher_id=user.id,
        researcher_name=user.display_name,
        status=activity.status,
        reason=activity.reason,
        disclaimer=DISCLAIMER,
        projects=_projects(db, bounds),
        window=_window(since, generated_at),
        activity=activity,
        coverage=coverage,
        rhythm=rhythm,
        evidence=evidence,
        limits=DigitalTwinLimits(
            window_days=WINDOW_DAYS,
            minimum_activity=MIN_ACTIVITY,
            minimum_papers=MIN_PAPERS,
            minimum_rhythm_events=MIN_RHYTHM_EVENTS,
            evidence_per_source=EVIDENCE_PER_SOURCE,
            evidence_total=MAX_EVIDENCE_TOTAL,
            group_limit=MAX_GROUPS,
            paper_scan_limit=PAPER_SCAN_LIMIT,
            event_scan_limit=EVENT_SCAN_LIMIT,
        ),
    )
