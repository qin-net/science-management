"""Immutable experiment records, not a runner or a reproducibility certification."""

import hashlib
import json
import platform
import sys
import uuid
from datetime import UTC, datetime
from math import isfinite
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import events, lab_runner, mlflow_tracking, notifications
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
from researchos.models import (
    ExperimentInputVersion,
    ExperimentRun,
    Project,
    ResearchHypothesis,
    ResearchPlan,
    ResearchQuestion,
    User,
)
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
    # Explicit research references. They become 验证/依赖 edges in the project graph, so each
    # must resolve to a row of this project; foreign ids are rejected rather than dropped.
    hypothesis_id: uuid.UUID | None = None
    question_id: uuid.UUID | None = None
    plan_id: uuid.UUID | None = None
    seed: int = Field(strict=True, ge=-(2**31), le=2**31 - 1)
    parameters: str = Field(default="", max_length=4000)
    result: str = Field(default="", max_length=4000)
    # "pending" is used by reruns: the inputs and parameters are known, but no result has been
    # observed yet, so the row must not be counted as a completed or failed trial.
    outcome: Literal["pending", "completed", "failed"]
    metrics: list[Metric] = Field(default_factory=list, max_length=20)

    @field_validator("metrics")
    @classmethod
    def unique_metrics(cls, metrics: list[Metric]) -> list[Metric]:
        if len({(item.name, item.unit) for item in metrics}) != len(metrics):
            raise ValueError("duplicate metric name and unit")
        return metrics

    @model_validator(mode="after")
    def pending_has_no_result(self):
        if self.outcome == "pending":
            if self.result.strip() or self.metrics:
                raise ValueError("a pending run must not carry a result or metrics")
        elif not self.result.strip():
            raise ValueError("result is required for completed and failed runs")
        return self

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
    outcome: Literal["pending", "completed", "failed"]


class RunOut(RunInput):
    dataset_input: InputOut | None
    environment_input: InputOut | None
    id: uuid.UUID
    created_at: datetime
    created_by: uuid.UUID
    # Optional MLflow tracking state; never a fake run id. ``None`` only on list/compare
    # responses that deliberately skip the lookup (POST and single GET populate it).
    mlflow: dict | None = None
    # Derived sub-objects written by the explicit run actions. They are optional so older
    # records (and records that were never executed or snapshotted) keep the same shape.
    execution: dict | None = None
    environment_snapshot: dict | None = None
    rerun_of: uuid.UUID | None = None


class RunPage(BaseModel):
    items: list[RunSummary]
    has_more: bool


RUN_REFERENCE_FIELDS = ("hypothesis_id", "question_id", "plan_id")


def _scope(project_id: uuid.UUID):
    return select(ExperimentRun).where(ExperimentRun.project_id == project_id)


