"""Read-only replay of project research events (EXTRA-02).

The time machine reads the append-only `research_events` log. It never writes, replays or
mutates anything. Two endpoints:

* ``GET /workspaces/{workspace_id}/time-machine`` lists events in a UTC range with stable
  cursor pagination and enough joined labels and object routes for one request to render.
* ``GET /workspaces/{workspace_id}/time-machine/snapshot`` reconstructs a referenced object's
  version metadata at an event instant from immutable version rows. Objects without version
  history are reported as unavailable instead of being guessed.
"""

import base64
import binascii
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    Manuscript,
    ManuscriptVersion,
    Milestone,
    MilestoneVersion,
    Paper,
    PaperVersion,
    Project,
    ResearchEvent,
    ResearchQuestion,
    User,
)
from researchos.schemas import (
    SnapshotUnavailable,
    SnapshotVersion,
    TimeMachineEvent,
    TimeMachinePage,
    TimeMachineSnapshot,
)
from researchos.security import current_user, require_workspace

router = APIRouter(prefix="/workspaces", tags=["time machine"])

PRIVATE = "private, no-store"
MAX_SPAN = timedelta(days=366)
KIND_PATTERN = r"^[a-z][a-z0-9_.]{0,63}$"

# Chinese labels for the known event types. An unknown type is shown verbatim rather than
# invented, so a new event type still appears in the stream as soon as it is recorded.
LABELS = {
    "workspace.created": "创建工作区",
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
    "meeting.imported": "导入组会",
    "meeting.updated": "修改组会",
    "meeting.deleted": "删除组会",
    "meeting.cancelled": "取消组会",
    "milestone.created": "新建里程碑",
    "milestone.updated": "修改里程碑",
    "milestone.accept": "验收里程碑",
    "milestone.reopen": "重新打开里程碑",
    "milestone.archive": "归档里程碑",
    "milestone.restore": "恢复里程碑",
    "glossary.created": "添加术语",
    "glossary.updated": "修改术语",
    "glossary.deleted": "删除术语",
    "submission.create": "登记投稿",
    "submission.update": "修改投稿",
    "submission.delete": "删除投稿",
    "reader.marked_read": "标记已读",
    "reader.mark_removed": "取消已读",
}

SNAPSHOT_TYPES = (
    "paper",
    "paper_version",
    "milestone",
    "manuscript",
    "manuscript_version",
    "task",
    "note",
    "meeting",
    "submission",
)
EVENT_SNAPSHOT_TYPES = ("task", "note", "meeting", "submission")
SNAPSHOT_LABELS = {
    "task": "任务当时状态",
    "note": "笔记当时版本",
    "meeting": "组会当时版本",
    "submission": "投稿目标当时版本",
}


def _label(event_type: str) -> str:
    return LABELS.get(event_type, event_type)


def _kind(event_type: str) -> str:
    return event_type.split(".", 1)[0]


def _utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ApiError(422, "invalid_time_range", f"{name} must include a UTC offset")
    return value.astimezone(UTC)


def _range(since: datetime, until: datetime) -> tuple[datetime, datetime]:
    start, end = _utc(since, "since"), _utc(until, "until")
    if end < start:
        raise ApiError(422, "invalid_time_range", "until must not be before since")
    if end - start > MAX_SPAN:
        raise ApiError(
            422,
            "time_range_too_large",
            "the range must not exceed 366 days",
            {"max_span_days": 366},
        )
    return start, end


def _encode_cursor(event: ResearchEvent) -> str:
    raw = f"{event.created_at.astimezone(UTC).isoformat()}|{event.id}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_cursor(value: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = value + "=" * (-len(value) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        at_text, id_text = raw.rsplit("|", 1)
        at = datetime.fromisoformat(at_text)
        if at.tzinfo is None:
            raise ValueError("naive cursor instant")
        return at.astimezone(UTC), uuid.UUID(id_text)
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise ApiError(422, "invalid_cursor", "the cursor is not valid") from None


