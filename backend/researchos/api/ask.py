"""Questions about the papers in a project, answered with evidence (specs/007)."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session, undefer

from researchos import knowledge, model, paperqa_adapter
from researchos.api.papers import _load_version
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import ModelCall, Paper, PaperBlock, PaperVersion, Project, User
from researchos.pdf_geometry import range_box
from researchos.schemas import (
    AnswerSegmentOut,
    AskOut,
    AskRequest,
    AskSelection,
    AskTurn,
    AskUsageOut,
    EvidenceOut,
    KnowledgeHitOut,
    KnowledgeQuery,
    ReaderQuestion,
    SummaryRequest,
    UnavailablePaperOut,
)
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}", tags=["ask"])

MAX_EVIDENCE = 5
MAX_RETRIEVED = 24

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
) -> tuple[list[Source], list[UnavailablePaperOut]]:
    """The numbered blocks of the papers, or the refusal when there is nothing fit to send."""
    papers = _select_papers(db, project_id, paper_ids)
    usable, unavailable = _readable(db, papers, selected_version)

    jobs = {version.current_parse_job_id: (paper, version) for paper, version in usable}
    total = (
        db.scalar(
            select(func.coalesce(func.sum(func.char_length(PaperBlock.text)), 0)).where(
                PaperBlock.parse_job_id.in_(list(jobs))
            )
        )
        or 0
    )
    if total == 0:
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
    if retrieval_query is not None and settings.private_embedding_model_dir:
        if total + history_chars > limit and history_chars < limit:
            return _retrieved_sources(
                db, project_id, usable, settings, retrieval_query, limit - history_chars
            ), unavailable
    _check_context(total + history_chars, limit)

    blocks = db.scalars(
        select(PaperBlock)
        .where(PaperBlock.parse_job_id.in_(list(jobs)))
        .order_by(PaperBlock.paper_version_id, PaperBlock.seq)
    ).all()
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
        retrieved = selection is None and any(source.span for source in sources)
        out = _present(result, lookup, unavailable, retrieved)
    except model.ModelFailure as failure:
        if call is not None:
            model.finish(db, call, result=None, failure=failure)
        raise failure.error from None
    assert call is not None
    model.finish(db, call, result=result)
    return out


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
    project, _ = require_project(db, user, project_id, "member")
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
    project, _ = require_project(db, user, project_id, "member")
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


@router.post("/papers/{paper_id}/summary", response_model=AskOut)
def summarize(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    body: SummaryRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AskOut:
    project, _ = require_project(db, user, project_id, "member")
    return run_cited_question(
        db,
        user,
        project,
        settings,
        paper_ids=[paper_id],
        question=SUMMARY_QUESTIONS[body.language],
        kind="summary",
    )
