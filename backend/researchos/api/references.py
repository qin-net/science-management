"""Reference list and in-text citation recognition for one parsed PDF version (READ-05).

Read-only and viewer-readable. The analysis is computed per request from the parse bound to the
exact ``PaperVersion``; nothing is stored and nothing outside the selected version is read.
GROBID is optional: when configured and reachable its TEI bibliography replaces the reference
list, otherwise the deterministic parser over the parsed blocks is used and its mode is labelled.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal, cast

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import grobid, reference_analysis, storage
from researchos.api.papers import _load_paper, _load_version
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.models import Paper, PaperBlock, PaperVersion, User, utcnow
from researchos.schemas import EvidenceOut
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}", tags=["references"])

MAX_BLOCKS = 5000
MAX_TOTAL_CHARS = 2_000_000

DoiStatus = Literal["missing", "unverified", "invalid_format"]
Confidence = Literal["high", "medium", "low"]
GrobidState = Literal["used", "not_configured", "failed", "empty"]


class ReferenceEntryOut(BaseModel):
    index: int
    number: int | None
    label: str | None
    authors: list[str]
    title: str | None
    venue: str | None
    year: int | None
    doi: str | None
    doi_status: DoiStatus
    raw_text: str
    missing_fields: list[str]
    cited: bool
    page_no: int | None
    evidence: list[EvidenceOut]


class CitationOut(BaseModel):
    raw_marker: str
    style: Literal["numeric", "author_year"]
    page_no: int
    author_surname: str | None
    year: int | None
    matched: bool
    confidence: Confidence | None
    ambiguous: bool
    reference_indices: list[int]
    reference_labels: list[str]
    unresolved_numbers: list[int]
    evidence: list[EvidenceOut]


class UnmatchedMarkerOut(BaseModel):
    raw_marker: str
    style: Literal["numeric", "author_year"]
    reason: Literal["no_matching_reference", "partial_numbers", "ambiguous"]
    page_no: int
    unresolved_numbers: list[int]
    evidence: list[EvidenceOut]


class ReferenceCountsOut(BaseModel):
    references: int
    citations: int
    matched_citations: int
    unmatched_citations: int
    uncited_references: int


class GrobidOut(BaseModel):
    configured: bool
    status: GrobidState
    detail: str | None = None


class ReferencesOut(BaseModel):
    paper_id: uuid.UUID
    version_id: uuid.UUID
    version_no: int
    parse_job_id: uuid.UUID
    generated_at: datetime
    mode: Literal["parsed_blocks", "grobid"]
    grobid: GrobidOut
    references: list[ReferenceEntryOut]
    citations: list[CitationOut]
    unmatched_markers: list[UnmatchedMarkerOut]
    uncited_references: list[int]
    counts: ReferenceCountsOut
    truncated: bool
    empty_reason: Literal["no_references", "no_text"] | None
    warnings: list[str]


def _evidence(
    block: reference_analysis.Block, paper: Paper, version: PaperVersion
) -> EvidenceOut:
    return EvidenceOut(
        block_id=cast(uuid.UUID, block.id),
        paper_id=paper.id,
        paper_title=paper.title,
        version_id=version.id,
        seq=block.seq,
        page_no=block.page_no,
        text=block.text,
        range=None,
        range_bbox=None,
    )


def _entry_out(
    entry: reference_analysis.ReferenceEntry,
    cited: set[int],
    paper: Paper,
    version: PaperVersion,
) -> ReferenceEntryOut:
    evidence = [
        EvidenceOut(
            block_id=cast(uuid.UUID, item.block.id),
            paper_id=paper.id,
            paper_title=paper.title,
            version_id=version.id,
            seq=item.block.seq,
            page_no=item.block.page_no,
            text=item.text,
            range=(item.start, item.end),
            range_bbox=None,
        )
        for item in entry.evidence
    ]
    page_no = entry.page_no
    if page_no is None and evidence:
        page_no = evidence[0].page_no
    return ReferenceEntryOut(
        index=entry.index,
        number=entry.number,
        label=entry.label,
        authors=entry.authors,
        title=entry.title,
        venue=entry.venue,
        year=entry.year,
        doi=entry.doi,
        doi_status=entry.doi_status,  # type: ignore[arg-type]
        raw_text=entry.raw_text,
        missing_fields=entry.missing_fields,
        cited=entry.index in cited,
        page_no=page_no,
        evidence=evidence,
    )


def _citation_out(
    citation: reference_analysis.Citation,
    references: list[reference_analysis.ReferenceEntry],
    paper: Paper,
    version: PaperVersion,
) -> CitationOut:
    labels = {
        entry.index: entry.label or (f"[{entry.number}]" if entry.number is not None else None)
        for entry in references
    }
    item = citation.slice
    evidence = EvidenceOut(
        block_id=cast(uuid.UUID, item.block.id),
        paper_id=paper.id,
        paper_title=paper.title,
        version_id=version.id,
        seq=item.block.seq,
        page_no=item.block.page_no,
        text=item.text,
        range=(item.start, item.end),
        range_bbox=None,
    )
    return CitationOut(
        raw_marker=citation.raw_marker,
        style=citation.style,  # type: ignore[arg-type]
        page_no=citation.block.page_no,
        author_surname=citation.author_surname,
        year=citation.year,
        matched=citation.matched,
        confidence=citation.confidence,  # type: ignore[arg-type]
        ambiguous=citation.ambiguous,
        reference_indices=citation.reference_indices,
        reference_labels=[
            label
            for index in citation.reference_indices
            if (label := labels.get(index)) is not None
        ],
        unresolved_numbers=citation.unresolved_numbers,
        evidence=[evidence],
    )


def _unmatched(
    citations: list[reference_analysis.Citation],
    paper: Paper,
    version: PaperVersion,
) -> list[UnmatchedMarkerOut]:
    result: list[UnmatchedMarkerOut] = []
    for citation in citations:
        if citation.style == "numeric" and citation.unresolved_numbers:
            reason: Literal["no_matching_reference", "partial_numbers", "ambiguous"] = (
                "partial_numbers" if citation.matched else "no_matching_reference"
            )
        elif citation.style == "author_year" and citation.ambiguous:
            reason = "ambiguous"
        elif not citation.matched:
            reason = "no_matching_reference"
        else:
            continue
        item = citation.slice
        result.append(
            UnmatchedMarkerOut(
                raw_marker=citation.raw_marker,
                style=citation.style,  # type: ignore[arg-type]
                reason=reason,
                page_no=citation.block.page_no,
                unresolved_numbers=citation.unresolved_numbers,
                evidence=[
                    EvidenceOut(
                        block_id=cast(uuid.UUID, item.block.id),
                        paper_id=paper.id,
                        paper_title=paper.title,
                        version_id=version.id,
                        seq=item.block.seq,
                        page_no=item.block.page_no,
                        text=item.text,
                        range=(item.start, item.end),
                        range_bbox=None,
                    )
                ],
            )
        )
    return result


def _load_blocks(
    db: Session, version: PaperVersion, parse_job_id: uuid.UUID
) -> list[reference_analysis.Block]:
    rows = db.scalars(
        select(PaperBlock)
        .where(
            PaperBlock.parse_job_id == parse_job_id,
            PaperBlock.paper_version_id == version.id,
            PaperBlock.project_id == version.project_id,
        )
        .order_by(PaperBlock.seq)
        .limit(MAX_BLOCKS)
    ).all()
    return [
        reference_analysis.Block(
            id=row.id,
            seq=row.seq,
            page_no=row.page_no,
            kind=row.kind,
            text=row.text,
        )
        for row in rows
    ]


def _pdf_path(version: PaperVersion) -> tuple[Path, bool]:
    """The stored PDF path and whether it is a temporary copy that must be removed."""
    if not storage.uses_s3():
        return storage.open_pdf(version.storage_key), False
    target = storage.temp_dir() / f"grobid-{version.id}.pdf"
    path = storage.materialize_pdf(
        version.storage_key, target, version.size_bytes, version.sha256
    )
    return path, True


def _grobid_entries(
    settings: Settings, version: PaperVersion
) -> tuple[list[reference_analysis.ReferenceEntry], GrobidOut, str | None]:
    if not grobid.configured(settings):
        return [], GrobidOut(configured=False, status="not_configured"), None
    temporary = False
    try:
        path, temporary = _pdf_path(version)
        entries = grobid.parse_tei(grobid.fetch_tei(settings, path))  # type: ignore[arg-type]
    except (grobid.GrobidError, ApiError, OSError) as exc:
        return (
            [],
            GrobidOut(
                configured=True,
                status="failed",
                detail="GROBID 不可用，已回退到解析文本的确定性识别。",
            ),
            f"GROBID 未使用：{exc}",
        )
    finally:
        if temporary:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    if not entries:
        return (
            [],
            GrobidOut(
                configured=True,
                status="empty",
                detail="GROBID 未返回参考文献条目，已回退到解析文本。",
            ),
            "GROBID 未返回参考文献条目，已回退到解析文本的确定性识别。",
        )
    return [entry.to_entry() for entry in entries], GrobidOut(
        configured=True, status="used"
    ), None


@router.get(
    "/papers/{paper_id}/versions/{version_id}/references", response_model=ReferencesOut
)
def read_references(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ReferencesOut:
    project, _role = require_project(db, user, project_id, "viewer")
    version = _load_version(db, project_id, paper_id, version_id)
    if version.current_parse_job_id is None:
        # Unparsed: no deterministic list exists, so no parser (GROBID included) is called.
        raise ApiError(
            422,
            "references_not_parsed",
            "this PDF version has not been parsed yet",
        )
    parse_job_id = version.current_parse_job_id
    paper = _load_paper(db, project_id, paper_id)

    block_count, total_chars = db.execute(
        select(
            func.count(PaperBlock.id),
            func.coalesce(func.sum(func.char_length(PaperBlock.text)), 0),
        ).where(
            PaperBlock.parse_job_id == parse_job_id,
            PaperBlock.paper_version_id == version.id,
        )
    ).one()
    if block_count > MAX_BLOCKS or total_chars > MAX_TOTAL_CHARS:
        raise ApiError(
            422,
            "document_too_large",
            "this parsed version is too large for reference analysis",
            {"blocks": block_count, "characters": total_chars, "limit": MAX_BLOCKS},
        )

    headers = {"Cache-Control": "private, no-store", "X-References-Version": str(version.id)}
    if block_count == 0:
        grobid_status = "not_configured" if not grobid.configured(settings) else "empty"
        response.headers.update(
            {
                **headers,
                "X-References-Mode": "parsed_blocks",
                "X-References-Grobid": grobid_status,
            }
        )
        return ReferencesOut(
            paper_id=paper.id,
            version_id=version.id,
            version_no=version.version_no,
            parse_job_id=parse_job_id,
            generated_at=utcnow(),
            mode="parsed_blocks",
            grobid=GrobidOut(
                configured=grobid.configured(settings),
                status=cast(GrobidState, grobid_status),
            ),
            references=[],
            citations=[],
            unmatched_markers=[],
            uncited_references=[],
            counts=ReferenceCountsOut(
                references=0,
                citations=0,
                matched_citations=0,
                unmatched_citations=0,
                uncited_references=0,
            ),
            truncated=False,
            empty_reason="no_text",
            warnings=["当前解析没有任何文本块。"],
        )

    blocks = _load_blocks(db, version, parse_job_id)
    grobid_entries, grobid_out, grobid_warning = _grobid_entries(settings, version)
    mode: Literal["parsed_blocks", "grobid"] = "grobid" if grobid_entries else "parsed_blocks"
    analysis = reference_analysis.analyse(
        blocks,
        grobid_entries if grobid_entries else None,
        grobid_warning=grobid_warning,
    )

    cited = {
        index for citation in analysis.citations for index in citation.reference_indices
    }
    references = [
        _entry_out(entry, cited, paper, version) for entry in analysis.references
    ]
    citations = [
        _citation_out(citation, analysis.references, paper, version)
        for citation in analysis.citations
    ]
    matched = sum(1 for citation in citations if citation.matched)
    counts = ReferenceCountsOut(
        references=len(references),
        citations=len(citations),
        matched_citations=matched,
        unmatched_citations=len(citations) - matched,
        uncited_references=len(analysis.uncited_references),
    )
    response.headers.update(
        {**headers, "X-References-Mode": mode, "X-References-Grobid": grobid_out.status}
    )
    return ReferencesOut(
        paper_id=paper.id,
        version_id=version.id,
        version_no=version.version_no,
        parse_job_id=parse_job_id,
        generated_at=utcnow(),
        mode=mode,
        grobid=grobid_out,
        references=references,
        citations=citations,
        unmatched_markers=_unmatched(analysis.citations, paper, version),
        uncited_references=analysis.uncited_references,
        counts=counts,
        truncated=analysis.truncated,
        empty_reason=cast(Literal["no_references", "no_text"] | None, analysis.empty_reason),
        warnings=analysis.warnings,
    )


# Keep the binding explicit: a version re-parsed after this read would produce a different
# parse_job_id, and the response states the one it used. No row is ever written here.
__all__ = ["router", "MAX_BLOCKS", "MAX_TOTAL_CHARS"]
