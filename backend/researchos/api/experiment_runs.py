"""Immutable experiment records, not a runner or a reproducibility certification."""

import json
import uuid
from datetime import UTC, datetime
from math import isfinite
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import mlflow_tracking, notifications
from researchos.api.experiment_artifacts import artifact_metadata
from researchos.api.experiment_inputs import InputOut, Kind, scoped_input, view_input
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.experiment_stats import (
    DEFAULT_BOOTSTRAP_ITERATIONS,
    DEFAULT_BOOTSTRAP_SEED,
    METHOD_LABELS,
    METHOD_WELCH,
    compare_samples,
    holm_bonferroni,
    sample_summary,
)
from researchos.models import ExperimentRun, Project, User
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/experiment-runs", tags=["experiment runs"])
PRIVATE = "private, no-store"


class Metric(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    unit: str = Field(default="", max_length=40)
    value: float = Field(strict=True, allow_inf_nan=False, ge=-1e100, le=1e100)

    @field_validator("name", "unit")
    @classmethod
    def clean_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    commit: str = Field(pattern=r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
    dataset_version: str = Field(default="", max_length=303)
    environment: str = Field(default="", max_length=4000)
    dataset_input_id: uuid.UUID | None = None
    environment_input_id: uuid.UUID | None = None
    seed: int = Field(strict=True, ge=-(2**31), le=2**31 - 1)
    parameters: str = Field(default="", max_length=4000)
    result: str = Field(min_length=1, max_length=4000)
    outcome: Literal["completed", "failed"]
    metrics: list[Metric] = Field(default_factory=list, max_length=20)

    @field_validator("metrics")
    @classmethod
    def unique_metrics(cls, metrics: list[Metric]) -> list[Metric]:
        if len({(item.name, item.unit) for item in metrics}) != len(metrics):
            raise ValueError("duplicate metric name and unit")
        return metrics

    @field_validator("title", "dataset_version", "environment", "parameters", "result")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class RunSummary(BaseModel):
    id: uuid.UUID
    created_at: datetime
    title: str
    outcome: Literal["completed", "failed"]


class RunOut(RunInput):
    dataset_input: InputOut | None
    environment_input: InputOut | None
    id: uuid.UUID
    created_at: datetime
    created_by: uuid.UUID
    # Optional MLflow tracking state; never a fake run id. ``None`` only on list/compare
    # responses that deliberately skip the lookup (POST and single GET populate it).
    mlflow: dict | None = None


class RunPage(BaseModel):
    items: list[RunSummary]
    has_more: bool


def _scope(project_id: uuid.UUID):
    return select(ExperimentRun).where(ExperimentRun.project_id == project_id)


def _output(db: Session, row: ExperimentRun) -> RunOut:
    return RunOut(
        **row.record,
        dataset_input_id=row.dataset_input_id,
        environment_input_id=row.environment_input_id,
        dataset_input=view_input(scoped_input(db, row.project_id, row.dataset_input_id, "dataset"))
        if row.dataset_input_id
        else None,
        environment_input=view_input(
            scoped_input(db, row.project_id, row.environment_input_id, "environment")
        )
        if row.environment_input_id
        else None,
        id=row.id,
        created_by=row.created_by,
        created_at=row.created_at.astimezone(UTC),
    )


@router.get("", response_model=RunPage)
def list_runs(
    project_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0, le=2147483647),
    limit: int = Query(10, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RunPage:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    rows = list(
        db.scalars(
            _scope(project_id)
            .order_by(ExperimentRun.created_at.desc(), ExperimentRun.id.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    )
    return RunPage(
        items=[
            RunSummary(
                id=row.id,
                created_at=row.created_at.astimezone(UTC),
                title=row.record["title"],
                outcome=row.record["outcome"],
            )
            for row in rows[:limit]
        ],
        has_more=len(rows) > limit,
    )


@router.post("", response_model=RunOut, status_code=201)
def record_run(
    project_id: uuid.UUID,
    payload: RunInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RunOut:
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    record = payload.model_dump(exclude={"dataset_input_id", "environment_input_id"})
    inputs: tuple[tuple[str, uuid.UUID | None, Kind], ...] = (
        ("dataset_version", payload.dataset_input_id, "dataset"),
        ("environment", payload.environment_input_id, "environment"),
    )
    for field, ident, kind in inputs:
        if ident is not None:
            linked = scoped_input(db, project_id, ident, kind)
            record[field] = f"{linked.name} · {linked.version}"
        elif not record[field] or (kind == "dataset" and len(record[field]) > 300):
            raise ApiError(
                422, "experiment_input_required", "select a version or provide an input label"
            )
    row = ExperimentRun(
        project_id=project_id,
        created_by=user.id,
        dataset_input_id=payload.dataset_input_id,
        environment_input_id=payload.environment_input_id,
        record={**record, "commit": payload.commit.lower()},
    )
    db.add(row)
    db.flush()
    notifications.experiment_outcome(db, run=row, project=project, actor_id=user.id)
    result = _output(db, row)
    db.commit()
    # Log after the database commit so a tracking failure never loses the recorded run.
    result.mlflow = mlflow_tracking.log_experiment_run(
        settings, project_id=project_id, run_id=row.id, record=row.record
    )
    response.headers["Cache-Control"] = PRIVATE
    return result


class ComparedMetric(BaseModel):
    name: str
    unit: str
    baseline: float | None
    candidate: float | None
    delta: float | None


class RunComparison(BaseModel):
    baseline: RunOut
    candidate: RunOut
    changed_inputs: list[str]
    unverified_inputs: list[str]
    metrics: list[ComparedMetric]


@router.get("/compare", response_model=RunComparison)
def compare_runs(
    project_id: uuid.UUID,
    baseline_id: uuid.UUID,
    candidate_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RunComparison:
    require_project(db, user, project_id)
    if baseline_id == candidate_id:
        raise ApiError(422, "experiment_same_run", "choose two distinct runs")
    rows = {
        row.id: row
        for row in db.scalars(
            _scope(project_id).where(ExperimentRun.id.in_((baseline_id, candidate_id)))
        )
    }
    if len(rows) != 2:
        raise not_found("experiment run")
    baseline = _output(db, rows[baseline_id])
    candidate = _output(db, rows[candidate_id])
    baseline.mlflow = mlflow_tracking.experiment_run_state(settings, baseline_id)
    candidate.mlflow = mlflow_tracking.experiment_run_state(settings, candidate_id)
    changed = [
        field
        for field in ("commit", "seed", "parameters")
        if getattr(baseline, field) != getattr(candidate, field)
    ]
    unverified = []
    for kind, left_id, right_id, left_label, right_label in (
        (
            "dataset",
            baseline.dataset_input_id,
            candidate.dataset_input_id,
            baseline.dataset_version,
            candidate.dataset_version,
        ),
        (
            "environment",
            baseline.environment_input_id,
            candidate.environment_input_id,
            baseline.environment,
            candidate.environment,
        ),
    ):
        if left_id is None or right_id is None:
            unverified.append(kind)
        if left_id != right_id or left_label != right_label:
            changed.append(kind)
    left = {(item.name, item.unit): item.value for item in baseline.metrics}
    right = {(item.name, item.unit): item.value for item in candidate.metrics}
    metrics = []
    for name, unit in sorted(left.keys() | right.keys()):
        a, b = left.get((name, unit)), right.get((name, unit))
        delta = (
            b - a
            if a is not None
            and b is not None
            and baseline.outcome == candidate.outcome == "completed"
            else None
        )
        metrics.append(ComparedMetric(name=name, unit=unit, baseline=a, candidate=b, delta=delta))
    response.headers["Cache-Control"] = PRIVATE
    return RunComparison(
        baseline=baseline,
        candidate=candidate,
        changed_inputs=changed,
        unverified_inputs=unverified,
        metrics=metrics,
    )


class StatisticsGroup(BaseModel):
    run_ids: list[uuid.UUID]
    values: list[float]
    n: int
    mean: float | None
    sd: float | None
    status: str


class MetricStatistics(BaseModel):
    name: str
    unit: str
    baseline: StatisticsGroup
    candidate: StatisticsGroup
    difference: float | None
    ci_low: float | None
    ci_high: float | None
    statistic: float | None
    df: float | None
    p_value: float | None
    # Holm–Bonferroni adjustment within the metrics returned by this request.
    adjusted_p_value: float | None = None
    method: str
    method_label: str
    effect_size: float | None
    status: str
    warnings: list[str]


class StatisticsOut(BaseModel):
    baseline_ids: list[uuid.UUID]
    candidate_ids: list[uuid.UUID]
    excluded_failed_ids: list[uuid.UUID]
    method: str
    method_label: str
    seed: int
    warnings: list[str]
    metrics: list[MetricStatistics]


STATISTICS_LIMIT = 20


def _selection(ids: list[uuid.UUID], label: str) -> list[uuid.UUID]:
    if not ids or len(ids) > STATISTICS_LIMIT:
        raise ApiError(
            422,
            "experiment_statistics_group",
            f"{label} must contain 1 to {STATISTICS_LIMIT} distinct runs",
        )
    if len(set(ids)) != len(ids):
        raise ApiError(422, "experiment_statistics_group", f"{label} contains duplicate runs")
    return ids


def _metric_values(row: ExperimentRun) -> dict[tuple[str, str], float]:
    return {
        (str(item["name"]), str(item.get("unit", ""))): float(item["value"])
        for item in row.record.get("metrics", [])
    }


def _collect(
    run_ids: list[uuid.UUID],
    values_by_run: dict[uuid.UUID, dict[tuple[str, str], float]],
    key: tuple[str, str],
) -> tuple[list[uuid.UUID], list[float]]:
    contributing = [run_id for run_id in run_ids if key in values_by_run[run_id]]
    return contributing, [values_by_run[run_id][key] for run_id in contributing]


def _group(run_ids: list[uuid.UUID], values: list[float]) -> StatisticsGroup:
    summary = sample_summary(values)
    return StatisticsGroup(
        run_ids=run_ids,
        # Corrupt legacy records cannot smuggle NaN/inf into the JSON response. The status and
        # warnings above still report that the group was unusable.
        values=[value for value in summary.values if isfinite(value)],
        n=summary.n,
        mean=summary.mean,
        sd=summary.sd,
        status=summary.status,
    )


@router.get("/statistics", response_model=StatisticsOut)
def metric_statistics(
    project_id: uuid.UUID,
    response: Response,
    baseline_id: list[uuid.UUID] = Query(...),
    candidate_id: list[uuid.UUID] = Query(...),
    method: Literal["welch", "mann_whitney"] = Query(METHOD_WELCH),
    seed: int = Query(DEFAULT_BOOTSTRAP_SEED, ge=-(2**31), le=2**31 - 1),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> StatisticsOut:
    """Read-only statistical comparison over one or more completed runs per side.

    Each run contributes one value per registered metric name and unit. Failed runs are
    excluded from the samples; metrics missing on one side are reported with n=0. No p-value
    is invented when a sample is too small or a test statistic is undefined.
    """

    require_project(db, user, project_id)
    baseline_ids = _selection(list(baseline_id), "baseline_id")
    candidate_ids = _selection(list(candidate_id), "candidate_id")
    if set(baseline_ids) & set(candidate_ids):
        raise ApiError(
            422, "experiment_statistics_selection", "baseline and candidate runs must differ"
        )
    requested = baseline_ids + candidate_ids
    rows = {
        row.id: row
        for row in db.scalars(
            _scope(project_id).where(ExperimentRun.id.in_(tuple(set(requested))))
        )
    }
    if len(rows) != len(set(requested)):
        raise not_found("experiment run")

    excluded = list(
        dict.fromkeys(
            run_id for run_id in requested if rows[run_id].record.get("outcome") != "completed"
        )
    )
    usable = {
        run_id: _metric_values(rows[run_id])
        for run_id in requested
        if run_id not in excluded
    }
    baseline_usable = [run_id for run_id in baseline_ids if run_id in usable]
    candidate_usable = [run_id for run_id in candidate_ids if run_id in usable]
    keys: set[tuple[str, str]] = set()
    for values in usable.values():
        keys.update(values)

    metrics: list[MetricStatistics] = []
    for key in sorted(keys):
        name, unit = key
        left_ids, left_values = _collect(baseline_usable, usable, key)
        right_ids, right_values = _collect(candidate_usable, usable, key)
        # Raw values drive the test so a non-finite legacy value still suppresses p-values.
        left = _group(left_ids, left_values)
        right = _group(right_ids, right_values)
        result = compare_samples(
            left_values,
            right_values,
            method=method,
            seed=seed,
            iterations=DEFAULT_BOOTSTRAP_ITERATIONS,
        )
        metrics.append(
            MetricStatistics(
                name=name,
                unit=unit,
                baseline=left,
                candidate=right,
                difference=result.difference,
                ci_low=result.ci_low,
                ci_high=result.ci_high,
                statistic=result.statistic,
                df=result.df,
                p_value=result.p_value,
                method=result.method,
                method_label=result.method_label,
                effect_size=result.effect_size,
                status=result.status,
                warnings=list(result.warnings),
            )
        )

    adjusted = holm_bonferroni([metric.p_value for metric in metrics])
    for metric, adjusted_p in zip(metrics, adjusted, strict=True):
        metric.adjusted_p_value = adjusted_p
    tested = sum(1 for value in adjusted if value is not None)
    warnings = []
    if excluded:
        warnings.append("已排除失败记录，不参与统计")
    if not metrics:
        warnings.append("所选记录没有可比较的指标")
    if tested > 1:
        warnings.append(f"p 值已按 Holm–Bonferroni 在同一响应的 {tested} 个指标内校正")
    elif tested == 1:
        warnings.append("只有 1 个指标有 p 值，未发生多重比较校正")
    response.headers["Cache-Control"] = PRIVATE
    return StatisticsOut(
        baseline_ids=baseline_ids,
        candidate_ids=candidate_ids,
        excluded_failed_ids=excluded,
        method=method,
        method_label=METHOD_LABELS[method],
        seed=seed,
        warnings=warnings,
        metrics=metrics,
    )


@router.get("/{run_id}", response_model=RunOut)
def read_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RunOut:
    require_project(db, user, project_id)
    row = db.scalar(_scope(project_id).where(ExperimentRun.id == run_id))
    if row is None:
        raise not_found("experiment run")
    response.headers["Cache-Control"] = PRIVATE
    out = _output(db, row)
    out.mlflow = mlflow_tracking.experiment_run_state(settings, row.id)
    return out


@router.get("/{run_id}/manifest")
def download_manifest(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    row = db.scalar(_scope(project_id).where(ExperimentRun.id == run_id))
    if row is None:
        raise not_found("experiment run")
    manifest = {
        "schema_version": 1,
        "project_id": str(project_id),
        "exported_at": datetime.now(UTC).isoformat(),
        "run": _output(db, row).model_dump(mode="json"),
        "artifacts": [item.model_dump(mode="json") for item in artifact_metadata(db, run_id)],
        "reproduction_status": "not_verified",
    }
    return Response(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        media_type="application/json",
        headers={
            "Cache-Control": PRIVATE,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="experiment-{run_id}.json"',
        },
    )
