"""Transactional persistence for a future execution engine; no tasks are dispatched here."""

import hashlib
import uuid
from typing import Literal

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from researchos.errors import ApiError, not_found
from researchos.models import (
    AgentExecution,
    ArtifactVersion,
    Paper,
    PaperBlock,
    PaperVersion,
    ResearchEvidence,
    Task,
    User,
    utcnow,
)
from researchos.security import require_writable_project

EvidenceStatus = Literal["current", "superseded_version", "superseded_parse", "missing"]
MAX_EVIDENCE = 200
MAX_ARTIFACTS = 32
MAX_ARTIFACT_BYTES = 128 * 1024
TRANSITIONS = {
    "queued": {"running", "cancelled"},
    "running": {"succeeded", "failed", "cancelled"},
}


def create_execution(
    db: Session,
    user: User,
    project_id: uuid.UUID,
    *,
    workflow: str,
    workflow_version: str,
    agent_role: str,
    input_bytes: bytes,
    step_budget: int,
    task_id: uuid.UUID | None = None,
) -> AgentExecution:
    require_writable_project(db, user, project_id)
    if (
        task_id is not None
        and db.scalar(
            select(Task.id)
            .where(Task.id == task_id, Task.project_id == project_id)
            .with_for_update()
        )
        is None
    ):
        raise not_found("task")
    for value, limit in ((workflow, 100), (workflow_version, 64), (agent_role, 64)):
        if not value.strip() or len(value) > limit or "\x00" in value:
            raise ApiError(422, "invalid_execution", "invalid execution metadata")
    if not 1 <= step_budget <= 100:
        raise ApiError(422, "invalid_execution", "step budget must be between 1 and 100")
    run = AgentExecution(
        project_id=project_id,
        task_id=task_id,
        created_by=user.id,
        workflow=workflow,
        workflow_version=workflow_version,
        agent_role=agent_role,
        input_sha256=hashlib.sha256(input_bytes).hexdigest(),
        step_budget=step_budget,
    )
    db.add(run)
    db.flush()
    return run


def get_execution(
    db: Session, project_id: uuid.UUID, execution_id: uuid.UUID, *, lock: bool = False
) -> AgentExecution:
    query = select(AgentExecution).where(
        AgentExecution.project_id == project_id, AgentExecution.id == execution_id
    )
    # Refresh an already loaded object after obtaining the lock, so it cannot carry stale state.
    if lock:
        db.flush()
        query = query.with_for_update().execution_options(populate_existing=True)
    run = db.scalar(query)
    if run is None:
        raise not_found("agent execution")
    return run


def _writable_execution(
    db: Session, user: User, project_id: uuid.UUID, execution_id: uuid.UUID
) -> AgentExecution:
    require_writable_project(db, user, project_id)
    run = get_execution(db, project_id, execution_id, lock=True)
    if run.created_by != user.id:
        raise ApiError(403, "forbidden", "only the execution creator may write its records")
    return run


def transition(
    db: Session, user: User, project_id: uuid.UUID, execution_id: uuid.UUID, status: str
) -> AgentExecution:
    run = _writable_execution(db, user, project_id, execution_id)
    if status not in TRANSITIONS.get(run.status, set()):
        raise ApiError(409, "execution_state_conflict", "invalid execution state transition")
    run.status = status
    if status == "running":
        run.started_at = utcnow()
    else:
        run.finished_at = utcnow()
    db.flush()
    return run


def _require_running(
    db: Session, user: User, project_id: uuid.UUID, execution_id: uuid.UUID
) -> None:
    if _writable_execution(db, user, project_id, execution_id).status != "running":
        raise ApiError(409, "execution_state_conflict", "execution is not running")


