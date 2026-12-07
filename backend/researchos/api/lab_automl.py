"""Bounded search studies, trials, AutoML candidates and budgets (LAB-14..17).

The server never trains a model and never estimates resource use. Trial readings come from
the request or from a recorded experiment run in this project; budget totals are sums of the
recorded trial ledger. Optuna is an optional engine behind ``researchos.lab_automl``.
"""

import math
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import lab_automl as engine
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    ExperimentRun,
    LabBudgetAlert,
    LabSearchObjective,
    LabSearchSpace,
    LabSearchStudy,
    LabSearchTrial,
    LabStudyBudget,
    User,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(
    prefix="/projects/{project_id}/lab/search-studies", tags=["lab automl"]
)
PRIVATE = "private, no-store"
Number = StrictFloat | StrictInt
Scalar = StrictFloat | StrictInt | StrictStr

RESOURCE_LABELS = {
    "trials": "试验次数",
    "seconds": "运行时长",
    "tokens": "Token",
    "gpu_seconds": "GPU 秒",
}


class NumericParam(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["numeric"]
    name: str = Field(min_length=1, max_length=80)
    low: Number
    high: Number
    step: Number | None = None
    log: bool = False

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value

    @model_validator(mode="after")
    def check_range(self) -> "NumericParam":
        low, high = float(self.low), float(self.high)
        if not (math.isfinite(low) and math.isfinite(high)):
            raise ValueError("numeric bounds must be finite")
        if low >= high:
            raise ValueError("low must be less than high")
        if self.step is not None:
            step = float(self.step)
            if not math.isfinite(step) or step <= 0:
                raise ValueError("step must be positive and finite")
        if self.log and low <= 0:
            raise ValueError("log scale needs a positive low bound")
        return self


class ChoiceParam(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["enum", "categorical"]
    name: str = Field(min_length=1, max_length=80)
    values: list[str] = Field(min_length=2, max_length=50)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value

    @field_validator("values")
    @classmethod
    def valid_values(cls, values: list[str]) -> list[str]:
        clean = []
        for value in values:
            if not value:
                raise ValueError("values cannot be empty")
            if len(value) > 80:
                raise ValueError("a value is longer than 80 characters")
            if "\x00" in value:
                raise ValueError("NUL is not allowed")
            clean.append(value)
        if len(set(clean)) != len(clean):
            raise ValueError("values must be unique")
        return clean


ParamSpec = Annotated[NumericParam | ChoiceParam, Field(discriminator="kind")]


class ObjectiveIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=80)
    metric_name: str = Field(min_length=1, max_length=80)
    unit: str = Field(default="", max_length=40)
    direction: Literal["minimize", "maximize"]

    @field_validator("name", "metric_name", "unit")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class BudgetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_trials: int = Field(ge=1, le=1000)
    max_seconds: float | None = Field(default=None, gt=0, le=31536000)
    max_tokens: int | None = Field(default=None, gt=0, le=1_000_000_000_000)
    max_gpu_seconds: float | None = Field(default=None, gt=0, le=1_000_000_000)
    warning_ratio: float = Field(default=engine.WARNING_RATIO, gt=0, lt=1)


class StudyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)
    engine: Literal["auto", "fallback"] = "auto"
    space: list[ParamSpec] = Field(min_length=1, max_length=20)
    objectives: list[ObjectiveIn] = Field(min_length=1, max_length=4)
    budget: BudgetIn

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value

    @model_validator(mode="after")
    def unique_names(self) -> "StudyCreate":
        space_names = [spec.name for spec in self.space]
        if len(set(space_names)) != len(space_names):
            raise ValueError("space parameter names must be unique")
        objective_names = [objective.name for objective in self.objectives]
        if len(set(objective_names)) != len(objective_names):
            raise ValueError("objective names must be unique")
        return self


def _space_config(spec: NumericParam | ChoiceParam) -> dict[str, Any]:
    if spec.kind == "numeric":
        return {
            "low": float(spec.low),
            "high": float(spec.high),
            "step": None if spec.step is None else float(spec.step),
            "log": spec.log,
        }
    return {"values": list(spec.values)}


