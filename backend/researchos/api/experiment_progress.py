"""Workspace experiment progress for the home page (specs/experiment-progress.md, HOME-05).

Only recorded experiment runs are aggregated. The record schema stores an ``outcome`` of
``completed`` or ``failed``; it has no "running" state, so no running bucket is invented.
Every number here comes from the existing experiment tables; nothing is stored or inferred.
"""

import uuid
from datetime import UTC, datetime, time, timedelta
from math import isfinite

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import case, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.orm import Session

from researchos.db import get_db
from researchos.models import ExperimentRun, Project, User
from researchos.security import current_user, require_workspace

router = APIRouter(prefix="/workspaces", tags=["experiment progress"])

PRIVATE = "private, no-store"
# The panel shows a bounded slice; the totals still describe every active project.
PROJECT_CAP = 10
FAILURE_CAP = 5
# Recent failures are the UTC calendar days [today - 6, today], lower bound inclusive.
RECENT_FAILURE_DAYS = 7
RECORDED_STATUSES = ("completed", "failed")
METRIC_LIMIT = 20


class ProgressMetric(BaseModel):
    name: str
    unit: str
    value: float


class ProgressRun(BaseModel):
    id: uuid.UUID
    created_at: datetime
    title: str
    outcome: str


class ProgressMetrics(BaseModel):
    run_id: uuid.UUID
    created_at: datetime
    outcome: str
    metrics: list[ProgressMetric]


class ProgressProject(BaseModel):
    id: uuid.UUID
    name: str
    runs: int
    completed: int
    failed: int
    recent_failures: int
    latest_run: ProgressRun | None
    latest_metrics: ProgressMetrics | None


