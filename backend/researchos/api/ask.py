"""Questions about the papers in a project, answered with evidence (specs/007)."""

import hashlib
import json
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, undefer

from researchos import (
    graph_retrieval,
    knowledge,
    lightrag_backend,
    model,
    paperqa_adapter,
    summary_cache,
)
from researchos.api.papers import _load_version
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    ModelCall,
    Paper,
    PaperBlock,
    PaperSummaryCache,
    PaperVersion,
    Project,
    User,
    utcnow,
)
from researchos.pdf_geometry import range_box
from researchos.schemas import (
    AnswerSegmentOut,
    AskOut,
    AskRequest,
    AskSelection,
    AskTurn,
    AskUsageOut,
    BatchSummaryOut,
    BatchSummaryRequest,
    EvidenceOut,
    KnowledgeHitOut,
    KnowledgeQuery,
    PaperSummaryError,
    PaperSummaryFailure,
    PaperSummaryOut,
    ReaderQuestion,
    SummaryRequest,
    UnavailablePaperOut,
)
from researchos.security import (
    current_user,
    require_capability_project,
    require_project,
)

router = APIRouter(prefix="/projects/{project_id}", tags=["ask"])
log = logging.getLogger(__name__)

MAX_EVIDENCE = 5
MAX_RETRIEVED = 24
# Bump when the summary pipeline changes in a way not captured by the rendered prompt.
SUMMARY_CACHE_REVISION = 1

SUMMARY_QUESTIONS = {
    "zh": (
        "请用中文概括这篇论文的核心贡献，写成 3 至 5 个短段落，"
        "说明它解决什么问题、提出什么方法、得到什么结果。"
    ),
    "en": (
        "Summarize the core contributions of this paper in 3 to 5 short paragraphs: what problem "
        "it addresses, what method it proposes, and what results it reports."
    ),
}


@dataclass
class Source:
    """A block as the model saw it, under the number the model was told."""

    number: int
    block: PaperBlock
    paper: Paper
    span: tuple[int, int] | None = None

    @property
    def text(self) -> str:
        if self.span is None:
            return self.block.text
        start, end = self.span
        return self.block.text[start:end]


def _select_papers(db: Session, project_id: uuid.UUID, ids: list[uuid.UUID] | None) -> list[Paper]:
    query = select(Paper).where(Paper.project_id == project_id)
    if ids is not None:
        wanted = set(ids)
        query = query.where(Paper.id.in_(wanted))
    papers = list(db.scalars(query.order_by(Paper.created_at, Paper.id)))
    if ids is not None and len(papers) != len(set(ids)):
        # One foreign or unknown id refuses the whole request, so nothing leaks about it.
        raise not_found("paper")
    return papers


def _readable(
    db: Session, papers: list[Paper], selected_version: PaperVersion | None
) -> tuple[list[tuple[Paper, PaperVersion]], list[UnavailablePaperOut]]:
    usable: list[tuple[Paper, PaperVersion]] = []
    unavailable: list[UnavailablePaperOut] = []
    for paper in papers:
        reason: Literal["no_file", "not_parsed"]
        version: PaperVersion | None
        if selected_version and selected_version.paper_id == paper.id:
            version = selected_version
        else:
            version = (
                db.get(PaperVersion, paper.current_version_id) if paper.current_version_id else None
            )
        if version is None:
            reason = "no_file"
        elif version.current_parse_job_id is None:
            reason = "not_parsed"
        else:
            usable.append((paper, version))
            continue
        unavailable.append(
            UnavailablePaperOut(paper_id=paper.id, paper_title=paper.title, reason=reason)
        )
    return usable, unavailable


