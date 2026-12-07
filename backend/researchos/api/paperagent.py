"""External PaperAgent autonomous-research runs (specs/paperagent-integration.md).

The API binds a run to a project, submits real uploads/questions to the separately deployed
service, reports only observed state, and imports only bytes actually returned by that service.
When the service is unconfigured or unreachable the answer is an explicit unavailable/failure
state; no paper text, file or task is invented.
"""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from datetime import UTC
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session, undefer

from researchos import paperagent
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    PaperAgentOutput,
    PaperAgentRun,
    ResearchQuestion,
    Task,
    User,
    utcnow,
)
from researchos.schemas import (
    PaperAgentAttachmentOut,
    PaperAgentExperimentsOut,
    PaperAgentFileOut,
    PaperAgentImportIn,
    PaperAgentImportOut,
    PaperAgentOutputOut,
    PaperAgentOutputsOut,
    PaperAgentRunIn,
    PaperAgentRunOut,
    PaperAgentRunPage,
    PaperAgentStatusOut,
    PaperAgentTemplateOut,
    PaperAgentTemplatesOut,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/paperagent", tags=["paperagent"])
PRIVATE = "private, no-store"
RUN_PAGE_LIMIT = 100
UPSTREAM_COMMIT = paperagent.UPSTREAM_COMMIT
TERMINAL = {"completed", "failed", "paused", "unavailable"}
MAX_TEMPLATES = 200
MAX_EXPERIMENT_ITEMS = 100


def _utc(value):
    return value.astimezone(UTC) if value is not None else None


def _headers(response: Response) -> None:
    response.headers["Cache-Control"] = PRIVATE


def _run(db: Session, project_id: uuid.UUID, run_id: uuid.UUID, *, lock: bool = False):
    query = select(PaperAgentRun).where(
        PaperAgentRun.project_id == project_id, PaperAgentRun.id == run_id
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise not_found("paperagent run")
    return row


def _validate_references(db: Session, project_id: uuid.UUID, payload: PaperAgentRunIn) -> None:
    if payload.manuscript_question_id is not None:
        question = db.scalar(
            select(ResearchQuestion.id).where(
                ResearchQuestion.id == payload.manuscript_question_id,
                ResearchQuestion.project_id == project_id,
            )
        )
        if question is None:
            raise not_found("research question")
    if payload.task_id is not None:
        task = db.scalar(
            select(Task.id).where(Task.id == payload.task_id, Task.project_id == project_id)
        )
        if task is None:
            raise not_found("task")


def _decode_attachments(
    settings: Settings, payload: PaperAgentRunIn
) -> tuple[list[dict[str, Any]], list[tuple[str, bytes]]]:
    if len(payload.attachments) > settings.paperagent_attachments_max_files:
        raise ApiError(
            422,
            "paperagent_attachment_invalid",
            f"at most {settings.paperagent_attachments_max_files} attachments are allowed",
        )
    seen: set[str] = set()
    total = 0
    metadata: list[dict[str, Any]] = []
    blobs: list[tuple[str, bytes]] = []
    for item in payload.attachments:
        name = item.filename.strip()
        if name in seen:
            raise ApiError(
                422,
                "paperagent_attachment_invalid",
                f"duplicate attachment filename {name!r}",
            )
        try:
            content = base64.b64decode(item.content_base64, validate=True)
        except (ValueError, TypeError) as exc:
            raise ApiError(
                422, "paperagent_attachment_invalid", "attachment is not valid base64"
            ) from exc
        if len(content) > settings.paperagent_attachment_max_bytes:
            raise ApiError(
                422,
                "paperagent_attachment_invalid",
                f"attachment {name!r} exceeds the per-file size limit",
            )
        total += len(content)
        if total > settings.paperagent_attachments_max_total_bytes:
            raise ApiError(
                422,
                "paperagent_attachment_invalid",
                "attachments exceed the total size limit",
            )
        seen.add(name)
        metadata.append(
            {
                "filename": name[:255],
                "sha256": hashlib.sha256(content).hexdigest(),
                "size_bytes": len(content),
            }
        )
        blobs.append((name[:255], content))
    return metadata, blobs


def _apply_task_status(row: PaperAgentRun, task: dict[str, Any]) -> None:
    status = task.get("status")
    if status == "pending":
        row.status = "running"
    elif status == "running":
        row.status = "running"
    elif status == "completed":
        row.status = "completed"
    elif status == "failed":
        row.status = "failed"
        row.error_code = "paperagent_task_failed"
        error = str(task.get("error") or "").strip()
        row.error_message = (error or "PaperAgent reported a failed task")[:500]
    elif status == "cancelled":
        row.status = "paused"


def _persist_failure(db: Session, row: PaperAgentRun, exc: paperagent.PaperAgentError) -> None:
    row.status = "unavailable" if exc.code == "paperagent_unreachable" else "failed"
    row.error_code = exc.code[:64]
    row.error_message = exc.message[:500]
    row.last_seen_at = utcnow()
    db.commit()


def _failure(exc: paperagent.PaperAgentError, run_id: uuid.UUID | None = None) -> ApiError:
    if exc.code == "paperagent_unreachable":
        status = 503
    elif exc.code == "paperagent_attachment_exists":
        status = 409
    elif exc.code in {
        "paperagent_message_rejected",
        "paperagent_setup_rejected",
        "paperagent_work_rejected",
    }:
        status = 422
    elif exc.code == "paperagent_template_not_found":
        status = 404
    elif exc.code == "paperagent_template_forbidden":
        status = 403
    elif exc.upstream_status == 409:
        status = 409
    else:
        status = 502
    details: dict[str, Any] = {}
    if exc.upstream_status is not None:
        details["upstream_status"] = exc.upstream_status
    if run_id is not None:
        details["run_id"] = str(run_id)
    return ApiError(status, exc.code, exc.message, details)


def _attachment_rows(row: PaperAgentRun) -> list[PaperAgentAttachmentOut]:
    rows: list[PaperAgentAttachmentOut] = []
    for item in row.attachments or []:
        if not isinstance(item, dict):
            continue
        try:
            rows.append(
                PaperAgentAttachmentOut(
                    filename=str(item["filename"]),
                    sha256=str(item["sha256"]),
                    size_bytes=int(item["size_bytes"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def _run_out(
    row: PaperAgentRun,
    *,
    reachable: bool | None = None,
    task: dict[str, Any] | None = None,
    research: dict[str, Any] | None = None,
    reply: str | None = None,
) -> PaperAgentRunOut:
    return PaperAgentRunOut(
        id=row.id,
        project_id=row.project_id,
        external_work_id=row.external_work_id,
        title=row.title,
        question=row.question,
        manuscript_question_id=row.manuscript_question_id,
        task_id=row.task_id,
        status=row.status,
        upstream_commit=row.upstream_commit,
        attachments=_attachment_rows(row),
        last_seen_at=_utc(row.last_seen_at),
        error_code=row.error_code,
        error_message=row.error_message,
        created_at=_utc(row.created_at),
        updated_at=_utc(row.updated_at),
        reachable=reachable,
        task=task,
        research=research,
        reply=reply,
    )


MAX_REPLY_CHARS = 20_000


def _latest_reply(history: dict[str, Any]) -> str | None:
    """Return the last non-empty assistant message without inventing text."""
    messages = history.get("messages")
    if not isinstance(messages, list):
        return None
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content[:MAX_REPLY_CHARS]
    return None


def _output_out(row: PaperAgentOutput) -> PaperAgentOutputOut:
    return PaperAgentOutputOut(
        id=row.id,
        filename=row.filename,
        path=row.path,
        kind=row.kind,
        sha256=row.sha256,
        size_bytes=row.size_bytes,
        source_modified_at=row.source_modified_at,
        created_at=_utc(row.created_at),
    )


def _imported(db: Session, run_id: uuid.UUID) -> list[PaperAgentOutput]:
    return list(
        db.scalars(
            select(PaperAgentOutput)
            .where(PaperAgentOutput.run_id == run_id)
            .order_by(PaperAgentOutput.created_at, PaperAgentOutput.id)
        )
    )


def _safe_path(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    path = value.strip()
    if (
        not path
        or len(path) > 500
        or path.startswith("/")
        or "\\" in path
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
        or any(part in {"", ".", ".."} for part in path.split("/"))
    ):
        return None
    first = path.split("/", 1)[0]
    if first in {"attachment", "template", ".system"}:
        return None
    return path


def _paper_has_content(payload: dict[str, Any]) -> bool:
    sections = payload.get("sections")
    if not isinstance(sections, list):
        return False
    for section in sections:
        if not isinstance(section, dict):
            continue
        for key in ("text", "content"):
            value = section.get(key)
            if isinstance(value, str) and value.strip():
                return True
    return False


@router.get("/status", response_model=PaperAgentStatusOut)
def status(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperAgentStatusOut:
    require_project(db, user, project_id)
    _headers(response)
    is_configured = paperagent.configured(settings)
    return PaperAgentStatusOut(
        configured=is_configured,
        enabled=is_configured,
        credentials_configured=paperagent.credentials_configured(settings),
        base_url_configured=bool(settings.paperagent_base_url.strip()),
        upstream_commit=UPSTREAM_COMMIT,
        message=(
            "PaperAgent is configured as an external service."
            if is_configured
            else "PaperAgent is not configured; no run can be started."
        ),
    )


def _template_out(raw: Any) -> PaperAgentTemplateOut | None:
    if not isinstance(raw, dict):
        return None
    identifier = raw.get("id")
    if not isinstance(identifier, int) or isinstance(identifier, bool) or identifier < 1:
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        return None

    def _text(key: str) -> str | None:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:500]
        return None

    output_format = raw.get("output_format")
    return PaperAgentTemplateOut(
        id=identifier,
        name=name.strip()[:200],
        description=_text("description"),
        category=_text("category"),
        output_format=(
            output_format.strip()[:32]
            if isinstance(output_format, str) and output_format.strip()
            else "markdown"
        ),
        is_public=raw.get("is_public") is True,
    )


@router.get("/templates", response_model=PaperAgentTemplatesOut)
def list_templates(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperAgentTemplatesOut:
    """Templates visible to the configured PaperAgent account: its own plus public ones."""
    require_project(db, user, project_id)
    _headers(response)
    if not paperagent.configured(settings):
        return PaperAgentTemplatesOut(
            configured=False,
            upstream_available=False,
            error_code="paperagent_not_configured",
            error_message="PaperAgent is not configured",
        )
    client = paperagent.PaperAgentClient(settings)
    try:
        own = client.templates()
        public = client.public_templates()
    except paperagent.PaperAgentError as exc:
        return PaperAgentTemplatesOut(
            configured=True,
            upstream_available=False,
            error_code=exc.code,
            error_message=exc.message,
        )
    items: list[PaperAgentTemplateOut] = []
    seen: set[int] = set()
    for raw in [*own, *public]:
        item = _template_out(raw)
        if item is None or item.id in seen:
            continue
        seen.add(item.id)
        items.append(item)
        if len(items) >= MAX_TEMPLATES:
            break
    return PaperAgentTemplatesOut(configured=True, upstream_available=True, items=items)


@router.post("/runs", response_model=PaperAgentRunOut, status_code=201)
def start_run(
    project_id: uuid.UUID,
    payload: PaperAgentRunIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperAgentRunOut:
    project = require_writable_project(db, user, project_id)
    _headers(response)
    if not paperagent.configured(settings):
        raise ApiError(
            503,
            "paperagent_not_configured",
            "PaperAgent is not configured; set PAPERAGENT_BASE_URL and credentials",
        )
    _validate_references(db, project.id, payload)
    metadata, blobs = _decode_attachments(settings, payload)
    title = payload.title or payload.question[:80]
    row = PaperAgentRun(
        project_id=project.id,
        created_by=user.id,
        title=title,
        question=payload.question,
        manuscript_question_id=payload.manuscript_question_id,
        task_id=payload.task_id,
        status="starting",
        upstream_commit=UPSTREAM_COMMIT,
        attachments=metadata,
    )
    db.add(row)
    # Persist the attempt before the external call so a timeout still leaves explicit evidence.
    db.commit()

    client = paperagent.PaperAgentClient(settings)
    try:
        work = client.create_work(
            title,
            description=payload.question,
            template_id=payload.template_id,
            output_mode=payload.output_mode,
        )
        work_id = str(work["work_id"])
        row.external_work_id = work_id
        db.commit()
        # Upstream refuses research-setup once a graph checkpoint exists, so apply it before
        # uploading attachments and submitting the first turn.
        if payload.setup is not None:
            client.research_setup(work_id, payload.setup.model_dump())
        for filename, content in blobs:
            client.upload_attachment(work_id, filename, content)
        client.send_problem(work_id, payload.question)
        task = client.poll_started(work_id)
        _apply_task_status(row, task)
        if row.status not in {"running", "completed", "failed", "paused"}:
            row.status = "running"
        row.last_seen_at = utcnow()
        db.commit()
    except paperagent.PaperAgentError as exc:
        _persist_failure(db, row, exc)
        raise _failure(exc, row.id) from exc
    except Exception as exc:
        # A client bug must not leave the run stuck in "starting"; persist bounded evidence.
        row.status = "failed"
        row.error_code = "paperagent_internal_error"
        row.error_message = type(exc).__name__[:500]
        row.last_seen_at = utcnow()
        db.commit()
        raise ApiError(
            502,
            "paperagent_internal_error",
            "unexpected PaperAgent client failure",
            {"run_id": str(row.id)},
        ) from exc

    return _run_out(row, reachable=True, task=task)


@router.get("/runs", response_model=PaperAgentRunPage)
def list_runs(
    project_id: uuid.UUID,
    response: Response,
    offset: int = Query(default=0, ge=0, le=2147483647),
    limit: int = Query(default=20, ge=1, le=RUN_PAGE_LIMIT),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PaperAgentRunPage:
    require_project(db, user, project_id)
    _headers(response)
    rows = db.scalars(
        select(PaperAgentRun)
        .where(PaperAgentRun.project_id == project_id)
        .order_by(PaperAgentRun.created_at.desc(), PaperAgentRun.id.desc())
        .limit(limit)
        .offset(offset)
    )
    total = db.scalar(
        select(func.count())
        .select_from(PaperAgentRun)
        .where(PaperAgentRun.project_id == project_id)
    )
    return PaperAgentRunPage(items=[_run_out(row) for row in rows], total=total or 0)


@router.get("/runs/{run_id}", response_model=PaperAgentRunOut)
def get_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperAgentRunOut:
    require_project(db, user, project_id)
    _headers(response)
    row = _run(db, project_id, run_id)
    if not paperagent.configured(settings):
        return _run_out(row, reachable=False).model_copy(
            update={"error_code": row.error_code or "paperagent_not_configured"}
        )
    if not row.external_work_id:
        return _run_out(row, reachable=None)

    client = paperagent.PaperAgentClient(settings)
    task: dict[str, Any] | None = None
    research: dict[str, Any] | None = None
    reply: str | None = None
    reachable = True
    try:
        task = client.task_status(row.external_work_id)
        _apply_task_status(row, task)
        if task.get("status") in {"pending", "running", "completed"}:
            try:
                research = client.research(row.external_work_id)
            except paperagent.PaperAgentError:
                research = None
        # The upstream task slot is process-local and can report ``none`` after a restart,
        # while the chat history still holds the agent's real final text. Read it regardless
        # of the task status; the history endpoint is the durable record.
        try:
            reply = _latest_reply(client.history(row.external_work_id))
        except paperagent.PaperAgentError:
            # A history read is supplementary: task status and files stay authoritative.
            reply = None
        row.last_seen_at = utcnow()
        db.commit()
    except paperagent.PaperAgentError as exc:
        row.error_code = exc.code[:64]
        row.error_message = exc.message[:500]
        row.last_seen_at = utcnow()
        db.commit()
        reachable = False
    return _run_out(row, reachable=reachable, task=task, research=research, reply=reply)


@router.get("/runs/{run_id}/outputs", response_model=PaperAgentOutputsOut)
def list_outputs(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperAgentOutputsOut:
    require_project(db, user, project_id)
    _headers(response)
    row = _run(db, project_id, run_id)
    imported = [_output_out(item) for item in _imported(db, run_id)]
    if not paperagent.configured(settings):
        return PaperAgentOutputsOut(
            run_id=row.id,
            upstream_available=False,
            error_code="paperagent_not_configured",
            error_message="PaperAgent is not configured",
            imported=imported,
        )
    if not row.external_work_id:
        return PaperAgentOutputsOut(
            run_id=row.id,
            upstream_available=False,
            error_code="paperagent_not_started",
            error_message="no external work was created for this run",
            imported=imported,
        )
    client = paperagent.PaperAgentClient(settings)
    try:
        files = client.list_files(row.external_work_id)
    except paperagent.PaperAgentError as exc:
        row.error_code = exc.code[:64]
        row.error_message = exc.message[:500]
        db.commit()
        return PaperAgentOutputsOut(
            run_id=row.id,
            upstream_available=False,
            error_code=exc.code,
            error_message=exc.message,
            imported=imported,
        )
    hashes = {item.path: item.sha256 for item in _imported(db, run_id)}
    items: list[PaperAgentFileOut] = []
    for entry in files:
        path = _safe_path(entry.get("path"))
        if path is None:
            continue
        items.append(
            PaperAgentFileOut(
                path=path,
                name=str(entry.get("name") or path.rsplit("/", 1)[-1])[:255],
                size_bytes=max(0, int(entry.get("size_bytes") or 0)),
                modified=(
                    float(entry["modified"])
                    if isinstance(entry.get("modified"), (int, float))
                    else None
                ),
                category=str(entry.get("category") or "outputs"),
                imported=path in hashes,
                sha256=hashes.get(path),
            )
        )
    return PaperAgentOutputsOut(
        run_id=row.id, upstream_available=True, files=items, imported=imported
    )


@router.get("/runs/{run_id}/experiments", response_model=PaperAgentExperimentsOut)
def list_experiments(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperAgentExperimentsOut:
    """Experiment policy and comparison history as reported by the external service."""
    require_project(db, user, project_id)
    _headers(response)
    row = _run(db, project_id, run_id)
    if not paperagent.configured(settings):
        return PaperAgentExperimentsOut(
            run_id=row.id,
            upstream_available=False,
            error_code="paperagent_not_configured",
            error_message="PaperAgent is not configured",
        )
    if not row.external_work_id:
        return PaperAgentExperimentsOut(
            run_id=row.id,
            upstream_available=False,
            error_code="paperagent_not_started",
            error_message="no external work was created for this run",
        )
    client = paperagent.PaperAgentClient(settings)
    try:
        payload = client.experiments(row.external_work_id)
    except paperagent.PaperAgentError as exc:
        row.error_code = exc.code[:64]
        row.error_message = exc.message[:500]
        db.commit()
        return PaperAgentExperimentsOut(
            run_id=row.id,
            upstream_available=False,
            error_code=exc.code,
            error_message=exc.message,
        )
    policy = payload.get("policy")
    files = payload.get("files")
    comparisons = payload.get("comparisons")
    return PaperAgentExperimentsOut(
        run_id=row.id,
        upstream_available=True,
        policy=policy if isinstance(policy, dict) else {},
        files=(
            [item for item in files if isinstance(item, dict)][:MAX_EXPERIMENT_ITEMS]
            if isinstance(files, list)
            else []
        ),
        comparisons=(
            [item for item in comparisons if isinstance(item, dict)][:MAX_EXPERIMENT_ITEMS]
            if isinstance(comparisons, list)
            else []
        ),
    )


@router.post("/runs/{run_id}/import", response_model=PaperAgentImportOut)
def import_outputs(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: PaperAgentImportIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperAgentImportOut:
    require_writable_project(db, user, project_id)
    _headers(response)
    if not paperagent.configured(settings):
        raise ApiError(503, "paperagent_not_configured", "PaperAgent is not configured")
    row = _run(db, project_id, run_id, lock=True)
    if not row.external_work_id:
        raise ApiError(409, "paperagent_not_started", "no external work was created for this run")
    client = paperagent.PaperAgentClient(settings)
    try:
        files = client.list_files(row.external_work_id)
    except paperagent.PaperAgentError as exc:
        row.error_code = exc.code[:64]
        row.error_message = exc.message[:500]
        db.commit()
        raise _failure(exc, row.id) from exc

    available: dict[str, dict[str, Any]] = {}
    for entry in files:
        path = _safe_path(entry.get("path"))
        if path is None or str(entry.get("category") or "") == "attachments":
            continue
        available[path] = entry
    if payload.paths is not None:
        missing = [path for path in payload.paths if path not in available]
        if missing:
            raise ApiError(
                404,
                "paperagent_output_not_found",
                "one or more selected files are not present in the PaperAgent workspace",
                {"paths": missing[:20]},
            )
        selected = [available[path] for path in payload.paths]
    else:
        selected = list(available.values())

    if len(selected) > settings.paperagent_output_max_files:
        raise ApiError(
            413,
            "paperagent_import_too_large",
            f"at most {settings.paperagent_output_max_files} files can be imported at once",
        )
    downloaded: list[tuple[str, dict[str, Any], bytes, float | None]] = []
    total = 0
    empty_files = 0
    for entry in selected:
        path = _safe_path(entry.get("path"))
        assert path is not None
        try:
            content = client.download(
                row.external_work_id, path, settings.paperagent_output_max_bytes
            )
        except paperagent.PaperAgentError as exc:
            row.error_code = exc.code[:64]
            row.error_message = exc.message[:500]
            db.commit()
            raise _failure(exc, row.id) from exc
        if not content:
            # Upstream creates placeholders (for example an empty ``paper.md``) before the
            # agent writes anything. Importing them would look like a successful result.
            empty_files += 1
            continue
        total += len(content)
        if total > settings.paperagent_import_max_total_bytes:
            raise ApiError(
                413,
                "paperagent_import_too_large",
                "selected outputs exceed the total import size limit",
            )
        modified = entry.get("modified")
        downloaded.append(
            (
                path,
                entry,
                content,
                float(modified) if isinstance(modified, (int, float)) else None,
            )
        )

    paper_entry: tuple[str, str, bytes] | None = None
    if payload.include_paper:
        try:
            document = client.paper(row.external_work_id)
        except paperagent.PaperAgentError as exc:
            row.error_code = exc.code[:64]
            row.error_message = exc.message[:500]
            db.commit()
            raise _failure(exc, row.id) from exc
        if _paper_has_content(document):
            body = json.dumps(document, ensure_ascii=False, sort_keys=True).encode("utf-8")
            if len(body) > settings.paperagent_output_max_bytes:
                raise ApiError(
                    413,
                    "paperagent_import_too_large",
                    "the generated paper document exceeds the import size limit",
                )
            paper_entry = ("paper/document.json", "paper.json", body)

    if not downloaded and paper_entry is None:
        raise ApiError(
            409,
            "paperagent_no_outputs",
            (
                "PaperAgent has no non-empty files or generated paper to import"
                if empty_files
                else "PaperAgent has no files or generated paper to import"
            ),
            {"empty_files": empty_files} if empty_files else None,
        )

    existing = {item.path for item in _imported(db, run_id)}
    skipped = 0
    created: list[PaperAgentOutput] = []
    for path, entry, content, modified in downloaded:
        if path in existing:
            skipped += 1
            continue
        output = PaperAgentOutput(
            run_id=row.id,
            project_id=project_id,
            imported_by=user.id,
            filename=str(entry.get("name") or path.rsplit("/", 1)[-1])[:255],
            path=path,
            kind="file",
            sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            source_modified_at=modified,
            content=content,
        )
        db.add(output)
        created.append(output)
        existing.add(path)
    if paper_entry is not None:
        path, filename, content = paper_entry
        if path in existing:
            skipped += 1
        else:
            output = PaperAgentOutput(
                run_id=row.id,
                project_id=project_id,
                imported_by=user.id,
                filename=filename,
                path=path,
                kind="paper",
                sha256=hashlib.sha256(content).hexdigest(),
                size_bytes=len(content),
                source_modified_at=None,
                content=content,
            )
            db.add(output)
            created.append(output)
    db.commit()
    return PaperAgentImportOut(
        run_id=row.id,
        imported=[_output_out(item) for item in created],
        skipped_existing=skipped,
    )


@router.post("/runs/{run_id}/pause", response_model=PaperAgentRunOut)
def pause_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaperAgentRunOut:
    require_writable_project(db, user, project_id)
    _headers(response)
    if not paperagent.configured(settings):
        raise ApiError(503, "paperagent_not_configured", "PaperAgent is not configured")
    row = _run(db, project_id, run_id, lock=True)
    if row.status in TERMINAL:
        raise ApiError(409, "paperagent_run_finished", "this PaperAgent run has already finished")
    if not row.external_work_id:
        raise ApiError(409, "paperagent_not_started", "no external work was created for this run")
    client = paperagent.PaperAgentClient(settings)
    try:
        payload = client.pause(row.external_work_id)
    except paperagent.PaperAgentError as exc:
        row.error_code = exc.code[:64]
        row.error_message = exc.message[:500]
        db.commit()
        raise _failure(exc, row.id) from exc
    upstream_status = payload.get("work_status")
    if upstream_status not in {"paused", "cancelled"}:
        row.error_code = "paperagent_pause_ineffective"
        row.error_message = "PaperAgent did not pause the task"
        db.commit()
        raise ApiError(
            409,
            "paperagent_pause_ineffective",
            "PaperAgent did not pause the task",
            {"upstream_work_status": upstream_status},
        )
    row.status = "paused"
    row.last_seen_at = utcnow()
    db.commit()
    return _run_out(row, reachable=True, task={"work_status": upstream_status})


@router.get("/runs/{run_id}/outputs/{output_id}/download")
def download_output(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    output_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    _run(db, project_id, run_id)
    row = db.scalar(
        select(PaperAgentOutput)
        .where(
            PaperAgentOutput.id == output_id,
            PaperAgentOutput.run_id == run_id,
            PaperAgentOutput.project_id == project_id,
        )
        .options(undefer(PaperAgentOutput.content))
    )
    if row is None:
        raise not_found("paperagent output")
    response = Response(content=row.content, media_type="application/octet-stream")
    response.headers["Cache-Control"] = PRIVATE
    response.headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(row.filename)
    return response
