"""Automatic literature surveys over an explicit set of parsed papers (LIT-13).

The client sends paper IDs and, optionally, the exact version it is looking at. The server
never accepts corpus text: it reads the blocks of those versions from PostgreSQL, numbers
them, and verifies every citation and every evidence quote against that same corpus. A model
answer whose evidence cannot be found in the corpus is refused, not repaired.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC
from typing import Literal

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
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
    SurveyOut,
    SurveyReferenceOut,
    SurveyRequest,
    SurveySectionOut,
    UnavailablePaperOut,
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


@dataclass
class SurveySource:
    """One numbered block as the model saw it."""

    number: int
    paper_index: int
    block: PaperBlock
    paper: Paper
    version: PaperVersion


def _empty(
    topic: str,
    reason: Literal["no_papers", "no_parsed_papers", "no_text"],
    unavailable: list[UnavailablePaperOut],
) -> SurveyOut:
    return SurveyOut(
        status="empty",
        empty_reason=reason,
        topic=topic,
        unavailable=unavailable,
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


def _corpus(
    db: Session, settings: Settings, entries: list[tuple[Paper, PaperVersion | None]]
) -> tuple[
    list[SurveySource],
    list[UnavailablePaperOut],
    Literal["no_papers", "no_parsed_papers", "no_text"] | None,
]:
    """Numbered blocks of the usable versions, or an explicit empty reason and no model call."""
    if not entries:
        return [], [], "no_papers"

    usable: list[tuple[Paper, PaperVersion]] = []
    unavailable: list[UnavailablePaperOut] = []
    for paper, version in entries:
        if version is None:
            unavailable.append(
                UnavailablePaperOut(paper_id=paper.id, paper_title=paper.title, reason="no_file")
            )
        elif version.current_parse_job_id is None:
            unavailable.append(
                UnavailablePaperOut(paper_id=paper.id, paper_title=paper.title, reason="not_parsed")
            )
        else:
            usable.append((paper, version))
    if not usable:
        return [], unavailable, "no_parsed_papers"

    jobs = {version.current_parse_job_id for _paper, version in usable}
    total = (
        db.scalar(
            select(func.coalesce(func.sum(func.char_length(PaperBlock.text)), 0)).where(
                PaperBlock.parse_job_id.in_(list(jobs))
            )
        )
        or 0
    )
    if total == 0:
        for paper, _version in usable:
            unavailable.append(
                UnavailablePaperOut(paper_id=paper.id, paper_title=paper.title, reason="no_text")
            )
        return [], unavailable, "no_text"
    if total > settings.model_context_chars:
        raise ApiError(
            422,
            "context_too_large",
            "the selected papers are too long for one survey; choose fewer papers",
            {"characters": total, "limit": settings.model_context_chars},
        )

    blocks = list(
        db.scalars(
            select(PaperBlock)
            .where(PaperBlock.parse_job_id.in_(list(jobs)))
            .order_by(PaperBlock.paper_version_id, PaperBlock.seq)
        ).all()
    )
    present = {block.paper_version_id for block in blocks}
    with_text = [(paper, version) for paper, version in usable if version.id in present]
    present_papers = {paper.id for paper, _version in with_text}
    for paper, _version in usable:
        if paper.id not in present_papers:
            unavailable.append(
                UnavailablePaperOut(paper_id=paper.id, paper_title=paper.title, reason="no_text")
            )
    order = {version.id: index for index, (_paper, version) in enumerate(with_text)}
    blocks.sort(key=lambda block: (order[block.paper_version_id], block.seq))
    papers = {version.id: paper for paper, version in with_text}
    versions = {version.id: version for _paper, version in with_text}
    sources = [
        SurveySource(
            number=number,
            paper_index=order[block.paper_version_id] + 1,
            block=block,
            paper=papers[block.paper_version_id],
            version=versions[block.paper_version_id],
        )
        for number, block in enumerate(blocks, start=1)
    ]
    return sources, unavailable, None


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
            title = model.xml_attr(source.paper.title or "(untitled)")
            lines.append(f'<document paper="{source.paper_index}" title="{title}">')
        lines.append(
            f'<block n="{source.number}" paper="{source.paper_index}" '
            f'page="{source.block.page_no}">{model.xml_text(source.block.text)}</block>'
        )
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
    """Valid paper indices in model order without duplicates, and how many were invented."""
    known = {source.paper_index for source in sources}
    references: list[SurveyReferenceOut] = []
    seen: set[int] = set()
    dropped = 0
    for number in numbers:
        if number not in known:
            dropped += 1
            continue
        if number in seen:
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
    start = source.block.text.find(quote)
    if not quote or start < 0:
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


@router.post("/papers/survey", response_model=SurveyOut)
def generate_survey(
    project_id: uuid.UUID,
    body: SurveyRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SurveyOut:
    project: Project
    project, _ = require_capability_project(db, user, project_id, "run")
    response.headers["Cache-Control"] = "private, no-store"

    entries = _selection(db, project_id, body)
    sources, unavailable, empty_reason = _corpus(db, settings, entries)
    if empty_reason is not None:
        return _empty(body.topic, empty_reason, unavailable)

    prompt = build_survey_prompt(sources, body.topic, body.language, body.sections)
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
        survey, dropped_references, dropped_citations = _present(result, sources, body)
    except model.ModelFailure as failure:
        model.finish(db, call, result=None, failure=failure)
        raise failure.error from None
    model.finish(db, call, result=result)
    return SurveyOut(
        status="completed",
        topic=body.topic,
        unavailable=unavailable,
        survey=survey,
        dropped_references=dropped_references,
        dropped_citations=dropped_citations,
        model=result.model,
        usage=AskUsageOut(
            input_tokens=result.input_tokens, output_tokens=result.output_tokens
        ),
        generated_at=utcnow().astimezone(UTC),
    )