def build_prompt(sources: list[Source], question: str, history: Sequence[AskTurn] = ()) -> str:
    lines = ["<documents>"]
    current: uuid.UUID | None = None
    index = 0
    for source in sources:
        if source.paper.id != current:
            if current is not None:
                lines.append("</document>")
            current = source.paper.id
            index += 1
            title = model.xml_attr(source.paper.title or "(untitled)")
            lines.append(f'<document paper="{index}" title="{title}">')
        lines.append(
            f'<block n="{source.number}" paper="{index}" page="{source.block.page_no}">'
            f"{model.xml_text(source.text)}</block>"
        )
    if current is not None:
        lines.append("</document>")
    lines.append("</documents>")
    if history:
        lines.append("<conversation>")
        for turn in history:
            lines.append(
                "<turn>"
                f"<previous_question>{model.xml_text(turn.question)}</previous_question>"
                f"<previous_answer>{model.xml_text(turn.answer)}</previous_answer>"
                "</turn>"
            )
        lines.append("</conversation>")
    lines.append(f"<question>{model.xml_text(question)}</question>")
    return "\n".join(lines)


def _evidence(source: Source) -> EvidenceOut:
    block = source.block
    return EvidenceOut(
        block_id=block.id,
        paper_id=source.paper.id,
        paper_title=source.paper.title,
        version_id=block.paper_version_id,
        seq=block.seq,
        page_no=block.page_no,
        text=source.text,
        range=source.span,
        range_bbox=range_box(block, source.span) if source.span else None,
    )


def evidence_slice(source: Source, start: int, end: int) -> EvidenceOut:
    """Evidence for one exact slice of a block, such as a quote the model copied."""
    return _evidence(
        Source(number=source.number, block=source.block, paper=source.paper, span=(start, end))
    )


def evidence_for(numbers: list[int], sources: dict[int, Source]) -> tuple[list[EvidenceOut], int]:
    """The blocks behind a segment, from the database, and how many numbers were not ours."""
    evidence: list[EvidenceOut] = []
    dropped = 0
    seen: set[int] = set()
    for number in numbers:
        source = sources.get(number)
        if source is None:
            dropped += 1
            continue
        if number in seen or len(evidence) >= MAX_EVIDENCE:
            continue
        seen.add(number)
        evidence.append(_evidence(source))
    return evidence, dropped


def _present(
    result: model.ModelResult[model.RawAnswer],
    sources: dict[int, Source],
    unavailable: list[UnavailablePaperOut],
    retrieved: bool = False,
) -> AskOut:
    segments: list[AnswerSegmentOut] = []
    dropped = 0
    if result.answer.answerable:
        for raw in result.answer.segments:
            text = raw.text.strip()
            if not text:
                continue
            evidence, unknown = evidence_for(raw.block_numbers, sources)
            dropped += unknown
            segments.append(
                AnswerSegmentOut(text=text, supported=bool(evidence), evidence=evidence)
            )
        if not segments:
            raise model.ModelFailure(
                ApiError(
                    502, "model_bad_output", "the model returned an answer that cannot be used"
                ),
                "bad_output",
                result.request_id,
            )
    return AskOut(
        answerable=result.answer.answerable,
        segments=segments,
        unavailable=unavailable,
        dropped_citations=dropped,
        retrieved=retrieved,
        model=result.model,
        usage=AskUsageOut(input_tokens=result.input_tokens, output_tokens=result.output_tokens),
    )


def _check_context(characters: int, limit: int) -> None:
    if characters > limit:
        raise ApiError(
            422,
            "context_too_large",
            "the selected papers or conversation are too long; choose a smaller scope",
            {"characters": characters, "limit": limit},
        )


