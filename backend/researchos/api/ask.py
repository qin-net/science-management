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
from researchos.api import memories, project_memory
from researchos.api.papers import _load_version
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    ModelCall,
    Paper,
    PaperBlock,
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
SUMMARY_CACHE_REVISION = 2
# The chunked pipeline caches each chunk independently; its own revision distinguishes those
# entries from whole-summary ones in the shared cache table.
SUMMARY_CHUNK_REVISION = 1
# Hard caps that bound cost for pathological documents. Omitting a chunk is reported in a
# response header and the log; it is never presented as a complete summary.
MAX_SUMMARY_CHUNKS = 256
MAX_MERGE_DEPTH = 6

# Added to the system prompt only when a memory block is present. Memories are context, never
# evidence: the request and the paper text always win, and every citation is still a block.
MEMORY_INSTRUCTION = (
    " <user_memories> and <project_memory>, when present, are the researcher's saved context, "
    "not evidence. The request in <question> and the text in <documents> take precedence over "
    "them; if they disagree, follow the question and the papers. Use the memories only to shape "
    "emphasis and wording, never as a fact: every block number you cite must still name a block "
    "inside the current <documents>."
)


def _memory_context(
    db: Session, user: User, project_id: uuid.UUID, request: str
) -> tuple[str, str, list[str], list[str]]:
    """The bounded blocks for one prompt, plus the ids that fit (for structured logging)."""
    user_memory, user_ids = memories.user_memory_block(db, user, request)
    project_text, project_ids = project_memory.project_memory_block(db, project_id)
    return user_memory, project_text, user_ids, project_ids


def _memory_system(base: str, user_memory: str, project_memory: str) -> str:
    return base + MEMORY_INSTRUCTION if (user_memory or project_memory) else base


def _log_memory_ids(scope: str, user_ids: list[str], project_ids: list[str]) -> None:
    if user_ids or project_ids:
        log.info(
            "%s memory context", scope,
            extra={"user_memory_ids": user_ids, "project_memory_ids": project_ids},
        )

SUMMARY_QUESTIONS = {
    "zh": (
        "请用中文概括这篇论文的核心贡献，写成 3 至 5 个短段落，"
        "说明它解决什么问题、提出什么方法、得到什么结果。"
        "每个有出处的段落尽量在 quote 中附上被引块原文的逐字摘录。"
    ),
    "en": (
        "Summarize the core contributions of this paper in 3 to 5 short paragraphs: what problem "
        "it addresses, what method it proposes, and what results it reports. For every cited "
        "segment, include a short verbatim quote copied from the cited block when possible."
    ),
}

