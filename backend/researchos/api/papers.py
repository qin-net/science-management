"""PDF import, versions, located blocks and parse-job control."""

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import case, delete, func, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from researchos import bibliography, citations, events, ocr, reading, storage
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.jobs import PARSE_KIND, enqueue_parse
from researchos.literature import sources as literature_sources
from researchos.literature.ids import normalize_arxiv_id, normalize_doi
from researchos.literature.parsers import parse_crossref_work
from researchos.literature.types import BadResponse
from researchos.models import (
    ACTIVE_JOB_STATUSES,
    BlockTranslation,
    Job,
    Note,
    Paper,
    PaperBlock,
    PaperVersion,
    Project,
    StorageCleanup,
    Task,
    User,
    WorkerHeartbeat,
)
from researchos.parsers.registry import docling_status
from researchos.schemas import (
    BlockOut,
    BlocksPage,
    FigureOut,
    FiguresOut,
    JobOut,
    PaperOut,
    PaperPatch,
    PapersPage,
    PaperStructure,
    PaperStructureItem,
    SelectionGeometry,
    SelectionGeometryItem,
    VersionOut,
    VersionReadingPatch,
    VersionReadingState,
)
from researchos.security import (
    current_user,
    require_capability_project,
    require_project,
    require_run_project,
    require_writable_project,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects/{project_id}", tags=["papers"])

STATUSES = "^(queued|running|succeeded|failed|cancelled)$"
STRUCTURE_LIMIT = 300
DOI_TIMEOUT_SECONDS = 5.0
_TITLE_NOISE = re.compile(r"[^0-9a-z一-鿿]+", re.IGNORECASE)


class OcrBoxOut(BaseModel):
    text: str
    confidence: float
    # [x0, y0, x1, y1] normalized to the page, origin top-left.
    box: list[float]


class OcrPageOut(BaseModel):
    paper_id: uuid.UUID
    version_id: uuid.UUID
    page: int
    page_count: int | None
    boxes: list[OcrBoxOut]


class DoiFieldCheckOut(BaseModel):
    field: Literal["doi", "title", "year"]
    expected: str | None
    actual: str | None
    # None means the field could not be compared (one side is missing), not that it matched.
    match: bool | None


class VerifyDoiOut(BaseModel):
    paper_id: uuid.UUID
    doi: str
    status: Literal["verified", "mismatch", "not_found", "unavailable"]
    checked: list[DoiFieldCheckOut]
    message: str


def _latest_job(db: Session, version_id: uuid.UUID | None) -> Job | None:
    if version_id is None:
        return None
    return db.scalar(
        select(Job)
        .where(Job.subject_id == version_id, Job.kind == PARSE_KIND)
        .order_by(Job.created_at.desc())
        .limit(1)
    )


def _paper_out(
    paper: Paper, version: PaperVersion | None = None, job: Job | None = None
) -> PaperOut:
    return PaperOut(
        id=paper.id,
        workspace_id=paper.workspace_id,
        project_id=paper.project_id,
        title=paper.title,
        authors=paper.authors,
        year=paper.year,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        abstract=paper.abstract,
        venue=paper.venue,
        source_links=paper.source_links,
        citation_key=paper.citation_key,
        metadata_provenance=paper.metadata_provenance,
        current_version=VersionOut.model_validate(version) if version else None,
        parse_job=JobOut.model_validate(job) if job else None,
        created_at=paper.created_at,
    )


def _paper_detail(db: Session, paper: Paper) -> PaperOut:
    version = db.get(PaperVersion, paper.current_version_id) if paper.current_version_id else None
    return _paper_out(paper, version, _latest_job(db, paper.current_version_id))


def _papers_out(db: Session, papers: list[Paper]) -> list[PaperOut]:
    """Serialize a page with two bulk queries instead of two per paper."""
    version_ids = {p.current_version_id for p in papers if p.current_version_id is not None}
    versions: dict[uuid.UUID, PaperVersion] = {}
    jobs: dict[uuid.UUID, Job] = {}
    if version_ids:
        versions = {
            version.id: version
            for version in db.scalars(
                select(PaperVersion).where(PaperVersion.id.in_(version_ids))
            )
        }
        latest = (
            select(Job)
            .where(Job.subject_id.in_(version_ids), Job.kind == PARSE_KIND)
            .ext(distinct_on(Job.subject_id))
            .order_by(Job.subject_id, Job.created_at.desc())
        )
        jobs = {job.subject_id: job for job in db.scalars(latest)}
    return [
        _paper_out(
            paper,
            versions.get(paper.current_version_id) if paper.current_version_id else None,
            jobs.get(paper.current_version_id) if paper.current_version_id else None,
        )
        for paper in papers
    ]


def _load_paper(
    db: Session, project_id: uuid.UUID, paper_id: uuid.UUID, lock: bool = False
) -> Paper:
    query = select(Paper).where(Paper.id == paper_id, Paper.project_id == project_id)
    paper = db.scalar(query.with_for_update() if lock else query)
    if paper is None:
        raise not_found("paper")
    return paper


def _load_version(
    db: Session, project_id: uuid.UUID, paper_id: uuid.UUID, version_id: uuid.UUID
) -> PaperVersion:
    version = db.scalar(
        select(PaperVersion).where(
            PaperVersion.id == version_id,
            PaperVersion.paper_id == paper_id,
            PaperVersion.project_id == project_id,
        )
    )
    if version is None:
        raise not_found("paper version")
    return version


def _duplicate_file(db: Session, project_id: uuid.UUID, sha256: str) -> ApiError:
    existing = db.scalar(
        select(PaperVersion).where(
            PaperVersion.project_id == project_id, PaperVersion.sha256 == sha256
        )
    )
    return ApiError(
        409,
        "duplicate_file",
        "this file is already in the project",
        {"paper_id": str(existing.paper_id)} if existing else {},
    )


async def _receive(request: Request) -> storage.IncomingFile:
    """Spool the request body to storage. Runs after authorization, so unauthorized
    clients cannot make the server write anything."""
    max_bytes = get_settings().max_upload_bytes
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/pdf":
        raise ApiError(415, "not_a_pdf", "send the file as Content-Type: application/pdf")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise ApiError(413, "file_too_large", f"file exceeds {max_bytes // (1024 * 1024)} MB")
    incoming = await run_in_threadpool(storage.IncomingFile, max_bytes)
    try:
        async for chunk in request.stream():
            if chunk:
                await run_in_threadpool(incoming.write, chunk)
    except ClientDisconnect as exc:
        incoming.discard()
        raise ApiError(400, "upload_aborted", "the client disconnected during upload") from exc
    except BaseException:
        incoming.discard()
        raise
    return incoming


def _store_version(
    db: Session,
    paper: Paper,
    user: User,
    incoming: storage.IncomingFile,
    sha256: str,
    filename: str,
    version_no: int,
) -> PaperVersion:
    """Insert first and move the file second: the unique index settles concurrent duplicates
    while nothing has reached storage. The caller commits through _commit_version."""
    version_id = uuid.uuid4()
    version = PaperVersion(
        id=version_id,
        workspace_id=paper.workspace_id,
        project_id=paper.project_id,
        paper_id=paper.id,
        version_no=version_no,
        sha256=sha256,
        size_bytes=incoming.size,
        original_filename=filename,
        storage_key=storage.storage_key(paper.workspace_id, paper.project_id, version_id),
        created_by=user.id,
    )
    db.add(version)
    db.flush()
    paper.current_version_id = version.id
    enqueue_parse(db, version, user)
    db.flush()
    events.record(
        db,
        event_type="paper.imported",
        object_type="paper",
        object_id=paper.id,
        workspace_id=paper.workspace_id,
        project_id=paper.project_id,
        actor_id=user.id,
        payload={"version_id": str(version.id), "version_no": version_no, "sha256": sha256},
    )
    incoming.commit(version.storage_key)
    return version


def _commit_version(db: Session, version: PaperVersion) -> None:
    """The file is already in place, so a failed commit must not leave it behind."""
    key = version.storage_key
    try:
        db.commit()
    except BaseException:
        db.rollback()
        try:
            storage.delete(key)
        except ApiError as error:
            logger.warning("rolled back PDF cleanup failed (%s)", error.code)
        raise


def _ingest_new(
    db: Session,
    project_id: uuid.UUID,
    user: User,
    incoming: storage.IncomingFile,
    filename: str,
) -> PaperOut:
    sha256 = incoming.finish()
    project = require_writable_project(db, user, project_id)
    paper = Paper(workspace_id=project.workspace_id, project_id=project.id, created_by=user.id)
    db.add(paper)
    try:
        db.flush()
        version = _store_version(db, paper, user, incoming, sha256, filename, 1)
    except IntegrityError as exc:
        db.rollback()
        raise _duplicate_file(db, project_id, sha256) from exc
    _commit_version(db, version)
    return _paper_detail(db, paper)


def _ingest_version(
    db: Session,
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    user: User,
    incoming: storage.IncomingFile,
    filename: str,
) -> PaperOut:
    sha256 = incoming.finish()
    require_writable_project(db, user, project_id)
    paper = _load_paper(db, project_id, paper_id, lock=True)
    last = db.scalar(
        select(func.max(PaperVersion.version_no)).where(PaperVersion.paper_id == paper.id)
    )
    try:
        version = _store_version(db, paper, user, incoming, sha256, filename, (last or 0) + 1)
    except IntegrityError as exc:
        db.rollback()
        raise _duplicate_file(db, project_id, sha256) from exc
    _commit_version(db, version)
    return _paper_detail(db, paper)


@router.post("/papers", status_code=202, response_model=PaperOut)
async def upload_paper(
    project_id: uuid.UUID,
    request: Request,
    filename: str | None = Query(default=None, max_length=1024),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PaperOut:
    await run_in_threadpool(require_writable_project, db, user, project_id)
    # A slow client must not hold a transaction open for the length of its upload.
    await run_in_threadpool(db.rollback)
    incoming = await _receive(request)
    try:
        return await run_in_threadpool(
            _ingest_new, db, project_id, user, incoming, storage.clean_filename(filename)
        )
    finally:
        incoming.discard()


@router.post("/papers/{paper_id}/versions", status_code=202, response_model=PaperOut)
async def upload_version(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    request: Request,
    filename: str | None = Query(default=None, max_length=1024),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PaperOut:
    await run_in_threadpool(require_writable_project, db, user, project_id)
    await run_in_threadpool(_load_paper, db, project_id, paper_id)
    await run_in_threadpool(db.rollback)
    incoming = await _receive(request)
    try:
        return await run_in_threadpool(
            _ingest_version,
            db,
            project_id,
            paper_id,
            user,
            incoming,
            storage.clean_filename(filename),
        )
    finally:
        incoming.discard()


@router.get("/papers", response_model=PapersPage)
def list_papers(
    project_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    status: str | None = Query(default=None, pattern=STATUSES),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PapersPage:
    require_project(db, user, project_id)
    latest = (
        select(Job.subject_id, Job.status)
        .where(Job.project_id == project_id, Job.kind == PARSE_KIND)
        .ext(distinct_on(Job.subject_id))
        .order_by(Job.subject_id, Job.created_at.desc())
        .subquery()
    )
    query = select(Paper).where(Paper.project_id == project_id)
    if status:
        query = query.join(latest, latest.c.subject_id == Paper.current_version_id).where(
            latest.c.status == status
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    papers = db.scalars(query.order_by(Paper.created_at.desc()).offset(offset).limit(limit))
    stale_before = datetime.now(UTC) - timedelta(seconds=get_settings().worker_stale_seconds)
    online = db.scalar(
        select(func.count())
        .select_from(WorkerHeartbeat)
        .where(WorkerHeartbeat.last_seen_at >= stale_before)
    )
    return PapersPage(
        items=_papers_out(db, list(papers)),
        total=total,
        offset=offset,
        limit=limit,
        worker_online=bool(online),
    )


EXPORT_LIMIT = 500


@router.get("/papers/export")
def export_papers(
    project_id: uuid.UUID,
    format: Literal["bibtex", "ris", "apa", "gbt7714-2015", "gbt7714-2025"],
    paper_id: list[uuid.UUID] | None = Query(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Citations for the project's papers (specs/006). Read-only, so no event is written."""
    require_project(db, user, project_id)
    query = select(Paper).where(Paper.project_id == project_id)
    if paper_id:
        wanted = set(paper_id)
        query = query.where(Paper.id.in_(wanted))
    papers = list(
        db.scalars(query.order_by(Paper.created_at.desc(), Paper.id).limit(EXPORT_LIMIT + 1))
    )
    if paper_id and len(papers) != len(wanted):
        raise not_found("paper")
    if len(papers) > EXPORT_LIMIT:
        raise ApiError(
            422, "too_many", f"export at most {EXPORT_LIMIT} papers at once; choose with paper_id"
        )
    titled = [paper for paper in papers if paper.title and paper.title.strip()]
    if not titled:
        raise ApiError(422, "nothing_to_export", "no paper with a title to export")
    if format == "bibtex":
        text, media, filename = citations.bibtex(titled), citations.BIBTEX_TYPE, "references.bib"
    elif format == "ris":
        text, media, filename = citations.ris(titled), citations.RIS_TYPE, "references.ris"
    else:
        text = bibliography.format_bibliography(titled, format)
        media, filename = "text/plain; charset=utf-8", f"references-{format}.txt"
    return Response(
        content=text.encode("utf-8"),
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "X-Export-Count": str(len(titled)),
            "X-Export-Skipped": str(len(papers) - len(titled)),
        },
    )


@router.get("/papers/{paper_id}", response_model=PaperOut)
def get_paper(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PaperOut:
    require_project(db, user, project_id)
    return _paper_detail(db, _load_paper(db, project_id, paper_id))


def _normalize_doi(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    doi = normalize_doi(raw)
    if doi is None:
        raise ApiError(422, "invalid_doi", "DOI must look like 10.1234/abc")
    return doi


def _normalize_arxiv(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    arxiv_id = normalize_arxiv_id(raw)
    if arxiv_id is None:
        raise ApiError(422, "invalid_arxiv_id", "arXiv ID must look like 1706.03762")
    return arxiv_id


@router.patch("/papers/{paper_id}", response_model=PaperOut)
def patch_paper(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    payload: PaperPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PaperOut:
    require_writable_project(db, user, project_id)
    paper = _load_paper(db, project_id, paper_id, lock=True)
    changes = payload.model_dump(exclude_unset=True)
    requested_key = changes.pop("citation_key", None)
    expected_key = changes.pop("expected_citation_key", None)
    key_fields = payload.model_fields_set & {"citation_key", "expected_citation_key"}
    if key_fields:
        if len(key_fields) != 2 or requested_key is None:
            raise ApiError(422, "validation_error", "provide a citation key and its previous value")
        if expected_key != paper.citation_key:
            raise ApiError(409, "version_conflict", "the citation key changed")
    if "doi" in changes:
        changes["doi"] = _normalize_doi(changes["doi"])
    if "authors" in changes:
        changes["authors"] = [a.strip() for a in changes["authors"] or [] if a.strip()]
    if "arxiv_id" in changes:
        changes["arxiv_id"] = _normalize_arxiv(changes["arxiv_id"])
    if "title" in changes:
        changes["title"] = (changes["title"] or "").strip() or None
    provenance = dict(paper.metadata_provenance)
    for field, value in changes.items():
        setattr(paper, field, value)
        provenance[field] = "user"
    citations.assign_key(db, paper, requested_key)
    if requested_key is not None:
        changes["citation_key"] = requested_key
        provenance["citation_key"] = "user"
    paper.metadata_provenance = provenance
    events.record(
        db,
        event_type="paper.metadata_updated",
        object_type="paper",
        object_id=paper.id,
        workspace_id=paper.workspace_id,
        project_id=paper.project_id,
        actor_id=user.id,
        payload={"fields": sorted(changes)},
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # Two unique indexes can fire; look at the values rather than parse the driver message.
        doi, arxiv_id = changes.get("doi"), changes.get("arxiv_id")
        by_doi = (
            db.scalar(select(Paper.id).where(Paper.project_id == project_id, Paper.doi == doi))
            if doi
            else None
        )
        if by_doi is not None and by_doi != paper_id:
            raise ApiError(
                409,
                "duplicate_doi",
                "another paper in this project has this DOI",
                {"paper_id": str(by_doi)},
            ) from exc
        by_arxiv = (
            db.scalar(
                select(Paper.id).where(Paper.project_id == project_id, Paper.arxiv_id == arxiv_id)
            )
            if arxiv_id
            else None
        )
        raise ApiError(
            409,
            "duplicate_arxiv_id",
            "another paper in this project has this arXiv ID",
            {"paper_id": str(by_arxiv)} if by_arxiv else {},
        ) from exc
    return _paper_detail(db, paper)


@router.delete("/papers/{paper_id}", status_code=204)
def delete_paper(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    require_writable_project(db, user, project_id)
    paper = _load_paper(db, project_id, paper_id, lock=True)
    versions = list(db.scalars(select(PaperVersion).where(PaperVersion.paper_id == paper.id)))
    version_ids = [version.id for version in versions]
    active = db.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.subject_id.in_(version_ids), Job.status.in_(ACTIVE_JOB_STATUSES))
    )
    if active:
        raise ApiError(409, "job_active", "cancel the running parse before deleting this paper")
    keys = [version.storage_key for version in versions]
    # Annotations point at versions that are about to go, so the paper's notes go with it.
    # Tasks outlive the paper they pointed at; only the link goes.
    unlink = update(Task).where(Task.paper_id == paper.id).values(paper_id=None)
    task_count = len(list(db.scalars(unlink.returning(Task.id))))
    note_count = len(
        list(db.scalars(delete(Note).where(Note.paper_id == paper.id).returning(Note.id)))
    )
    db.execute(delete(BlockTranslation).where(BlockTranslation.paper_id == paper.id))
    db.execute(delete(PaperBlock).where(PaperBlock.paper_version_id.in_(version_ids)))
    paper.current_version_id = None
    db.execute(
        update(PaperVersion)
        .where(PaperVersion.paper_id == paper.id)
        .values(current_parse_job_id=None)
    )
    db.flush()
    db.execute(delete(Job).where(Job.subject_id.in_(version_ids)))
    db.execute(delete(PaperVersion).where(PaperVersion.paper_id == paper.id))
    events.record(
        db,
        event_type="paper.deleted",
        object_type="paper",
        object_id=paper.id,
        workspace_id=paper.workspace_id,
        project_id=paper.project_id,
        actor_id=user.id,
        payload={
            "title": paper.title,
            "versions": len(versions),
            "note_count": note_count,
            "task_count": task_count,
        },
    )
    db.delete(paper)
    object_storage = storage.uses_s3()
    if object_storage:
        db.add_all(StorageCleanup(key=key) for key in keys)
    db.commit()
    if not object_storage:
        for key in keys:
            storage.delete(key)
            storage.delete_tree(storage.version_dir(key))


@router.get("/papers/{paper_id}/versions", response_model=list[VersionOut])
def list_versions(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[PaperVersion]:
    require_project(db, user, project_id)
    _load_paper(db, project_id, paper_id)
    return list(
        db.scalars(
            select(PaperVersion)
            .where(PaperVersion.paper_id == paper_id)
            .order_by(PaperVersion.version_no.desc())
        )
    )


@router.get("/papers/{paper_id}/versions/{version_id}/file")
def get_file(
    request: Request,
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    version = _load_version(db, project_id, paper_id, version_id)
    return storage.respond(
        version.storage_key,
        "application/pdf",
        request=request,
        size=version.size_bytes,
        digest=version.sha256,
        filename=version.original_filename,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-store",
        },
    )


def _normalized_title(value: str | None) -> str:
    return _TITLE_NOISE.sub("", (value or "").casefold())


@router.get("/papers/{paper_id}/ocr", response_model=OcrPageOut)
def get_page_ocr(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    response: Response,
    page: int = Query(ge=1, le=100_000),
    lang: str | None = Query(default=None, max_length=ocr.MAX_LANGUAGE_LENGTH),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> OcrPageOut:
    """OCR word boxes for one page of the current PDF version (READ-08).

    Viewers may call it because it changes nothing. The binary is checked before the file is
    touched, and absence is an explicit 503 rather than an empty result. Nothing is cached.
    """
    require_project(db, user, project_id)
    if lang is not None and not ocr.valid_language(lang):
        raise ApiError(
            422,
            "invalid_language",
            "the language must look like 'eng', 'chi_sim' or 'eng+chi_sim'",
        )
    paper = _load_paper(db, project_id, paper_id)
    if paper.current_version_id is None:
        raise ApiError(409, "no_current_version", "this paper has no current PDF version")
    version = _load_version(db, project_id, paper_id, paper.current_version_id)
    if version.page_count is not None and page > version.page_count:
        raise ApiError(
            422,
            "invalid_page",
            "the page is outside this PDF",
            {"page_count": version.page_count},
        )
    if ocr.tesseract_binary() is None:
        raise ApiError(
            503,
            "ocr_unavailable",
            "OCR is unavailable because the tesseract binary is not installed",
        )
    target = storage.temp_dir() / f"ocr-{uuid.uuid4()}.pdf"
    try:
        local = storage.materialize_pdf(
            version.storage_key, target, version.size_bytes, version.sha256
        )
        boxes = ocr.ocr_page(local, page, language=lang)
    except ocr.OcrPageOutOfRange as error:
        # The stored page_count can be unknown for older imports; the rendered document is
        # still the authority, and a missing page is a client error, not a gateway fault.
        raise ApiError(422, "invalid_page", str(error)) from error
    except ocr.OcrUnavailable as error:
        raise ApiError(503, "ocr_unavailable", str(error)) from error
    except ocr.OcrError as error:
        raise ApiError(502, "ocr_failed", str(error)) from error
    finally:
        target.unlink(missing_ok=True)
    response.headers["Cache-Control"] = "private, no-store"
    return OcrPageOut(
        paper_id=paper.id,
        version_id=version.id,
        page=page,
        page_count=version.page_count,
        boxes=[
            OcrBoxOut(text=item.text, confidence=item.confidence, box=item.box) for item in boxes
        ],
    )


@router.post("/papers/{paper_id}/verify-doi", response_model=VerifyDoiOut)
def verify_doi(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VerifyDoiOut:
    """Compare the stored DOI, title and year with Crossref (WRITE-08).

    Only the real upstream message is reported; a failed or missing lookup never invents
    metadata. The query is a single bounded GET with redirects disabled (the source helper).
    """
    require_project(db, user, project_id, "member")
    paper = _load_paper(db, project_id, paper_id)
    normalized = normalize_doi(paper.doi)
    if normalized is None:
        if paper.doi is None or not paper.doi.strip():
            raise ApiError(422, "no_doi", "this paper has no DOI to verify")
        raise ApiError(422, "invalid_doi", "the stored DOI is not shaped like a DOI")

    request = literature_sources.build_lookup(settings, "crossref", normalized)
    timeout = min(settings.search_source_timeout_seconds, DOI_TIMEOUT_SECONDS)
    try:
        result = literature_sources.fetch(request, timeout)
    except (
        literature_sources.FetchTimeout,
        literature_sources.FetchUnavailable,
        BadResponse,
    ) as error:
        return VerifyDoiOut(
            paper_id=paper.id,
            doi=normalized,
            status="unavailable",
            checked=[],
            message=f"无法连接 Crossref：{type(error).__name__}",
        )
    if result.status == 404:
        return VerifyDoiOut(
            paper_id=paper.id,
            doi=normalized,
            status="not_found",
            checked=[],
            message="Crossref 没有登记这个 DOI。",
        )
    if result.status != 200:
        return VerifyDoiOut(
            paper_id=paper.id,
            doi=normalized,
            status="unavailable",
            checked=[],
            message=f"Crossref 返回了 HTTP {result.status}。",
        )
    try:
        record = parse_crossref_work(result.body)
    except BadResponse as error:
        return VerifyDoiOut(
            paper_id=paper.id,
            doi=normalized,
            status="unavailable",
            checked=[],
            message=f"无法读取 Crossref 响应：{error}",
        )

    actual_doi = normalize_doi(record.doi)
    doi_match = actual_doi == normalized
    expected_title, actual_title = paper.title, record.title
    title_match = (
        None
        if not (expected_title or "").strip() or not (actual_title or "").strip()
        else _normalized_title(expected_title) == _normalized_title(actual_title)
    )
    year_match = None if paper.year is None or record.year is None else paper.year == record.year
    checked = [
        DoiFieldCheckOut(field="doi", expected=normalized, actual=record.doi, match=doi_match),
        DoiFieldCheckOut(
            field="title",
            expected=expected_title,
            actual=actual_title,
            match=title_match,
        ),
        DoiFieldCheckOut(
            field="year",
            expected=str(paper.year) if paper.year is not None else None,
            actual=str(record.year) if record.year is not None else None,
            match=year_match,
        ),
    ]
    if not doi_match:
        message = "Crossref 返回的 DOI 与本地记录不一致。"
    elif title_match is False:
        message = "DOI 一致，但 Crossref 的标题与本地记录不同（本地记录可能过时或被手工修改）。"
    elif year_match is False:
        message = "DOI 一致，但 Crossref 的年份与本地记录不同（本地记录可能过时）。"
    else:
        message = "Crossref 返回的 DOI、标题与年份与本地记录一致。"
    status: Literal["verified", "mismatch"] = (
        "verified"
        if doi_match and title_match is not False and year_match is not False
        else "mismatch"
    )
    return VerifyDoiOut(
        paper_id=paper.id,
        doi=normalized,
        status=status,
        checked=checked,
        message=message,
    )


@router.get("/papers/{paper_id}/versions/{version_id}/figures", response_model=FiguresOut)
def get_figures(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FiguresOut:
    require_project(db, user, project_id)
    version = _load_version(db, project_id, paper_id, version_id)
    return FiguresOut(
        parsed=version.current_parse_job_id is not None,
        extracted=version.figures is not None,
        items=[FigureOut(has_image=bool(item["file"]), **item) for item in version.figures or []],
    )


@router.get("/papers/{paper_id}/versions/{version_id}/figures/{figure_id}/image")
def get_figure_image(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    figure_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    version = _load_version(db, project_id, paper_id, version_id)
    for item in version.figures or []:
        if item["id"] == str(figure_id) and item["file"]:
            return storage.respond(
                item["file"],
                "image/png",
                headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
            )
    raise not_found("figure image")


@router.get("/papers/{paper_id}/versions/{version_id}/blocks", response_model=BlocksPage)
def get_blocks(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    page: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> BlocksPage:
    require_project(db, user, project_id)
    version = _load_version(db, project_id, paper_id, version_id)
    if version.current_parse_job_id is None:
        return BlocksPage(items=[], total=0, offset=offset, limit=limit, parsed=False)
    query = select(PaperBlock).where(PaperBlock.parse_job_id == version.current_parse_job_id)
    if page is not None:
        query = query.where(PaperBlock.page_no == page)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    blocks = db.scalars(query.order_by(PaperBlock.seq).offset(offset).limit(limit))
    return BlocksPage(
        items=[BlockOut.model_validate(block) for block in blocks],
        total=total,
        offset=offset,
        limit=limit,
        parsed=True,
    )


@router.get("/papers/{paper_id}/versions/{version_id}/reading", response_model=VersionReadingState)
def get_version_reading(
    response: Response,
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> VersionReadingState:
    require_project(db, user, project_id)
    version = _load_version(db, project_id, paper_id, version_id)
    response.headers["Cache-Control"] = "private, no-store"
    return reading.get_state(db, version, user.id)


@router.put("/papers/{paper_id}/versions/{version_id}/reading", response_model=VersionReadingState)
def update_version_reading(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: VersionReadingPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> VersionReadingState:
    require_project(db, user, project_id)
    project = db.get_one(
        Project, project_id, with_for_update={"read": True}, populate_existing=True
    )
    paper = _load_paper(db, project_id, paper_id, lock=True)
    version = _load_version(db, project_id, paper_id, version_id)
    # Authorization may have changed while this request waited for the paper lock.
    require_project(db, user, project_id)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    if paper.current_version_id != version.id:
        raise ApiError(409, "reading_version_changed", "only the current PDF can be marked read")
    state = reading.set_state(db, version, user.id, payload.read)
    db.commit()
    return state


@router.get("/papers/{paper_id}/versions/{version_id}/structure", response_model=PaperStructure)
def get_structure(
    response: Response,
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PaperStructure:
    require_project(db, user, project_id)
    version = _load_version(db, project_id, paper_id, version_id)
    response.headers["Cache-Control"] = "private, no-store"
    job_id = version.current_parse_job_id
    job = db.get(Job, job_id) if job_id is not None else None
    parser = (job.result.get("parser") or job.parser) if job else None
    result = PaperStructure(
        version_id=version.id,
        parse_job_id=job_id,
        parser=parser,
        docling_available=docling_status() == "available",
        items=[],
    )
    # PDFium now publishes conservatively detected section headers; its rows carry no
    # tables, so the same projection is valid. Any other parser has no structure to show.
    if parser not in ("docling", "pdfium"):
        return result

    # Tables may contain large Markdown blocks. Return only their locator, never the table text.
    title = case((PaperBlock.kind == "section_header", func.left(PaperBlock.text, 240)))
    rows = db.execute(
        select(
            PaperBlock.id,
            PaperBlock.seq,
            PaperBlock.kind,
            title,
            PaperBlock.page_no,
            PaperBlock.bbox,
        )
        .where(
            PaperBlock.paper_version_id == version.id,
            PaperBlock.parse_job_id == job_id,
            PaperBlock.kind.in_(("section_header", "table")),
            (PaperBlock.kind == "table") | (func.trim(PaperBlock.text) != ""),
        )
        .order_by(PaperBlock.seq)
        .limit(STRUCTURE_LIMIT + 1)
    ).all()
    result.truncated = len(rows) > STRUCTURE_LIMIT
    for item_id, seq, kind, label, page_no, bbox in rows[:STRUCTURE_LIMIT]:
        # Existing parses may carry a zero-area box after clipping. Keep a reliable page link.
        if bbox is not None and (
            len(bbox) != 4 or not (0 <= bbox[0] < bbox[2] <= 1 and 0 <= bbox[1] < bbox[3] <= 1)
        ):
            bbox = None
        result.items.append(
            PaperStructureItem(
                id=item_id,
                seq=seq,
                kind="table" if kind == "table" else "section_header",
                title=label,
                page_no=page_no,
                bbox=bbox,
            )
        )
    return result


@router.get(
    "/papers/{paper_id}/versions/{version_id}/selection-geometry",
    response_model=SelectionGeometry,
)
def selection_geometry(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    page: int = Query(ge=1, le=100_000),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SelectionGeometry:
    require_project(db, user, project_id)
    version = _load_version(db, project_id, paper_id, version_id)
    if version.page_count is not None and page > version.page_count:
        raise ApiError(
            422,
            "invalid_page",
            "the page is outside this PDF",
            {"page_count": version.page_count},
        )
    job_id = version.current_parse_job_id
    items = []
    if job_id is not None:
        rows = db.execute(
            select(PaperBlock.id, PaperBlock.char_boxes)
            .where(
                PaperBlock.parse_job_id == job_id,
                PaperBlock.page_no == page,
                PaperBlock.char_boxes.is_not(None),
            )
            .order_by(PaperBlock.seq)
        )
        items = [
            SelectionGeometryItem(block_id=block_id, boxes=boxes)
            for block_id, boxes in rows
            if boxes is not None
        ]
    return SelectionGeometry(version_id=version.id, parse_job_id=job_id, page_no=page, items=items)


@router.post(
    "/papers/{paper_id}/versions/{version_id}/parse", status_code=202, response_model=JobOut
)
def reparse(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    parser: str | None = Query(default=None, max_length=32),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Job:
    require_run_project(db, user, project_id)
    _load_paper(db, project_id, paper_id, lock=True)
    version = _load_version(db, project_id, paper_id, version_id)
    job = enqueue_parse(db, version, user, parser)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "job_active", "a parse is already queued or running") from exc
    return job


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel_job(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Job:
    require_capability_project(db, user, project_id, "run")
    job = db.scalar(
        select(Job).where(Job.id == job_id, Job.project_id == project_id).with_for_update()
    )
    if job is None:
        raise not_found("job")
    if job.status not in ACTIVE_JOB_STATUSES:
        raise ApiError(409, "job_finished", f"this job already ended as {job.status}")
    if job.status == "queued":
        job.status = "cancelled"
        job.finished_at = datetime.now(UTC)
        job.error_code = None
        job.error_message = None
        events.record(
            db,
            event_type="paper.parse_cancelled",
            object_type="paper_version",
            object_id=job.subject_id,
            workspace_id=job.workspace_id,
            project_id=job.project_id,
            actor_id=user.id,
            payload={"job_id": str(job.id)},
        )
    else:
        # The owning worker sees this at its next lease renewal and kills the parser.
        job.cancel_requested = True
    db.commit()
    return job
