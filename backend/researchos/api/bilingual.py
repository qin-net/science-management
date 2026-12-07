"""Version-level side-by-side bilingual reading (specs/read-bilingual).

The payload is aligned on the parsed blocks of the version's current parse, in `seq` order.
Translations come from the same cache, glossary and budget as the page-level endpoint
(specs/012, specs/014); a block without a translation is reported as such, never invented.
"""

import uuid
from datetime import UTC
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from researchos.api.papers import _load_paper, _load_version
from researchos.api.translations import (
    _current_blocks,
    _is_current,
    _known,
    _terms,
    translate_blocks,
)
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.models import BlockTranslation, GlossaryTerm, PaperBlock, PaperVersion, User
from researchos.schemas import (
    AskUsageOut,
    BilingualBlockOut,
    BilingualOut,
    BilingualProgressOut,
    BilingualTranslateRequest,
)
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}", tags=["bilingual"])

PRIVATE = "private, no-store"
DEFAULT_PAGE = 200
MAX_PAGE = 500

State = Literal["current", "stale", "untranslated", "no_text"]


def _state(
    block: PaperBlock,
    known: dict[str, BlockTranslation],
    terms: list[GlossaryTerm],
) -> State:
    if not block.text.strip():
        return "no_text"
    row = known.get(block.content_hash)
    if row is None:
        return "untranslated"
    return "current" if _is_current(block, known, terms) else "stale"


def _item(
    block: PaperBlock,
    known: dict[str, BlockTranslation],
    terms: list[GlossaryTerm],
) -> BilingualBlockOut:
    state = _state(block, known, terms)
    row = known.get(block.content_hash)
    return BilingualBlockOut(
        block_id=block.id,
        seq=block.seq,
        page_no=block.page_no,
        kind=block.kind,
        source=block.text,
        translation=row.text if row is not None else None,
        state=state,
        stale=state == "stale",
        model=row.model if row is not None else None,
        created_at=row.created_at.astimezone(UTC) if row is not None else None,
    )


def _progress(
    blocks: list[PaperBlock],
    known: dict[str, BlockTranslation],
    terms: list[GlossaryTerm],
) -> BilingualProgressOut:
    counts = {"current": 0, "stale": 0, "untranslated": 0, "no_text": 0}
    for block in blocks:
        counts[_state(block, known, terms)] += 1
    return BilingualProgressOut(
        blocks=len(blocks),
        translatable=len(blocks) - counts["no_text"],
        **counts,
    )


def _payload(
    db: Session,
    project_id: uuid.UUID,
    version: PaperVersion,
    language: Literal["zh", "en"],
    offset: int,
    limit: int,
    *,
    missing: list[uuid.UUID] | None = None,
    model: str | None = None,
    usage: AskUsageOut | None = None,
) -> BilingualOut:
    blocks = _current_blocks(db, version)
    known = _known(db, version.paper_id, language, {block.content_hash for block in blocks})
    terms = _terms(db, project_id, language)
    progress = _progress(blocks, known, terms)
    parsed = version.current_parse_job_id is not None
    return BilingualOut(
        version_id=version.id,
        parse_job_id=version.current_parse_job_id,
        language=language,
        parsed=parsed,
        items=[_item(block, known, terms) for block in blocks[offset : offset + limit]],
        total=len(blocks),
        offset=offset,
        limit=limit,
        progress=progress,
        complete=parsed and progress.untranslated == 0 and progress.stale == 0,
        missing=missing or [],
        model=model,
        usage=usage,
    )


@router.get(
    "/papers/{paper_id}/versions/{version_id}/bilingual", response_model=BilingualOut
)
def get_bilingual(
    response: Response,
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    language: Literal["zh", "en"] = Query(default="zh"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=DEFAULT_PAGE, ge=1, le=MAX_PAGE),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> BilingualOut:
    project, _ = require_project(db, user, project_id)
    version = _load_version(db, project_id, paper_id, version_id)
    response.headers["Cache-Control"] = PRIVATE
    return _payload(db, project.id, version, language, offset, limit)


@router.post(
    "/papers/{paper_id}/versions/{version_id}/bilingual", response_model=BilingualOut
)
def translate_bilingual(
    response: Response,
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    body: BilingualTranslateRequest,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=DEFAULT_PAGE, ge=1, le=MAX_PAGE),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> BilingualOut:
    # Archived projects may translate, as with the page-level endpoint.
    project, _ = require_project(db, user, project_id, "member")
    paper = _load_paper(db, project_id, paper_id)
    version = _load_version(db, project_id, paper_id, version_id)
    response.headers["Cache-Control"] = PRIVATE

    # Blank blocks carry no text to translate (scanned pages have none); they stay no_text.
    blocks = [block for block in _current_blocks(db, version) if block.text.strip()]
    outcome = translate_blocks(db, project, paper, blocks, body.language, user, settings)
    return _payload(
        db,
        project.id,
        version,
        body.language,
        offset,
        limit,
        missing=outcome.missing,
        model=outcome.model,
        usage=outcome.usage,
    )