def collect_sources(
    db: Session,
    project_id: uuid.UUID,
    settings: Settings,
    paper_ids: list[uuid.UUID] | None,
    *,
    selected_version: PaperVersion | None = None,
    history_chars: int = 0,
    retrieval_query: str | None = None,
    block_ids: set[uuid.UUID] | None = None,
) -> tuple[list[Source], list[UnavailablePaperOut]]:
    """The numbered blocks of the papers, or the refusal when there is nothing fit to send.

    ``block_ids`` narrows the read to an explicit selection of the current parse (specs
    limitations-analysis). Every requested id must be in that parse, otherwise nothing is sent.
    """
    papers = _select_papers(db, project_id, paper_ids)
    usable, unavailable = _readable(db, papers, selected_version)

    jobs = {version.current_parse_job_id: (paper, version) for paper, version in usable}
    total_query = select(func.coalesce(func.sum(func.char_length(PaperBlock.text)), 0)).where(
        PaperBlock.parse_job_id.in_(list(jobs))
    )
    if block_ids is not None:
        total_query = total_query.where(PaperBlock.id.in_(block_ids))
    total = db.scalar(total_query) or 0
    if total == 0:
        if block_ids is not None and jobs:
            raise ApiError(
                422,
                "invalid_selection",
                "the selected blocks are not available in the current parse",
            )
        # Parsed, but nothing came out of it: say so per paper rather than ask about nothing.
        for paper, _version in usable:
            unavailable.append(
                UnavailablePaperOut(paper_id=paper.id, paper_title=paper.title, reason="no_text")
            )
        raise ApiError(
            422,
            "no_readable_papers",
            "none of the papers has parsed text to answer from",
            {"unavailable": [u.model_dump(mode="json") for u in unavailable]},
        )
    limit = settings.model_context_chars
    over_budget = total + history_chars > limit
    if retrieval_query is not None and history_chars < limit and over_budget:
        budget = limit - history_chars
        retrieval_error: ApiError | None = None
        if settings.lightrag_enabled:
            try:
                lightrag_hits = lightrag_backend.retrieve(
                    db, project_id, settings, retrieval_query, MAX_RETRIEVED
                )
            except Exception as error:  # noqa: BLE001 - optional backend must not break ask
                # Optional backend: an unavailable index must not break existing answers.
                log.warning("lightrag retrieval unavailable (%s)", type(error).__name__)
                lightrag_hits = []
            if lightrag_hits:
                try:
                    return _lightrag_sources(usable, lightrag_hits, budget), unavailable
                except ApiError as error:
                    # Hits existed but none fit the budget: try the graph fallback below
                    # and re-raise the original refusal when nothing matches.
                    retrieval_error = error
        if settings.private_embedding_model_dir:
            # Preserve the existing private-index contract, including 409/503 refusals.
            return _retrieved_sources(
                db, project_id, usable, settings, retrieval_query, budget
            ), unavailable
        graph_sources = _graph_sources(
            db, project_id, usable, retrieval_query, budget
        )
        if graph_sources:
            return graph_sources, unavailable
        if retrieval_error is not None:
            raise retrieval_error
    _check_context(total + history_chars, limit)

    blocks_query = select(PaperBlock).where(PaperBlock.parse_job_id.in_(list(jobs)))
    if block_ids is not None:
        blocks_query = blocks_query.where(PaperBlock.id.in_(block_ids))
    blocks = db.scalars(
        blocks_query.order_by(PaperBlock.paper_version_id, PaperBlock.seq)
    ).all()
    if block_ids is not None and len(blocks) != len(block_ids):
        raise ApiError(
            422, "invalid_selection", "the selected blocks are not available in the current parse"
        )
    order = {version.id: position for position, (_p, version) in enumerate(usable)}
    blocks = sorted(blocks, key=lambda b: (order[b.paper_version_id], b.seq))
    by_version = {version.id: paper for paper, version in usable}
    sources = [
        Source(number=n, block=block, paper=by_version[block.paper_version_id])
        for n, block in enumerate(blocks, start=1)
    ]
    return sources, unavailable