def _version_papers(
    db: Session, events: list[ResearchEvent]
) -> dict[uuid.UUID, uuid.UUID]:
    """Map each referenced PDF version id to its paper id in one query."""
    version_ids = {e.object_id for e in events if e.object_type == "paper_version"}
    if not version_ids:
        return {}
    return dict(
        db.execute(
            select(PaperVersion.id, PaperVersion.paper_id).where(
                PaperVersion.id.in_(version_ids)
            )
        ).all()
    )


def _route(
    event: ResearchEvent,
    *,
    paper_id: uuid.UUID | None,
) -> str | None:
    base = f"/projects/{event.project_id}"
    payload = event.payload or {}
    if event.object_type == "paper":
        return f"{base}/papers/{paper_id or event.object_id}"
    if event.object_type == "paper_version":
        return f"{base}/papers/{paper_id}" if paper_id else base
    if event.object_type == "milestone":
        version = payload.get("version")
        suffix = f"&milestone_version={version}" if version else ""
        return f"{base}?milestone={event.object_id}{suffix}#milestones"
    if event.object_type == "task":
        return f"{base}#tasks"
    if event.object_type == "note":
        paper = payload.get("paper_id")
        return f"{base}/papers/{paper}" if paper else f"{base}#notes"
    if event.object_type == "meeting":
        return f"{base}#project-meetings"
    if event.object_type == "submission":
        return f"{base}#project-submissions"
    if event.object_type == "glossary_term":
        return f"{base}#glossary"
    if event.object_type == "manuscript":
        return f"{base}#project-questions"
    if event.object_type == "project":
        return base
    if event.object_type == "workspace":
        return "/"
    return base