class ProgressFailure(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    title: str
    created_at: datetime
    result: str


class ProgressTotals(BaseModel):
    active_projects: int
    projects_with_runs: int
    runs: int
    completed: int
    failed: int


class ExperimentProgress(BaseModel):
    generated_at: datetime
    recent_failure_days: int
    recent_failure_since: datetime
    running_supported: bool
    recorded_statuses: list[str]
    totals: ProgressTotals
    projects: list[ProgressProject]
    projects_truncated: bool
    failures: list[ProgressFailure]
    failures_truncated: bool


def _record(row: ExperimentRun) -> dict:
    return row.record if isinstance(row.record, dict) else {}


def _title(row: ExperimentRun) -> str:
    return _text(row, "title")


def _outcome(row: ExperimentRun) -> str:
    value = _record(row).get("outcome")
    return value if isinstance(value, str) else "unknown"


def _text(row: ExperimentRun, key: str) -> str:
    value = _record(row).get(key)
    return value if isinstance(value, str) else ""


def _run(row: ExperimentRun) -> ProgressRun:
    return ProgressRun(
        id=row.id,
        created_at=row.created_at.astimezone(UTC),
        title=_title(row),
        outcome=_outcome(row),
    )


def _metrics(row: ExperimentRun) -> list[ProgressMetric]:
    """Keep only stored, finite numbers. Legacy/corrupt values are skipped, never emitted as NaN."""
    raw = _record(row).get("metrics")
    if not isinstance(raw, list):
        return []
    metrics: list[ProgressMetric] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        unit = item.get("unit", "")
        if not isinstance(name, str) or not name:
            continue
        # bool is an int subclass; a JSON string is not a measurement.
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        number = float(value)
        if not isfinite(number):
            continue
        metrics.append(
            ProgressMetric(name=name, unit=unit if isinstance(unit, str) else "", value=number)
        )
        if len(metrics) >= METRIC_LIMIT:
            break
    return metrics


def _metrics_snapshot(row: ExperimentRun | None) -> ProgressMetrics | None:
    if row is None:
        return None
    metrics = _metrics(row)
    if not metrics:
        return None
    return ProgressMetrics(
        run_id=row.id,
        created_at=row.created_at.astimezone(UTC),
        outcome=_outcome(row),
        metrics=metrics,
    )


@router.get("/{workspace_id}/experiment-progress", response_model=ExperimentProgress)
def experiment_progress(
    workspace_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExperimentProgress:
    require_workspace(db, user, workspace_id)
    response.headers["Cache-Control"] = PRIVATE
    now = datetime.now(UTC)
    today = now.date()
    since = datetime.combine(today - timedelta(days=RECENT_FAILURE_DAYS - 1), time.min, tzinfo=UTC)

    # Archived projects are read-only history, excluded exactly like the overview's active set.
    active = list(
        db.scalars(
            select(Project).where(Project.workspace_id == workspace_id, Project.status == "active")
        )
    )
    names = {project.id: project.name for project in active}
    active_ids = list(names)
    if not active_ids:
        return ExperimentProgress(
            generated_at=now,
            recent_failure_days=RECENT_FAILURE_DAYS,
            recent_failure_since=since,
            running_supported=False,
            recorded_statuses=list(RECORDED_STATUSES),
            totals=ProgressTotals(
                active_projects=0, projects_with_runs=0, runs=0, completed=0, failed=0
            ),
            projects=[],
            projects_truncated=False,
            failures=[],
            failures_truncated=False,
        )

    outcome = ExperimentRun.record["outcome"].astext
    # A pending rerun has not produced an observation yet: it is not progress evidence, so it
    # never counts and never becomes a project's latest run or metrics snapshot.
    not_pending = outcome.is_distinct_from("pending")
    # One grouped query for all active projects, never one query per project.
    counts: dict[tuple[uuid.UUID, str], int] = {
        (project_id, value): count
        for project_id, value, count in db.execute(
            select(ExperimentRun.project_id, outcome, func.count())
            .where(ExperimentRun.project_id.in_(active_ids), not_pending)
            .group_by(ExperimentRun.project_id, outcome)
        ).all()
    }
    completed = sum(count for (_pid, value), count in counts.items() if value == "completed")
    failed = sum(count for (_pid, value), count in counts.items() if value == "failed")
    projects_with_runs = len({project_id for project_id, _value in counts})

    # The newest run per project, and the newest run that actually stored metrics.
    latest_rows = db.scalars(
        select(ExperimentRun)
        .where(ExperimentRun.project_id.in_(active_ids), not_pending)
        .ext(distinct_on(ExperimentRun.project_id))
        .order_by(
            ExperimentRun.project_id,
            ExperimentRun.created_at.desc(),
            ExperimentRun.id.desc(),
        )
    ).all()
    latest = {row.project_id: row for row in latest_rows}
    metrics_json = ExperimentRun.record["metrics"]
    # Guard the length call: a corrupt non-array value must not make the query raise.
    metrics_value = case(
        (func.jsonb_typeof(metrics_json) == "array", metrics_json),
        else_=literal([], JSONB),
    )
    has_metrics = func.jsonb_array_length(metrics_value) > 0
    metric_rows = db.scalars(
        select(ExperimentRun)
        .where(ExperimentRun.project_id.in_(active_ids), has_metrics, not_pending)
        .ext(distinct_on(ExperimentRun.project_id))
        .order_by(
            ExperimentRun.project_id,
            ExperimentRun.created_at.desc(),
            ExperimentRun.id.desc(),
        )
    ).all()
    metric_latest = {row.project_id: row for row in metric_rows}

    recent = (
        ExperimentRun.project_id.in_(active_ids),
        outcome == "failed",
        ExperimentRun.created_at >= since,
        ExperimentRun.created_at <= now,
    )
    recent_by_project = dict(
        db.execute(
            select(ExperimentRun.project_id, func.count())
            .where(*recent)
            .group_by(ExperimentRun.project_id)
        ).all()
    )
    failure_rows = list(
        db.scalars(
            select(ExperimentRun)
            .where(*recent)
            .order_by(ExperimentRun.created_at.desc(), ExperimentRun.id.desc())
            .limit(FAILURE_CAP + 1)
        )
    )
    failures = [
        ProgressFailure(
            id=row.id,
            project_id=row.project_id,
            project_name=names[row.project_id],
            title=_title(row),
            created_at=row.created_at.astimezone(UTC),
            result=_text(row, "result"),
        )
        for row in failure_rows[:FAILURE_CAP]
    ]

    cards = [
        ProgressProject(
            id=project.id,
            name=project.name,
            runs=counts.get((project.id, "completed"), 0) + counts.get((project.id, "failed"), 0),
            completed=counts.get((project.id, "completed"), 0),
            failed=counts.get((project.id, "failed"), 0),
            recent_failures=recent_by_project.get(project.id, 0),
            latest_run=_run(latest[project.id]) if project.id in latest else None,
            latest_metrics=_metrics_snapshot(metric_latest.get(project.id)),
        )
        for project in active
    ]
    # Projects with a recorded run come first, newest run first; then name and id break ties.
    cards.sort(
        key=lambda card: (
            0 if card.latest_run is not None else 1,
            -card.latest_run.created_at.timestamp() if card.latest_run is not None else 0.0,
            card.name,
            str(card.id),
        )
    )

    return ExperimentProgress(
        generated_at=now,
        recent_failure_days=RECENT_FAILURE_DAYS,
        recent_failure_since=since,
        running_supported=False,
        recorded_statuses=list(RECORDED_STATUSES),
        totals=ProgressTotals(
            active_projects=len(active_ids),
            projects_with_runs=projects_with_runs,
            runs=completed + failed,
            completed=completed,
            failed=failed,
        ),
        projects=cards[:PROJECT_CAP],
        projects_truncated=len(cards) > PROJECT_CAP,
        failures=failures,
        failures_truncated=len(failure_rows) > FAILURE_CAP,
    )
