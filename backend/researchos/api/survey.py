"""Automatic literature surveys over an explicit set of parsed papers (LIT-13).

The client sends paper IDs and, optionally, the exact version it is looking at. The server
never accepts corpus text: it reads the blocks of those versions from PostgreSQL, numbers
them, and verifies every citation and every evidence quote against that same corpus. A model
answer whose evidence cannot be found in the corpus is refused, not repaired.

Complex selections are bounded deterministically: a corpus larger than the model budget is
truncated at a whole-block boundary in request order (never mid-block, so every stored quote
stays verbatim), unavailable papers are reported per paper, and an oversized model reply is
refused before any evidence or citation is validated.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import model
from researchos.api.ask import _load_version
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import ModelCall, Paper, PaperBlock, PaperVersion, Project, User, utcnow
from researchos.pdf_geometry import range_box
from researchos.schemas import (
    AskUsageOut,
    SurveyBodyOut,
    SurveyEvidenceOut,
    SurveyReferenceOut,
    SurveyRequest,
    SurveySectionOut,
)
from researchos.security import (
    current_user,
    require_capability_project,
)

router = APIRouter(prefix="/projects/{project_id}", tags=["survey"])

# The model_calls.kind CHECK constraint has no survey value and this change may not migrate the
# schema. A survey is a summary-shaped call, so it is audited under that existing kind.
SURVEY_CALL_KIND = "summary"
# Markers such as [1] in generated prose. Only provided paper numbers survive; others are
# removed and counted, so an invented marker never reaches the reader.
INLINE_MARKER = re.compile(r"\[(\d{1,3})\]")

EmptyReason = Literal["no_papers", "no_parsed_papers", "no_text"]
TruncationReason = Literal["context_budget"]

# Deterministic upper bounds for one model reply. They are checked before any evidence or
# citation validation, so a pathological reply cannot make the server walk an unbounded list.
# A real survey is far smaller; these only reject content no valid answer needs.
MAX_REPLY_TITLE_CHARS = 1_000
MAX_REPLY_HEADING_CHARS = 500
MAX_REPLY_SECTION_CHARS = 40_000
MAX_REPLY_QUOTE_CHARS = 20_000
MAX_REPLY_EVIDENCE = 32
MAX_REPLY_PAPER_NUMBERS = 64
MAX_REPLY_REFERENCES = 64
MAX_REPLY_TOTAL_CHARS = 500_000


class SurveyUnavailableOut(BaseModel):
    """An unavailable paper, with `context_budget` for papers dropped by truncation."""

    paper_id: uuid.UUID
    paper_title: str | None
    reason: Literal["no_file", "not_parsed", "no_text", "context_budget"]


class SurveyCorpusOut(BaseModel):
    """What the server offered, what it sent, and what the context budget removed."""

    selected_papers: int = 0
    available_papers: int = 0
    used_papers: int = 0
    partial_papers: int = 0
    available_blocks: int = 0
    used_blocks: int = 0
    available_characters: int = 0
    used_characters: int = 0
    omitted_blocks: int = 0
    omitted_characters: int = 0
    character_limit: int = 0


class SurveyResponseOut(BaseModel):
    """SurveyOut plus the explicit truncation state. Fields have defaults so older clients
    and empty responses keep the same shape."""

    status: Literal["completed", "empty"] = "completed"
    empty_reason: EmptyReason | None = None
    unavailable: list[SurveyUnavailableOut] = Field(default_factory=list)
    topic: str | None = None
    survey: SurveyBodyOut | None = None
    dropped_references: int = 0
    dropped_citations: int = 0
    truncated: bool = False
    truncation_reason: TruncationReason | None = None
    corpus: SurveyCorpusOut | None = None
    model: str | None = None
    usage: AskUsageOut | None = None
    generated_at: datetime | None = None


@dataclass
class SurveySource:
    """One numbered block as the model saw it."""

    number: int
    paper_index: int
    block: PaperBlock
    paper: Paper
    version: PaperVersion


@dataclass
class SurveyCorpus:
    sources: list[SurveySource]
    unavailable: list[SurveyUnavailableOut]
    empty_reason: EmptyReason | None
    truncated: bool
    stats: SurveyCorpusOut


def _empty(
    topic: str,
    reason: EmptyReason,
    unavailable: list[SurveyUnavailableOut],
    stats: SurveyCorpusOut,
    truncated: bool = False,
) -> SurveyResponseOut:
    return SurveyResponseOut(
        status="empty",
        empty_reason=reason,
        topic=topic,
        unavailable=unavailable,
        truncated=truncated,
        truncation_reason="context_budget" if truncated else None,
        corpus=stats,
    )


def _selection(
    db: Session, project_id: uuid.UUID, body: SurveyRequest
) -> list[tuple[Paper, PaperVersion | None]]:
    """The selected papers in request order, bound to a project version or the current one."""
    ids = [item.paper_id for item in body.papers]
    wanted = set(ids)
    papers = {
        paper.id: paper
        for paper in db.scalars(
            select(Paper).where(Paper.project_id == project_id, Paper.id.in_(wanted))
        )
    }
    if len(papers) != len(wanted):
        # A foreign or unknown id refuses the whole request, so nothing leaks about it.
        raise not_found("paper")

    entries: list[tuple[Paper, PaperVersion | None]] = []
    for item in body.papers:
        paper = papers[item.paper_id]
        version: PaperVersion | None
        if item.version_id is not None:
            version = _load_version(db, project_id, paper.id, item.version_id)
        elif paper.current_version_id is not None:
            version = db.get(PaperVersion, paper.current_version_id)
        else:
            version = None
        entries.append((paper, version))
    return entries


def _numbered(
    candidates: list[tuple[Paper, PaperVersion, PaperBlock]]
) -> list[SurveySource]:
    """Number blocks globally and papers in first-appearance order (request order)."""
    paper_numbers: dict[uuid.UUID, int] = {}
    sources: list[SurveySource] = []
    for number, (paper, version, block) in enumerate(candidates, start=1):
        if version.id not in paper_numbers:
            paper_numbers[version.id] = len(paper_numbers) + 1
        sources.append(
            SurveySource(
                number=number,
                paper_index=paper_numbers[version.id],
                block=block,
                paper=paper,
                version=version,
            )
        )
    return sources


def _document_open(paper_index: int, title: str | None) -> str:
    return (
        f'<document paper="{paper_index}" '
        f'title="{model.xml_attr(title or "(untitled)")}">'
    )


def _block_line(source: SurveySource) -> str:
    return (
        f'<block n="{source.number}" paper="{source.paper_index}" '
        f'page="{source.block.page_no}">{model.xml_text(source.block.text)}</block>'
    )


def _corpus(
    db: Session,
    settings: Settings,
    entries: list[tuple[Paper, PaperVersion | None]],
    topic: str,
    language: str,
    sections: int,
) -> SurveyCorpus:
    """Numbered blocks of the usable versions, bounded to the model context budget.

    Papers that are missing a file, unparsed or have no text are isolated: the remaining
    papers still produce a survey and every omission is reported. If the full corpus does not
    fit, the longest prefix of whole blocks that fits is sent; blocks after it are omitted and
    counted, never trimmed inside a block, so a stored quote is still exactly verifiable.
    """
    limit = settings.model_context_chars
    stats = SurveyCorpusOut(selected_papers=len(entries), character_limit=limit)
    if not entries:
        return SurveyCorpus([], [], "no_papers", False, stats)

    usable: list[tuple[Paper, PaperVersion]] = []
    unavailable: list[SurveyUnavailableOut] = []
    for paper, version in entries:
        if version is None:
            unavailable.append(
                SurveyUnavailableOut(
                    paper_id=paper.id, paper_title=paper.title, reason="no_file"
                )
            )
        elif version.current_parse_job_id is None:
            unavailable.append(
                SurveyUnavailableOut(
                    paper_id=paper.id, paper_title=paper.title, reason="not_parsed"
                )
            )
        else:
            usable.append((paper, version))
    if not usable:
        return SurveyCorpus([], unavailable, "no_parsed_papers", False, stats)

    jobs = {version.current_parse_job_id for _paper, version in usable}
    blocks = list(
        db.scalars(
            select(PaperBlock).where(PaperBlock.parse_job_id.in_(list(jobs)))
        ).all()
    )
    by_version: dict[uuid.UUID, list[PaperBlock]] = {
        version.id: [] for _paper, version in usable
    }
    for block in blocks:
        if block.paper_version_id in by_version:
            by_version[block.paper_version_id].append(block)
    for version_blocks in by_version.values():
        version_blocks.sort(key=lambda block: (block.seq, str(block.id)))

    with_text: list[tuple[Paper, PaperVersion]] = []
    for paper, version in usable:
        has_text = any(block.text for block in by_version[version.id])
        if has_text:
            with_text.append((paper, version))
        else:
            unavailable.append(
                SurveyUnavailableOut(
                    paper_id=paper.id, paper_title=paper.title, reason="no_text"
                )
            )
    if not with_text:
        return SurveyCorpus([], unavailable, "no_text", False, stats)

    # Whole non-empty blocks only: a shortened block would break exact quote verification.
    candidates: list[tuple[Paper, PaperVersion, PaperBlock]] = []
    for paper, version in with_text:
        for block in by_version[version.id]:
            if block.text:
                candidates.append((paper, version, block))

    available_chars = sum(len(block.text) for _paper, _version, block in candidates)
    stats.available_papers = len(with_text)
    stats.available_blocks = len(candidates)
    stats.available_characters = available_chars

    full_sources = _numbered(candidates)
    # Cost the prompt incrementally instead of rendering the whole (possibly very large)
    # corpus just to learn it does not fit. Adding a block or a document only grows the
    # prompt, so the first block that crosses the limit ends the kept prefix.
    base = len(build_survey_prompt([], topic, language, sections))
    cost = base
    kept = 0
    current_paper: uuid.UUID | None = None
    for index, source in enumerate(full_sources):
        if source.paper.id != current_paper:
            current_paper = source.paper.id
            cost += len(_document_open(source.paper_index, source.paper.title)) + 1
            cost += len("</document>") + 1
        cost += len(_block_line(source)) + 1
        if cost > limit:
            break
        kept = index + 1
    truncated = kept < len(candidates)
    if truncated and kept == 0:
        # Not even one whole block fits: an explicit context error, never a silently
        # empty survey and never a sliced block that would break quote verification.
        raise ApiError(
            422,
            "context_too_large",
            "the selected papers are too long for one survey; choose fewer papers",
            {"characters": max(available_chars, base), "limit": limit},
        )
    candidates = candidates[:kept]
    sources = full_sources[:kept]

    used_chars = sum(len(block.text) for _paper, _version, block in candidates)
    total_by_version = {
        version.id: sum(1 for block in by_version[version.id] if block.text)
        for _paper, version in with_text
    }
    used_by_version: dict[uuid.UUID, int] = {}
    for _paper, version, _block in candidates:
        used_by_version[version.id] = used_by_version.get(version.id, 0) + 1
    for paper, version in with_text:
        if version.id not in used_by_version:
            # This paper was parsed, but the budget ended before any of its blocks.
            unavailable.append(
                SurveyUnavailableOut(
                    paper_id=paper.id,
                    paper_title=paper.title,
                    reason="context_budget",
                )
            )

    stats.used_papers = len(used_by_version)
    stats.partial_papers = sum(
        1
        for version_id, used in used_by_version.items()
        if used < total_by_version[version_id]
    )
    stats.used_blocks = len(candidates)
    stats.used_characters = used_chars
    stats.omitted_blocks = stats.available_blocks - stats.used_blocks
    stats.omitted_characters = available_chars - used_chars
    return SurveyCorpus(sources, unavailable, None, truncated, stats)


def build_survey_prompt(
    sources: list[SurveySource], topic: str, language: str, sections: int
) -> str:
    lines = ["<documents>"]
    current: uuid.UUID | None = None
    for source in sources:
        if source.paper.id != current:
            if current is not None:
                lines.append("</document>")
            current = source.paper.id
            lines.append(_document_open(source.paper_index, source.paper.title))
        lines.append(_block_line(source))
    if current is not None:
        lines.append("</document>")
    lines.append("</documents>")
    lines.append(f"<topic>{model.xml_text(topic)}</topic>")
    language_name = "Chinese" if language == "zh" else "English"
    lines.append(
        f"<instructions>Write in {language_name}. Produce exactly {sections} "
        "thematic sections.</instructions>"
    )
    return "\n".join(lines)


def _failure(result: model.ModelResult, detail: dict) -> model.ModelFailure:
    return model.ModelFailure(
        ApiError(
            502,
            "survey_evidence_invalid",
            "the model returned a survey whose evidence cannot be verified against the papers",
            detail,
        ),
        "bad_output",
        result.request_id,
    )


def _oversized(
    result: model.ModelResult[model.RawSurvey],
    field: str,
    size: int,
    limit: int,
) -> model.ModelFailure:
    """A reply no valid survey needs; refuse it before walking its contents."""
    return model.ModelFailure(
        ApiError(
            502,
            "model_bad_output",
            "the model returned an answer that cannot be used",
            {"reason": "reply_too_large", "field": field, "size": size, "limit": limit},
        ),
        "bad_output",
        result.request_id,
    )


def _check_reply_bounds(
    result: model.ModelResult[model.RawSurvey], body: SurveyRequest
) -> None:
    """Bound every collection and text field before evidence/citation validation.

    A section-count mismatch is left to `_present`, which already rejects it without
    walking the sections; this function only needs to keep a well-sized reply's contents
    finite.
    """
    answer = result.answer
    if len(answer.title) > MAX_REPLY_TITLE_CHARS:
        raise _oversized(result, "title", len(answer.title), MAX_REPLY_TITLE_CHARS)
    if len(answer.references) > MAX_REPLY_REFERENCES:
        raise _oversized(
            result, "references", len(answer.references), MAX_REPLY_REFERENCES
        )
    if len(answer.sections) != body.sections:
        return

    total = len(answer.title)
    for raw in (answer.introduction, *answer.sections, answer.future_directions):
        if len(raw.heading) > MAX_REPLY_HEADING_CHARS:
            raise _oversized(
                result, "heading", len(raw.heading), MAX_REPLY_HEADING_CHARS
            )
        if len(raw.text) > MAX_REPLY_SECTION_CHARS:
            raise _oversized(result, "text", len(raw.text), MAX_REPLY_SECTION_CHARS)
        if len(raw.papers) > MAX_REPLY_PAPER_NUMBERS:
            raise _oversized(
                result, "papers", len(raw.papers), MAX_REPLY_PAPER_NUMBERS
            )
        if len(raw.evidence) > MAX_REPLY_EVIDENCE:
            raise _oversized(
                result, "evidence", len(raw.evidence), MAX_REPLY_EVIDENCE
            )
        total += len(raw.heading) + len(raw.text) + len(raw.papers)
        for item in raw.evidence:
            if len(item.quote) > MAX_REPLY_QUOTE_CHARS:
                raise _oversized(
                    result, "quote", len(item.quote), MAX_REPLY_QUOTE_CHARS
                )
            total += len(item.quote)
        if total > MAX_REPLY_TOTAL_CHARS:
            raise _oversized(result, "survey", total, MAX_REPLY_TOTAL_CHARS)


def _reference(index: int, sources: list[SurveySource]) -> SurveyReferenceOut:
    source = next(item for item in sources if item.paper_index == index)
    paper = source.paper
    return SurveyReferenceOut(
        paper_id=paper.id,
        paper_title=paper.title,
        authors=paper.authors or [],
        year=paper.year,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        version_id=source.version.id,
    )


def _references(
    numbers: list[int], sources: list[SurveySource]
) -> tuple[list[SurveyReferenceOut], int]:
    """Valid paper indices in model order without duplicates, and how many were dropped.

    Out-of-range numbers and repeated numbers are both counted: a dropped citation stays
    visible in `dropped_references` / `dropped_citations` instead of disappearing. Two
    distinct selected papers with the same title (or the same normalized DOI, which the
    project uniqueness rule normally prevents) stay distinct references because they have
    different paper IDs and versions.
    """
    known = {source.paper_index for source in sources}
    references: list[SurveyReferenceOut] = []
    seen: set[int] = set()
    dropped = 0
    for number in numbers:
        if number not in known:
            dropped += 1
            continue
        if number in seen:
            dropped += 1
            continue
        seen.add(number)
        references.append(_reference(number, sources))
    return references, dropped


def _repair_markers(text: str, sources: list[SurveySource]) -> tuple[str, int]:
    known = {source.paper_index for source in sources}
    dropped = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal dropped
        if int(match.group(1)) in known:
            return match.group(0)
        dropped += 1
        return ""

    return INLINE_MARKER.sub(replace, text).strip(), dropped


def _evidence(
    raw: model.RawSurveyEvidence, lookup: dict[int, SurveySource]
) -> SurveyEvidenceOut:
    source = lookup.get(raw.block)
    if source is None or source.paper_index != raw.paper:
        raise ValueError("unknown_block")
    if raw.page != source.block.page_no:
        raise ValueError("page_mismatch")
    quote = raw.quote.strip()
    # A quote longer than its block cannot be a substring; reject before `find` walks it.
    if not quote or len(quote) > len(source.block.text):
        raise ValueError("quote_not_in_block")
    start = source.block.text.find(quote)
    if start < 0:
        raise ValueError("quote_not_in_block")
    end = start + len(quote)
    return SurveyEvidenceOut(
        paper_id=source.paper.id,
        paper_title=source.paper.title,
        version_id=source.version.id,
        block_id=source.block.id,
        seq=source.block.seq,
        page_no=source.block.page_no,
        quote=quote,
        range=(start, end),
        range_bbox=range_box(source.block, (start, end)),
    )


def _section(
    raw: model.RawSurveySection,
    label: str,
    sources: list[SurveySource],
    lookup: dict[int, SurveySource],
    result: model.ModelResult,
) -> tuple[SurveySectionOut, int, int]:
    heading = raw.heading.strip()
    text = raw.text.strip()
    if not heading or not text:
        raise _failure(result, {"section": label, "reason": "empty_section"})

    evidence: list[SurveyEvidenceOut] = []
    evidence_papers: list[int] = []
    for item in raw.evidence:
        try:
            evidence.append(_evidence(item, lookup))
        except ValueError as exc:
            raise _failure(
                result,
                {"section": label, "reason": str(exc), "block": item.block, "paper": item.paper},
            ) from None
        evidence_papers.append(item.paper)
    if not evidence:
        raise _failure(result, {"section": label, "reason": "no_evidence"})

    references, dropped = _references(raw.papers, sources)
    if not references:
        # Repair: a section with verified evidence already names the papers it draws on.
        references = [
            _reference(index, sources) for index in sorted(set(evidence_papers))
        ]
    text, marker_drops = _repair_markers(text, sources)
    if not text:
        raise _failure(result, {"section": label, "reason": "empty_section"})
    return (
        SurveySectionOut(
            heading=heading, text=text, references=references, evidence=evidence
        ),
        dropped,
        marker_drops,
    )


def _present(
    result: model.ModelResult[model.RawSurvey],
    sources: list[SurveySource],
    body: SurveyRequest,
) -> tuple[SurveyBodyOut, int, int]:
    answer = result.answer
    title = answer.title.strip()
    sections = answer.sections
    if not title or not sections:
        raise _failure(result, {"reason": "empty_output"})
    if len(sections) != body.sections:
        raise _failure(
            result,
            {"reason": "section_count", "expected": body.sections, "got": len(sections)},
        )

    lookup = {source.number: source for source in sources}
    introduction, intro_dropped, intro_markers = _section(
        answer.introduction, "introduction", sources, lookup, result
    )
    rendered: list[SurveySectionOut] = []
    dropped_citations = intro_dropped + intro_markers
    for index, raw in enumerate(sections, start=1):
        section, dropped, markers = _section(
            raw, f"sections[{index}]", sources, lookup, result
        )
        rendered.append(section)
        dropped_citations += dropped + markers
    future, future_dropped, future_markers = _section(
        answer.future_directions, "future_directions", sources, lookup, result
    )
    dropped_citations += future_dropped + future_markers

    references, dropped_references = _references(answer.references, sources)
    # A section may cite a paper the model forgot to repeat at the top level: add it, but do
    # not add a paper that appears nowhere in the survey.
    cited = {
        reference.paper_id
        for section in (introduction, *rendered, future)
        for reference in section.references
    }
    known_ids = {reference.paper_id for reference in references}
    for source in sources:
        if source.paper.id in cited and source.paper.id not in known_ids:
            references.append(_reference(source.paper_index, sources))
            known_ids.add(source.paper.id)
    references.sort(
        key=lambda item: next(
            source.paper_index for source in sources if source.paper.id == item.paper_id
        )
    )

    return (
        SurveyBodyOut(
            title=title,
            introduction=introduction,
            sections=rendered,
            future_directions=future,
            references=references,
        ),
        dropped_references,
        dropped_citations,
    )


@router.post("/papers/survey", response_model=SurveyResponseOut)
def generate_survey(
    project_id: uuid.UUID,
    body: SurveyRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SurveyResponseOut:
    project: Project
    project, _ = require_capability_project(db, user, project_id, "run")
    response.headers["Cache-Control"] = "private, no-store"

    entries = _selection(db, project_id, body)
    corpus = _corpus(
        db, settings, entries, body.topic, body.language, body.sections
    )
    if corpus.empty_reason is not None:
        return _empty(
            body.topic,
            corpus.empty_reason,
            corpus.unavailable,
            corpus.stats,
            truncated=corpus.truncated,
        )

    prompt = build_survey_prompt(corpus.sources, body.topic, body.language, body.sections)
    model.require_configured(settings)
    call: ModelCall = model.charge(
        db,
        settings,
        user_id=user.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        kind=SURVEY_CALL_KIND,
    )
    try:
        result = model.survey(settings, prompt)
        _check_reply_bounds(result, body)
        survey, dropped_references, dropped_citations = _present(result, corpus.sources, body)
    except model.ModelFailure as failure:
        model.finish(db, call, result=None, failure=failure)
        raise failure.error from None
    model.finish(db, call, result=result)
    return SurveyResponseOut(
        status="completed",
        topic=body.topic,
        unavailable=corpus.unavailable,
        survey=survey,
        dropped_references=dropped_references,
        dropped_citations=dropped_citations,
        truncated=corpus.truncated,
        truncation_reason="context_budget" if corpus.truncated else None,
        corpus=corpus.stats,
        model=result.model,
        usage=AskUsageOut(
            input_tokens=result.input_tokens, output_tokens=result.output_tokens
        ),
        generated_at=utcnow().astimezone(UTC),
    )