@router.get("/{workspace_id}/time-machine", response_model=TimeMachinePage)
def list_events(
    workspace_id: uuid.UUID,
    response: Response,
    since: datetime,
    until: datetime,
    project_id: uuid.UUID | None = None,
    kind: Annotated[str | None, Query(pattern=KIND_PATTERN)] = None,
    actor_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TimeMachinePage:
    require_workspace(db, user, workspace_id)
    start, end = _range(since, until)
    response.headers["Cache-Control"] = PRIVATE

    base = ResearchEvent.workspace_id == workspace_id
    # Project-scoped events only: workspace-level records and personal reading marks are not
    # part of a project's shared research history (same rule as the overview and weekly report).
    base = base & ResearchEvent.project_id.is_not(None)
    base = base & (ResearchEvent.created_at >= start) & (ResearchEvent.created_at <= end)

    if project_id is not None:
        owned = db.scalar(
            select(Project.id).where(
                Project.id == project_id, Project.workspace_id == workspace_id
            )
        )
        if owned is None:
            raise not_found("project")
        base = base & (ResearchEvent.project_id == project_id)
    if kind is not None:
        base = base & ResearchEvent.event_type.startswith(kind, autoescape=True)
    if actor_id is not None:
        base = base & (ResearchEvent.actor_id == actor_id)
    if cursor:
        at, ident = _decode_cursor(cursor)
        base = base & or_(
            ResearchEvent.created_at > at,
            (ResearchEvent.created_at == at) & (ResearchEvent.id > ident),
        )

    rows = db.execute(
        select(ResearchEvent, Project.name, Project.status, User.display_name)
        .outerjoin(Project, Project.id == ResearchEvent.project_id)
        .outerjoin(User, User.id == ResearchEvent.actor_id)
        .where(base)
        .order_by(ResearchEvent.created_at.asc(), ResearchEvent.id.asc())
        .limit(limit + 1)
    ).all()

    page = rows[:limit]
    has_more = len(rows) > limit
    events = [row[0] for row in page]
    version_paper = _version_papers(db, events)
    items = [
        TimeMachineEvent(
            id=event.id,
            event_type=event.event_type,
            kind=_kind(event.event_type),
            label=_label(event.event_type),
            object_type=event.object_type,
            object_id=event.object_id,
            project_id=cast(uuid.UUID, event.project_id),
            project_name=project_name,
            project_archived=project_status == "archived",
            actor_id=event.actor_id,
            actor_name=actor_name,
            object_route=_route(
                event,
                paper_id=(
                    version_paper.get(event.object_id)
                    if event.object_type == "paper_version"
                    else None
                ),
            ),
            payload=event.payload or {},
            created_at=event.created_at.astimezone(UTC),
        )
        for event, project_name, project_status, actor_name in page
    ]
    return TimeMachinePage(
        items=items,
        since=start,
        until=end,
        limit=limit,
        has_more=has_more,
        next_cursor=_encode_cursor(events[-1]) if has_more else None,
    )


def _unavailable(
    object_type: str, object_id: uuid.UUID, reason: str, label: str
) -> SnapshotUnavailable:
    return SnapshotUnavailable(
        object_type=object_type, object_id=object_id, reason=reason, label=label
    )


def _deleted(
    object_type: str, object_id: uuid.UUID
) -> tuple[list[SnapshotVersion], list[SnapshotUnavailable]]:
    return [], [
        _unavailable(
            object_type, object_id, "object_deleted", "该对象已被删除或不可见，无法重建当时状态"
        )
    ]


def _paper_snapshot(
    db: Session,
    workspace_id: uuid.UUID,
    object_type: str,
    object_id: uuid.UUID,
    as_of: datetime,
    *,
    strict: bool,
) -> tuple[list[SnapshotVersion], list[SnapshotUnavailable]]:
    if object_type == "paper_version":
        version = db.get(PaperVersion, object_id)
        if version is None or version.workspace_id != workspace_id:
            if not strict:
                return _deleted(object_type, object_id)
            raise not_found("paper version")
        paper = db.get(Paper, version.paper_id)
        project = db.get(Project, version.project_id)
        if version.created_at > as_of:
            return [], [
                _unavailable(
                    object_type,
                    object_id,
                    "not_recorded_yet",
                    "该版本在所选时刻尚未记录",
                )
            ]
        return [
            SnapshotVersion(
                object_type=object_type,
                object_id=object_id,
                label=f"论文版本 v{version.version_no}",
                project_id=version.project_id,
                project_name=project.name if project else None,
                version=version.version_no,
                version_key=version.id,
                recorded_at=version.created_at.astimezone(UTC),
                details={
                    "sha256": version.sha256,
                    "size_bytes": version.size_bytes,
                    "page_count": version.page_count,
                },
                object_route=f"/projects/{version.project_id}/papers/{version.paper_id}",
            )
        ], []

    paper = db.get(Paper, object_id)
    if paper is None or paper.workspace_id != workspace_id:
        if not strict:
            return _deleted(object_type, object_id)
        raise not_found("paper")
    project = db.get(Project, paper.project_id)
    version = db.scalar(
        select(PaperVersion)
        .where(PaperVersion.paper_id == paper.id, PaperVersion.created_at <= as_of)
        .order_by(PaperVersion.version_no.desc(), PaperVersion.created_at.desc())
        .limit(1)
    )
    if version is None:
        return [], [
            _unavailable(
                object_type,
                object_id,
                "no_recorded_version",
                "该文献在所选时刻还没有记录的 PDF 版本",
            )
        ]
    return [
        SnapshotVersion(
            object_type=object_type,
            object_id=object_id,
            label=f"论文版本 v{version.version_no}",
            project_id=paper.project_id,
            project_name=project.name if project else None,
            version=version.version_no,
            version_key=version.id,
            recorded_at=version.created_at.astimezone(UTC),
            details={
                "sha256": version.sha256,
                "size_bytes": version.size_bytes,
                "page_count": version.page_count,
            },
            object_route=f"/projects/{paper.project_id}/papers/{paper.id}",
        )
    ], []


def _milestone_snapshot(
    db: Session,
    workspace_id: uuid.UUID,
    object_type: str,
    object_id: uuid.UUID,
    as_of: datetime,
    *,
    strict: bool,
) -> tuple[list[SnapshotVersion], list[SnapshotUnavailable]]:
    milestone = db.get(Milestone, object_id)
    if milestone is None:
        if not strict:
            return _deleted(object_type, object_id)
        raise not_found("milestone")
    project = db.get(Project, milestone.project_id)
    if project is None or project.workspace_id != workspace_id:
        if not strict:
            return _deleted(object_type, object_id)
        raise not_found("milestone")
    revision = db.scalar(
        select(MilestoneVersion)
        .where(MilestoneVersion.milestone_id == object_id, MilestoneVersion.updated_at <= as_of)
        .order_by(MilestoneVersion.version.desc())
        .limit(1)
    )
    if revision is None:
        return [], [
            _unavailable(
                object_type, object_id, "no_recorded_version", "该里程碑在所选时刻还没有版本记录"
            )
        ]
    return [
        SnapshotVersion(
            object_type=object_type,
            object_id=object_id,
            label=f"里程碑版本 v{revision.version}",
            project_id=project.id,
            project_name=project.name,
            version=revision.version,
            recorded_at=revision.updated_at.astimezone(UTC),
            state=revision.state,
            details={"due_date": revision.due_date.isoformat() if revision.due_date else None},
            object_route=(
                f"/projects/{project.id}?milestone={object_id}"
                f"&milestone_version={revision.version}#milestones"
            ),
        )
    ], []


def _manuscript_snapshot(
    db: Session,
    workspace_id: uuid.UUID,
    object_type: str,
    object_id: uuid.UUID,
    as_of: datetime,
    *,
    strict: bool,
) -> tuple[list[SnapshotVersion], list[SnapshotUnavailable]]:
    if object_type == "manuscript_version":
        version = db.get(ManuscriptVersion, object_id)
        if version is None:
            if not strict:
                return _deleted(object_type, object_id)
            raise not_found("manuscript version")
        manuscript = db.get(Manuscript, version.manuscript_id)
        if version.created_at > as_of:
            return [], [
                _unavailable(
                    object_type, object_id, "not_recorded_yet", "该稿件版本在所选时刻尚未记录"
                )
            ]
    else:
        manuscript = db.get(Manuscript, object_id)
        if manuscript is None:
            if not strict:
                return _deleted(object_type, object_id)
            raise not_found("manuscript")
        version = db.scalar(
            select(ManuscriptVersion)
            .where(
                ManuscriptVersion.manuscript_id == manuscript.id,
                ManuscriptVersion.created_at <= as_of,
            )
            .order_by(ManuscriptVersion.version_no.desc())
            .limit(1)
        )
    if manuscript is None:
        if not strict:
            return _deleted(object_type, object_id)
        raise not_found("manuscript")
    question = db.get(ResearchQuestion, manuscript.question_id)
    project = db.get(Project, question.project_id) if question else None
    if project is None or project.workspace_id != workspace_id:
        if not strict:
            return _deleted(object_type, object_id)
        raise not_found("manuscript")
    if version is None:
        return [], [
            _unavailable(
                object_type, object_id, "no_recorded_version", "该稿件在所选时刻还没有版本记录"
            )
        ]
    return [
        SnapshotVersion(
            object_type=object_type,
            object_id=object_id,
            label=f"稿件版本 v{version.version_no}",
            project_id=project.id,
            project_name=project.name,
            version=version.version_no,
            version_key=version.id,
            recorded_at=version.created_at.astimezone(UTC),
            details={},
            object_route=f"/projects/{project.id}#project-questions",
        )
    ], []


def _event_snapshot(
    db: Session,
    workspace_id: uuid.UUID,
    object_type: str,
    object_id: uuid.UUID,
    as_of: datetime,
    event: ResearchEvent | None,
    *,
    strict: bool,
) -> tuple[list[SnapshotVersion], list[SnapshotUnavailable]]:
    """Return the state recorded on the event, or the latest one before the instant.

    The snapshot column is intentionally separate from the public activity payload. Old events
    written before this column existed have no snapshot and stay explicitly unavailable.
    """
    row = event
    if row is None:
        row = db.scalar(
            select(ResearchEvent)
            .where(
                ResearchEvent.workspace_id == workspace_id,
                ResearchEvent.object_type == object_type,
                ResearchEvent.object_id == object_id,
                ResearchEvent.created_at <= as_of,
                ResearchEvent.snapshot.is_not(None),
            )
            .order_by(ResearchEvent.created_at.desc(), ResearchEvent.id.desc())
            .limit(1)
        )
    if row is None or row.snapshot is None:
        if not strict:
            return [], [
                _unavailable(
                    object_type,
                    object_id,
                    "snapshot_not_recorded",
                    "该对象在该事件之前没有记录状态快照",
                )
            ]
        return [], [
            _unavailable(
                object_type,
                object_id,
                "snapshot_not_recorded",
                "该事件没有记录对象状态快照",
            )
        ]
    project = db.get(Project, row.project_id) if row.project_id else None
    details = dict(row.snapshot)
    version = details.get("version")
    if not isinstance(version, int):
        version = 1
    return [
        SnapshotVersion(
            object_type=object_type,
            object_id=object_id,
            label=SNAPSHOT_LABELS.get(object_type, "事件当时状态"),
            project_id=row.project_id,
            project_name=project.name if project else None,
            version=version,
            version_key=row.id,
            recorded_at=row.created_at.astimezone(UTC),
            state=row.event_type.rsplit(".", 1)[-1],
            details=details,
            object_route=_route(row, paper_id=None),
        )
    ], []


@router.get("/{workspace_id}/time-machine/snapshot", response_model=TimeMachineSnapshot)
def snapshot(
    workspace_id: uuid.UUID,
    response: Response,
    event_id: uuid.UUID | None = None,
    object_type: str | None = None,
    object_id: uuid.UUID | None = None,
    at: datetime | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TimeMachineSnapshot:
    """Version metadata as of one event (or one object at one instant).

    Only immutable version rows that already existed are read. No state is recomputed from
    today's values, so a missing history is reported as unavailable rather than guessed.
    """
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE

    event: ResearchEvent | None = None
    if event_id is not None:
        if object_type is not None or object_id is not None or at is not None:
            raise ApiError(
                422,
                "invalid_snapshot_request",
                "give either event_id or object_type/object_id/at, not both",
            )
        event = db.get(ResearchEvent, event_id)
        if event is None or event.workspace_id != workspace_id:
            raise not_found("event")
        target_type, target_id = event.object_type, event.object_id
        as_of = event.created_at.astimezone(UTC)
    else:
        if object_type is None or object_id is None or at is None:
            raise ApiError(
                422,
                "invalid_snapshot_request",
                "object_type, object_id and at are required without event_id",
            )
        if object_type not in SNAPSHOT_TYPES:
            raise ApiError(
                422,
                "unsupported_snapshot_object",
                "this object type has no recorded version history",
                {"supported": list(SNAPSHOT_TYPES)},
            )
        target_type, target_id = object_type, object_id
        as_of = _utc(at, "at")

    strict = event is None
    if target_type in ("paper", "paper_version"):
        items, missing = _paper_snapshot(
            db, workspace_id, target_type, target_id, as_of, strict=strict
        )
    elif target_type == "milestone":
        items, missing = _milestone_snapshot(
            db, workspace_id, target_type, target_id, as_of, strict=strict
        )
    elif target_type in ("manuscript", "manuscript_version"):
        items, missing = _manuscript_snapshot(
            db, workspace_id, target_type, target_id, as_of, strict=strict
        )
    elif target_type in EVENT_SNAPSHOT_TYPES:
        items, missing = _event_snapshot(
            db, workspace_id, target_type, target_id, as_of, event, strict=strict
        )
    else:
        items, missing = [], [
            _unavailable(
                target_type,
                target_id,
                "version_history_not_recorded",
                "该对象没有按版本保存的历史，无法重建当时状态",
            )
        ]

    return TimeMachineSnapshot(
        event_id=event.id if event is not None else None,
        as_of=as_of,
        items=items,
        unavailable=missing,
    )
