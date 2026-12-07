"""Versioned agent-evaluation datasets, explicit results, deterministic reports (AUDIT-09).

The server stores frozen input references, hashes every case, and scores only the results a
caller explicitly submits. It never calls a model, never fabricates an observation and never
emits a single quality score. See specs/agent-evaluation.md.
"""

import uuid
from datetime import UTC
from typing import Any, cast

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos import agent_eval, mlflow_tracking
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    AgentEvalCase,
    AgentEvalDataset,
    AgentEvalDatasetRevision,
    AgentEvalResult,
    AgentEvalRun,
    ExperimentInputVersion,
    ExperimentRun,
    Manuscript,
    ManuscriptVersion,
    Meeting,
    PaperVersion,
    ResearchQuestion,
    User,
    utcnow,
)
from researchos.schemas import (
    AgentEvalCaseOut,
    AgentEvalCaseScore,
    AgentEvalCompareIn,
    AgentEvalCompareOut,
    AgentEvalDatasetDetail,
    AgentEvalDatasetIn,
    AgentEvalDatasetOut,
    AgentEvalDatasetPage,
    AgentEvalDatasetSummary,
    AgentEvalFinishIn,
    AgentEvalMetricAggregate,
    AgentEvalReport,
    AgentEvalResultCreated,
    AgentEvalResultIn,
    AgentEvalResultOut,
    AgentEvalRevisionIn,
    AgentEvalRevisionOut,
    AgentEvalRevisionSummary,
    AgentEvalRunIn,
    AgentEvalRunOut,
    AgentEvalRunPage,
    AgentEvalRunStatus,
    AgentEvalRunSummary,
    AgentEvalTaskKind,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/agent-evaluation", tags=["agent evaluation"])
PRIVATE = "private, no-store"
LIST_LIMIT = 100


def _utc(value):
    return value.astimezone(UTC) if value is not None else None


def _as_list(value) -> list[Any]:
    """Malformed JSONB entries are reported as empty lists rather than crashing a report."""

    return list(value) if isinstance(value, (list, tuple)) else []


def _invalid(case_key: str, message: str) -> ApiError:
    return ApiError(422, "agent_eval_case_invalid", message, {"case_key": case_key})


# --- reference resolution ----------------------------------------------------------------


def _paper_reference(db: Session, project_id: uuid.UUID, value: uuid.UUID | None):
    if value is None:
        return None
    row = db.get(PaperVersion, value)
    if row is None or row.project_id != project_id:
        raise not_found("paper version")
    return {"id": str(row.id), "version_no": row.version_no, "sha256": row.sha256}


def _manuscript_reference(db: Session, project_id: uuid.UUID, value: uuid.UUID | None):
    if value is None:
        return None
    row = db.get(ManuscriptVersion, value)
    if row is None:
        raise not_found("manuscript version")
    manuscript = db.get(Manuscript, row.manuscript_id)
    question = db.get(ResearchQuestion, manuscript.question_id) if manuscript else None
    if question is None or question.project_id != project_id:
        raise not_found("manuscript version")
    return {
        "id": str(row.id),
        "version_no": row.version_no,
        "manuscript_id": str(row.manuscript_id),
    }


def _experiment_references(
    db: Session, project_id: uuid.UUID, values: list[uuid.UUID]
) -> list[dict]:
    references = []
    for value in values:
        row = db.get(ExperimentRun, value)
        if row is None or row.project_id != project_id:
            raise not_found("experiment run")
        references.append({"id": str(row.id), "created_at": _utc(row.created_at).isoformat()})
    return references


def _meeting_reference(db: Session, project_id: uuid.UUID, value: uuid.UUID | None):
    if value is None:
        return None
    row = db.get(Meeting, value)
    if row is None or row.project_id != project_id:
        raise not_found("meeting")
    return {"id": str(row.id), "version": row.version}


def _dataset_reference(db: Session, project_id: uuid.UUID, value: uuid.UUID | None):
    if value is None:
        return None
    row = db.get(ExperimentInputVersion, value)
    if row is None or row.project_id != project_id or row.kind != "dataset":
        raise not_found("dataset version")
    return {
        "id": str(row.id),
        "name": row.name,
        "version": row.version,
        "sha256": row.sha256,
    }


def _normalise_case(
    db: Session, project_id: uuid.UUID, task_kind: str, payload
) -> dict[str, Any]:
    """Validate references and expectations, then freeze one case and its hash."""

    paper = _paper_reference(db, project_id, payload.paper_version_id)
    manuscript = _manuscript_reference(db, project_id, payload.manuscript_version_id)
    runs = _experiment_references(db, project_id, payload.experiment_run_ids)
    meeting = _meeting_reference(db, project_id, payload.meeting_id)
    dataset = _dataset_reference(db, project_id, payload.dataset_version_id)

    question = payload.question
    outline = payload.outline
    goal = payload.goal
    if task_kind == "retrieval_qa" and not (question and question.strip()):
        raise _invalid(payload.case_key, "retrieval_qa cases require a question")
    if task_kind == "matrix_writing" and not (
        (outline and outline.strip()) or manuscript is not None
    ):
        raise _invalid(
            payload.case_key, "matrix_writing cases require an outline or manuscript version"
        )
    if task_kind == "experiment_repro" and not runs:
        raise _invalid(
            payload.case_key, "experiment_repro cases require at least one experiment run"
        )
    if task_kind == "ppt_meeting" and meeting is None:
        raise _invalid(payload.case_key, "ppt_meeting cases require a meeting")
    if task_kind == "agent_flow" and not (goal and goal.strip()):
        raise _invalid(payload.case_key, "agent_flow cases require a goal")

    frozen_sources = [
        {"source_id": item.source_id, "text": item.text} for item in payload.frozen_sources
    ]
    source_text = {item["source_id"]: item["text"] for item in frozen_sources}
    expected_evidence = [
        {"source_id": item.source_id, "quote": item.quote} for item in payload.expected_evidence
    ]
    for item in expected_evidence:
        if item["source_id"] not in source_text:
            raise _invalid(
                payload.case_key,
                f"expected evidence source {item['source_id']!r} is not a frozen source",
            )
        if item["quote"] not in source_text[item["source_id"]]:
            raise _invalid(
                payload.case_key,
                f"expected evidence quote is not verbatim in source {item['source_id']!r}",
            )
    if task_kind == "retrieval_qa" and not payload.no_answer and not expected_evidence:
        raise _invalid(
            payload.case_key,
            "answerable retrieval_qa cases require at least one expected evidence quote",
        )

    expected_numbers = [
        {
            "name": item.name,
            "value": item.value,
            "tolerance": item.tolerance,
        }
        for item in payload.expected_numbers
    ]
    expected_fields = [
        {"name": item.name, "value": item.value} for item in payload.expected_fields
    ]
    limits = payload.limits.model_dump()

    document = {
        "task_kind": task_kind,
        "case_key": payload.case_key,
        "paper_version": paper,
        "manuscript_version": manuscript,
        "experiment_runs": runs,
        "meeting": meeting,
        "dataset_version": dataset,
        "question": question,
        "outline": outline,
        "goal": goal,
        "frozen_sources": frozen_sources,
        "expected_evidence": expected_evidence,
        "expected_numbers": expected_numbers,
        "expected_fields": expected_fields,
        "no_answer": payload.no_answer,
        "limits": limits,
    }
    return {
        "case_key": payload.case_key,
        "task_kind": task_kind,
        "input": {
            "paper_version": paper,
            "manuscript_version": manuscript,
            "experiment_runs": runs,
            "meeting": meeting,
            "dataset_version": dataset,
            "question": question,
            "outline": outline,
            "goal": goal,
            "frozen_sources": frozen_sources,
        },
        "input_sha256": agent_eval.case_input_sha(document),
        "expected_evidence": expected_evidence,
        "expected_numbers": expected_numbers,
        "expected_fields": expected_fields,
        "limits": limits,
        "no_answer": payload.no_answer,
    }


# --- loading and rendering ---------------------------------------------------------------


def _dataset_or_404(db: Session, project_id: uuid.UUID, dataset_id: uuid.UUID) -> AgentEvalDataset:
    row = db.scalar(
        select(AgentEvalDataset).where(
            AgentEvalDataset.id == dataset_id, AgentEvalDataset.project_id == project_id
        )
    )
    if row is None:
        raise not_found("agent evaluation dataset")
    return row


def _revision_or_404(
    db: Session, project_id: uuid.UUID, revision_id: uuid.UUID
) -> AgentEvalDatasetRevision:
    row = db.scalar(
        select(AgentEvalDatasetRevision).where(
            AgentEvalDatasetRevision.id == revision_id,
            AgentEvalDatasetRevision.project_id == project_id,
        )
    )
    if row is None:
        raise not_found("agent evaluation dataset revision")
    return row


def _run_or_404(
    db: Session, project_id: uuid.UUID, run_id: uuid.UUID, lock: bool = False
) -> AgentEvalRun:
    query = select(AgentEvalRun).where(
        AgentEvalRun.id == run_id, AgentEvalRun.project_id == project_id
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise not_found("agent evaluation run")
    return row


def _cases(db: Session, revision_id: uuid.UUID) -> list[AgentEvalCase]:
    return list(
        db.scalars(
            select(AgentEvalCase)
            .where(AgentEvalCase.revision_id == revision_id)
            .order_by(AgentEvalCase.position)
        )
    )


def _case_out(row: AgentEvalCase) -> AgentEvalCaseOut:
    return AgentEvalCaseOut(
        id=row.id,
        position=row.position,
        case_key=row.case_key,
        task_kind=cast(AgentEvalTaskKind, row.task_kind),
        input=row.input if isinstance(row.input, dict) else {},
        input_sha256=row.input_sha256,
        expected_evidence=_as_list(row.expected_evidence),
        expected_numbers=_as_list(row.expected_numbers),
        expected_fields=_as_list(row.expected_fields),
        limits=dict(row.limits) if isinstance(row.limits, dict) else {},
        no_answer=row.no_answer,
    )


def _revision_out(db: Session, row: AgentEvalDatasetRevision) -> AgentEvalRevisionOut:
    return AgentEvalRevisionOut(
        id=row.id,
        dataset_id=row.dataset_id,
        revision_no=row.revision_no,
        case_count=row.case_count,
        input_sha256=row.input_sha256,
        note=row.note,
        created_by=row.created_by,
        created_at=_utc(row.created_at),
        cases=[_case_out(case) for case in _cases(db, row.id)],
    )


def _revision_summary(row: AgentEvalDatasetRevision) -> AgentEvalRevisionSummary:
    return AgentEvalRevisionSummary(
        id=row.id,
        revision_no=row.revision_no,
        case_count=row.case_count,
        input_sha256=row.input_sha256,
        note=row.note,
        created_at=_utc(row.created_at),
    )


def _latest_revision(db: Session, dataset: AgentEvalDataset) -> AgentEvalDatasetRevision:
    row = db.scalar(
        select(AgentEvalDatasetRevision).where(
            AgentEvalDatasetRevision.dataset_id == dataset.id,
            AgentEvalDatasetRevision.revision_no == dataset.latest_revision,
        )
    )
    if row is None:  # defensive: creation always writes the latest revision
        raise not_found("agent evaluation dataset revision")
    return row


def _submitted_counts(db: Session, project_id: uuid.UUID) -> dict[uuid.UUID, int]:
    return dict(
        db.execute(
            select(AgentEvalResult.run_id, func.count())
            .where(AgentEvalResult.project_id == project_id)
            .group_by(AgentEvalResult.run_id)
        ).all()
    )


def _revision_numbers(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    return dict(
        db.execute(
            select(AgentEvalDatasetRevision.id, AgentEvalDatasetRevision.revision_no).where(
                AgentEvalDatasetRevision.id.in_(ids)
            )
        ).all()
    )


def _run_out(
    db: Session, run: AgentEvalRun, revision: AgentEvalDatasetRevision, submitted: int
) -> AgentEvalRunOut:
    return AgentEvalRunOut(
        id=run.id,
        project_id=run.project_id,
        dataset_id=run.dataset_id,
        dataset_revision_id=run.revision_id,
        revision_no=revision.revision_no,
        input_sha256=run.input_sha256,
        model_name=run.model_name,
        prompt_version=run.prompt_version,
        graph_version=run.graph_version,
        tool_versions=dict(run.tool_versions) if isinstance(run.tool_versions, dict) else {},
        optimization_steps=_as_list(run.optimization_steps),
        sample_count=run.sample_count,
        status=cast(AgentEvalRunStatus, run.status),
        error_code=run.error_code,
        error_message=run.error_message,
        created_by=run.created_by,
        created_at=_utc(run.created_at),
        started_at=_utc(run.started_at),
        finished_at=_utc(run.finished_at),
        submitted_results=submitted,
        missing_results=max(0, revision.case_count - submitted),
    )


def _result_out(row: AgentEvalResult) -> AgentEvalResultOut:
    return AgentEvalResultOut(
        id=row.id,
        run_id=row.run_id,
        case_id=row.case_id,
        case_key=row.case_key,
        observed_output=row.observed_output if isinstance(row.observed_output, str) else "",
        citations=_as_list(row.citations),
        numbers=_as_list(row.numbers),
        fields=_as_list(row.fields),
        artifacts=_as_list(row.artifacts),
        no_answer_claimed=row.no_answer_claimed,
        completed=row.completed,
        tool_calls=row.tool_calls,
        tool_errors=row.tool_errors,
        retries=row.retries,
        latency_ms=row.latency_ms,
        tokens=row.tokens,
        cost=row.cost,
        submitted_by=row.submitted_by,
        created_at=_utc(row.created_at),
        updated_at=_utc(row.updated_at),
    )


def _dataset_summary(db: Session, dataset: AgentEvalDataset) -> AgentEvalDatasetSummary:
    revision = _latest_revision(db, dataset)
    return AgentEvalDatasetSummary(
        id=dataset.id,
        name=dataset.name,
        task_kind=cast(AgentEvalTaskKind, dataset.task_kind),
        description=dataset.description,
        latest_revision=dataset.latest_revision,
        case_count=revision.case_count,
        input_sha256=revision.input_sha256,
        created_at=_utc(dataset.created_at),
        updated_at=_utc(dataset.updated_at),
    )


def _dataset_out(db: Session, dataset: AgentEvalDataset) -> AgentEvalDatasetOut:
    revision = _latest_revision(db, dataset)
    return AgentEvalDatasetOut(
        id=dataset.id,
        project_id=dataset.project_id,
        name=dataset.name,
        task_kind=cast(AgentEvalTaskKind, dataset.task_kind),
        description=dataset.description,
        latest_revision=dataset.latest_revision,
        created_by=dataset.created_by,
        created_at=_utc(dataset.created_at),
        updated_at=_utc(dataset.updated_at),
        revision=_revision_out(db, revision),
    )


# --- dataset endpoints -------------------------------------------------------------------


def _write_revision(
    db: Session,
    project_id: uuid.UUID,
    dataset: AgentEvalDataset,
    payload: AgentEvalRevisionIn,
    user: User,
    note: str | None,
    revision_no: int,
) -> AgentEvalDatasetRevision:
    normalised = [
        _normalise_case(db, project_id, dataset.task_kind, case) for case in payload.cases
    ]
    revision = AgentEvalDatasetRevision(
        project_id=project_id,
        dataset_id=dataset.id,
        created_by=user.id,
        revision_no=revision_no,
        case_count=len(normalised),
        input_sha256=agent_eval.revision_input_sha(dataset.task_kind, normalised),
        note=note,
    )
    db.add(revision)
    db.flush()
    for position, item in enumerate(normalised):
        db.add(
            AgentEvalCase(
                project_id=project_id,
                revision_id=revision.id,
                case_key=item["case_key"],
                position=position,
                task_kind=item["task_kind"],
                input=item["input"],
                input_sha256=item["input_sha256"],
                expected_evidence=item["expected_evidence"],
                expected_numbers=item["expected_numbers"],
                expected_fields=item["expected_fields"],
                limits=item["limits"],
                no_answer=item["no_answer"],
            )
        )
    dataset.latest_revision = revision.revision_no
    dataset.updated_at = utcnow()
    db.commit()
    db.refresh(revision)
    return revision


@router.get("/datasets", response_model=AgentEvalDatasetPage)
def list_datasets(
    project_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0, le=2147483647),
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AgentEvalDatasetPage:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    rows = list(
        db.scalars(
            select(AgentEvalDataset)
            .where(AgentEvalDataset.project_id == project_id)
            .order_by(AgentEvalDataset.created_at.desc(), AgentEvalDataset.id.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    )
    return AgentEvalDatasetPage(
        items=[_dataset_summary(db, row) for row in rows[:limit]],
        has_more=len(rows) > limit,
    )


@router.post("/datasets", response_model=AgentEvalDatasetOut, status_code=201)
def create_dataset(
    project_id: uuid.UUID,
    payload: AgentEvalDatasetIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AgentEvalDatasetOut:
    require_writable_project(db, user, project_id)
    existing = db.scalar(
        select(AgentEvalDataset).where(
            AgentEvalDataset.project_id == project_id, AgentEvalDataset.name == payload.name
        )
    )
    if existing is not None:
        raise ApiError(409, "agent_eval_dataset_exists", "a dataset with this name already exists")
    dataset = AgentEvalDataset(
        project_id=project_id,
        created_by=user.id,
        name=payload.name,
        task_kind=payload.task_kind,
        description=payload.description,
        latest_revision=1,
    )
    db.add(dataset)
    try:
        db.flush()
    except IntegrityError:
        # A concurrent create with the same name lost the unique race; report it like the
        # pre-check above instead of leaking a database error.
        db.rollback()
        raced = db.scalar(
            select(AgentEvalDataset).where(
                AgentEvalDataset.project_id == project_id,
                AgentEvalDataset.name == payload.name,
            )
        )
        if raced is not None:
            raise ApiError(
                409, "agent_eval_dataset_exists", "a dataset with this name already exists"
            ) from None
        raise
    _write_revision(
        db,
        project_id,
        dataset,
        AgentEvalRevisionIn(note=None, cases=payload.cases),
        user,
        note=None,
        revision_no=1,
    )
    response.headers["Cache-Control"] = PRIVATE
    return _dataset_out(db, dataset)


@router.get("/datasets/{dataset_id}", response_model=AgentEvalDatasetDetail)
def read_dataset(
    project_id: uuid.UUID,
    dataset_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AgentEvalDatasetDetail:
    require_project(db, user, project_id)
    dataset = _dataset_or_404(db, project_id, dataset_id)
    revisions = list(
        db.scalars(
            select(AgentEvalDatasetRevision)
            .where(AgentEvalDatasetRevision.dataset_id == dataset.id)
            .order_by(AgentEvalDatasetRevision.revision_no.desc())
            .limit(LIST_LIMIT)
        )
    )
    response.headers["Cache-Control"] = PRIVATE
    return AgentEvalDatasetDetail(
        id=dataset.id,
        project_id=dataset.project_id,
        name=dataset.name,
        task_kind=cast(AgentEvalTaskKind, dataset.task_kind),
        description=dataset.description,
        latest_revision=dataset.latest_revision,
        created_by=dataset.created_by,
        created_at=_utc(dataset.created_at),
        updated_at=_utc(dataset.updated_at),
        revisions=[_revision_summary(row) for row in revisions],
        latest=_revision_out(db, _latest_revision(db, dataset)),
    )


@router.post(
    "/datasets/{dataset_id}/revisions", response_model=AgentEvalRevisionOut, status_code=201
)
def create_revision(
    project_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: AgentEvalRevisionIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AgentEvalRevisionOut:
    require_writable_project(db, user, project_id)
    # Lock the dataset so two concurrent edits cannot claim the same revision number.
    dataset = db.scalar(
        select(AgentEvalDataset)
        .where(AgentEvalDataset.id == dataset_id, AgentEvalDataset.project_id == project_id)
        .with_for_update()
    )
    if dataset is None:
        raise not_found("agent evaluation dataset")
    revision = _write_revision(
        db,
        project_id,
        dataset,
        payload,
        user,
        payload.note,
        revision_no=dataset.latest_revision + 1,
    )
    response.headers["Cache-Control"] = PRIVATE
    return _revision_out(db, revision)


@router.get(
    "/datasets/{dataset_id}/revisions/{revision_id}", response_model=AgentEvalRevisionOut
)
def read_revision(
    project_id: uuid.UUID,
    dataset_id: uuid.UUID,
    revision_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AgentEvalRevisionOut:
    require_project(db, user, project_id)
    dataset = _dataset_or_404(db, project_id, dataset_id)
    revision = _revision_or_404(db, project_id, revision_id)
    if revision.dataset_id != dataset.id:
        raise not_found("agent evaluation dataset revision")
    response.headers["Cache-Control"] = PRIVATE
    return _revision_out(db, revision)


# --- run endpoints -----------------------------------------------------------------------


@router.get("/runs", response_model=AgentEvalRunPage)
def list_runs(
    project_id: uuid.UUID,
    response: Response,
    dataset_id: uuid.UUID | None = Query(default=None),
    offset: int = Query(0, ge=0, le=2147483647),
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AgentEvalRunPage:
    require_project(db, user, project_id)
    query = select(AgentEvalRun).where(AgentEvalRun.project_id == project_id)
    if dataset_id is not None:
        query = query.where(AgentEvalRun.dataset_id == dataset_id)
    rows = list(
        db.scalars(
            query.order_by(AgentEvalRun.created_at.desc(), AgentEvalRun.id.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    )
    shown = rows[:limit]
    counts = _submitted_counts(db, project_id)
    numbers = _revision_numbers(db, {row.revision_id for row in shown})
    response.headers["Cache-Control"] = PRIVATE
    return AgentEvalRunPage(
        items=[
            AgentEvalRunSummary(
                id=row.id,
                dataset_id=row.dataset_id,
                dataset_revision_id=row.revision_id,
                revision_no=numbers.get(row.revision_id, 0),
                model_name=row.model_name,
                prompt_version=row.prompt_version,
                graph_version=row.graph_version,
                sample_count=row.sample_count,
                status=cast(AgentEvalRunStatus, row.status),
                submitted_results=counts.get(row.id, 0),
                created_by=row.created_by,
                created_at=_utc(row.created_at),
            )
            for row in shown
        ],
        has_more=len(rows) > limit,
    )


@router.post("/runs", response_model=AgentEvalRunOut, status_code=201)
def create_run(
    project_id: uuid.UUID,
    payload: AgentEvalRunIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AgentEvalRunOut:
    require_writable_project(db, user, project_id)
    revision = _revision_or_404(db, project_id, payload.dataset_revision_id)
    if payload.sample_count != revision.case_count:
        raise ApiError(
            422,
            "agent_eval_sample_mismatch",
            "sample_count must equal the frozen case count of the selected revision",
            {"case_count": revision.case_count},
        )
    run = AgentEvalRun(
        project_id=project_id,
        dataset_id=revision.dataset_id,
        revision_id=revision.id,
        created_by=user.id,
        model_name=payload.model_name,
        prompt_version=payload.prompt_version,
        graph_version=payload.graph_version,
        tool_versions=dict(payload.tool_versions),
        optimization_steps=list(payload.optimization_steps),
        sample_count=payload.sample_count,
        input_sha256=revision.input_sha256,
        status="running",
        started_at=utcnow(),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    response.headers["Cache-Control"] = PRIVATE
    return _run_out(db, run, revision, 0)


@router.get("/runs/{run_id}", response_model=AgentEvalRunOut)
def read_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AgentEvalRunOut:
    require_project(db, user, project_id)
    run = _run_or_404(db, project_id, run_id)
    revision = _revision_or_404(db, project_id, run.revision_id)
    submitted = db.scalar(
        select(func.count()).select_from(AgentEvalResult).where(AgentEvalResult.run_id == run.id)
    )
    response.headers["Cache-Control"] = PRIVATE
    out = _run_out(db, run, revision, int(submitted or 0))
    out.mlflow = mlflow_tracking.eval_run_state(settings, run.id)
    return out


@router.get("/runs/{run_id}/results", response_model=list[AgentEvalResultOut])
def list_results(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[AgentEvalResultOut]:
    require_project(db, user, project_id)
    run = _run_or_404(db, project_id, run_id)
    response.headers["Cache-Control"] = PRIVATE
    rows = list(
        db.scalars(
            select(AgentEvalResult)
            .where(AgentEvalResult.run_id == run.id)
            .order_by(AgentEvalResult.created_at, AgentEvalResult.id)
        )
    )
    return [_result_out(row) for row in rows]


def _result_payload(payload: AgentEvalResultIn) -> dict:
    return {
        "observed_output": payload.observed_output,
        "citations": [item.model_dump() for item in payload.citations],
        "numbers": [item.model_dump() for item in payload.numbers],
        "fields": [item.model_dump() for item in payload.fields],
        "artifacts": list(payload.artifacts),
        "no_answer_claimed": payload.no_answer_claimed,
        "completed": payload.completed,
        "tool_calls": payload.tool_calls,
        "tool_errors": payload.tool_errors,
        "retries": payload.retries,
        "latency_ms": payload.latency_ms,
        "tokens": payload.tokens,
        "cost": payload.cost,
    }


@router.post("/runs/{run_id}/results", response_model=AgentEvalResultCreated)
def submit_result(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: AgentEvalResultIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AgentEvalResultCreated:
    require_writable_project(db, user, project_id)
    run = _run_or_404(db, project_id, run_id, lock=True)
    if run.status != "running":
        raise ApiError(
            409, "agent_eval_run_finished", "results can only be added to a running run"
        )
    case = db.scalar(
        select(AgentEvalCase).where(
            AgentEvalCase.revision_id == run.revision_id,
            AgentEvalCase.case_key == payload.case_key,
        )
    )
    if case is None:
        raise not_found("agent evaluation case")
    body = _result_payload(payload)
    digest = agent_eval.sha256_hex(body)
    existing = db.scalar(
        select(AgentEvalResult).where(
            AgentEvalResult.run_id == run.id,
            AgentEvalResult.case_key == payload.case_key,
        )
    )
    if existing is not None:
        if existing.payload_sha256 != digest:
            raise ApiError(
                409,
                "agent_eval_result_conflict",
                "this case already has a different explicit result; create a new run to change it",
            )
        response.headers["Cache-Control"] = PRIVATE
        return AgentEvalResultCreated(result=_result_out(existing), created=False)
    row = AgentEvalResult(
        project_id=project_id,
        run_id=run.id,
        case_id=case.id,
        case_key=payload.case_key,
        submitted_by=user.id,
        payload_sha256=digest,
        **body,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        # Two identical retries can both miss the SELECT under READ COMMITTED. The unique
        # (run_id, case_key) constraint keeps one row; resolve the loser idempotently.
        db.rollback()
        current = _run_or_404(db, project_id, run_id)
        if current.status != "running":
            raise ApiError(
                409, "agent_eval_run_finished", "results can only be added to a running run"
            ) from None
        existing = db.scalar(
            select(AgentEvalResult).where(
                AgentEvalResult.run_id == run_id,
                AgentEvalResult.case_key == payload.case_key,
            )
        )
        if existing is None:
            raise ApiError(
                409,
                "agent_eval_result_conflict",
                "this case already has a different explicit result; create a new run to change it",
            ) from None
        if existing.payload_sha256 != digest:
            raise ApiError(
                409,
                "agent_eval_result_conflict",
                "this case already has a different explicit result; create a new run to change it",
            ) from None
        response.headers["Cache-Control"] = PRIVATE
        return AgentEvalResultCreated(result=_result_out(existing), created=False)
    db.refresh(row)
    response.headers["Cache-Control"] = PRIVATE
    return AgentEvalResultCreated(result=_result_out(row), created=True)


@router.post("/runs/{run_id}/finish", response_model=AgentEvalRunOut)
def finish_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: AgentEvalFinishIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AgentEvalRunOut:
    require_writable_project(db, user, project_id)
    run = _run_or_404(db, project_id, run_id, lock=True)
    if run.status != "running":
        raise ApiError(409, "agent_eval_run_finished", "this run is already finished")
    run.status = payload.status
    run.error_code = payload.error_code
    run.error_message = payload.error_message
    run.finished_at = utcnow()
    db.commit()
    revision = _revision_or_404(db, project_id, run.revision_id)
    submitted = db.scalar(
        select(func.count()).select_from(AgentEvalResult).where(AgentEvalResult.run_id == run.id)
    )
    report = _build_report(db, settings, run, revision)
    mlflow_info = mlflow_tracking.log_eval_report(
        settings,
        project_id=project_id,
        eval_run_id=run.id,
        report=report.model_dump(mode="json"),
    )
    response.headers["Cache-Control"] = PRIVATE
    out = _run_out(db, run, revision, int(submitted or 0))
    out.mlflow = mlflow_info
    return out


# --- report and comparison ---------------------------------------------------------------


def _result_view(row: AgentEvalResult | None) -> dict | None:
    if row is None:
        return None
    output = row.observed_output if isinstance(row.observed_output, str) else ""
    return {
        # The report records the size, never the full observation text, so a huge stored
        # output cannot inflate the report or be mistaken for evidence.
        "observed_output_chars": len(output),
        "observed_output_truncated": len(output) > agent_eval.MAX_OBSERVED_OUTPUT_CHARS,
        "citations": _as_list(row.citations),
        "numbers": _as_list(row.numbers),
        "fields": _as_list(row.fields),
        "artifacts": _as_list(row.artifacts),
        "no_answer_claimed": row.no_answer_claimed,
        "completed": row.completed,
        "tool_calls": row.tool_calls,
        "tool_errors": row.tool_errors,
        "retries": row.retries,
        "latency_ms": row.latency_ms,
        "tokens": row.tokens,
        "cost": row.cost,
    }


def _build_report(
    db: Session,
    settings: Settings,
    run: AgentEvalRun,
    revision: AgentEvalDatasetRevision,
) -> AgentEvalReport:
    cases = _cases(db, revision.id)
    truncated_cases = max(0, len(cases) - agent_eval.MAX_CASES)
    cases = cases[: agent_eval.MAX_CASES]
    # Deterministic order makes a duplicate key pick the oldest row, not a database-order
    # accident. The unique constraint prevents duplicates in normal operation; this path
    # only matters for externally imported data.
    rows = list(
        db.scalars(
            select(AgentEvalResult)
            .where(AgentEvalResult.run_id == run.id)
            .order_by(AgentEvalResult.created_at, AgentEvalResult.id)
        )
    )
    by_key: dict[str, AgentEvalResult] = {}
    duplicate_keys: list[str] = []
    for row in rows:
        if row.case_key in by_key:
            duplicate_keys.append(row.case_key)
            continue
        by_key[row.case_key] = row
    case_scores = []
    result_views: list[dict | None] = []
    input_cases: dict[str, str] = {}
    references: dict[str, dict] = {}
    for case in cases:
        source = case.input if isinstance(case.input, dict) else {}
        limits = case.limits if isinstance(case.limits, dict) else {}
        view = {
            "case_key": case.case_key,
            "input_sha256": case.input_sha256,
            "no_answer": case.no_answer,
            "frozen_sources": _as_list(source.get("frozen_sources")),
            "expected_evidence": _as_list(case.expected_evidence),
            "expected_numbers": _as_list(case.expected_numbers),
            "expected_fields": _as_list(case.expected_fields),
            "limits": dict(limits),
        }
        result_view = _result_view(by_key.get(case.case_key))
        result_views.append(result_view)
        case_scores.append(agent_eval.score_case(view, result_view))
        input_cases[case.case_key] = case.input_sha256
        references[case.case_key] = {
            "paper_version": source.get("paper_version"),
            "manuscript_version": source.get("manuscript_version"),
            "experiment_runs": _as_list(source.get("experiment_runs")),
            "meeting": source.get("meeting"),
            "dataset_version": source.get("dataset_version"),
        }
    metrics, cost = agent_eval.aggregate(case_scores, result_views)
    submitted = sum(1 for item in result_views if item is not None)
    report = AgentEvalReport(
        run_id=run.id,
        dataset_id=run.dataset_id,
        dataset_revision_id=revision.id,
        revision_no=revision.revision_no,
        revision_input_sha256=revision.input_sha256,
        sample_count=run.sample_count,
        case_count=revision.case_count,
        submitted_results=submitted,
        missing_results=max(0, revision.case_count - submitted),
        status=cast(AgentEvalRunStatus, run.status),
        model_name=run.model_name,
        prompt_version=run.prompt_version,
        graph_version=run.graph_version,
        tool_versions=dict(run.tool_versions) if isinstance(run.tool_versions, dict) else {},
        optimization_steps=_as_list(run.optimization_steps),
        input_versions={
            "dataset_revision_id": str(revision.id),
            "revision_no": revision.revision_no,
            "revision_input_sha256": revision.input_sha256,
            "case_inputs": input_cases,
            "references": references,
            # Explicit diagnostics: a truncated/malformed external row is named, not
            # silently folded into a normal-looking report.
            "truncated_cases": truncated_cases,
            "duplicate_result_case_keys": sorted(set(duplicate_keys)),
            "truncated_results": cost.get("truncated_results", 0),
            "invalid_result_payloads": cost.get("invalid_result_payloads", 0),
            # A failed run (for example a budget or timeout failure) is visible here rather
            # than being inferred from an empty metric.
            "run_error_code": run.error_code,
            "run_error_message": run.error_message,
        },
        metrics=[AgentEvalMetricAggregate(**item) for item in metrics],
        cost=cost,
        cases=[AgentEvalCaseScore(**item) for item in case_scores],
        # Filled below: the exporter receives the assembled report so the uploaded trace
        # carries the real run id, metrics and cases instead of an empty envelope.
        trace_export={},
        mlflow=mlflow_tracking.eval_run_state(settings, run.id),
        caveats=agent_eval.CAVEATS,
        no_single_score=True,
        generated_at=utcnow(),
    )
    payload = report.model_dump(mode="json", exclude={"trace_export"})
    return report.model_copy(
        update={"trace_export": agent_eval.trace_export_state(settings, report=payload)}
    )


@router.get("/runs/{run_id}/report", response_model=AgentEvalReport)
def read_report(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AgentEvalReport:
    require_project(db, user, project_id)
    run = _run_or_404(db, project_id, run_id)
    revision = _revision_or_404(db, project_id, run.revision_id)
    response.headers["Cache-Control"] = PRIVATE
    return _build_report(db, settings, run, revision)


@router.post("/compare", response_model=AgentEvalCompareOut)
def compare_runs(
    project_id: uuid.UUID,
    payload: AgentEvalCompareIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AgentEvalCompareOut:
    require_project(db, user, project_id)
    baseline = _run_or_404(db, project_id, payload.baseline_run_id)
    candidate = _run_or_404(db, project_id, payload.candidate_run_id)
    if baseline.revision_id != candidate.revision_id:
        raise ApiError(
            422,
            "agent_eval_not_comparable",
            "baseline and candidate must use the same frozen dataset revision",
        )
    if baseline.sample_count != candidate.sample_count:
        raise ApiError(
            422,
            "agent_eval_not_comparable",
            "baseline and candidate sample counts differ",
        )
    revision = _revision_or_404(db, project_id, baseline.revision_id)
    expected_keys = {
        case.case_key
        for case in _cases(db, revision.id)[: agent_eval.MAX_CASES]
    }
    baseline_keys = set(
        db.scalars(
            select(AgentEvalResult.case_key).where(AgentEvalResult.run_id == baseline.id)
        )
    )
    candidate_keys = set(
        db.scalars(
            select(AgentEvalResult.case_key).where(AgentEvalResult.run_id == candidate.id)
        )
    )
    if baseline_keys != candidate_keys:
        raise ApiError(
            422,
            "agent_eval_not_comparable",
            "baseline and candidate must contain the same submitted case set",
        )
    if baseline_keys and not baseline_keys.issubset(expected_keys):
        raise ApiError(422, "agent_eval_not_comparable", "result case set does not match revision")
    baseline_report = _build_report(db, settings, baseline, revision)
    candidate_report = _build_report(db, settings, candidate, revision)
    verdict = agent_eval.compare(
        [item.model_dump() for item in baseline_report.metrics],
        baseline_report.cost,
        [item.model_dump() for item in candidate_report.metrics],
        candidate_report.cost,
        baseline_cases=[item.model_dump() for item in baseline_report.cases],
        candidate_cases=[item.model_dump() for item in candidate_report.cases],
        baseline_status=baseline.status,
        candidate_status=candidate.status,
    )
    response.headers["Cache-Control"] = PRIVATE
    compare = AgentEvalCompareOut(
        verdict=verdict["verdict"],
        reason_zh=verdict["reason_zh"],
        baseline_run_id=baseline.id,
        candidate_run_id=candidate.id,
        dataset_revision_id=revision.id,
        sample_count=baseline.sample_count,
        quality=verdict["quality"],
        cost=verdict["cost"],
        regressions=verdict["regressions"],
        quality_improved=verdict["quality_improved"],
        comparable_quality_metrics=verdict["comparable_quality_metrics"],
        trace_export={},
    )
    export_payload = compare.model_dump(mode="json", exclude={"trace_export"})
    return compare.model_copy(
        update={
            "trace_export": agent_eval.trace_export_state(settings, report=export_payload)
        }
    )