def _retrieved_sources(
    db: Session,
    project_id: uuid.UUID,
    usable: list[tuple[Paper, PaperVersion]],
    settings: Settings,
    query: str,
    budget: int,
) -> list[Source]:
    papers = {version.id: paper for paper, version in usable}
    hits = knowledge.retrieve(
        db, project_id, [version for _, version in usable],
        settings.private_embedding_model_dir, query, MAX_RETRIEVED,
    )
    chosen: list[tuple[PaperBlock, int, int]] = []
    for hit in hits:
        length = hit.end - hit.start
        if length <= budget:
            chosen.append((hit.block, hit.start, hit.end))
            budget -= length
    if not chosen:
        raise ApiError(
            422, "no_retrievable_text", "no retrieved passage fits the question's context budget"
        )
    order = {version.id: index for index, (_, version) in enumerate(usable)}
    chosen.sort(key=lambda item: (order[item[0].paper_version_id], item[0].seq, item[1]))
    return [
        Source(n, block, papers[block.paper_version_id], (start, end))
        for n, (block, start, end) in enumerate(chosen, 1)
    ]


def _lightrag_sources(
    usable: list[tuple[Paper, PaperVersion]],
    hits: list[lightrag_backend.LightRAGHit],
    budget: int,
) -> list[Source]:
    """Turn LightRAG hits into numbered sources within the model's context budget."""
    papers = {version.id: paper for paper, version in usable}
    order = {version.id: index for index, (_, version) in enumerate(usable)}
    chosen: list[lightrag_backend.LightRAGHit] = []
    for hit in hits:
        if hit.version_id not in papers or hit.block.paper_version_id not in order:
            continue
        length = hit.end - hit.start
        if length <= budget:
            chosen.append(hit)
            budget -= length
    if not chosen:
        raise ApiError(
            422, "no_retrievable_text", "no retrieved passage fits the question's context budget"
        )
    chosen.sort(key=lambda hit: (order[hit.version_id], hit.seq, hit.start))
    return [
        Source(
            number,
            hit.block,
            papers[hit.version_id],
            (hit.start, hit.end),
        )
        for number, hit in enumerate(chosen, 1)
    ]


def _graph_sources(
    db: Session,
    project_id: uuid.UUID,
    usable: list[tuple[Paper, PaperVersion]],
    query: str,
    budget: int,
) -> list[Source]:
    """BRAIN-08 fallback: numbered sources from stored graph relations, within budget."""
    hits = graph_retrieval.rank_blocks(
        db, project_id, usable, query, budget=budget, limit=MAX_RETRIEVED
    )
    if not hits:
        return []
    papers = {version.id: paper for paper, version in usable}
    order = {version.id: index for index, (_paper, version) in enumerate(usable)}
    chosen = [hit for hit in hits if hit.block.paper_version_id in papers]
    if not chosen:
        return []
    # Number the sources in reading order while keeping the graph ranking for selection.
    chosen.sort(key=lambda hit: (order[hit.block.paper_version_id], hit.block.seq, hit.start))
    return [
        Source(
            number,
            hit.block,
            papers[hit.block.paper_version_id],
            (hit.start, hit.end),
        )
        for number, hit in enumerate(chosen, 1)
    ]


def _selected_source(
    db: Session, project: Project, version: PaperVersion, selected: AskSelection
) -> Source:
    block = db.scalar(
        select(PaperBlock)
        .options(undefer(PaperBlock.char_boxes))
        .where(
            PaperBlock.id == selected.block_id,
            PaperBlock.project_id == project.id,
            PaperBlock.paper_version_id == version.id,
            PaperBlock.parse_job_id == version.current_parse_job_id,
        )
    )
    start, end = selected.start, selected.end
    if (
        block is None
        or not 0 <= start < end <= len(block.text)
        or not block.text[start:end].strip()
    ):
        raise ApiError(
            422, "invalid_selection", "the selected text is not available in this version"
        )
    paper = _select_papers(db, project.id, [version.paper_id])[0]
    return Source(1, block, paper, (start, end))


