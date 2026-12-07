"""Literature search and metadata import (specs/002)."""

import re
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos import citations, events
from researchos.api.papers import _load_paper, _paper_detail
from researchos.config import get_settings
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.literature import citation_network, related_research, service
from researchos.literature.ids import arxiv_id_from_doi
from researchos.literature.sources import source_availability
from researchos.literature.types import DEFAULT_SOURCES, NO_YEAR_SOURCES, SOURCES, Record
from researchos.models import Paper, User
from researchos.schemas import ImportIn, PaperOut, PublicSearchIn, SearchIn
from researchos.security import (
    current_user,
    require_project,
    require_run_project,
    require_writable_project,
)

router = APIRouter(prefix="/projects/{project_id}", tags=["literature"])

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _invalid(message: str, field: str) -> ApiError:
    return ApiError(422, "validation_error", message, {"fields": [{"loc": field, "msg": message}]})


def _validated(payload: SearchIn) -> dict:
    query = payload.query.strip()
    if not query or len(query) > 300:
        raise _invalid("query must be 1 to 300 characters", "query")
    if _CONTROL.search(query):
        raise _invalid("query must not contain control characters", "query")
    sources = list(DEFAULT_SOURCES) if payload.sources is None else payload.sources
    if not sources or len(set(sources)) != len(sources) or not set(sources) <= set(SOURCES):
        raise _invalid("sources must be a non-empty list of distinct known sources", "sources")
    year_scoped = sorted(set(sources) & NO_YEAR_SOURCES)
    if year_scoped and (payload.year_from is not None or payload.year_to is not None):
        names = ", ".join(name.upper() if name == "dblp" else name for name in year_scoped)
        raise _invalid(
            f"{names} does not support publication year ranges in this search", "sources"
        )
    ceiling = datetime.now(UTC).year + 1
    for name in ("year_from", "year_to"):
        value = getattr(payload, name)
        if value is not None and value > ceiling:
            raise _invalid(f"{name} must not be after {ceiling}", name)
    if (
        payload.year_from is not None
        and payload.year_to is not None
        and payload.year_from > payload.year_to
    ):
        raise _invalid("year_from must not be after year_to", "year_from")
    return {
        "query": query,
        "sources": sources,
        "limit": payload.limit,
        "year_from": payload.year_from,
        "year_to": payload.year_to,
    }


@router.post("/papers/search")
def search_papers(
    project_id: uuid.UUID,
    payload: PublicSearchIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    params = _validated(payload)
    settings = get_settings()
    require_run_project(db, user, project_id)
    service.charge_user(db, user.id, params["sources"], settings.search_user_per_minute)
    return service.search(
        db, settings, project_id, params, semantic=True, remote_semantic=payload.remote_semantic
    )


@router.get("/literature-sources")
def list_literature_sources(
    project_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Capability report for every registered source; no upstream request is made.

    Viewers can read it because it only describes configuration, not project content.
    """
    require_project(db, user, project_id, "viewer")
    return {
        "default_sources": list(DEFAULT_SOURCES),
        "sources": source_availability(get_settings()),
    }


@router.post("/papers/{paper_id}/citation-network")
def load_citation_network(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    require_run_project(db, user, project_id)
    paper = _load_paper(db, project_id, paper_id)
    doi = citation_network.public_doi(paper.doi, paper.arxiv_id)
    if doi is None:
        raise ApiError(422, "public_identifier_required", "citation lookup needs a DOI or arXiv ID")
    settings = get_settings()
    service.charge_user(db, user.id, ["openalex"], settings.search_user_per_minute)
    return citation_network.load(settings, doi)


@router.get("/papers/{paper_id}/related-research")
def load_related_research(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    # Read-only recommendations are available to viewers, unlike the member-only citation
    # network (POST). Outsiders and other projects still get the same 404 as other papers.
    require_project(db, user, project_id, "viewer")
    paper = _load_paper(db, project_id, paper_id)
    identifier = related_research.public_identifier(paper.doi, paper.source_links)
    if identifier is None:
        raise ApiError(
            422,
            "public_identifier_required",
            "related research needs a DOI or OpenAlex ID",
        )
    settings = get_settings()
    service.charge_user(db, user.id, ["openalex"], settings.search_user_per_minute)
    return related_research.load(settings, *identifier)


def _record_fields(record: Record) -> dict:
    fields = {
        "title": record.title,
        "authors": record.authors or None,
        "year": record.year,
        "doi": record.doi,
        "arxiv_id": record.arxiv_id,
    }
    return {k: v for k, v in fields.items() if v}


@router.post("/papers/import", status_code=201, response_model=PaperOut)
def import_paper(
    project_id: uuid.UUID,
    payload: ImportIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PaperOut:
    settings = get_settings()
    doi, arxiv_id = service.requested_identifier(payload.doi, payload.arxiv_id)
    project = require_writable_project(db, user, project_id)
    if (existing := service.existing_paper(db, project_id, doi, arxiv_id)) is not None:
        raise _duplicate(existing)
    service.charge_user(db, user.id, ["import"], settings.search_user_per_minute)
    record = service.fetch_metadata(settings, doi, arxiv_id)
    if not record.title:
        raise ApiError(422, "record_incomplete", "the source record has no title")

    fields = _record_fields(record)
    # The lookup key is the identifier the user asked for, even if the record spells it
    # differently (an arXiv DOI is stored as the arXiv ID, never as a second identifier).
    if via := arxiv_id_from_doi(fields.get("doi")):
        fields.pop("doi")
        fields["arxiv_id"] = via
    paper = Paper(
        workspace_id=project.workspace_id,
        project_id=project.id,
        created_by=user.id,
        abstract=record.abstract,
        venue=record.venue,
        source_links={
            k: v
            for k, v in (
                ("open_access_url", record.open_access_url),
                ("landing_url", record.landing_url),
            )
            if v
        }
        or None,
        metadata_provenance={
            **{name: record.source for name in fields},
            **{n: record.source for n in ("abstract", "venue") if getattr(record, n)},
        },
        **{k: v for k, v in fields.items() if k != "authors"},
        authors=fields.get("authors", []),
    )
    citations.assign_key(db, paper)
    db.add(paper)
    try:
        db.flush()
        events.record(
            db,
            event_type="paper.imported",
            object_type="paper",
            object_id=paper.id,
            workspace_id=paper.workspace_id,
            project_id=paper.project_id,
            actor_id=user.id,
            payload={"method": "metadata", "source": record.source},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing = service.existing_paper(db, project_id, paper.doi, paper.arxiv_id)
        raise _duplicate(existing) from exc
    return _paper_detail(db, paper)


def _duplicate(paper_id: uuid.UUID | None) -> ApiError:
    return ApiError(
        409,
        "duplicate_paper",
        "this paper is already in the project",
        {"paper_id": str(paper_id)} if paper_id else {},
    )
