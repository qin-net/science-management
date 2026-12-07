"""Workspace overview for the home page (specs/005-p0-cockpit.md)."""

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, nulls_last, select
from sqlalchemy.orm import Session, aliased

from researchos import collaboration, reading, task_dependencies, writing_progress
from researchos.api.tasks import overdue_condition
from researchos.db import get_db
from researchos.meeting_occurrences import next_workspace_meeting
from researchos.models import (
    OPEN_TASK_STATUSES,
    TASK_STATUSES,
    Milestone,
    MilestoneVersion,
    Note,
    Paper,
    PaperVersion,
    Project,
    ResearchEvent,
    SubmissionDeadline,
    Task,
    TaskDependency,
    User,
)
from researchos.schemas import (
    Overview,
    OverviewDay,
    OverviewEvent,
    OverviewMeeting,
    OverviewMilestoneProgress,
    OverviewMyTasks,
    OverviewProject,
    OverviewProjectProgress,
    OverviewSubmission,
    OverviewTask,
    OverviewTopicCoverage,
    OverviewTotals,
    OverviewWritingProgress,
    ReadingCoverage,
)
from researchos.security import current_user, require_workspace

router = APIRouter(prefix="/workspaces", tags=["overview"])

LIST_LIMIT = 20
ACTIVITY_DAYS = 14
# The home page is a summary: cap project cards and the papers tokenized per project instead of
# scaling with workspace size. Both caps are explicit in the response.
PROJECT_CARD_LIMIT = 50
TOPIC_PAPERS_PER_PROJECT = 100


class OverviewProjectCard(OverviewProject):
    """A project card plus the exact window its reading topics were computed over."""

    papers_scanned: int
    papers_truncated: bool


class OverviewResponse(Overview):
    """Additive home-page envelope. ``truncated`` refers to the capped project cards."""

    # Narrower element type than the base schema; every card still has all base fields.
    projects: list[OverviewProjectCard]  # type: ignore[assignment]
    truncated: bool


def _utc(value: datetime) -> datetime:
    """Serialize every instant as UTC.

    Rows normally come back timezone-aware from PostgreSQL, but treating a naive value as UTC
    (instead of letting ``astimezone`` apply the machine's local zone) keeps the home page
    contract stable across drivers and deployments.
    """
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _project_name(
    db: Session, names: dict[uuid.UUID, str], project_id: uuid.UUID
) -> str:
    """Resolve a project name that may fall outside the capped card rows."""
    name = names.get(project_id)
    if name is None:
        name = db.scalar(select(Project.name).where(Project.id == project_id))
    return name or ""


# Event type prefix -> the column it is counted under.
ACTIVITY_KINDS = {
    "paper": "papers",
    "note": "notes",
    "task": "tasks",
    "project": "projects",
    "meeting": "meetings",
}