# A long paper is summarized in ordered chunks. This instruction is deliberately short so the
# final merge prompt leaves most of the context budget for the summaries themselves.
SUMMARY_MERGE_QUESTIONS = {
    "zh": (
        "下面是对同一篇论文按顺序分块得到的小结。请把它们合并成 3 至 5 个短段落："
        "只使用每个小结里给出的块编号，逐字保留这些编号，不要编造事实或编号，"
        "也不要补充原文中没有的内容。"
    ),
    "en": (
        "Below are ordered summaries of chunks of one paper. Merge them into 3 to 5 short "
        "paragraphs. Use only the block numbers shown in those summaries, keep those numbers "
        "verbatim, and do not invent facts or numbers."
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


def build_prompt(
    sources: list[Source],
    question: str,
    history: Sequence[AskTurn] = (),
    *,
    user_memory: str = "",
    project_memory: str = "",
) -> str:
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
    if user_memory:
        lines.append(user_memory)
    if project_memory:
        lines.append(project_memory)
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


def _evidence_stats(
    numbers: list[int], sources: dict[int, Source]
) -> tuple[list[EvidenceOut], int, int, int]:
    """Resolve cited numbers to database blocks and account for every dropped one.

    Returns ``(evidence, unknown, duplicates, overflow)``. Duplicates and the per-segment
    evidence cap are dropped just like unknown numbers, but remain visible to the caller.
    """
    evidence: list[EvidenceOut] = []
    unknown = duplicates = overflow = 0
    seen: set[int] = set()
    for number in numbers:
        source = sources.get(number)
        if source is None:
            unknown += 1
            continue
        if number in seen:
            duplicates += 1
            continue
        if len(evidence) >= MAX_EVIDENCE:
            overflow += 1
            continue
        seen.add(number)
        evidence.append(_evidence(source))
    return evidence, unknown, duplicates, overflow


def evidence_for(numbers: list[int], sources: dict[int, Source]) -> tuple[list[EvidenceOut], int]:
    """The blocks behind a segment, from the database, and how many numbers were not ours."""
    evidence, unknown, _duplicates, _overflow = _evidence_stats(numbers, sources)
    return evidence, unknown


def _normalise(value: str) -> str:
    return " ".join(value.split())


def _quote_span(text: str, quote: str) -> tuple[int, int] | None:
    """Locate a verbatim quote in a block, allowing only whitespace to differ.

    The returned offsets are for the stored text. A quote that was paraphrased, translated or
    invented is not found; a quote whose internal whitespace was re-wrapped is found at the
    real offsets rather than trusting any offset the model supplied.
    """
    quote = quote.strip()
    if not quote:
        return None
    start = text.find(quote)
    if start >= 0:
        return start, start + len(quote)

    collapsed: list[str] = []
    positions: list[int] = []
    index = 0
    while index < len(text):
        if text[index].isspace():
            end = index
            while end < len(text) and text[end].isspace():
                end += 1
            collapsed.append(" ")
            positions.append(index)
            index = end
        else:
            collapsed.append(text[index])
            positions.append(index)
            index += 1
    needle = _normalise(quote)
    if not needle:
        return None
    found = "".join(collapsed).find(needle)
    if found < 0:
        return None
    return positions[found], positions[found + len(needle) - 1] + 1


def _present(
    result: model.ModelResult[model.RawAnswer],
    sources: dict[int, Source],
    unavailable: list[UnavailablePaperOut],
    retrieved: bool = False,
) -> AskOut:
    segments: list[AnswerSegmentOut] = []
    dropped = dropped_quotes = duplicates = overflow = 0
    seen_quotes: set[str] = set()
    if result.answer.answerable:
        for raw in result.answer.segments:
            text = raw.text.strip()
            if not text:
                continue
            evidence, unknown, repeated, truncated = _evidence_stats(raw.block_numbers, sources)
            dropped += unknown
            duplicates += repeated
            overflow += truncated
            quote, quote_range = "", None
            quote_block_id = None
            raw_quote = raw.quote.strip()
            if raw_quote:
                normalised = _normalise(raw_quote)
                if not normalised or normalised in seen_quotes:
                    # Empty and repeated quotes are not evidence; count them like a bad quote.
                    dropped_quotes += 1
                else:
                    for item in evidence:
                        span = _quote_span(item.text, raw_quote)
                        if span is None:
                            continue
                        base = item.range[0] if item.range else 0
                        quote_range = (base + span[0], base + span[1])
                        quote_block_id = item.block_id
                        # Echo the stored text, so whitespace differences cannot smuggle a
                        # paraphrase into the response.
                        quote = item.text[span[0] : span[1]]
                        seen_quotes.add(normalised)
                        break
                    if quote_range is None:
                        # Fabricated, paraphrased, translated or attached to the wrong block.
                        dropped_quotes += 1
            segments.append(
                AnswerSegmentOut(
                    text=text,
                    supported=bool(evidence),
                    evidence=evidence,
                    quote=quote or None,
                    quote_range=quote_range,
                    quote_block_id=quote_block_id,
                )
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
        dropped_duplicates=duplicates,
        truncated_evidence=overflow,
        dropped_quotes=dropped_quotes,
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
    allow_oversized: bool = False,
) -> tuple[list[Source], list[UnavailablePaperOut]]:
    """The numbered blocks of the papers, or the refusal when there is nothing fit to send.

    ``block_ids`` narrows the read to an explicit selection of the current parse (specs
    limitations-analysis). Every requested id must be in that parse, otherwise nothing is sent.
    ``allow_oversized`` is for the summary pipeline, which chunks an over-budget paper instead
    of retrieving a subset or refusing the request.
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
    if (
        not allow_oversized
        and retrieval_query is not None
        and history_chars < limit
        and over_budget
    ):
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
        graph_sources = _graph_sources(db, project_id, usable, retrieval_query, budget)
        if graph_sources:
            return graph_sources, unavailable
        if retrieval_error is not None:
            raise retrieval_error
    if not allow_oversized:
        _check_context(total + history_chars, limit)

    blocks_query = select(PaperBlock).where(PaperBlock.parse_job_id.in_(list(jobs)))
    if block_ids is not None:
        blocks_query = blocks_query.where(PaperBlock.id.in_(block_ids))
    blocks = db.scalars(blocks_query.order_by(PaperBlock.paper_version_id, PaperBlock.seq)).all()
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
        db,
        project_id,
        [version for _, version in usable],
        settings.private_embedding_model_dir,
        query,
        MAX_RETRIEVED,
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
    user_memory_text, project_memory_text, user_ids, project_ids = _memory_context(
        db, user, project.id, question
    )
    # Reserve the injected blocks against the same context budget the papers are checked on.
    memory_chars = len(user_memory_text) + len(project_memory_text)
    history_chars = sum(len(turn.question) + len(turn.answer) for turn in history) + memory_chars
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
            if kind == "ask"
            else None,
        )
    _log_memory_ids(kind, user_ids, project_ids)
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
        user_memory=user_memory_text,
        project_memory=project_memory_text,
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
    user_memory: str = "",
    project_memory: str = "",
) -> tuple[AskOut, model.ModelResult[model.RawAnswer]]:
    lookup = {source.number: source for source in sources}
    model.require_configured(settings)
    call: ModelCall | None = None
    system = _memory_system(model.SYSTEM_PROMPT, user_memory, project_memory)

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
        return model.call(
            settings,
            system=system,
            user_message=prompt,
            schema=model.ANSWER_SCHEMA,
            parse=model.RawAnswer,
        )

    def prompt_for(numbers: list[int]) -> str:
        return build_prompt(
            [lookup[number] for number in numbers],
            question,
            history,
            user_memory=user_memory,
            project_memory=project_memory,
        )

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
            result = ask_model(
                build_prompt(
                    sources,
                    question,
                    history,
                    user_memory=user_memory,
                    project_memory=project_memory,
                )
            )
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
        db,
        project_id,
        [version for _, version in usable],
        settings.private_embedding_model_dir,
        body.question,
        body.limit,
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


@dataclass
class SummaryGeneration:
    """The response item plus the chunk accounting kept out of the fixed response schema."""

    item: PaperSummaryOut
    chunk_count: int | None = None
    chunks_omitted: int = 0


@dataclass
class _MergeItem:
    answer: model.RawAnswer
    chunks: int


_SENTENCE_ENDINGS = ".!?。！？；;…"


def _sentence_spans(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Split at sentence-ending punctuation followed by whitespace, deterministically."""
    spans: list[tuple[int, int]] = []
    cursor = start
    index = start
    while index < end:
        if text[index] in _SENTENCE_ENDINGS:
            following = index + 1
            while following < end and text[following].isspace():
                following += 1
            spans.append((cursor, following))
            cursor = index = following
        else:
            index += 1
    if cursor < end:
        spans.append((cursor, end))
    return spans


def _split_source(source: Source, budget: int) -> list[Source]:
    """One source, split only when the block itself is over the per-call budget.

    Sentence boundaries are preferred; a single over-budget sentence is cut on character
    boundaries. Offsets are retained, so citations still resolve to the real block.
    """
    text = source.block.text
    start, end = source.span if source.span is not None else (0, len(text))
    if end - start <= budget:
        return [source]
    spans: list[tuple[int, int]] = []
    for sentence_start, sentence_end in _sentence_spans(text, start, end):
        if sentence_end - sentence_start <= budget:
            spans.append((sentence_start, sentence_end))
        else:
            position = sentence_start
            while position < sentence_end:
                spans.append((position, min(position + budget, sentence_end)))
                position += budget
    # Pack adjacent sentences back together up to the budget.
    packed: list[tuple[int, int]] = []
    if spans:
        current_start, current_end = spans[0]
        for sentence_start, sentence_end in spans[1:]:
            if sentence_end - current_start <= budget:
                current_end = sentence_end
            else:
                packed.append((current_start, current_end))
                current_start, current_end = sentence_start, sentence_end
        packed.append((current_start, current_end))
    return [
        Source(number=source.number, block=source.block, paper=source.paper, span=(s, e))
        for s, e in packed
    ]


def _chunk_sources(sources: list[Source], budget: int) -> list[list[Source]]:
    """Deterministic chunks along block boundaries, each at most ``budget`` characters."""
    parts: list[Source] = []
    for source in sources:
        parts.extend(_split_source(source, budget))
    chunks: list[list[Source]] = []
    current: list[Source] = []
    used = 0
    for part in parts:
        size = len(part.text)
        if current and used + size > budget:
            chunks.append(current)
            current = []
            used = 0
        current.append(part)
        used += size
    if current:
        chunks.append(current)
    # Number every part once, so a chunk prompt and the merged answer share one namespace.
    number = 1
    numbered: list[list[Source]] = []
    for chunk in chunks:
        row: list[Source] = []
        for part in chunk:
            row.append(
                Source(number=number, block=part.block, paper=part.paper, span=part.span)
            )
            number += 1
        numbered.append(row)
    return numbered


def _summary_merge_question(language: Literal["zh", "en"]) -> str:
    return SUMMARY_MERGE_QUESTIONS[language]


def _render_merge_items(items: list[_MergeItem]) -> str:
    lines = ["<chunk_summaries>"]
    for index, item in enumerate(items, start=1):
        lines.append(f'<chunk index="{index}">')
        if not item.answer.answerable:
            lines.append("<unanswerable/>")
        else:
            for segment in item.answer.segments:
                numbers = " ".join(str(number) for number in segment.block_numbers)
                lines.append(
                    f'<summary blocks="{numbers}">{model.xml_text(segment.text)}</summary>'
                )
        lines.append("</chunk>")
    lines.append("</chunk_summaries>")
    return "\n".join(lines)


def _merge_prompt(items: list[_MergeItem], language: Literal["zh", "en"]) -> str:
    return (
        f"{_render_merge_items(items)}\n"
        f"<question>{model.xml_text(_summary_merge_question(language))}</question>"
    )


def _summary_key(
    project_id: uuid.UUID,
    sources: list[Source],
    body: SummaryRequest,
    settings: Settings,
    user_memory: str = "",
    project_memory: str = "",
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
        "prompt": build_prompt(
            sources,
            SUMMARY_QUESTIONS[body.language],
            user_memory=user_memory,
            project_memory=project_memory,
        ),
        "system": _memory_system(model.SYSTEM_PROMPT, user_memory, project_memory),
        "schema": model.ANSWER_SCHEMA,
        "model": settings.model_name,
        "output_limit": settings.model_max_output_tokens,
        "gateway": settings.anthropic_base_url.rstrip("/"),
        "gateway_version": model.ANTHROPIC_VERSION,
        "paperqa": settings.paperqa_enabled,
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def _summary_chunk_key(
    project_id: uuid.UUID,
    chunk: list[Source],
    body: SummaryRequest,
    settings: Settings,
    user_memory: str = "",
    project_memory: str = "",
) -> str:
    """sha256(block content hashes + rendered prompt + prompt/pipeline version).

    The prompt is included so renumbering or a changed chunk boundary is a cache miss; the
    content hashes make a changed block invalidate only the chunk that contains it. The memory
    blocks are in the prompt, so different users do not share a chunk shaped by their memories.
    """
    first = chunk[0]
    key = {
        "kind": "summary_chunk",
        "revision": SUMMARY_CHUNK_REVISION,
        "pipeline": SUMMARY_CACHE_REVISION,
        "project": str(project_id),
        "paper": str(first.paper.id),
        "version": str(first.block.paper_version_id),
        "parse": str(first.block.parse_job_id),
        "language": body.language,
        "sources": [(str(s.block.id), s.block.content_hash, s.span) for s in chunk],
        "prompt": build_prompt(
            chunk,
            SUMMARY_QUESTIONS[body.language],
            user_memory=user_memory,
            project_memory=project_memory,
        ),
        "system": _memory_system(model.SYSTEM_PROMPT, user_memory, project_memory),
        "schema": model.ANSWER_SCHEMA,
        "model": settings.model_name,
        "output_limit": settings.model_max_output_tokens,
        "gateway": settings.anthropic_base_url.rstrip("/"),
        "gateway_version": model.ANTHROPIC_VERSION,
        "paperqa": settings.paperqa_enabled,
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def _cached_chunk(db: Session, key: str) -> model.RawAnswer | None:
    cached = summary_cache.get(db, key)
    if cached is None:
        return None
    try:
        return model.RawAnswer.model_validate(cached.answer)
    except ValidationError:
        return None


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
        and not answer.dropped_quotes
        and not answer.dropped_duplicates
        and not answer.truncated_evidence
        and all(segment.supported for segment in answer.segments)
    )


def _cached_summary(
    db: Session,
    key: str,
    lookup: dict[int, Source],
    unavailable: list[UnavailablePaperOut],
    *,
    retrieved: bool = False,
) -> tuple[AskOut, datetime] | None:
    cached = summary_cache.get(db, key)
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
        out = _present(result, lookup, unavailable, retrieved=retrieved)
    except (ValidationError, model.ModelFailure):
        return None
    return (out, cached.generated_at) if _cacheable_summary(out) else None


def _summary_response(
    response: Response,
    result: AskOut,
    version_id: uuid.UUID,
    generated_at: datetime,
    *,
    hit: bool,
    chunk_count: int | None = None,
    chunks_omitted: int = 0,
) -> AskOut:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Summary-Cache"] = "hit" if hit else "miss"
    response.headers["X-Summary-Version"] = str(version_id)
    response.headers["X-Summary-Generated-At"] = generated_at.astimezone(UTC).isoformat()
    # The fixed PaperSummaryOut schema has no chunk fields; report the accounting in headers.
    if chunk_count is not None and chunk_count > 1:
        response.headers["X-Summary-Chunks"] = str(chunk_count)
        response.headers["X-Summary-Chunks-Omitted"] = str(chunks_omitted)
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


def _run_summary_call(
    db: Session,
    user: User,
    project: Project,
    settings: Settings,
    prompt: str,
) -> model.ModelResult[model.RawAnswer]:
    """One billed summary call, recorded as succeeded or failed like a single-shot summary."""
    call = model.charge(
        db,
        settings,
        user_id=user.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        kind="summary",
    )
    try:
        result = model.ask(settings, prompt)
    except model.ModelFailure as failure:
        model.finish(db, call, result=None, failure=failure)
        raise failure.error from None
    model.finish(db, call, result=result)
    return result


def _generate_chunked_summary(
    db: Session,
    user: User,
    project: Project,
    settings: Settings,
    chunks: list[list[Source]],
    body: SummaryRequest,
    user_memory: str = "",
    project_memory: str = "",
) -> tuple[model.ModelResult[model.RawAnswer], int]:
    """Summarize each chunk (reusing unchanged chunk results) and merge them.

    A provider failure is raised: successful chunks remain cached, so a retry re-runs only the
    failed chunk and the merge, and no partial result is presented as complete.
    """
    question = SUMMARY_QUESTIONS[body.language]
    version_id = chunks[0][0].block.paper_version_id
    # Materialize every prompt before the first call commits the session, so a parse replaced
    # mid-generation cannot make a later chunk lazily reload deleted blocks.
    prepared = [
        (
            _summary_chunk_key(
                project.id, chunk, body, settings, user_memory, project_memory
            ),
            build_prompt(
                chunk,
                question,
                user_memory=user_memory,
                project_memory=project_memory,
            ),
        )
        for chunk in chunks
    ]
    items: list[_MergeItem] = []
    for key, prompt in prepared:
        answer = None if body.refresh else _cached_chunk(db, key)
        if answer is None:
            result = _run_summary_call(db, user, project, settings, prompt)
            summary_cache.store(db, key, version_id, result)
            answer = result.answer
        items.append(_MergeItem(answer=answer, chunks=1))
    return _merge_chunk_answers(db, user, project, settings, items, body)


def _merge_chunk_answers(
    db: Session,
    user: User,
    project: Project,
    settings: Settings,
    items: list[_MergeItem],
    body: SummaryRequest,
) -> tuple[model.ModelResult[model.RawAnswer], int]:
    """Merge summaries with bounded prompts, reducing in deterministic groups if needed.

    Returns ``(merge_result, omitted_chunks)``. The final call's user message is always at
    most ``model_context_chars``. At the depth cap the tail groups that cannot fit are omitted
    (whole summaries only, never fabricated text) and counted for the response header.
    """
    language = body.language
    limit = settings.model_context_chars
    omitted = 0
    depth = 0
    while True:
        fitting: list[_MergeItem] = []
        for item in items:
            if len(_merge_prompt([item], language)) <= limit:
                fitting.append(item)
            else:
                omitted += item.chunks
        items = fitting
        if not items:
            raise ApiError(
                502,
                "model_bad_output",
                "the chunk summaries cannot be merged within the context budget",
            )
        prompt = _merge_prompt(items, language)
        if len(prompt) <= limit or depth >= MAX_MERGE_DEPTH:
            if len(prompt) > limit:
                # Depth cap reached: keep the longest fitting prefix, omit only whole groups.
                kept: list[_MergeItem] = []
                for item in items:
                    if len(_merge_prompt([*kept, item], language)) <= limit:
                        kept.append(item)
                    else:
                        omitted += item.chunks
                items = kept
            result = _run_summary_call(db, user, project, settings, _merge_prompt(items, language))
            log.info(
                "summary merge",
                extra={
                    "chunks": sum(item.chunks for item in items),
                    "omitted": omitted,
                    "depth": depth,
                },
            )
            return result, omitted
        groups: list[list[_MergeItem]] = []
        current: list[_MergeItem] = []
        for item in items:
            if current and len(_merge_prompt([*current, item], language)) > limit:
                groups.append(current)
                current = [item]
            else:
                current.append(item)
        if current:
            groups.append(current)
        merged: list[_MergeItem] = []
        for group in groups:
            result = _run_summary_call(
                db, user, project, settings, _merge_prompt(group, language)
            )
            merged.append(
                _MergeItem(
                    answer=result.answer,
                    chunks=sum(item.chunks for item in group),
                )
            )
        items = merged
        depth += 1


def _summarize_paper(
    db: Session,
    user: User,
    project: Project,
    settings: Settings,
    paper_id: uuid.UUID,
    body: SummaryRequest,
) -> SummaryGeneration:
    project_id = project.id
    question = SUMMARY_QUESTIONS[body.language]
    user_memory_text, project_memory_text, user_ids, project_ids = _memory_context(
        db, user, project_id, question
    )
    sources, unavailable = collect_sources(
        db, project_id, settings, [paper_id], retrieval_query=question, allow_oversized=True
    )
    first = sources[0]
    version_id = first.block.paper_version_id
    # Leave room in the same budget for the injected blocks, so a chunk prompt still fits.
    memory_chars = len(user_memory_text) + len(project_memory_text)
    budget = max(1, settings.model_context_chars - memory_chars)
    oversized = sum(len(source.text) for source in sources) > budget
    chunk_count = 0
    chunks: list[list[Source]] = []
    chunks_omitted = 0
    if oversized:
        chunks = _chunk_sources(sources, budget)
        chunk_count = len(chunks)
        if chunk_count > MAX_SUMMARY_CHUNKS:
            chunks_omitted = chunk_count - MAX_SUMMARY_CHUNKS
            chunks = chunks[:MAX_SUMMARY_CHUNKS]
        lookup = {part.number: part for chunk in chunks for part in chunk}
    else:
        lookup = {source.number: source for source in sources}
    key = _summary_key(
        project_id, sources, body, settings, user_memory_text, project_memory_text
    )
    _check_summary_source(db, user, project_id, first)
    retrieved = any(source.span for source in sources)
    if not body.refresh and (
        hit := _cached_summary(db, key, lookup, unavailable, retrieved=retrieved)
    ):
        answer, generated_at = hit
        return SummaryGeneration(
            _paper_summary(first, answer, generated_at, cached=True),
            chunk_count if oversized else None,
            chunks_omitted,
        )

    model.require_configured(settings)
    _log_memory_ids("summary", user_ids, project_ids)
    _check_summary_source(db, user, project_id, first, take_lock=True)
    token = summary_cache.reserve(db, key, version_id, settings.model_timeout_seconds)
    try:
        # Someone may have published between the initial miss and our lease claim.
        _check_summary_source(db, user, project_id, first)
        if not body.refresh and (
            hit := _cached_summary(db, key, lookup, unavailable, retrieved=retrieved)
        ):
            answer, generated_at = hit
            return SummaryGeneration(
                _paper_summary(first, answer, generated_at, cached=True),
                chunk_count if oversized else None,
                chunks_omitted,
            )
        if oversized:
            merge, merge_omitted = _generate_chunked_summary(
                db,
                user,
                project,
                settings,
                chunks,
                body,
                user_memory_text,
                project_memory_text,
            )
            try:
                answer = _present(merge, lookup, unavailable, retrieved=False)
            except model.ModelFailure as failure:
                raise failure.error from None
            raw = merge
            chunks_omitted += merge_omitted
        else:
            answer, raw = _generate_cited_answer(
                db,
                user,
                project,
                settings,
                sources=sources,
                unavailable=unavailable,
                question=question,
                kind="summary",
                retrieved=retrieved,
                user_memory=user_memory_text,
                project_memory=project_memory_text,
            )
        _check_summary_source(db, user, project_id, first, take_lock=True)
        generated_at = (
            summary_cache.publish(db, key, version_id, token, raw)
            if _cacheable_summary(answer)
            else utcnow()
        )
        return SummaryGeneration(
            _paper_summary(first, answer, generated_at, cached=False),
            chunk_count if oversized else None,
            chunks_omitted,
        )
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
    generation = _summarize_paper(db, user, project, settings, paper_id, body)
    item = generation.item
    if generation.chunk_count and generation.chunk_count > 1:
        log.info(
            "chunked summary",
            extra={
                "paper_id": str(paper_id),
                "chunks": generation.chunk_count,
                "omitted": generation.chunks_omitted,
            },
        )
    return _summary_response(
        response,
        item.answer,
        item.version_id,
        item.generated_at,
        hit=item.cached,
        chunk_count=generation.chunk_count,
        chunks_omitted=generation.chunks_omitted,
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
            generation = _summarize_paper(db, user, project, settings, paper_id, body)
            if generation.chunk_count and generation.chunk_count > 1:
                log.info(
                    "chunked summary",
                    extra={
                        "paper_id": str(paper_id),
                        "chunks": generation.chunk_count,
                        "omitted": generation.chunks_omitted,
                    },
                )
            items.append(generation.item)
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