def record_evidence(
    db: Session, user: User, project_id: uuid.UUID, execution_id: uuid.UUID, block_id: uuid.UUID
) -> ResearchEvidence:
    _require_running(db, user, project_id, execution_id)
    source = db.execute(
        select(PaperBlock, PaperVersion.paper_id)
        .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
        .join(Paper, Paper.id == PaperVersion.paper_id)
        .where(
            PaperBlock.id == block_id,
            PaperBlock.project_id == project_id,
            PaperVersion.project_id == project_id,
            Paper.project_id == project_id,
            Paper.current_version_id == PaperVersion.id,
            PaperVersion.current_parse_job_id == PaperBlock.parse_job_id,
        )
    ).one_or_none()
    if source is None:
        raise not_found("current source block")
    previous = db.scalar(
        select(ResearchEvidence).where(
            ResearchEvidence.execution_id == execution_id, ResearchEvidence.block_id == block_id
        )
    )
    if previous is not None:
        return previous
    count = db.scalar(
        select(func.count())
        .select_from(ResearchEvidence)
        .where(ResearchEvidence.execution_id == execution_id)
    )
    if count is not None and count >= MAX_EVIDENCE:
        raise ApiError(409, "execution_limit", "evidence limit reached")
    block, paper_id = source
    row = ResearchEvidence(
        execution_id=execution_id,
        paper_id=paper_id,
        paper_version_id=block.paper_version_id,
        parse_job_id=block.parse_job_id,
        block_id=block.id,
        page_no=block.page_no,
        bbox=block.bbox,
        content_hash=block.content_hash,
    )
    db.add(row)
    db.flush()
    return row


def list_evidence(
    db: Session, run: AgentExecution
) -> list[tuple[ResearchEvidence, EvidenceStatus]]:
    """Resolve provenance, never redirecting old evidence to a newer block."""
    rows = db.execute(
        select(
            ResearchEvidence,
            Paper.current_version_id,
            PaperVersion.current_parse_job_id,
            PaperBlock.id,
        )
        .outerjoin(
            Paper, and_(Paper.id == ResearchEvidence.paper_id, Paper.project_id == run.project_id)
        )
        .outerjoin(
            PaperVersion,
            and_(
                PaperVersion.id == ResearchEvidence.paper_version_id,
                PaperVersion.paper_id == Paper.id,
                PaperVersion.project_id == run.project_id,
            ),
        )
        .outerjoin(
            PaperBlock,
            and_(
                PaperBlock.id == ResearchEvidence.block_id,
                PaperBlock.paper_version_id == PaperVersion.id,
                PaperBlock.project_id == run.project_id,
                PaperBlock.parse_job_id == ResearchEvidence.parse_job_id,
                PaperBlock.content_hash == ResearchEvidence.content_hash,
            ),
        )
        .where(ResearchEvidence.execution_id == run.id)
        .order_by(ResearchEvidence.created_at, ResearchEvidence.id)
    )
    result: list[tuple[ResearchEvidence, EvidenceStatus]] = []
    for evidence, current_version, current_parse, block in rows:
        status: EvidenceStatus
        if block is None or current_version is None or current_parse is None:
            status = "missing"
        elif evidence.paper_version_id != current_version:
            status = "superseded_version"
        elif evidence.parse_job_id != current_parse:
            status = "superseded_parse"
        else:
            status = "current"
        result.append((evidence, status))
    return result


def publish_artifact(
    db: Session,
    user: User,
    project_id: uuid.UUID,
    execution_id: uuid.UUID,
    *,
    text: str,
    media_type: Literal["text/plain", "text/markdown"] = "text/plain",
    artifact_id: uuid.UUID | None = None,
) -> ArtifactVersion:
    _require_running(db, user, project_id, execution_id)
    try:
        content = text.encode("utf-8")
    except UnicodeError as exc:
        raise ApiError(422, "invalid_artifact", "artifact must be valid UTF-8 text") from exc
    if not 1 <= len(content) <= MAX_ARTIFACT_BYTES or media_type not in (
        "text/plain",
        "text/markdown",
    ):
        raise ApiError(422, "invalid_artifact", "invalid artifact type or size")
    scope = ArtifactVersion.execution_id == execution_id
    number = 1
    if artifact_id is not None:
        latest = db.scalar(
            select(func.max(ArtifactVersion.version_no)).where(
                scope, ArtifactVersion.artifact_id == artifact_id
            )
        )
        if latest is None:
            raise not_found("artifact")
        number = latest + 1
    count = db.scalar(select(func.count()).select_from(ArtifactVersion).where(scope))
    if count is not None and count >= MAX_ARTIFACTS:
        raise ApiError(409, "execution_limit", "artifact version limit reached")
    row = ArtifactVersion(
        execution_id=execution_id,
        artifact_id=artifact_id or uuid.uuid4(),
        version_no=number,
        media_type=media_type,
        sha256=hashlib.sha256(content).hexdigest(),
        content=content,
    )
    db.add(row)
    db.flush()
    return row
