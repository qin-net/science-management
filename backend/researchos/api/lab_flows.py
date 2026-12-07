"""Experiment-flow DAG versions, compilation, run events and the digital twin.

Every status in a run response comes from an ``experiment_flow_run`` or
``experiment_flow_run_node`` row that was written on submission or by a runner event. The
service never turns a missing or unavailable execution into ``succeeded``.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import events, lab_flow, lab_runner
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    ExperimentFlowEdge,
    ExperimentFlowNode,
    ExperimentFlowRun,
    ExperimentFlowRunNode,
    ExperimentFlowValidation,
    ExperimentFlowVersion,
    Project,
    User,
    utcnow,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/lab", tags=["lab flows"])
PRIVATE = "private, no-store"
DOWNSTREAM_BLOCKABLE = {"pending", "running", "not_executed", "blocked"}


class PortOut(BaseModel):
    name: str
    data_type: str


class FlowNodeIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    node_key: str = Field(min_length=1, max_length=64)
    node_type: Literal["dataset", "preprocess", "train", "evaluate", "statistics", "chart"]
    label: str = Field(default="", max_length=200)
    params: dict[str, Any] = Field(default_factory=dict)
    position: dict[str, float] | None = None

    @field_validator("label")
    @classmethod
    def no_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value


class FlowEdgeIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_node_key: str = Field(min_length=1, max_length=64)
    source_port: str = Field(min_length=1, max_length=40)
    target_node_key: str = Field(min_length=1, max_length=64)
    target_port: str = Field(min_length=1, max_length=40)


class FlowSaveIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    expected_version: int = Field(default=0, ge=0, le=1_000_000)
    nodes: list[FlowNodeIn] = Field(min_length=1, max_length=lab_flow.MAX_NODES)
    edges: list[FlowEdgeIn] = Field(default_factory=list, max_length=lab_flow.MAX_EDGES)

    @field_validator("title")
    @classmethod
    def no_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value


class FlowNodeOut(BaseModel):
    node_key: str
    node_type: str
    label: str
    params: dict[str, Any]
    input_ports: list[PortOut]
    output_ports: list[PortOut]
    position: dict[str, float]


class FlowEdgeOut(BaseModel):
    source_node_key: str
    source_port: str
    target_node_key: str
    target_port: str


class FlowIssueOut(BaseModel):
    code: str
    message: str
    node_key: str | None = None
    field: str | None = None


class ValidationOut(BaseModel):
    valid: bool
    checksum: str
    errors: list[FlowIssueOut]
    created_at: datetime


class FlowVersionSummary(BaseModel):
    id: uuid.UUID
    version: int
    title: str
    checksum: str
    created_at: datetime
    node_count: int
    edge_count: int
    valid: bool


class FlowVersionOut(FlowVersionSummary):
    nodes: list[FlowNodeOut]
    edges: list[FlowEdgeOut]
    validation: ValidationOut | None


class CompileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_attempts: int = Field(default=3, ge=1, le=20)
    budget_seconds: int = Field(default=3600, ge=60, le=86400)


class RetryIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    node_key: str = Field(min_length=1, max_length=64)


class NodeEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    node_key: str = Field(min_length=1, max_length=64)
    status: Literal["running", "succeeded", "failed", "skipped", "cancelled"]
    attempt: int | None = Field(default=None, ge=0, le=20)
    inputs: dict[str, Any] = Field(default_factory=dict)
    outputs: dict[str, Any] = Field(default_factory=dict)
    resources: dict[str, Any] = Field(default_factory=dict)
    duration_ms: int | None = Field(default=None, ge=0, le=604_800_000)
    failure_reason: str | None = Field(default=None, max_length=1000)

    @field_validator("failure_reason")
    @classmethod
    def reason_text(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value


class EventBatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[NodeEventIn] = Field(min_length=1, max_length=50)


class RunnerOut(BaseModel):
    status: str
    code: str
    message: str | None = None


class FlowRef(BaseModel):
    id: uuid.UUID
    version: int
    title: str
    checksum: str


class FlowRunNodeOut(BaseModel):
    node_key: str
    node_type: str
    label: str
    params: dict[str, Any]
    input_ports: list[PortOut]
    output_ports: list[PortOut]
    position: dict[str, float]
    status: str
    attempt: int
    inputs: dict[str, Any]
    outputs: dict[str, Any]
    resources: dict[str, Any]
    duration_ms: int | None
    failure_reason: str | None
    updated_at: datetime
    evidence_ids: list[str]


class FlowRunOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    mode: str
    status: str
    attempt: int
    max_attempts: int
    budget_seconds: int
    runner: RunnerOut
    failure_reason: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    flow_version: FlowRef
    nodes: list[FlowRunNodeOut]
    edges: list[FlowEdgeOut]
    compiled_job: dict[str, Any]
    loop: dict[str, Any]


class FlowRunSummary(BaseModel):
    id: uuid.UUID
    mode: str
    status: str
    attempt: int
    max_attempts: int
    runner: RunnerOut
    failure_reason: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    flow_version: FlowRef


class FlowRunPage(BaseModel):
    items: list[FlowRunSummary]
    has_more: bool


def _headers(response: Response) -> None:
    response.headers["Cache-Control"] = PRIVATE


def _version_rows(
    db: Session, project_id: uuid.UUID, version_id: uuid.UUID
) -> tuple[ExperimentFlowVersion, list[ExperimentFlowNode], list[ExperimentFlowEdge]]:
    version = db.scalar(
        select(ExperimentFlowVersion).where(
            ExperimentFlowVersion.id == version_id,
            ExperimentFlowVersion.project_id == project_id,
        )
    )
    if version is None:
        raise not_found("flow version")
    nodes = list(
        db.scalars(
            select(ExperimentFlowNode)
            .where(ExperimentFlowNode.flow_version_id == version.id)
            .order_by(ExperimentFlowNode.node_key)
        )
    )
    edges = list(
        db.scalars(
            select(ExperimentFlowEdge)
            .where(ExperimentFlowEdge.flow_version_id == version.id)
            .order_by(
                ExperimentFlowEdge.source_node_key,
                ExperimentFlowEdge.source_port,
                ExperimentFlowEdge.target_node_key,
                ExperimentFlowEdge.target_port,
            )
        )
    )
    return version, nodes, edges


def _node_dict(row: ExperimentFlowNode) -> dict:
    return {
        "node_key": row.node_key,
        "node_type": row.node_type,
        "label": row.label,
        "params": row.params,
        "input_ports": [
            {"name": port["name"], "data_type": port["data_type"]}
            for port in row.input_ports
        ],
        "output_ports": [
            {"name": port["name"], "data_type": port["data_type"]}
            for port in row.output_ports
        ],
        "position": row.position,
    }


def _edge_dict(row: ExperimentFlowEdge) -> dict:
    return {
        "source_node_key": row.source_node_key,
        "source_port": row.source_port,
        "target_node_key": row.target_node_key,
        "target_port": row.target_port,
    }


def _latest_validation(
    db: Session, version_id: uuid.UUID
) -> ExperimentFlowValidation | None:
    return db.scalar(
        select(ExperimentFlowValidation)
        .where(ExperimentFlowValidation.flow_version_id == version_id)
        .order_by(
            ExperimentFlowValidation.created_at.desc(),
            ExperimentFlowValidation.id.desc(),
        )
        .limit(1)
    )


def _validation_out(row: ExperimentFlowValidation | None) -> ValidationOut | None:
    if row is None:
        return None
    return ValidationOut(
        valid=row.valid,
        checksum=row.checksum,
        errors=row.errors,
        created_at=row.created_at.astimezone(UTC),
    )


def _version_out(
    db: Session, version: ExperimentFlowVersion
) -> FlowVersionOut:
    nodes, edges = _version_nodes(db, version)
    validation = _latest_validation(db, version.id)
    return FlowVersionOut(
        id=version.id,
        version=version.version,
        title=version.title,
        checksum=version.checksum,
        created_at=version.created_at.astimezone(UTC),
        node_count=version.node_count,
        edge_count=version.edge_count,
        valid=bool(validation and validation.valid),
        nodes=[FlowNodeOut(**_node_dict(row)) for row in nodes],
        edges=[FlowEdgeOut(**_edge_dict(row)) for row in edges],
        validation=_validation_out(validation),
    )


def _version_nodes(
    db: Session, version: ExperimentFlowVersion
) -> tuple[list[ExperimentFlowNode], list[ExperimentFlowEdge]]:
    nodes = list(
        db.scalars(
            select(ExperimentFlowNode)
            .where(ExperimentFlowNode.flow_version_id == version.id)
            .order_by(ExperimentFlowNode.node_key)
        )
    )
    edges = list(
        db.scalars(
            select(ExperimentFlowEdge)
            .where(ExperimentFlowEdge.flow_version_id == version.id)
            .order_by(
                ExperimentFlowEdge.source_node_key,
                ExperimentFlowEdge.source_port,
                ExperimentFlowEdge.target_node_key,
                ExperimentFlowEdge.target_port,
            )
        )
    )
    return nodes, edges


def _version_summary(
    db: Session, version: ExperimentFlowVersion
) -> FlowVersionSummary:
    validation = _latest_validation(db, version.id)
    return FlowVersionSummary(
        id=version.id,
        version=version.version,
        title=version.title,
        checksum=version.checksum,
        created_at=version.created_at.astimezone(UTC),
        node_count=version.node_count,
        edge_count=version.edge_count,
        valid=bool(validation and validation.valid),
    )


def _flow_ref(version: ExperimentFlowVersion) -> FlowRef:
    return FlowRef(
        id=version.id,
        version=version.version,
        title=version.title,
        checksum=version.checksum,
    )


def _runner_out(run: ExperimentFlowRun) -> RunnerOut:
    message = (
        "no experiment runner is configured for this deployment"
        if run.runner_status == "unavailable"
        else None
    )
    return RunnerOut(status=run.runner_status, code=run.runner_code, message=message)


def _run_summary(run: ExperimentFlowRun, version: ExperimentFlowVersion) -> FlowRunSummary:
    return FlowRunSummary(
        id=run.id,
        mode=run.mode,
        status=run.status,
        attempt=run.attempt,
        max_attempts=run.max_attempts,
        runner=_runner_out(run),
        failure_reason=run.failure_reason,
        created_at=run.created_at.astimezone(UTC),
        started_at=run.started_at.astimezone(UTC) if run.started_at else None,
        finished_at=run.finished_at.astimezone(UTC) if run.finished_at else None,
        flow_version=_flow_ref(version),
    )


def _run_detail(
    db: Session,
    run: ExperimentFlowRun,
    version: ExperimentFlowVersion,
    version_nodes: list[ExperimentFlowNode],
    version_edges: list[ExperimentFlowEdge],
) -> FlowRunOut:
    by_key = {node.node_key: node for node in version_nodes}
    rows = list(
        db.scalars(
            select(ExperimentFlowRunNode)
            .where(ExperimentFlowRunNode.run_id == run.id)
            .order_by(ExperimentFlowRunNode.node_key)
        )
    )
    nodes = []
    for row in rows:
        definition = by_key.get(row.node_key)
        nodes.append(
            FlowRunNodeOut(
                node_key=row.node_key,
                node_type=row.node_type,
                label=definition.label if definition else row.node_key,
                params=definition.params if definition else {},
                input_ports=[
                    PortOut(name=port["name"], data_type=port["data_type"])
                    for port in (definition.input_ports if definition else [])
                ],
                output_ports=[
                    PortOut(name=port["name"], data_type=port["data_type"])
                    for port in (definition.output_ports if definition else [])
                ],
                position=definition.position if definition else {"x": 0, "y": 0},
                status=row.status,
                attempt=row.attempt,
                inputs=row.inputs,
                outputs=row.outputs,
                resources=row.resources,
                duration_ms=row.duration_ms,
                failure_reason=row.failure_reason,
                updated_at=row.updated_at.astimezone(UTC),
                evidence_ids=[
                    f"flow_run:{run.id}",
                    f"flow_run_node:{row.id}",
                ],
            )
        )
    return FlowRunOut(
        id=run.id,
        project_id=run.project_id,
        mode=run.mode,
        status=run.status,
        attempt=run.attempt,
        max_attempts=run.max_attempts,
        budget_seconds=run.budget_seconds,
        runner=_runner_out(run),
        failure_reason=run.failure_reason,
        created_at=run.created_at.astimezone(UTC),
        started_at=run.started_at.astimezone(UTC) if run.started_at else None,
        finished_at=run.finished_at.astimezone(UTC) if run.finished_at else None,
        flow_version=_flow_ref(version),
        nodes=nodes,
        edges=[FlowEdgeOut(**_edge_dict(edge)) for edge in version_edges],
        compiled_job=run.compiled_job,
        loop=run.loop,
    )


def _scoped_run(
    db: Session, project_id: uuid.UUID, run_id: uuid.UUID, *, lock: bool = False
) -> ExperimentFlowRun:
    query = select(ExperimentFlowRun).where(
        ExperimentFlowRun.id == run_id,
        ExperimentFlowRun.project_id == project_id,
    )
    if lock:
        query = query.with_for_update()
    run = db.scalar(query)
    if run is None:
        raise not_found("flow run")
    return run


def _clean_issues(
    raw_nodes: list[dict], raw_edges: list[dict]
) -> tuple[list[dict], list[dict], list[dict]]:
    nodes = lab_flow.normalize_nodes(raw_nodes)
    edges = raw_edges
    issues = lab_flow.validate_flow(nodes, edges)
    return nodes, edges, issues


def _raise_invalid(issues: list[dict]) -> None:
    raise ApiError(
        422,
        "flow_invalid",
        "the flow is not valid; fix the reported issues before saving or running",
        {"errors": issues},
    )


def _record_validation(
    db: Session,
    project_id: uuid.UUID,
    version: ExperimentFlowVersion,
    user: User,
    issues: list[dict],
) -> None:
    db.add(
        ExperimentFlowValidation(
            project_id=project_id,
            flow_version_id=version.id,
            created_by=user.id,
            valid=not issues,
            checksum=version.checksum,
            errors=issues,
        )
    )


@router.get("/flows", response_model=list[FlowVersionSummary])
def list_flow_versions(
    project_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0, le=2_147_483_647),
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[FlowVersionSummary]:
    require_project(db, user, project_id)
    _headers(response)
    rows = list(
        db.scalars(
            select(ExperimentFlowVersion)
            .where(ExperimentFlowVersion.project_id == project_id)
            .order_by(ExperimentFlowVersion.version.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return [_version_summary(db, row) for row in rows]


@router.post("/flows", response_model=FlowVersionOut, status_code=201)
def save_flow_version(
    project_id: uuid.UUID,
    payload: FlowSaveIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FlowVersionOut:
    project = require_writable_project(db, user, project_id)
    # Serialize version allocation for this project so two clients cannot reuse a number.
    db.get(Project, project.id, with_for_update=True, populate_existing=True)
    latest = db.scalar(
        select(ExperimentFlowVersion.version)
        .where(ExperimentFlowVersion.project_id == project_id)
        .order_by(ExperimentFlowVersion.version.desc())
        .limit(1)
    )
    current = latest or 0
    if payload.expected_version != current:
        raise ApiError(
            409,
            "flow_version_conflict",
            "another version was saved; reload the history and try again",
            {"current_version": current},
        )
    raw_nodes = [node.model_dump() for node in payload.nodes]
    raw_edges = [edge.model_dump() for edge in payload.edges]
    nodes, edges, issues = _clean_issues(raw_nodes, raw_edges)
    if issues:
        _raise_invalid(issues)
    checksum = lab_flow.definition_checksum(nodes, edges)
    version = ExperimentFlowVersion(
        project_id=project_id,
        created_by=user.id,
        version=current + 1,
        title=payload.title,
        checksum=checksum,
        node_count=len(nodes),
        edge_count=len(edges),
    )
    db.add(version)
    db.flush()
    for node in nodes:
        db.add(
            ExperimentFlowNode(
                flow_version_id=version.id,
                node_key=node["node_key"],
                node_type=node["node_type"],
                label=node["label"],
                params=node["params"],
                input_ports=node["input_ports"],
                output_ports=node["output_ports"],
                position=node["position"],
            )
        )
    for edge in edges:
        db.add(
            ExperimentFlowEdge(
                flow_version_id=version.id,
                source_node_key=edge["source_node_key"],
                source_port=edge["source_port"],
                target_node_key=edge["target_node_key"],
                target_port=edge["target_port"],
            )
        )
    _record_validation(db, project_id, version, user, [])
    events.record(
        db,
        event_type="experiment_flow_version_saved",
        object_type="experiment_flow_version",
        object_id=version.id,
        workspace_id=project.workspace_id,
        project_id=project_id,
        actor_id=user.id,
        payload={"version": version.version, "checksum": checksum},
    )
    db.commit()
    _headers(response)
    return _version_out(db, version)


@router.get("/flows/{version_id}", response_model=FlowVersionOut)
def read_flow_version(
    project_id: uuid.UUID,
    version_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FlowVersionOut:
    require_project(db, user, project_id)
    version, _, _ = _version_rows(db, project_id, version_id)
    _headers(response)
    return _version_out(db, version)


@router.post("/flows/{version_id}/compile", response_model=FlowRunOut, status_code=201)
def compile_flow_version(
    project_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: CompileIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FlowRunOut:
    project = require_writable_project(db, user, project_id)
    version, node_rows, edge_rows = _version_rows(db, project_id, version_id)
    nodes = [_node_dict(row) for row in node_rows]
    edges = [_edge_dict(row) for row in edge_rows]
    issues = lab_flow.validate_flow(nodes, edges)
    if issues:
        _record_validation(db, project_id, version, user, issues)
        db.commit()
        _raise_invalid(issues)
    _record_validation(db, project_id, version, user, [])
    submitted_at = utcnow()
    job = lab_flow.compile_job(
        project_id=project_id,
        version=version,
        nodes=nodes,
        edges=edges,
        actor_id=user.id,
        max_attempts=payload.max_attempts,
        budget_seconds=payload.budget_seconds,
        submitted_at=submitted_at,
    )
    try:
        submission = lab_runner.get_runner().submit(job)
    except lab_runner.RunnerError as exc:
        raise ApiError(
            502, "runner_error", "the experiment runner did not accept the job"
        ) from exc
    run = _new_run(
        db,
        project=project,
        version=version,
        user=user,
        mode="manual",
        max_attempts=payload.max_attempts,
        budget_seconds=payload.budget_seconds,
        job=job,
        submission=submission,
        loop={},
        attempt=1,
        node_rows=node_rows,
    )
    db.commit()
    _headers(response)
    return _run_detail(db, run, version, node_rows, edge_rows)


def _new_run(
    db: Session,
    *,
    project: Project,
    version: ExperimentFlowVersion,
    user: User,
    mode: str,
    max_attempts: int,
    budget_seconds: int,
    job: dict,
    submission: dict,
    loop: dict,
    attempt: int,
    node_rows: list[ExperimentFlowNode],
) -> ExperimentFlowRun:
    unavailable = submission.get("status") == "unavailable"
    runner_status = "unavailable" if unavailable else "available"
    runner_code = str(
        submission.get("code") or (lab_runner.RUNNER_UNAVAILABLE if unavailable else "")
    )
    status = "unavailable" if unavailable else "queued"
    failure_reason = (
        f"{runner_code}: the compiled job was not submitted" if unavailable else None
    )
    now = utcnow()
    run = ExperimentFlowRun(
        project_id=project.id,
        flow_version_id=version.id,
        created_by=user.id,
        created_at=now,
        mode=mode,
        status=status,
        attempt=attempt,
        max_attempts=max_attempts,
        budget_seconds=budget_seconds,
        runner_status=runner_status,
        runner_code=runner_code,
        failure_reason=failure_reason,
        compiled_job=job,
        loop=loop,
    )
    db.add(run)
    db.flush()
    node_status = "not_executed" if unavailable else "pending"
    for node in node_rows:
        db.add(
            ExperimentFlowRunNode(
                run_id=run.id,
                node_key=node.node_key,
                node_type=node.node_type,
                status=node_status,
                attempt=0,
                inputs={},
                outputs={},
                resources={},
                failure_reason=runner_code if unavailable else None,
                updated_at=now,
            )
        )
    events.record(
        db,
        event_type="experiment_flow_run_submitted",
        object_type="experiment_flow_run",
        object_id=run.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={
            "mode": mode,
            "status": status,
            "runner_status": runner_status,
            "runner_code": runner_code,
            "flow_version_id": str(version.id),
        },
    )
    return run


@router.post("/flows/{version_id}/auto-loop", response_model=FlowRunOut, status_code=201)
def start_auto_loop(
    project_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: CompileIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FlowRunOut:
    """Bounded automatic loop: submit until a cap, a failure or an unavailable runner."""
    project = require_writable_project(db, user, project_id)
    version, node_rows, edge_rows = _version_rows(db, project_id, version_id)
    nodes = [_node_dict(row) for row in node_rows]
    edges = [_edge_dict(row) for row in edge_rows]
    issues = lab_flow.validate_flow(nodes, edges)
    if issues:
        _record_validation(db, project_id, version, user, issues)
        db.commit()
        _raise_invalid(issues)
    _record_validation(db, project_id, version, user, [])
    submitted_at = utcnow()
    job = lab_flow.compile_job(
        project_id=project_id,
        version=version,
        nodes=nodes,
        edges=edges,
        actor_id=user.id,
        max_attempts=payload.max_attempts,
        budget_seconds=payload.budget_seconds,
        submitted_at=submitted_at,
    )
    deadline = submitted_at + timedelta(seconds=payload.budget_seconds)
    attempts: list[dict] = []
    stop_reason = "attempt_cap"
    final: dict = {"status": "unavailable", "code": lab_runner.RUNNER_UNAVAILABLE}
    for index in range(1, payload.max_attempts + 1):
        if utcnow() >= deadline:
            stop_reason = "budget_exhausted"
            break
        try:
            submission = lab_runner.get_runner().submit(job)
        except lab_runner.RunnerError:
            # The bridge could not accept the job; record the attempt as not submitted.
            attempts.append(
                {
                    "attempt": index,
                    "status": "unavailable",
                    "code": lab_runner.RUNNER_UNAVAILABLE,
                    "job_id": None,
                    "at": utcnow().isoformat(),
                }
            )
            final = {"status": "unavailable", "code": lab_runner.RUNNER_UNAVAILABLE}
            stop_reason = lab_runner.RUNNER_UNAVAILABLE
            break
        attempts.append(
            {
                "attempt": index,
                "status": submission.get("status"),
                "code": submission.get("code"),
                "job_id": submission.get("job_id"),
                "at": utcnow().isoformat(),
            }
        )
        final = submission
        state = submission.get("status")
        if state == "succeeded":
            stop_reason = "completed"
            break
        if state in {"failed", "cancelled"}:
            stop_reason = str(submission.get("code") or state)
            break
        if state == "unavailable":
            # Only an explicit unavailable answer stops the loop as unavailable. An accepted
            # job ("submitted"/"available"/"running") is not terminal, so keep trying within
            # the bounded attempt budget instead of pretending it was rejected.
            stop_reason = str(submission.get("code") or lab_runner.RUNNER_UNAVAILABLE)
            break
    loop = {
        "requested_attempts": payload.max_attempts,
        "stop_on_failure": True,
        "attempts": attempts,
        "stop_reason": stop_reason,
        "deadline": deadline.astimezone(UTC).isoformat(),
    }
    run = _new_run(
        db,
        project=project,
        version=version,
        user=user,
        mode="auto_loop",
        max_attempts=payload.max_attempts,
        budget_seconds=payload.budget_seconds,
        job=job,
        submission=final,
        loop=loop,
        attempt=max(1, len(attempts)),
        node_rows=node_rows,
    )
    db.commit()
    _headers(response)
    return _run_detail(db, run, version, node_rows, edge_rows)


@router.get("/runs", response_model=FlowRunPage)
def list_runs(
    project_id: uuid.UUID,
    response: Response,
    flow_version_id: uuid.UUID | None = None,
    offset: int = Query(0, ge=0, le=2_147_483_647),
    limit: int = Query(10, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FlowRunPage:
    require_project(db, user, project_id)
    _headers(response)
    query = select(ExperimentFlowRun).where(ExperimentFlowRun.project_id == project_id)
    if flow_version_id is not None:
        query = query.where(ExperimentFlowRun.flow_version_id == flow_version_id)
    rows = list(
        db.scalars(
            query.order_by(
                ExperimentFlowRun.created_at.desc(), ExperimentFlowRun.id.desc()
            )
            .offset(offset)
            .limit(limit + 1)
        )
    )
    versions = {
        row.id: row
        for row in db.scalars(
            select(ExperimentFlowVersion).where(
                ExperimentFlowVersion.id.in_({row.flow_version_id for row in rows})
            )
        )
    }
    items = [
        _run_summary(row, versions[row.flow_version_id])
        for row in rows[:limit]
        if row.flow_version_id in versions
    ]
    return FlowRunPage(items=items, has_more=len(rows) > limit)


@router.get("/runs/{run_id}", response_model=FlowRunOut)
def read_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FlowRunOut:
    require_project(db, user, project_id)
    run = _scoped_run(db, project_id, run_id)
    version, node_rows, edge_rows = _version_rows(db, project_id, run.flow_version_id)
    _headers(response)
    return _run_detail(db, run, version, node_rows, edge_rows)


def _check_event(event: NodeEventIn, node: ExperimentFlowRunNode) -> None:
    if event.status == "failed" and not (event.failure_reason or "").strip():
        raise ApiError(422, "flow_event_invalid", "failed events need a failure reason")
    if node.status in {"succeeded", "cancelled"}:
        raise ApiError(409, "flow_run_state", "this node has already finished")
    if node.status == "failed":
        raise ApiError(409, "flow_run_state", "failed nodes must be retried first")
    for value, limit in (
        (event.inputs, 16384),
        (event.outputs, 16384),
        (event.resources, 4096),
    ):
        if not lab_flow.bounded_json(value, limit):
            raise ApiError(422, "flow_event_bounds", "runner event data exceeds its limit")
    if node.attempt and event.attempt is not None and event.attempt < node.attempt:
        raise ApiError(409, "flow_run_state", "event belongs to an older attempt")


def _derive_run_status(run: ExperimentFlowRun, nodes: list[ExperimentFlowRunNode]) -> None:
    statuses = {node.status for node in nodes}
    if "running" in statuses:
        run.status = "running"
        run.finished_at = None
        return
    if "failed" in statuses:
        run.status = "failed"
        run.finished_at = run.finished_at or utcnow()
        return
    if statuses <= {"succeeded", "skipped", "cancelled"}:
        if statuses and statuses <= {"cancelled"}:
            run.status = "cancelled"
        else:
            run.status = "succeeded"
        run.finished_at = run.finished_at or utcnow()
        run.failure_reason = None
        return
    if "blocked" in statuses or "pending" in statuses:
        # Some work is waiting. Without an available runner this stays explicitly unavailable.
        run.status = "unavailable" if run.runner_status == "unavailable" else "running"
        run.finished_at = None
        if run.runner_status == "unavailable":
            run.failure_reason = (
                f"{run.runner_code}: the runner has not reported a completed run"
            )
        return
    run.finished_at = None


def _block_downstream(
    edges: list[dict],
    target_key: str,
    nodes_by_key: dict[str, ExperimentFlowRunNode],
    reason: str,
) -> None:
    for key in lab_flow.downstream_keys(edges, target_key):
        downstream = nodes_by_key.get(key)
        if downstream is None or downstream.status not in DOWNSTREAM_BLOCKABLE:
            continue
        downstream.status = "blocked"
        downstream.failure_reason = reason
        downstream.updated_at = utcnow()


@router.post("/runs/{run_id}/events", response_model=FlowRunOut)
def record_runner_events(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: EventBatchIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FlowRunOut:
    """Record events reported by an external runner. No event is fabricated locally."""
    require_writable_project(db, user, project_id)
    run = _scoped_run(db, project_id, run_id, lock=True)
    version, node_rows, edge_rows = _version_rows(db, project_id, run.flow_version_id)
    edges = [_edge_dict(row) for row in edge_rows]
    nodes = list(
        db.scalars(
            select(ExperimentFlowRunNode)
            .where(ExperimentFlowRunNode.run_id == run.id)
            .with_for_update()
        )
    )
    by_key = {node.node_key: node for node in nodes}
    first_event = True
    for event in payload.events:
        node = by_key.get(event.node_key)
        if node is None:
            raise ApiError(
                422,
                "flow_node_unknown",
                "the event names a node that is not part of this run",
                {"node_key": event.node_key},
            )
        _check_event(event, node)
        if first_event and run.started_at is None:
            run.started_at = utcnow()
            first_event = False
        node.status = event.status
        node.attempt = max(node.attempt, event.attempt or node.attempt or 1)
        node.inputs = event.inputs
        node.outputs = event.outputs
        node.resources = event.resources
        node.duration_ms = event.duration_ms
        node.failure_reason = event.failure_reason
        node.updated_at = utcnow()
        if event.status == "failed":
            _block_downstream(
                edges,
                node.node_key,
                by_key,
                f"blocked: upstream node {node.node_key} failed",
            )
    _derive_run_status(run, nodes)
    db.commit()
    _headers(response)
    return _run_detail(db, run, version, node_rows, edge_rows)


@router.post("/runs/{run_id}/retry", response_model=FlowRunOut)
def retry_failed_node(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: RetryIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FlowRunOut:
    """Retry one failed node; its downstream becomes blocked until a new event arrives."""
    require_writable_project(db, user, project_id)
    run = _scoped_run(db, project_id, run_id, lock=True)
    version, node_rows, edge_rows = _version_rows(db, project_id, run.flow_version_id)
    edges = [_edge_dict(row) for row in edge_rows]
    nodes = list(
        db.scalars(
            select(ExperimentFlowRunNode)
            .where(ExperimentFlowRunNode.run_id == run.id)
            .with_for_update()
        )
    )
    by_key = {node.node_key: node for node in nodes}
    node = by_key.get(payload.node_key)
    if node is None:
        raise ApiError(422, "flow_node_unknown", "this node is not part of the run")
    if node.status != "failed":
        raise ApiError(409, "flow_run_state", "only a failed node can be retried")
    if node.attempt >= run.max_attempts:
        raise ApiError(
            409,
            "flow_retry_limit",
            "this run has used all of its attempts",
            {"attempt": node.attempt, "max_attempts": run.max_attempts},
        )
    node.attempt += 1
    node.status = "pending"
    node.inputs = {}
    node.outputs = {}
    node.resources = {}
    node.duration_ms = None
    node.failure_reason = None
    node.updated_at = utcnow()
    _block_downstream(
        edges,
        node.node_key,
        by_key,
        f"blocked: upstream node {node.node_key} is being retried",
    )
    try:
        submission = lab_runner.get_runner().submit(run.compiled_job)
    except lab_runner.RunnerError as exc:
        # The retry was recorded, but the bridge could not accept the submission. Keep the
        # attempt and its blocked downstream visible as an unavailable run, then report the
        # infrastructure failure explicitly instead of a generic 500.
        run.runner_status = "unavailable"
        run.runner_code = "runner_error"
        run.failure_reason = "runner_error: the retry was recorded but not submitted"
        run.finished_at = None
        _derive_run_status(run, nodes)
        db.commit()
        raise ApiError(
            502, "runner_error", "the experiment runner did not accept the retry"
        ) from exc
    if submission.get("status") == "unavailable":
        run.runner_status = "unavailable"
        run.runner_code = str(submission.get("code") or lab_runner.RUNNER_UNAVAILABLE)
        run.status = "unavailable"
        run.failure_reason = (
            f"{run.runner_code}: the retry was recorded but not submitted"
        )
    else:
        run.runner_status = "available"
        run.runner_code = str(submission.get("code") or "")
        run.status = "queued"
        run.failure_reason = None
    run.finished_at = None
    _derive_run_status(run, nodes)
    db.commit()
    _headers(response)
    return _run_detail(db, run, version, node_rows, edge_rows)