def run_cited_question(
    db: Session,
    user: User,
    project: Project,
    settings: Settings,
    *,
    paper_ids: list[uuid.UUID] | None,
    question: str,
    kind: str,
    selected_version: PaperVersion | None = None,
    selection: AskSelection | None = None,
    history: Sequence[AskTurn] = (),
) -> AskOut:
    """Everything after the permission check, shared by questions and summaries."""
    history_chars = sum(len(turn.question) + len(turn.answer) for turn in history)
    if selection is not None and selected_version is not None:
        source = _selected_source(db, project, selected_version, selection)
        _check_context(len(source.text) + history_chars, settings.model_context_chars)
        sources = [source]
        unavailable: list[UnavailablePaperOut] = []
    else:
        sources, unavailable = collect_sources(
            db,
            project.id,
            settings,
            paper_ids,
            selected_version=selected_version,
            history_chars=history_chars,
            retrieval_query=(question if not history else f"{question}\n{history[-1].question}")
            if kind == "ask" else None,
        )
    out, _ = _generate_cited_answer(
        db,
        user,
        project,
        settings,
        sources=sources,
        unavailable=unavailable,
        question=question,
        kind=kind,
        history=history,
        retrieved=selection is None and any(source.span for source in sources),
    )
    return out


def _generate_cited_answer(
    db: Session,
    user: User,
    project: Project,
    settings: Settings,
    *,
    sources: list[Source],
    unavailable: list[UnavailablePaperOut],
    question: str,
    kind: str,
    retrieved: bool,
    history: Sequence[AskTurn] = (),
) -> tuple[AskOut, model.ModelResult[model.RawAnswer]]:
    lookup = {source.number: source for source in sources}
    model.require_configured(settings)
    call: ModelCall | None = None

    def ask_model(prompt: str) -> model.ModelResult[model.RawAnswer]:
        nonlocal call
        call = model.charge(
            db,
            settings,
            user_id=user.id,
            workspace_id=project.workspace_id,
            project_id=project.id,
            kind=kind,
        )
        return model.ask(settings, prompt)

    def prompt_for(numbers: list[int]) -> str:
        return build_prompt([lookup[number] for number in numbers], question, history)

    try:
        if settings.paperqa_enabled:
            passages = [
                paperqa_adapter.Passage(
                    source.number,
                    str(source.block.paper_version_id),
                    source.block.page_no,
                    source.text,
                )
                for source in sources
            ]
            result, used = paperqa_adapter.answer(passages, question, prompt_for, ask_model)
            lookup = {number: lookup[number] for number in used}
        else:
            result = ask_model(build_prompt(sources, question, history))
        out = _present(result, lookup, unavailable, retrieved)
    except model.ModelFailure as failure:
        if call is not None:
            model.finish(db, call, result=None, failure=failure)
        raise failure.error from None
    assert call is not None
    model.finish(db, call, result=result)
    return out, result