def _require_project_reference(
    db: Session, project_id: uuid.UUID, field: str, ident: uuid.UUID
) -> None:
    """Reject an explicit run reference that does not belong to this project (BRAIN-02)."""
    if field == "hypothesis_id":
        stmt = (
            select(ResearchHypothesis.id)
            .join(ResearchQuestion, ResearchQuestion.id == ResearchHypothesis.question_id)
            .where(
                ResearchHypothesis.id == ident,
                ResearchQuestion.project_id == project_id,
            )
        )
    elif field == "question_id":
        stmt = select(ResearchQuestion.id).where(
            ResearchQuestion.id == ident, ResearchQuestion.project_id == project_id
        )
    else:
        stmt = (
            select(ResearchPlan.id)
            .join(ResearchQuestion, ResearchQuestion.id == ResearchPlan.question_id)
            .where(ResearchPlan.id == ident, ResearchQuestion.project_id == project_id)
        )
    if db.scalar(stmt) is None:
        raise ApiError(
            422,
            "experiment_reference",
            f"{field} does not belong to this project",
            {"field": field},
        )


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
    for field in RUN_REFERENCE_FIELDS:
        ident = getattr(payload, field)
        if ident is not None:
            _require_project_reference(db, project_id, field, ident)
    record = payload.model_dump(exclude={"dataset_input_id", "environment_input_id"})
    # Store the resolvable ids as JSON strings; omit absent ones so the graph does not count a
    # null as an invalid reference on every run.
    for field in RUN_REFERENCE_FIELDS:
        ident = getattr(payload, field)
        if ident is None:
            record.pop(field, None)
        else:
            record[field] = str(ident)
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
    if payload.outcome != "pending":
        notifications.experiment_outcome(db, run=row, project=project, actor_id=user.id)
    result = _output(db, row)
    db.commit()
    # Log after the database commit so a tracking failure never loses the recorded run. A
    # pending rerun has no observed result, so it is not a trackable trial.
    if payload.outcome != "pending":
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
        for row in db.scalars(_scope(project_id).where(ExperimentRun.id.in_(tuple(set(requested)))))
    }
    if len(rows) != len(set(requested)):
        raise not_found("experiment run")

    excluded = list(
        dict.fromkeys(
            run_id for run_id in requested if rows[run_id].record.get("outcome") != "completed"
        )
    )
    usable = {
        run_id: _metric_values(rows[run_id]) for run_id in requested if run_id not in excluded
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
    elif metrics:
        warnings.append("没有可计算的 p 值，未做多重比较校正")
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


# ---------------------------------------------------------------------------
# LAB-12: explicit execution through the configured bridge.
# ---------------------------------------------------------------------------

ACTIVE_EXECUTION = {"submitted", "running"}
MAX_LOG_CHARS = 64 * 1024
MAX_OUTPUT_CHARS = 64 * 1024
MAX_JOB_SECONDS = 3600


class ExecutionOut(BaseModel):
    job_id: str | None = None
    backend: str
    status: str
    submitted_at: datetime | None = None
    logs: str = ""
    output: str | None = None
    error: str | None = None
    duration_ms: int | None = None
    updated_at: datetime | None = None


class RerunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    submit: bool = False


class EnvironmentSnapshotOut(BaseModel):
    schema_version: int
    project_id: uuid.UUID
    run_id: uuid.UUID
    dataset: dict | None
    environment: dict | None
    parameters: str
    seed: int
    commit: str
    runtime: dict
    sha256: str


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _bounded(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return value.replace("\x00", "")[:limit]


def _locked_run(db: Session, project_id: uuid.UUID, run_id: uuid.UUID) -> ExperimentRun:
    row = db.scalar(
        _scope(project_id)
        .where(ExperimentRun.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found("experiment run")
    return row


def _require_runner():
    """Return a configured runner or refuse rather than pretending a job exists."""

    runner = lab_runner.get_runner()
    if getattr(runner, "status", "unavailable") == "unavailable":
        raise ApiError(
            503,
            lab_runner.RUNNER_UNAVAILABLE,
            "no experiment runner is configured for this deployment",
        )
    return runner


def _compile_experiment_job(
    row: ExperimentRun, actor_id: uuid.UUID, submitted_at: datetime
) -> dict:
    """Build the bounded runner description. It contains values, never a shell command."""

    record = row.record
    metrics: list[dict] = []
    raw_metrics = record.get("metrics")
    if not isinstance(raw_metrics, list):
        raw_metrics = []
    for item in raw_metrics[:20]:
        if not isinstance(item, dict):
            continue
        name, unit, value = item.get("name"), item.get("unit", ""), item.get("value")
        if (
            not isinstance(name, str)
            or not name
            or isinstance(value, bool)
            or not isinstance(value, int | float)
        ):
            continue
        number = float(value)
        if not isfinite(number):
            continue
        metrics.append(
            {
                "name": name[:80],
                "unit": (unit if isinstance(unit, str) else "")[:40],
                "value": number,
            }
        )
    seed = record.get("seed")
    experiment = {
        "run_id": str(row.id),
        "project_id": str(row.project_id),
        "title": _bounded(record.get("title"), 200),
        "commit": _bounded(record.get("commit"), 64),
        "seed": seed if isinstance(seed, int) and not isinstance(seed, bool) else 0,
        "dataset_input_id": str(row.dataset_input_id) if row.dataset_input_id else None,
        "environment_input_id": (
            str(row.environment_input_id) if row.environment_input_id else None
        ),
        "dataset_version": _bounded(record.get("dataset_version"), 303),
        "environment": _bounded(record.get("environment"), 4000),
        "parameters": _bounded(record.get("parameters"), 4000),
        "metrics": metrics,
    }
    raw_protocol = record.get("protocol")
    if isinstance(raw_protocol, dict):
        experiment["protocol"] = {
            "id": _bounded(raw_protocol.get("id") or raw_protocol.get("protocol_id"), 64),
            "version": raw_protocol.get("version"),
        }
    elif record.get("protocol_id"):
        experiment["protocol"] = {
            "id": _bounded(record.get("protocol_id"), 64),
            "version": record.get("protocol_version"),
        }
    return {
        "contract": lab_runner.RUNNER_CONTRACT,
        "kind": "experiment_flow",
        "experiment": experiment,
        "budget": {"max_seconds": MAX_JOB_SECONDS},
        "authorization": {
            "submitted_by": str(actor_id),
            "submitted_at": submitted_at.isoformat(),
        },
    }


def _submit_execution(db: Session, row: ExperimentRun, runner, actor_id: uuid.UUID) -> dict:
    submitted_at = datetime.now(UTC)
    job = _compile_experiment_job(row, actor_id, submitted_at)
    try:
        submission = runner.submit(job)
    except lab_runner.RunnerError as exc:
        raise ApiError(502, "runner_error", "the experiment runner did not accept the job") from exc
    if isinstance(submission, str):
        # Accept the old notebook-style contract where submit returns only the job id.
        submission = {"status": "submitted", "job_id": submission}
    elif not isinstance(submission, dict):
        submission = {
            name: getattr(submission, name, None)
            for name in ("status", "job_id", "backend", "code")
        }
    if not isinstance(submission, dict):
        raise ApiError(502, "runner_error", "the experiment runner answered unexpectedly")
    if submission.get("status") == "unavailable":
        raise ApiError(
            503,
            str(submission.get("code") or lab_runner.RUNNER_UNAVAILABLE),
            "the experiment runner is unavailable",
        )
    job_id = submission.get("job_id")
    if not isinstance(job_id, str) or not job_id.strip():
        raise ApiError(502, "runner_error", "the experiment runner did not return a usable job id")
    backend = submission.get("backend")
    execution = {
        "job_id": job_id[:200],
        "backend": _bounded(backend or getattr(runner, "name", ""), 64) or "runner",
        "status": "submitted",
        "submitted_at": submitted_at.isoformat(),
        "logs": "",
        "output": None,
        "error": None,
        "duration_ms": None,
        "updated_at": submitted_at.isoformat(),
    }
    row.record = {**row.record, "execution": execution}
    return execution


def _apply_poll(execution: dict, outcome: dict) -> dict:
    updated = dict(execution)
    updated["status"] = str(outcome["status"])
    if isinstance(outcome.get("logs"), str):
        updated["logs"] = _bounded(outcome.get("logs"), MAX_LOG_CHARS)
    if isinstance(outcome.get("output"), str):
        updated["output"] = _bounded(outcome.get("output"), MAX_OUTPUT_CHARS)
    if isinstance(outcome.get("error"), str):
        updated["error"] = _bounded(outcome.get("error"), 500)
    duration = outcome.get("duration_ms")
    if isinstance(duration, int) and not isinstance(duration, bool):
        updated["duration_ms"] = duration
    updated["updated_at"] = _now_iso()
    return updated


def _refresh_execution(db: Session, project_id: uuid.UUID, run_id: uuid.UUID) -> dict:
    """Return the stored execution, polling the bridge when a job is still active.

    A polling failure keeps the last real status and records the transport error; it never
    turns an unknown outcome into success.
    """

    row = db.scalar(_scope(project_id).where(ExperimentRun.id == run_id))
    if row is None:
        raise not_found("experiment run")
    execution = row.record.get("execution")
    if not isinstance(execution, dict):
        raise ApiError(404, "execution_missing", "this run has not been submitted")
    if not execution.get("job_id") or execution.get("status") not in ACTIVE_EXECUTION:
        return execution
    runner = lab_runner.get_runner()
    if getattr(runner, "status", "unavailable") == "unavailable":
        return execution
    # Re-read under a row lock so two viewers cannot overwrite each other's poll result.
    row = _locked_run(db, project_id, run_id)
    current = row.record.get("execution")
    if not isinstance(current, dict):
        return execution
    if not current.get("job_id") or current.get("status") not in ACTIVE_EXECUTION:
        return current
    try:
        outcome = runner.poll(str(current["job_id"]))
        if not isinstance(outcome, dict):
            outcome = {
                "status": getattr(outcome, "status", None),
                "logs": getattr(outcome, "logs", None),
                "output": getattr(outcome, "output", None),
                "error": getattr(outcome, "error", None) or getattr(outcome, "error_message", None),
                "duration_ms": getattr(outcome, "duration_ms", None),
            }
    except lab_runner.RunnerError as exc:
        updated = {
            **current,
            "error": f"poll failed: {type(exc).__name__}"[:500],
            "updated_at": _now_iso(),
        }
    else:
        if outcome.get("status") not in {"running", "succeeded", "failed"}:
            updated = {
                **current,
                "error": "runner returned an unknown status",
                "updated_at": _now_iso(),
            }
        else:
            updated = _apply_poll(current, outcome)
    row.record = {**row.record, "execution": updated}
    db.commit()
    return updated


@router.post("/{run_id}/execute", response_model=ExecutionOut)
def execute_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExecutionOut:
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    row = _locked_run(db, project_id, run_id)
    current = row.record.get("execution")
    if isinstance(current, dict) and current.get("status") in ACTIVE_EXECUTION:
        raise ApiError(409, "execution_in_progress", "this run already has a job in progress")
    runner = _require_runner()
    execution = _submit_execution(db, row, runner, user.id)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return ExecutionOut(**execution)


@router.get("/{run_id}/execution", response_model=ExecutionOut)
def read_execution(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExecutionOut:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return ExecutionOut(**_refresh_execution(db, project_id, run_id))


@router.get("/{run_id}/logs")
def read_execution_logs(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    execution = _refresh_execution(db, project_id, run_id)
    return {
        "job_id": execution.get("job_id"),
        "backend": execution.get("backend", "runner"),
        "status": execution.get("status", "unknown"),
        "logs": execution.get("logs", ""),
        "output": execution.get("output"),
        "error": execution.get("error"),
        "duration_ms": execution.get("duration_ms"),
    }


# ---------------------------------------------------------------------------
# LAB-21: deterministic environment snapshot and a distinct rerun.
# ---------------------------------------------------------------------------


def _input_snapshot(
    db: Session, project_id: uuid.UUID, ident: uuid.UUID | None, kind: Kind
) -> dict | None:
    if ident is None:
        return None
    row = db.scalar(
        select(ExperimentInputVersion).where(
            ExperimentInputVersion.id == ident,
            ExperimentInputVersion.project_id == project_id,
            ExperimentInputVersion.kind == kind,
        )
    )
    if row is None:
        return {"id": str(ident), "kind": kind, "missing": True}
    return {
        "id": str(row.id),
        "kind": row.kind,
        "name": row.name,
        "version": row.version,
        "sha256": row.sha256,
        "source": row.source,
    }


def _environment_snapshot(db: Session, row: ExperimentRun) -> dict:
    record = row.record
    seed = record.get("seed")
    core = {
        "schema_version": 1,
        "project_id": str(row.project_id),
        "run_id": str(row.id),
        "dataset": _input_snapshot(db, row.project_id, row.dataset_input_id, "dataset"),
        "environment": _input_snapshot(db, row.project_id, row.environment_input_id, "environment"),
        "parameters": _bounded(record.get("parameters"), 4000),
        "seed": seed if isinstance(seed, int) and not isinstance(seed, bool) else 0,
        "commit": _bounded(record.get("commit"), 64),
        # A safe subset only: never environment variables, secrets or paths.
        "runtime": {
            "python_version": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "platform": sys.platform,
            "machine": platform.machine(),
        },
    }
    digest = hashlib.sha256(_canonical_json(core)).hexdigest()
    return {**core, "sha256": digest}


@router.post("/{run_id}/environment-snapshot", response_model=EnvironmentSnapshotOut)
def capture_environment_snapshot(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> EnvironmentSnapshotOut:
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    row = _locked_run(db, project_id, run_id)
    snapshot = _environment_snapshot(db, row)
    row.record = {**row.record, "environment_snapshot": snapshot}
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return EnvironmentSnapshotOut(**snapshot)


def create_rerun(
    db: Session,
    *,
    project: Project,
    original: ExperimentRun,
    actor_id: uuid.UUID,
    submit: bool = False,
) -> ExperimentRun:
    """Create a new run from the original's inputs and parameters; never mutate it."""

    record = {
        key: value
        for key, value in original.record.items()
        if key not in {
            "execution",
            "environment_snapshot",
            "metrics",
            "outcome",
            "result",
            "rerun_of",
        }
    }
    # A rerun reuses inputs, parameters and explicit research references
    # (hypothesis_id/question_id/plan_id are copied by the comprehension above), never the
    # observed result. Counting the copied outcome/metrics would create a phantom completed
    # trial before anything has run.
    record.update(outcome="pending", result="", metrics=[], rerun_of=str(original.id))
    row = ExperimentRun(
        project_id=project.id,
        created_by=actor_id,
        dataset_input_id=original.dataset_input_id,
        environment_input_id=original.environment_input_id,
        record=record,
    )
    db.add(row)
    db.flush()
    if submit:
        runner = _require_runner()
        _submit_execution(db, row, runner, actor_id)
    events.record(
        db,
        event_type="experiment_run.rerun",
        object_type="experiment_run",
        object_id=row.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=actor_id,
        payload={"rerun_of": str(original.id), "submitted": bool(submit)},
    )
    return row


@router.post("/{run_id}/rerun", response_model=RunOut, status_code=201)
def rerun_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    payload: RerunRequest | None = None,
    submit: bool = Query(False),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RunOut:
    if payload is not None:
        submit = submit or payload.submit
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    original = _locked_run(db, project_id, run_id)
    if submit:
        # Refuse before creating a row when no bridge exists.
        _require_runner()
    try:
        row = create_rerun(db, project=project, original=original, actor_id=user.id, submit=submit)
    except lab_runner.RunnerError as exc:
        db.rollback()
        raise ApiError(502, "runner_error", "the experiment runner did not accept the job") from exc
    except Exception:
        db.rollback()
        raise
    result = _output(db, row)
    db.commit()
    # A rerun is pending until a result is observed; do not log it as a trial.
    if row.record.get("outcome") != "pending":
        result.mlflow = mlflow_tracking.log_experiment_run(
            settings, project_id=project_id, run_id=row.id, record=row.record
        )
    response.headers["Cache-Control"] = PRIVATE
    return result


@router.get("/{run_id}/manifest")
def download_manifest(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    require_project(db, user, project_id)
    row = db.scalar(_scope(project_id).where(ExperimentRun.id == run_id))
    if row is None:
        raise not_found("experiment run")
    # The manifest must describe the same run the read and create endpoints return; leaving
    # mlflow at its model default would export null where the run response reports a state.
    out = _output(db, row)
    out.mlflow = mlflow_tracking.experiment_run_state(settings, row.id)
    manifest = {
        "schema_version": 1,
        "project_id": str(project_id),
        "exported_at": datetime.now(UTC).isoformat(),
        "run": out.model_dump(mode="json"),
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