def _space_dict(row: LabSearchSpace) -> dict[str, Any]:
    return {"name": row.name, "kind": row.kind, **row.config}


def _objective_dict(row: LabSearchObjective) -> dict[str, Any]:
    return {
        "name": row.name,
        "metric_name": row.metric_name,
        "unit": row.unit,
        "direction": row.direction,
    }


def _load_space(db: Session, study_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(LabSearchSpace)
        .where(LabSearchSpace.study_id == study_id)
        .order_by(LabSearchSpace.position)
    )
    return [_space_dict(row) for row in rows]


def _load_objectives(db: Session, study_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(LabSearchObjective)
        .where(LabSearchObjective.study_id == study_id)
        .order_by(LabSearchObjective.position)
    )
    return [_objective_dict(row) for row in rows]


def _load_budget(db: Session, study_id: uuid.UUID) -> LabStudyBudget:
    row = db.scalar(select(LabStudyBudget).where(LabStudyBudget.study_id == study_id))
    if row is None:
        raise not_found("study budget")
    return row


def _budget_dict(row: LabStudyBudget) -> dict[str, Any]:
    return {
        "max_trials": row.max_trials,
        "max_seconds": row.max_seconds,
        "max_tokens": row.max_tokens,
        "max_gpu_seconds": row.max_gpu_seconds,
        "warning_ratio": row.warning_ratio,
    }


def _load_trials(db: Session, study_id: uuid.UUID) -> list[LabSearchTrial]:
    return list(
        db.scalars(
            select(LabSearchTrial)
            .where(LabSearchTrial.study_id == study_id)
            .order_by(LabSearchTrial.number)
        )
    )


def _trial_dict(row: LabSearchTrial) -> dict[str, Any]:
    return {
        "number": row.number,
        "params": row.params,
        "readings": row.readings,
        "status": row.status,
        "duration_seconds": row.duration_seconds,
        "tokens": row.tokens,
        "gpu_seconds": row.gpu_seconds,
    }


def _scope(db: Session, project_id: uuid.UUID, study_id: uuid.UUID) -> LabSearchStudy:
    row = db.scalar(
        select(LabSearchStudy).where(
            LabSearchStudy.id == study_id, LabSearchStudy.project_id == project_id
        )
    )
    if row is None:
        raise not_found("search study")
    return row


# ---------------------------------------------------------------- API schemas


class SpaceOut(BaseModel):
    name: str
    kind: Literal["numeric", "enum", "categorical"]
    low: float | None = None
    high: float | None = None
    step: float | None = None
    log: bool = False
    values: list[str] | None = None


class ObjectiveOut(BaseModel):
    name: str
    metric_name: str
    unit: str
    direction: Literal["minimize", "maximize"]


class BudgetStateOut(BaseModel):
    max_trials: int
    max_seconds: float | None
    max_tokens: int | None
    max_gpu_seconds: float | None
    warning_ratio: float
    used: dict[str, float]
    ratios: dict[str, float | None]


class TrialOut(BaseModel):
    id: uuid.UUID
    number: int
    params: dict[str, Any]
    readings: dict[str, Any]
    run_id: uuid.UUID | None
    source: Literal["injected", "experiment_run"]
    status: Literal["completed", "failed"]
    failure_reason: str
    duration_seconds: float
    tokens: int
    gpu_seconds: float
    created_at: datetime
    created_by: uuid.UUID


class AlertOut(BaseModel):
    id: uuid.UUID
    resource: Literal["trials", "seconds", "tokens", "gpu_seconds"]
    severity: Literal["warning", "critical"]
    measured: float
    limit_value: float
    ratio: float
    threshold: float
    message: str
    created_at: datetime