@router.post("/knowledge/query", response_model=list[KnowledgeHitOut])
def query_knowledge(
    project_id: uuid.UUID,
    body: KnowledgeQuery,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[KnowledgeHitOut]:
    require_project(db, user, project_id)
    papers = _select_papers(db, project_id, body.paper_ids)
    usable, _ = _readable(db, papers, None)
    by_version = {version.id: paper for paper, version in usable}
    hits = knowledge.retrieve(
        db, project_id, [version for _, version in usable],
        settings.private_embedding_model_dir, body.question, body.limit,
    )
    return [
        KnowledgeHitOut(
            evidence=_evidence(
                Source(n, hit.block, by_version[hit.block.paper_version_id], (hit.start, hit.end))
            ),
            similarity=hit.similarity,
        )
        for n, hit in enumerate(hits, 1)
    ]


@router.post("/ask", response_model=AskOut)
def ask(
    project_id: uuid.UUID,
    body: AskRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AskOut:
    project, _ = require_capability_project(db, user, project_id, "run")
    return run_cited_question(
        db,
        user,
        project,
        settings,
        paper_ids=body.paper_ids,
        question=body.question,
        kind="ask",
        history=body.history,
    )


@router.post("/papers/{paper_id}/versions/{version_id}/ask", response_model=AskOut)
def ask_version(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    version_id: uuid.UUID,
    body: ReaderQuestion,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AskOut:
    project, _ = require_capability_project(db, user, project_id, "run")
    version = _load_version(db, project_id, paper_id, version_id)
    return run_cited_question(
        db,
        user,
        project,
        settings,
        paper_ids=[paper_id],
        question=body.question,
        kind="ask",
        selected_version=version,
        selection=body.selection,
        history=body.history,
    )


def _summary_key(
    project_id: uuid.UUID, sources: list[Source], body: SummaryRequest, settings: Settings
) -> str:
    first = sources[0]
    key = {
        "revision": SUMMARY_CACHE_REVISION,
        "project": str(project_id),
        "paper": str(first.paper.id),
        "version": str(first.block.paper_version_id),
        "parse": str(first.block.parse_job_id),
        "language": body.language,
        "sources": [(str(s.block.id), s.block.content_hash, s.span) for s in sources],
        "prompt": build_prompt(sources, SUMMARY_QUESTIONS[body.language]),
        "system": model.SYSTEM_PROMPT,
        "schema": model.ANSWER_SCHEMA,
        "model": settings.model_name,
        "output_limit": settings.model_max_output_tokens,
        "gateway": settings.anthropic_base_url.rstrip("/"),
        "gateway_version": model.ANTHROPIC_VERSION,
        "paperqa": settings.paperqa_enabled,
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def _require_summary_project(db: Session, user: User, project_id: uuid.UUID) -> Project:
    if not db.scalar(select(User.is_active).where(User.id == user.id)):
        raise ApiError(401, "not_authenticated", "account is not active")
    return require_capability_project(db, user, project_id, "run")[0]


def _check_summary_source(
    db: Session, user: User, project_id: uuid.UUID, source: Source, *, take_lock: bool = False
) -> None:
    _require_summary_project(db, user, project_id)
    statement = (
        select(PaperVersion.id, PaperVersion.current_parse_job_id, Paper.title)
        .select_from(PaperVersion)
        .join(Paper, Paper.current_version_id == PaperVersion.id)
        .where(Paper.id == source.paper.id, Paper.project_id == project_id)
    )
    # Keep the referenced parse available during the short lease write or publication.
    if take_lock:
        statement = statement.with_for_update(of=PaperVersion, read=True)
    current = db.execute(statement).one_or_none()
    if current != (source.block.paper_version_id, source.block.parse_job_id, source.paper.title):
        raise ApiError(409, "summary_source_changed", "the paper changed; generate a new summary")


def _cacheable_summary(answer: AskOut) -> bool:
    return (
        answer.answerable
        and bool(answer.segments)
        and not answer.dropped_citations
        and all(segment.supported for segment in answer.segments)
    )


def _cached_summary(
    db: Session, key: str, sources: list[Source], unavailable: list[UnavailablePaperOut]
) -> tuple[AskOut, datetime] | None:
    cached = db.get(PaperSummaryCache, key, populate_existing=True)
    if cached is None:
        return None
    try:
        result = model.ModelResult(
            answer=model.RawAnswer.model_validate(cached.answer),
            model=cached.model,
            input_tokens=cached.input_tokens,
            output_tokens=cached.output_tokens,
            request_id=None,
        )
        out = _present(
            result,
            {source.number: source for source in sources},
            unavailable,
            retrieved=any(source.span for source in sources),
        )
    except (ValidationError, model.ModelFailure):
        return None
    return (out, cached.generated_at) if _cacheable_summary(out) else None


def _summary_response(
    response: Response, result: AskOut, version_id: uuid.UUID, generated_at: datetime, *, hit: bool
) -> AskOut:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Summary-Cache"] = "hit" if hit else "miss"
    response.headers["X-Summary-Version"] = str(version_id)
    response.headers["X-Summary-Generated-At"] = generated_at.astimezone(UTC).isoformat()
    return result


def _paper_summary(
    source: Source, answer: AskOut, generated_at: datetime, *, cached: bool
) -> PaperSummaryOut:
    return PaperSummaryOut(
        paper_id=source.paper.id,
        paper_title=source.paper.title,
        version_id=source.block.paper_version_id,
        generated_at=generated_at,
        cached=cached,
        answer=answer,
    )


def _summarize_paper(
    db: Session,
    user: User,
    project: Project,
    settings: Settings,
    paper_id: uuid.UUID,
    body: SummaryRequest,
) -> PaperSummaryOut:
    project_id = project.id
    question = SUMMARY_QUESTIONS[body.language]
    sources, unavailable = collect_sources(
        db, project_id, settings, [paper_id], retrieval_query=question
    )
    first = sources[0]
    version_id = first.block.paper_version_id
    key = _summary_key(project_id, sources, body, settings)
    _check_summary_source(db, user, project_id, first)
    if not body.refresh and (hit := _cached_summary(db, key, sources, unavailable)):
        answer, generated_at = hit
        return _paper_summary(first, answer, generated_at, cached=True)

    model.require_configured(settings)
    _check_summary_source(db, user, project_id, first, take_lock=True)
    token = summary_cache.reserve(db, key, version_id, settings.model_timeout_seconds)
    try:
        # Someone may have published between the initial miss and our lease claim.
        _check_summary_source(db, user, project_id, first)
        if not body.refresh and (hit := _cached_summary(db, key, sources, unavailable)):
            answer, generated_at = hit
            return _paper_summary(first, answer, generated_at, cached=True)
        answer, raw = _generate_cited_answer(
            db,
            user,
            project,
            settings,
            sources=sources,
            unavailable=unavailable,
            question=question,
            kind="summary",
            retrieved=any(s.span for s in sources),
        )
        _check_summary_source(db, user, project_id, first, take_lock=True)
        generated_at = (
            summary_cache.publish(db, key, version_id, token, raw)
            if _cacheable_summary(answer)
            else utcnow()
        )
        return _paper_summary(first, answer, generated_at, cached=False)
    finally:
        summary_cache.release(db, key, token)


@router.post("/papers/{paper_id}/summary", response_model=AskOut)
def summarize(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    body: SummaryRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AskOut:
    project, _ = require_capability_project(db, user, project_id, "run")
    item = _summarize_paper(db, user, project, settings, paper_id, body)
    return _summary_response(
        response, item.answer, item.version_id, item.generated_at, hit=item.cached
    )


@router.post("/papers/summary", response_model=BatchSummaryOut)
def summarize_papers(
    project_id: uuid.UUID,
    body: BatchSummaryRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> BatchSummaryOut:
    project = _require_summary_project(db, user, project_id)
    # Check the full selection before reading summaries or spending any allowance.
    titles = {paper.id: paper.title for paper in _select_papers(db, project_id, body.paper_ids)}
    items: list[PaperSummaryOut | PaperSummaryFailure] = []
    for paper_id in body.paper_ids:
        _require_summary_project(db, user, project_id)
        try:
            items.append(_summarize_paper(db, user, project, settings, paper_id, body))
        except ApiError as failure:
            db.rollback()
            # An item may disappear or fail to parse. Lost project access is batch-wide.
            if failure.status in (401, 403):
                raise
            _require_summary_project(db, user, project_id)
            items.append(
                PaperSummaryFailure(
                    paper_id=paper_id,
                    paper_title=titles[paper_id],
                    error=PaperSummaryError(
                        status=failure.status,
                        code=failure.code,
                        message=failure.message,
                        details=failure.details,
                    ),
                )
            )
    _require_summary_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    return BatchSummaryOut(items=items)
