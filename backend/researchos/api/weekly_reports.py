"""Project weekly reports derive from explicit event snapshots, not model inference."""

import uuid
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import Project, ResearchEvent, User, WeeklyReportVersion
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/weekly-report", tags=["weekly report"])
PRIVATE = "private, no-store"
EVENT_LIMIT = 200
LABELS = {
    "paper.imported": "导入文献",
    "paper.parsed": "解析文献",
    "task.created": "创建任务",
    "task.updated": "更新任务",
    "note.created": "创建笔记",
    "note.updated": "更新笔记",
    "meeting.created": "登记组会",
    "meeting.updated": "更新组会",
}


class Period(BaseModel):
    start: date
    end: date
    timezone: Literal["UTC", "Asia/Shanghai"]

    def bounds(self) -> tuple[datetime, datetime]:
        zone = ZoneInfo(self.timezone)
        return (
            datetime.combine(self.start, time.min, zone).astimezone(UTC),
            datetime.combine(self.end + timedelta(days=1), time.min, zone).astimezone(UTC),
        )


def _period(
    start: date, end: date, timezone: Literal["UTC", "Asia/Shanghai"] = "Asia/Shanghai"
) -> Period:
    # Bounded contemporary dates protect UTC conversion and avoid historical timezone ambiguity.
    if not date(1970, 1, 1) <= start <= end <= date(2099, 12, 31) or (end - start).days > 6:
        raise ApiError(
            422, "invalid_report_period", "choose one to seven consecutive dates from 1970 to 2099"
        )
    return Period(start=start, end=end, timezone=timezone)


ReportPeriod = Annotated[Period, Depends(_period)]
ReadVersion = Annotated[int | None, Query(ge=1, le=2147483647)]


class Sections(BaseModel):
    results: str = Field(default="", max_length=2000)
    problems: str = Field(default="", max_length=2000)
    next_steps: str = Field(default="", max_length=2000)
    discussion: str = Field(default="", max_length=2000)


class SaveReport(Sections):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_version: int = Field(ge=0, strict=True)

    @field_validator("results", "problems", "next_steps", "discussion")
    @classmethod
    def clean_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class SourceEvent(BaseModel):
    id: uuid.UUID
    event_type: str
    created_at: datetime


class Snapshot(BaseModel):
    sources: list[SourceEvent]
    counts: dict[str, int]
    truncated: bool


class Preview(BaseModel):
    period: Period
    snapshot: Snapshot


class Report(Snapshot):
    id: uuid.UUID
    period: Period
    version: int
    created_at: datetime
    sections: Sections


def _sample(db: Session, project: Project, period: Period) -> Snapshot:
    start, end = period.bounds()
    rows = db.execute(
        select(ResearchEvent.id, ResearchEvent.event_type, ResearchEvent.created_at)
        .where(
            ResearchEvent.project_id == project.id,
            ResearchEvent.workspace_id == project.workspace_id,
            ResearchEvent.created_at >= start,
            ResearchEvent.created_at < end,
            ResearchEvent.event_type.in_(list(LABELS)),
        )
        .order_by(ResearchEvent.created_at.desc(), ResearchEvent.id.desc())
        .limit(EVENT_LIMIT + 1)
    ).all()
    sources = [
        SourceEvent(id=ident, event_type=kind, created_at=at.astimezone(UTC))
        for ident, kind, at in rows[:EVENT_LIMIT]
    ]
    return Snapshot(
        sources=sources,
        counts=dict(Counter(row.event_type for row in sources)),
        truncated=len(rows) > EVENT_LIMIT,
    )


def _find(db: Session, project_id: uuid.UUID, period: Period, version: int | None = None):
    statement = select(WeeklyReportVersion).where(
        WeeklyReportVersion.project_id == project_id,
        WeeklyReportVersion.start_date == period.start,
        WeeklyReportVersion.end_date == period.end,
        WeeklyReportVersion.timezone == period.timezone,
    )
    if version is not None:
        statement = statement.where(WeeklyReportVersion.version == version)
    return db.scalar(statement.order_by(WeeklyReportVersion.version.desc()).limit(1))


def _read(
    db: Session, user: User, project_id: uuid.UUID, period: Period, version: int | None
) -> Report:
    require_project(db, user, project_id)
    row = _find(db, project_id, period, version)
    if row is None:
        raise ApiError(404, "weekly_report_not_saved", "weekly report version not found")
    return _output(row, period)


def _output(row: WeeklyReportVersion, period: Period) -> Report:
    return Report.model_validate(
        {
            **row.content,
            "id": row.id,
            "version": row.version,
            "period": period,
            "created_at": row.created_at.astimezone(UTC),
        }
    )


@router.get("/preview", response_model=Preview)
def preview(
    project_id: uuid.UUID,
    response: Response,
    period: ReportPeriod,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Preview:
    project = require_writable_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return Preview(period=period, snapshot=_sample(db, project, period))


@router.get("", response_model=Report)
def read_report(
    project_id: uuid.UUID,
    response: Response,
    period: ReportPeriod,
    version: ReadVersion = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Report:
    response.headers["Cache-Control"] = PRIVATE
    return _read(db, user, project_id, period, version)


@router.put("", response_model=Report)
def save_report(
    project_id: uuid.UUID,
    response: Response,
    period: ReportPeriod,
    payload: SaveReport,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Report:
    require_writable_project(db, user, project_id)
    # Lock the parent even on first save. Reload its state after taking the lock.
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    current = _find(db, project_id, period)
    previous = current.version if current else 0
    if previous != payload.expected_version:
        raise ApiError(409, "version_conflict", "weekly report changed; reload before saving")
    sections = payload.model_dump(exclude={"expected_version"})
    row = WeeklyReportVersion(
        project_id=project_id,
        start_date=period.start,
        end_date=period.end,
        timezone=period.timezone,
        version=previous + 1,
        created_by=user.id,
        content={**_sample(db, project, period).model_dump(mode="json"), "sections": sections},
    )
    db.add(row)
    db.flush()
    result = _output(row, period)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return result


@router.get("/file")
def download(
    project_id: uuid.UUID,
    period: ReportPeriod,
    version: ReadVersion = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    report = _read(db, user, project_id, period, version)
    return render_report_file(report)


def render_report_file(report: Report) -> Response:
    period = report.period
    lines = [
        f"项目周报 · {period.start} 至 {period.end}（{period.timezone}）· 第 {report.version} 版",
        "",
        f"系统记录（纳入 {len(report.sources)} 条）",
    ]
    if report.truncated:
        lines.append("来源列表已截断；计数不是区间总量。")
    if not report.sources:
        lines.append("该范围未发现符合条件的事件。")
    zone = ZoneInfo(period.timezone)
    for source in report.sources:
        local = source.created_at.astimezone(zone).isoformat()
        lines.append(f"{local} · {LABELS[source.event_type]} · {source.id}")
    for label, section in (
        ("结果", report.sections.results),
        ("问题", report.sections.problems),
        ("下周计划", report.sections.next_steps),
        ("待讨论", report.sections.discussion),
    ):
        lines.extend(("", label, section or "未填写"))
    filename = f"weekly-report-{period.start}-v{report.version}.txt"
    return Response(
        "\n".join(lines) + "\n",
        media_type="text/plain",
        headers={
            "Cache-Control": PRIVATE,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