@router.get("/{workspace_id}/overview", response_model=OverviewResponse)
def overview(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> OverviewResponse:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = "private, no-store"
    task_progress_at = datetime.now(UTC)
    today = task_progress_at.date()
    # Totals describe the whole workspace even when only the newest cards are returned. The
    # active ids stay complete because task, milestone and meeting scoping must remain exact.
    status_counts: dict[str, int] = dict(
        db.execute(
            select(Project.status, func.count())
            .where(Project.workspace_id == workspace_id)
            .group_by(Project.status)
        ).all()
    )
    project_total = sum(status_counts.values())
    active_count = status_counts.get("active", 0)
    active = set(
        db.scalars(
            select(Project.id).where(
                Project.workspace_id == workspace_id, Project.status == "active"
            )
        )
    )
    card_rows = list(
        db.scalars(
            select(Project)
            .where(Project.workspace_id == workspace_id)
            # ``id`` breaks created_at ties deterministically, so the cap keeps a stable set.
            .order_by(Project.created_at.desc(), Project.id)
            .limit(PROJECT_CARD_LIMIT + 1)
        )
    )
    projects_truncated = len(card_rows) > PROJECT_CARD_LIMIT
    projects = card_rows[:PROJECT_CARD_LIMIT]
    names = {p.id: p.name for p in projects}

    # One grouped query per kind of count, not one query per project.
    papers: dict[uuid.UUID, int] = dict(
        db.execute(
            select(Paper.project_id, func.count())
            .where(Paper.workspace_id == workspace_id)
            .group_by(Paper.project_id)
        ).all()
    )
    parsed: dict[uuid.UUID, int] = dict(
        db.execute(
            select(Paper.project_id, func.count())
            .join(PaperVersion, PaperVersion.id == Paper.current_version_id)
            .where(
                Paper.workspace_id == workspace_id, PaperVersion.current_parse_job_id.is_not(None)
            )
            .group_by(Paper.project_id)
        ).all()
    )
    noted: dict[uuid.UUID, int] = dict(
        db.execute(
            select(Note.project_id, func.count(func.distinct(Note.paper_id)))
            .where(Note.workspace_id == workspace_id, Note.paper_id.is_not(None))
            .group_by(Note.project_id)
        ).all()
    )
    reading_coverage = reading.coverage_by_project(db, workspace_id, user.id)
    read_versions = reading.read_versions(db, workspace_id, user.id)
    card_project_ids = [project.id for project in projects]
    if card_project_ids:
        # Rank inside PostgreSQL so only the newest TOPIC_PAPERS_PER_PROJECT rows per project
        # carry title/abstract into Python. Older rows never reach the tokenizer.
        ranked_papers = (
            select(
                Paper.project_id.label("project_id"),
                Paper.title.label("title"),
                Paper.abstract.label("abstract"),
                Paper.current_version_id.label("current_version_id"),
                func.row_number()
                .over(
                    partition_by=Paper.project_id,
                    order_by=(Paper.created_at.desc(), Paper.id),
                )
                .label("position"),
            )
            .where(
                Paper.workspace_id == workspace_id,
                Paper.project_id.in_(card_project_ids),
            )
            .subquery()
        )
        topic_rows = db.execute(
            select(
                ranked_papers.c.project_id,
                ranked_papers.c.title,
                ranked_papers.c.abstract,
                ranked_papers.c.current_version_id,
            ).where(ranked_papers.c.position <= TOPIC_PAPERS_PER_PROJECT)
        ).all()
    else:
        topic_rows = []
    reading_topics = _reading_topics(topic_rows, read_versions)
    no_current_pdf = ReadingCoverage(current_versions=0, read_versions=0)
    writing = writing_progress.by_project(db, workspace_id)
    no_manuscripts = OverviewWritingProgress()
    milestone_counts = _milestone_progress(db, active, today)
    no_milestones = OverviewMilestoneProgress(accepted=0, planned=0, overdue=0)
    prerequisite = aliased(Task)
    has_unfinished_prerequisite = (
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
    # Count each task once, even when it waits for several prerequisites. Keep the task counts
    # and both risk counts in one statement so they describe the same database snapshot.
    task_rows = db.execute(
        select(
            Task.project_id,
            Task.status,
            func.count(),
            func.count().filter(overdue_condition(today)),
            func.count().filter(
                Task.project_id.in_(active),
                Task.status.in_(OPEN_TASK_STATUSES),
                has_unfinished_prerequisite,
            ),
        )
        .where(Task.workspace_id == workspace_id)
        .group_by(Task.project_id, Task.status)
    )
    by_status: dict[tuple[uuid.UUID, str], int] = {}
    late: dict[uuid.UUID, int] = defaultdict(int)
    waiting: dict[uuid.UUID, int] = defaultdict(int)
    for project_id, status, count, overdue_count, waiting_count in task_rows:
        by_status[project_id, status] = count
        late[project_id] += overdue_count
        waiting[project_id] += waiting_count
    last_seen: dict[uuid.UUID, datetime] = {
        project_id: stamp
        for project_id, stamp in db.execute(
            select(ResearchEvent.project_id, func.max(ResearchEvent.created_at))
            .where(
                ResearchEvent.workspace_id == workspace_id, ResearchEvent.project_id.is_not(None)
            )
            .group_by(ResearchEvent.project_id)
        )
        if project_id is not None
    }

    scanned_by_project: dict[uuid.UUID, int] = defaultdict(int)
    for project_id, _title, _abstract, _version_id in topic_rows:
        scanned_by_project[project_id] += 1

    cards = []
    for project in projects:
        counts = {s: by_status.get((project.id, s), 0) for s in TASK_STATUSES}
        counts["overdue"] = late.get(project.id, 0)
        progress = None
        if project.id in active:
            completed = counts["done"]
            eligible_count = completed + sum(counts[s] for s in OPEN_TASK_STATUSES)
            progress = OverviewProjectProgress(
                completed_tasks=completed,
                eligible_tasks=eligible_count,
                # In a large project, 999/1000 complete must not be shown as 100%.
                percent=completed * 100 // eligible_count if eligible_count else None,
                waiting_tasks=waiting.get(project.id, 0),
                overdue_tasks=counts["overdue"],
                empty_reason=(
                    None
                    if eligible_count
                    else ("all_cancelled" if counts["cancelled"] else "no_tasks")
                ),
                milestones=milestone_counts.get(project.id, no_milestones),
            )
        scanned = scanned_by_project.get(project.id, 0)
        cards.append(
            OverviewProjectCard(
                id=project.id,
                name=project.name,
                status=project.status,
                paper_count=papers.get(project.id, 0),
                parsed_paper_count=parsed.get(project.id, 0),
                noted_paper_count=noted.get(project.id, 0),
                tasks=counts,
                progress=progress,
                reading_coverage=reading_coverage.get(project.id, no_current_pdf),
                reading_topics=reading_topics.get(project.id, []),
                writing_progress=writing.get(project.id, no_manuscripts),
                last_activity_at=(_utc(last_seen[project.id]) if project.id in last_seen else None),
                papers_scanned=scanned,
                papers_truncated=papers.get(project.id, 0) > scanned,
            )
        )

    # Archived projects are read-only history: their tasks are not work to do.
    totals = OverviewTotals(
        active_projects=active_count,
        archived_projects=project_total - active_count,
        papers=sum(papers.values()),
        open_tasks=sum(by_status.get((pid, s), 0) for pid in active for s in OPEN_TASK_STATUSES),
        overdue_tasks=sum(late.get(pid, 0) for pid in active),
        # Papers are counted in every project, archived or not, like the paper total.
        parsed_papers=sum(parsed.values()),
        noted_papers=sum(noted.values()),
    )

    mine = [
        Task.assignee_id == user.id,
        Task.project_id.in_(active) if active else Task.id.is_(None),
        Task.status.in_(OPEN_TASK_STATUSES),
    ]
    my_total = db.scalar(select(func.count()).select_from(Task).where(*mine)) or 0
    my_rows = db.scalars(
        select(Task)
        .where(*mine)
        # Every row is open, so an overdue task is exactly one due before today: ascending due
        # date already puts the overdue ones first, and undated tasks last.
        .order_by(nulls_last(Task.due_date.asc()), Task.created_at.desc(), Task.id)
        .limit(LIST_LIMIT)
    ).all()
    dependencies = task_dependencies.references(db, my_rows)
    # My tasks are bounded, but they may point at active projects beyond the card cap.
    missing_task_projects = {task.project_id for task in my_rows} - names.keys()
    if missing_task_projects:
        names.update(
            dict(
                db.execute(
                    select(Project.id, Project.name).where(
                        Project.id.in_(missing_task_projects)
                    )
                ).all()
            )
        )
    my_items = [
        OverviewTask(
            id=t.id,
            title=t.title,
            status=t.status,
            priority=t.priority,
            due_date=t.due_date,
            overdue=t.due_date is not None and t.due_date < today,
            project_id=t.project_id,
            project_name=names[t.project_id],
            dependencies=dependencies.get(t.id, []),
        )
        for t in my_rows
    ]

    event_project = aliased(Project)
    event_rows = db.execute(
        select(ResearchEvent, User.display_name, event_project.name)
        .outerjoin(User, User.id == ResearchEvent.actor_id)
        .outerjoin(
            event_project,
            (event_project.id == ResearchEvent.project_id)
            & (event_project.workspace_id == workspace_id),
        )
        .where(ResearchEvent.workspace_id == workspace_id, ResearchEvent.project_id.is_not(None))
        .order_by(ResearchEvent.created_at.desc(), ResearchEvent.id)
        .limit(LIST_LIMIT)
    ).all()
    recent = [
        OverviewEvent(
            id=event.id,
            event_type=event.event_type,
            project_id=event.project_id,
            project_name=project_name if event.project_id else None,
            actor_name=actor_name,
            created_at=_utc(event.created_at),
            milestone_id=event.object_id if event.object_type == "milestone" else None,
            milestone_version=(
                event.payload.get("version") if event.object_type == "milestone" else None
            ),
        )
        for event, actor_name, project_name in event_rows
    ]
    return OverviewResponse(
        today=today,
        task_progress_at=task_progress_at,
        reading_coverage=ReadingCoverage(
            current_versions=sum(
                coverage.current_versions for coverage in reading_coverage.values()
            ),
            read_versions=sum(coverage.read_versions for coverage in reading_coverage.values()),
        ),
        activity=_activity(db, workspace_id, today),
        next_meeting=_next_meeting(db, workspace_id, active, names),
        next_submission=_next_submission(db, workspace_id, active, names),
        totals=totals,
        projects=cards,
        truncated=projects_truncated,
        my_tasks=OverviewMyTasks(total=my_total, items=my_items),
        recent_events=recent,
    )


TOPIC_LIMIT = 8
TOPIC_TERMS_PER_PAPER = 12


def _reading_topics(
    rows, read_versions: set[uuid.UUID]
) -> dict[uuid.UUID, list[OverviewTopicCoverage]]:
    """Group papers by deterministic title/abstract terms and count the viewer's reads.

    This is a keyword view, not a subject taxonomy: only terms from visible paper metadata are
    used, never note bodies or model inference. A term is counted once per paper.
    """
    counts: dict[uuid.UUID, dict[str, list[int]]] = defaultdict(dict)
    for project_id, title, abstract, version_id in rows:
        text = f"{title or ''} {abstract or ''}".strip()
        if not text:
            continue
        # Sorted input keeps the intermediate dictionary insertion order deterministic too.
        for term in sorted(set(collaboration.terms(text, limit=TOPIC_TERMS_PER_PAPER))):
            item = counts[project_id].setdefault(term, [0, 0])
            item[0] += 1
            if version_id is not None and version_id in read_versions:
                item[1] += 1
    result: dict[uuid.UUID, list[OverviewTopicCoverage]] = {}
    for project_id, terms in counts.items():
        ordered = sorted(terms.items(), key=lambda item: (-item[1][1], -item[1][0], item[0]))
        result[project_id] = [
            OverviewTopicCoverage(term=term, papers=papers, read_papers=read)
            for term, (papers, read) in ordered[:TOPIC_LIMIT]
        ]
    return result


def _milestone_progress(
    db: Session, project_ids: set[uuid.UUID], today: date
) -> dict[uuid.UUID, OverviewMilestoneProgress]:
    if not project_ids:
        return {}

    planned = MilestoneVersion.state == "planned"
    rows = db.execute(
        select(
            Milestone.project_id,
            func.count().filter(MilestoneVersion.state == "accepted"),
            func.count().filter(planned),
            func.count().filter(planned, MilestoneVersion.due_date < today),
        )
        .join(
            MilestoneVersion,
            (MilestoneVersion.milestone_id == Milestone.id)
            & (MilestoneVersion.version == Milestone.current_version),
        )
        .where(Milestone.project_id.in_(project_ids), MilestoneVersion.state != "archived")
        .group_by(Milestone.project_id)
    )
    return {
        project_id: OverviewMilestoneProgress(accepted=accepted, planned=pending, overdue=overdue)
        for project_id, accepted, pending, overdue in rows
    }


def _activity(db: Session, workspace_id: uuid.UUID, today: date) -> list[OverviewDay]:
    """Events per UTC day for the last ACTIVITY_DAYS days, one entry per day even when empty."""
    first = today - timedelta(days=ACTIVITY_DAYS - 1)
    start = datetime.combine(first, time.min, tzinfo=UTC)
    day = func.date(func.timezone("UTC", ResearchEvent.created_at))
    kind = func.split_part(ResearchEvent.event_type, ".", 1)
    rows = db.execute(
        select(day, kind, func.count())
        .where(
            ResearchEvent.workspace_id == workspace_id,
            ResearchEvent.project_id.is_not(None),
            ResearchEvent.created_at >= start,
        )
        .group_by(day, kind)
    ).all()
    counts: dict[tuple[date, str], int] = {(d, k): n for d, k, n in rows}
    days = []
    for offset in range(ACTIVITY_DAYS):
        d = first + timedelta(days=offset)
        by_kind = {column: counts.get((d, prefix), 0) for prefix, column in ACTIVITY_KINDS.items()}
        days.append(OverviewDay(date=d, total=sum(by_kind.values()), **by_kind))
    return days


def _next_meeting(
    db: Session, workspace_id: uuid.UUID, active: set[uuid.UUID], names: dict[uuid.UUID, str]
) -> OverviewMeeting | None:
    """Select and count down to the earliest effective start using the same clock reading."""
    now = datetime.now(UTC)
    row = next_workspace_meeting(db, workspace_id, active, now)
    if row is None:
        return None
    meeting, starts_at, occurrence_id = row
    starts_at = _utc(starts_at)
    return OverviewMeeting(
        id=meeting.id,
        title=meeting.title,
        starts_at=starts_at,
        location=meeting.location,
        project_id=meeting.project_id,
        project_name=_project_name(db, names, meeting.project_id),
        seconds_until=max(0, int((starts_at - now).total_seconds())),
        timezone=meeting.timezone,
        occurrence_id=occurrence_id,
    )


def _next_submission(
    db: Session, workspace_id: uuid.UUID, active: set[uuid.UUID], names: dict[uuid.UUID, str]
) -> OverviewSubmission | None:
    """Earliest deadline that has not passed, in an active project of this workspace."""
    if not active:
        return None
    now = datetime.now(UTC)
    item = db.scalar(
        select(SubmissionDeadline)
        .where(
            SubmissionDeadline.workspace_id == workspace_id,
            SubmissionDeadline.project_id.in_(active),
            SubmissionDeadline.deadline_at >= now,
        )
        .order_by(
            SubmissionDeadline.deadline_at,
            SubmissionDeadline.created_at,
            SubmissionDeadline.id,
        )
        .limit(1)
    )
    if item is None:
        return None
    deadline_at = _utc(item.deadline_at)
    return OverviewSubmission(
        id=item.id,
        venue=item.venue,
        deadline_at=deadline_at,
        project_id=item.project_id,
        project_name=_project_name(db, names, item.project_id),
        seconds_until=max(0, int((deadline_at - now).total_seconds())),
        timezone=item.timezone,
        date_source=item.date_source,
        verified_at=_utc(item.verified_at) if item.verified_at else None,
    )