class StudyOut(BaseModel):
    id: uuid.UUID
    name: str
    engine: Literal["optuna", "fallback"]
    status: Literal["ready", "completed"]
    seed: int
    created_at: datetime
    created_by: uuid.UUID
    space: list[SpaceOut]
    objectives: list[ObjectiveOut]
    budget: BudgetStateOut
    trials: list[TrialOut]
    alerts: list[AlertOut]
    best_trial_number: int | None
    pareto_trial_numbers: list[int]
    note: str


class StudySummary(BaseModel):
    id: uuid.UUID
    name: str
    engine: Literal["optuna", "fallback"]
    status: Literal["ready", "completed"]
    created_at: datetime
    trial_count: int
    best_trial_number: int | None


class StudyPage(BaseModel):
    items: list[StudySummary]


class EvaluationIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    params: dict[str, Scalar]
    readings: dict[str, Number] = Field(default_factory=dict)
    run_id: uuid.UUID | None = None
    status: Literal["completed", "failed"] = "completed"
    failure_reason: str = Field(default="", max_length=500)
    duration_seconds: float = Field(default=0.0, ge=0, le=31536000)
    tokens: int = Field(default=0, ge=0, le=1_000_000_000_000)
    gpu_seconds: float = Field(default=0.0, ge=0, le=1_000_000_000)

    @field_validator("failure_reason")
    @classmethod
    def valid_reason(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value


class RecordTrialsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evaluations: list[EvaluationIn] = Field(min_length=1, max_length=50)


class AnalysisOut(BaseModel):
    engine: Literal["optuna", "fallback"]
    sampler: str
    suggested_params: dict[str, Any] | None
    best_trial_number: int | None
    pareto_trial_numbers: list[int]
    evaluated_trials: int
    fallback_reason: str | None = None
    optuna_version: str | None = None


class StudyAnalysisOut(StudyOut):
    analysis: AnalysisOut


class AutomlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    algorithms: list[str] | None = Field(default=None, max_length=20)
    max_candidates: int = Field(default=5, ge=1, le=20)


class AutomlCandidateOut(BaseModel):
    rank: int
    algorithm: str
    display_name: str
    params: dict[str, Any]
    pipeline: list[dict[str, Any]]
    score: float
    selected: bool


class AutomlOut(BaseModel):
    study_id: uuid.UUID
    generated_at: datetime
    selection_rule: str
    training_started: bool
    candidates: list[AutomlCandidateOut]
    note: str


class ActiveItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    key: str = Field(min_length=1, max_length=120)
    uncertainty: float = Field(default=0.0, ge=0, le=1)
    tags: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("key")
    @classmethod
    def valid_key(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value

    @field_validator("tags")
    @classmethod
    def valid_tags(cls, tags: list[str]) -> list[str]:
        clean = []
        for tag in tags:
            if not tag or len(tag) > 40 or "\x00" in tag:
                raise ValueError("tags must be 1 to 40 characters without NUL")
            clean.append(tag)
        if len(set(clean)) != len(clean):
            raise ValueError("tags must be unique")
        return clean


class ActiveLearningRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: Literal["uncertainty", "coverage"]
    items: list[ActiveItemIn] = Field(min_length=1, max_length=200)
    limit: int = Field(default=10, ge=1, le=50)

    @model_validator(mode="after")
    def unique_keys(self) -> "ActiveLearningRequest":
        keys = [item.key for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("item keys must be unique")
        return self


class ActiveItemOut(BaseModel):
    key: str
    rank: int
    score: float
    uncertainty: float
    tags: list[str]
    heuristic_label: str
    label_source: Literal["heuristic"]


class ActiveLearningOut(BaseModel):
    study_id: uuid.UUID
    strategy: Literal["uncertainty", "coverage"]
    generated_at: datetime
    model_training: bool
    rule: str
    selected: list[ActiveItemOut]
    note: str


# ---------------------------------------------------------------- output helpers


def _space_out(space: list[dict[str, Any]]) -> list[SpaceOut]:
    output = []
    for spec in space:
        output.append(
            SpaceOut(
                name=spec["name"],
                kind=spec["kind"],
                low=spec.get("low"),
                high=spec.get("high"),
                step=spec.get("step"),
                log=bool(spec.get("log", False)),
                values=spec.get("values"),
            )
        )
    return output


def _budget_state(
    budget: dict[str, Any], trials: list[LabSearchTrial]
) -> BudgetStateOut:
    used = engine.budget_measurements([_trial_dict(trial) for trial in trials])
    limits = engine.budget_limits(budget)
    ratios = {
        resource: (None if limit is None else used[resource] / limit)
        for resource, limit in limits.items()
    }
    return BudgetStateOut(
        **budget, used=used, ratios=ratios
    )


def _alert_out(row: LabBudgetAlert) -> AlertOut:
    return AlertOut(
        id=row.id,
        resource=cast("Literal['trials', 'seconds', 'tokens', 'gpu_seconds']", row.resource),
        severity=cast("Literal['warning', 'critical']", row.severity),
        measured=row.measured,
        limit_value=row.limit_value,
        ratio=row.ratio,
        threshold=row.threshold,
        message=row.message,
        created_at=row.created_at.astimezone(UTC),
    )


def _load_alerts(db: Session, study_id: uuid.UUID) -> list[LabBudgetAlert]:
    return list(
        db.scalars(
            select(LabBudgetAlert)
            .where(LabBudgetAlert.study_id == study_id)
            .order_by(LabBudgetAlert.created_at, LabBudgetAlert.resource)
        )
    )


def _trial_out(row: LabSearchTrial) -> TrialOut:
    return TrialOut(
        id=row.id,
        number=row.number,
        params=row.params,
        readings=row.readings,
        run_id=row.run_id,
        source=cast("Literal['injected', 'experiment_run']", row.source),
        status=cast("Literal['completed', 'failed']", row.status),
        failure_reason=row.failure_reason,
        duration_seconds=row.duration_seconds,
        tokens=row.tokens,
        gpu_seconds=row.gpu_seconds,
        created_at=row.created_at.astimezone(UTC),
        created_by=row.created_by,
    )


def _study_out(db: Session, study: LabSearchStudy) -> StudyOut:
    space = _load_space(db, study.id)
    objectives = _load_objectives(db, study.id)
    budget = _budget_dict(_load_budget(db, study.id))
    trials = _load_trials(db, study.id)
    trial_dicts = [_trial_dict(trial) for trial in trials]
    return StudyOut(
        id=study.id,
        name=study.name,
        engine=cast("Literal['optuna', 'fallback']", study.engine),
        status=cast("Literal['ready', 'completed']", study.status),
        seed=study.seed,
        created_at=study.created_at.astimezone(UTC),
        created_by=study.created_by,
        space=_space_out(space),
        objectives=[ObjectiveOut(**objective) for objective in objectives],
        budget=_budget_state(budget, trials),
        trials=[_trial_out(trial) for trial in trials],
        alerts=[_alert_out(alert) for alert in _load_alerts(db, study.id)],
        best_trial_number=engine.best_number(objectives, trial_dicts),
        pareto_trial_numbers=engine.pareto_numbers(objectives, trial_dicts),
        note=(
            "仅登记已发生的读取；引擎给出的建议参数不是试验结果。"
            "未训练任何模型，也未估算未提供的资源消耗。"
        ),
    )


# ---------------------------------------------------------------- validation


def _prepare_evaluation(
    db: Session,
    project_id: uuid.UUID,
    space: list[dict[str, Any]],
    objectives: list[dict[str, Any]],
    evaluation: EvaluationIn,
) -> dict[str, Any]:
    try:
        params = engine.evaluate_params(space, evaluation.params)
    except ValueError as exc:
        raise ApiError(422, "lab_trial_params_invalid", str(exc)) from None

    readings: dict[str, float] = {}
    source = "injected"
    if evaluation.run_id is not None:
        run = db.scalar(
            select(ExperimentRun).where(
                ExperimentRun.id == evaluation.run_id,
                ExperimentRun.project_id == project_id,
            )
        )
        if run is None:
            raise not_found("experiment run")
        source = "experiment_run"
        if run.record.get("outcome") != "completed" and evaluation.status == "completed":
            raise ApiError(
                422,
                "lab_run_not_completed",
                "experiment run did not complete; record it as a failed trial",
            )
        if run.record.get("outcome") == "failed" and evaluation.status == "failed":
            return {
                "params": params,
                "readings": {},
                "source": source,
                "status": "failed",
                "failure_reason": evaluation.failure_reason or run.record.get("result", "")[:500],
                "run_id": run.id,
            }
    if evaluation.status == "failed":
        if evaluation.readings:
            raise ApiError(
                422, "lab_trial_reading_invalid", "failed trials must not carry readings"
            )
        return {
            "params": params,
            "readings": {},
            "source": source,
            "status": "failed",
            "failure_reason": evaluation.failure_reason,
            "run_id": evaluation.run_id,
        }
    expected = {objective["name"] for objective in objectives}
    if set(evaluation.readings) != expected:
        raise ApiError(
            422,
            "lab_trial_reading_invalid",
            "provide one finite reading for every objective and nothing else",
        )
    supplied: dict[str, float] = {}
    for name, raw in evaluation.readings.items():
        if isinstance(raw, bool):
            raise ApiError(422, "lab_trial_reading_invalid", "readings must be numbers")
        value = float(raw)
        if not math.isfinite(value):
            raise ApiError(422, "lab_trial_reading_invalid", "readings must be finite")
        supplied[name] = value
    if evaluation.run_id is not None:
        assert run is not None
        metrics = run.record.get("metrics") or []
        for objective in objectives:
            matches = [
                metric
                for metric in metrics
                if metric.get("name") == objective["metric_name"]
                and (not objective["unit"] or metric.get("unit") == objective["unit"])
            ]
            if len(matches) != 1:
                raise ApiError(
                    422,
                    "lab_run_metric_missing",
                    f"run has no unique metric {objective['metric_name']}",
                )
            recorded = float(matches[0]["value"])
            if not math.isclose(
                supplied[objective["name"]], recorded, rel_tol=0, abs_tol=1e-9
            ):
                raise ApiError(
                    422,
                    "lab_reading_mismatch",
                    "supplied reading does not match the recorded experiment metric",
                )
            readings[objective["name"]] = recorded
    else:
        readings = supplied
    return {
        "params": params,
        "readings": readings,
        "source": source,
        "status": "completed",
        "failure_reason": "",
        "run_id": evaluation.run_id,
    }


def _space_from_request(payload: StudyCreate) -> list[dict[str, Any]]:
    space = []
    for spec in payload.space:
        space.append({"name": spec.name, "kind": spec.kind, **_space_config(spec)})
    return space


# ---------------------------------------------------------------- routes


@router.get("", response_model=StudyPage)
def list_studies(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> StudyPage:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    studies = list(
        db.scalars(
            select(LabSearchStudy)
            .where(LabSearchStudy.project_id == project_id)
            .order_by(LabSearchStudy.created_at.desc(), LabSearchStudy.id.desc())
            .limit(20)
        )
    )
    items = []
    for study in studies:
        objectives = _load_objectives(db, study.id)
        trials = [_trial_dict(row) for row in _load_trials(db, study.id)]
        items.append(
            StudySummary(
                id=study.id,
                name=study.name,
                engine=cast("Literal['optuna', 'fallback']", study.engine),
                status=cast("Literal['ready', 'completed']", study.status),
                created_at=study.created_at.astimezone(UTC),
                trial_count=len(trials),
                best_trial_number=engine.best_number(objectives, trials),
            )
        )
    return StudyPage(items=items)


@router.post("", response_model=StudyOut, status_code=201)
def create_study(
    project_id: uuid.UUID,
    payload: StudyCreate,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> StudyOut:
    require_writable_project(db, user, project_id)
    space = _space_from_request(payload)
    if engine.estimate_combinations(space) > engine.MAX_COMBINATIONS:
        raise ApiError(
            422,
            "lab_search_space_invalid",
            f"search space has more than {engine.MAX_COMBINATIONS} combinations",
        )
    resolved = (
        "fallback"
        if payload.engine == "fallback" or not engine.engine_available()
        else "optuna"
    )
    study = LabSearchStudy(
        project_id=project_id,
        created_by=user.id,
        name=payload.name,
        engine=resolved,
        status="ready",
        seed=payload.seed,
    )
    db.add(study)
    db.flush()
    for position, spec in enumerate(payload.space):
        db.add(
            LabSearchSpace(
                study_id=study.id,
                position=position,
                name=spec.name,
                kind=spec.kind,
                config=_space_config(spec),
            )
        )
    for position, objective in enumerate(payload.objectives):
        db.add(
            LabSearchObjective(
                study_id=study.id,
                position=position,
                name=objective.name,
                metric_name=objective.metric_name,
                unit=objective.unit,
                direction=objective.direction,
            )
        )
    db.add(
        LabStudyBudget(
            study_id=study.id,
            max_trials=payload.budget.max_trials,
            max_seconds=None
            if payload.budget.max_seconds is None
            else float(payload.budget.max_seconds),
            max_tokens=payload.budget.max_tokens,
            max_gpu_seconds=None
            if payload.budget.max_gpu_seconds is None
            else float(payload.budget.max_gpu_seconds),
            warning_ratio=payload.budget.warning_ratio,
        )
    )
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return _study_out(db, study)


@router.get("/{study_id}", response_model=StudyOut)
def read_study(
    project_id: uuid.UUID,
    study_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> StudyOut:
    require_project(db, user, project_id)
    study = _scope(db, project_id, study_id)
    response.headers["Cache-Control"] = PRIVATE
    return _study_out(db, study)


@router.post("/{study_id}/trials", response_model=StudyAnalysisOut)
def record_trials(
    project_id: uuid.UUID,
    study_id: uuid.UUID,
    payload: RecordTrialsRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> StudyAnalysisOut:
    require_writable_project(db, user, project_id)
    study = db.get(LabSearchStudy, study_id, with_for_update=True)
    if study is None or study.project_id != project_id:
        raise not_found("search study")
    space = _load_space(db, study.id)
    objectives = _load_objectives(db, study.id)
    budget = _budget_dict(_load_budget(db, study.id))
    existing = _load_trials(db, study.id)
    prepared = [
        _prepare_evaluation(db, project_id, space, objectives, evaluation)
        for evaluation in payload.evaluations
    ]
    denial = engine.preflight_denial(
        budget,
        [_trial_dict(trial) for trial in existing],
        [
            {
                "duration_seconds": float(evaluation.duration_seconds),
                "tokens": int(evaluation.tokens),
                "gpu_seconds": float(evaluation.gpu_seconds),
            }
            for evaluation in payload.evaluations
        ],
    )
    if denial is not None:
        raise ApiError(
            409,
            "lab_budget_exceeded",
            f"{RESOURCE_LABELS[denial['resource']]}预算不足，已拒绝本次登记",
            denial,
        )
    start = existing[-1].number + 1 if existing else 1
    rows = []
    for offset, (evaluation, item) in enumerate(
        zip(payload.evaluations, prepared, strict=True)
    ):
        row = LabSearchTrial(
            study_id=study.id,
            project_id=project_id,
            created_by=user.id,
            number=start + offset,
            params=item["params"],
            readings=item["readings"],
            run_id=item["run_id"],
            source=item["source"],
            status=item["status"],
            failure_reason=item["failure_reason"],
            duration_seconds=float(evaluation.duration_seconds),
            tokens=int(evaluation.tokens),
            gpu_seconds=float(evaluation.gpu_seconds),
        )
        db.add(row)
        rows.append(row)
    db.flush()
    study.status = "completed"
    _save_alerts(db, study, budget, [*existing, *rows])
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    trial_dicts = [_trial_dict(trial) for trial in _load_trials(db, study.id)]
    analysis = engine.analyse(
        space,
        objectives,
        trial_dicts,
        study.seed,
        force_fallback=study.engine == "fallback",
    )
    if analysis["engine"] == "fallback" and study.engine != "fallback":
        study.engine = "fallback"
        db.commit()
    base = _study_out(db, study)
    return StudyAnalysisOut(
        **base.model_dump(),
        analysis=AnalysisOut(**analysis),
    )


def _save_alerts(
    db: Session,
    study: LabSearchStudy,
    budget: dict[str, Any],
    trials: list[LabSearchTrial],
) -> None:
    existing = {
        (row.resource, row.severity)
        for row in db.scalars(
            select(LabBudgetAlert).where(LabBudgetAlert.study_id == study.id)
        )
    }
    for alert in engine.budget_alerts(
        budget, [_trial_dict(trial) for trial in trials]
    ):
        key = (alert["resource"], alert["severity"])
        if key in existing:
            continue
        db.add(
            LabBudgetAlert(
                study_id=study.id,
                project_id=study.project_id,
                resource=alert["resource"],
                severity=alert["severity"],
                measured=alert["measured"],
                limit_value=alert["limit"],
                ratio=alert["ratio"],
                threshold=alert["threshold"],
                message=(
                    f"{RESOURCE_LABELS[alert['resource']]}已使用 "
                    f"{alert['measured']:.0f}/{alert['limit']:.0f}"
                    f"（{alert['ratio']:.0%}），达到"
                    f"{'预警' if alert['severity'] == 'warning' else '上限'}阈值。"
                ),
            )
        )
        existing.add(key)


@router.post("/{study_id}/automl/candidates", response_model=AutomlOut)
def automl_candidates(
    project_id: uuid.UUID,
    study_id: uuid.UUID,
    payload: AutomlRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AutomlOut:
    require_writable_project(db, user, project_id)
    study = _scope(db, project_id, study_id)
    space = _load_space(db, study.id)
    try:
        candidates = engine.automl_candidates(
            space, payload.algorithms, payload.max_candidates
        )
    except ValueError as exc:
        raise ApiError(422, "lab_automl_algorithm_invalid", str(exc)) from None
    response.headers["Cache-Control"] = PRIVATE
    return AutomlOut(
        study_id=study.id,
        generated_at=datetime.now(UTC),
        selection_rule="固定算法优先级；数值参数取中位网格点，枚举/分类参数取首个值；取前 N 个",
        training_started=False,
        candidates=[AutomlCandidateOut(**candidate) for candidate in candidates],
        note="只生成候选配置，未训练、未评测，也没有推断任何指标。",
    )


@router.post("/{study_id}/active-learning/queue", response_model=ActiveLearningOut)
def active_learning_queue(
    project_id: uuid.UUID,
    study_id: uuid.UUID,
    payload: ActiveLearningRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ActiveLearningOut:
    require_writable_project(db, user, project_id)
    study = _scope(db, project_id, study_id)
    selected = engine.active_learning_queue(
        payload.strategy,
        [
            {
                "key": item.key,
                "uncertainty": float(item.uncertainty),
                "tags": list(item.tags),
            }
            for item in payload.items
        ],
        payload.limit,
    )
    response.headers["Cache-Control"] = PRIVATE
    rule = (
        "按不确定性降序，同值按 key 升序"
        if payload.strategy == "uncertainty"
        else "贪心选择新增覆盖标签最多的条目，同分按 key 升序"
    )
    return ActiveLearningOut(
        study_id=study.id,
        strategy=payload.strategy,
        generated_at=datetime.now(UTC),
        model_training=False,
        rule=rule,
        selected=[ActiveItemOut(**item) for item in selected],
        note="启发式排序与标签，未训练模型；标签不代表真实类别。",
    )
