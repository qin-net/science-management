"""Deterministic, database-only retrieval that uses stored graph relations (BRAIN-08).

This module is a fallback for long projects: when the selected papers do not fit the
model context and neither LightRAG nor the private embedding index can return sources,
it ranks already-parsed blocks using only refs that are really stored in this project.

Every signal is a row: a block that literally contains a query term, a paper linked to
a manually-entered literature-matrix method, a research question/hypothesis whose text
matches, a manuscript draft that cites the paper, or a note anchored to it. Nothing is
inferred, no model is called and no network is touched. Literal matches rank first; a
paper whose stored relation matches may contribute a small deterministic block prefix,
and that hit names the relation instead of claiming a text match.

The returned :class:`GraphHit` objects expose ``block``/``start``/``end``/``score``
and a human-readable ``reason``; ``similarity`` is provided for compatibility with
``researchos.knowledge.Hit``.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, undefer

from researchos.models import (
    LiteratureMatrixCell,
    Manuscript,
    ManuscriptVersion,
    Note,
    Paper,
    PaperBlock,
    PaperVersion,
    ResearchHypothesis,
    ResearchQuestion,
)

MAX_TERMS = 12
MAX_CANDIDATE_BLOCKS = 400
SPAN_CHARS = 600
SPAN_BEFORE = 160
MAX_CONTENT_REFS = 50
DEFAULT_LIMIT = 24
# Relation-only evidence: blocks of a paper whose stored method/question/draft/note
# reference matches the query, even when the block itself has no literal term.
SIGNAL_BLOCKS_PER_PAPER = 2
MAX_SIGNAL_PAPERS = 12
MAX_SIGNAL_BLOCKS = 24
# Per-source caps applied after a deterministic ORDER BY. A large project must not load
# every method cell, question, manuscript draft or note before ranking; rows beyond a cap
# are reported through :class:`RetrievalDiagnostics` instead of being silently ignored.
MAX_SIGNAL_METHOD_CELLS = 500
MAX_SIGNAL_QUESTIONS = 500
MAX_SIGNAL_HYPOTHESES = 500
MAX_SIGNAL_MANUSCRIPTS = 100
MAX_SIGNAL_NOTES = 500

_ASCII = re.compile(r"[0-9a-z_]+")
_CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿]+")
_STOPWORDS = frozenset(
    """
    a an and are as at be been but by did do does for from had has have how in into is it
    its of on or that the their then there these this those to was were what when where
    which who why will with would you your
    """.split()
)


@dataclass(frozen=True)
class GraphHit:
    """One ranked block span plus the stored relations that ranked it."""

    block: PaperBlock
    start: int
    end: int
    score: float
    reason: str

    @property
    def text(self) -> str:
        return self.block.text[self.start : self.end]

    @property
    def similarity(self) -> float:
        """Compatibility with :class:`researchos.knowledge.Hit`."""
        return self.score


@dataclass
class _Signals:
    weight: float = 0.0
    reasons: set[str] = field(default_factory=set)

    def add(self, weight: float, reason: str) -> None:
        self.weight += weight
        self.reasons.add(reason)


@dataclass
class RetrievalDiagnostics:
    """Bounded-read accounting for one graph-relation retrieval call.

    ``caps`` names the limit applied to each source and ``omitted`` counts the rows a cap
    left out. ``truncated`` is true when at least one source was capped, so a caller can
    distinguish a complete result from a bounded one without guessing.
    """

    truncated: bool = False
    caps: dict[str, int] = field(default_factory=dict)
    omitted: dict[str, int] = field(default_factory=dict)

    def bounded(self, source: str, cap: int, omitted: int) -> None:
        self.caps[source] = cap
        if omitted > 0:
            self.truncated = True
            self.omitted[source] = self.omitted.get(source, 0) + omitted


def _bounded_scalars(db: Session, stmt, cap: int) -> tuple[list, int]:
    """Execute ``stmt`` with ``cap`` rows after its ORDER BY; count rows left out."""
    rows = list(db.scalars(stmt.limit(cap + 1)))
    if len(rows) <= cap:
        return rows, 0
    total = db.scalar(
        select(func.count()).select_from(stmt.order_by(None).limit(None).subquery())
    )
    return rows[:cap], max(0, int(total or 0) - cap)


def _bounded_rows(db: Session, stmt, cap: int) -> tuple[list, int]:
    """Like :func:`_bounded_scalars` for multi-entity selects."""
    rows = list(db.execute(stmt.limit(cap + 1)).all())
    if len(rows) <= cap:
        return rows, 0
    total = db.scalar(
        select(func.count()).select_from(stmt.order_by(None).limit(None).subquery())
    )
    return rows[:cap], max(0, int(total or 0) - cap)


def query_terms(query: str) -> list[str]:
    """Case-folded, bounded terms used for literal matching.

    Latin words shorter than three characters and common English stopwords are skipped,
    so a generic question does not select an entire project. CJK runs have no spaces, so
    they are matched as whole runs (two characters) or overlapping bigrams.
    """
    folded = query.casefold()
    terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        if len(term) < 2 or term in seen:
            return
        seen.add(term)
        terms.append(term)

    for token in _ASCII.findall(folded):
        if len(token) < 3 or token in _STOPWORDS:
            continue
        add(token)
    for run in _CJK.findall(folded):
        if len(run) <= 2:
            add(run)
        else:
            for index in range(len(run) - 1):
                add(run[index : index + 2])
    return terms[:MAX_TERMS]


def _parse_uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _content_paper_ids(content: dict) -> list[uuid.UUID]:
    """Paper ids stored in a manuscript's citations/references lists (bounded)."""
    found: list[uuid.UUID] = []
    for key in ("citations", "references"):
        items = content.get(key)
        if not isinstance(items, list):
            continue
        for item in items[:MAX_CONTENT_REFS]:
            raw = item.get("paper_id") or item.get("id") if isinstance(item, dict) else item
            ident = _parse_uuid(raw)
            if ident is not None and ident not in found:
                found.append(ident)
    return found


def _paper_signals(
    db: Session,
    project_id: uuid.UUID,
    terms: list[str],
    diagnostics: RetrievalDiagnostics | None = None,
) -> dict[uuid.UUID, _Signals]:
    """Boost papers reachable through stored relations whose own text matches a term.

    Every source is filtered in SQL by the query terms and then capped after a
    deterministic order, so a long project cannot materialize thousands of rows. The
    bound and the number of rows it omitted are recorded in ``diagnostics``.
    """
    signals: dict[uuid.UUID, _Signals] = {}
    if not terms:
        return signals
    diag = diagnostics if diagnostics is not None else RetrievalDiagnostics()
    patterns = [f"%{_escape_like(term)}%" for term in terms]

    def bump(paper_id: uuid.UUID | None, weight: float, reason: str) -> None:
        if paper_id is None:
            return
        signals.setdefault(paper_id, _Signals()).add(weight, reason)

    # Manually entered method cells: a method match directly marks its paper, and papers
    # sharing the same normalized method line are co-occurring evidence.
    cell_stmt = (
        select(LiteratureMatrixCell)
        .join(Paper, Paper.id == LiteratureMatrixCell.paper_id)
        .where(
            Paper.project_id == project_id,
            LiteratureMatrixCell.dimension == "method",
            or_(
                *[
                    LiteratureMatrixCell.text.ilike(pattern, escape="\\")
                    for pattern in patterns
                ]
            ),
        )
        .order_by(LiteratureMatrixCell.paper_id, LiteratureMatrixCell.dimension)
    )
    cells, omitted = _bounded_scalars(db, cell_stmt, MAX_SIGNAL_METHOD_CELLS)
    diag.bounded("method_cells", MAX_SIGNAL_METHOD_CELLS, omitted)
    method_lines: dict[str, set[uuid.UUID]] = {}
    for cell in cells:
        folded = cell.text.casefold()
        matched = [term for term in terms if term in folded]
        if not matched:
            continue
        bump(cell.paper_id, 3.0 + 0.5 * (len(matched) - 1), "method")
        line = next((part.strip() for part in cell.text.splitlines() if part.strip()), "")
        if line:
            method_lines.setdefault(line.casefold(), set()).add(cell.paper_id)
    for line, cell_papers in method_lines.items():
        if len(cell_papers) > 1 and any(term in line for term in terms):
            for paper_id in cell_papers:
                bump(paper_id, 0.5, "method_cooccurrence")

    question_conditions = [
        or_(
            ResearchQuestion.question.ilike(pattern, escape="\\"),
            ResearchQuestion.scope.ilike(pattern, escape="\\"),
        )
        for pattern in patterns
    ]
    question_stmt = (
        select(ResearchQuestion)
        .where(ResearchQuestion.project_id == project_id, or_(*question_conditions))
        .order_by(ResearchQuestion.created_at, ResearchQuestion.id)
    )
    questions, omitted = _bounded_scalars(db, question_stmt, MAX_SIGNAL_QUESTIONS)
    diag.bounded("questions", MAX_SIGNAL_QUESTIONS, omitted)

    linked: dict[uuid.UUID, list[uuid.UUID]] = {}

    def link(question: ResearchQuestion) -> list[uuid.UUID]:
        paper_ids = [
            paper_id
            for paper_id in (_parse_uuid(value) for value in question.paper_ids or [])
            if paper_id is not None
        ]
        linked[question.id] = paper_ids
        return paper_ids

    for question in questions:
        paper_ids = link(question)
        folded = f"{question.question}\n{question.scope}".casefold()
        if any(term in folded for term in terms):
            for paper_id in paper_ids:
                bump(paper_id, 2.0, "question")

    hypothesis_conditions = [
        or_(
            ResearchHypothesis.statement.ilike(pattern, escape="\\"),
            ResearchHypothesis.falsification.ilike(pattern, escape="\\"),
        )
        for pattern in patterns
    ]
    hypothesis_stmt = (
        select(ResearchHypothesis)
        .join(ResearchQuestion, ResearchQuestion.id == ResearchHypothesis.question_id)
        .where(
            ResearchQuestion.project_id == project_id,
            or_(*hypothesis_conditions),
        )
        .order_by(ResearchHypothesis.created_at, ResearchHypothesis.id)
    )
    hypotheses, omitted = _bounded_scalars(
        db, hypothesis_stmt, MAX_SIGNAL_HYPOTHESES
    )
    diag.bounded("hypotheses", MAX_SIGNAL_HYPOTHESES, omitted)

    # A matching hypothesis may belong to a question whose own text did not match; load
    # only those bounded parents so the hypothesis still contributes its linked papers.
    missing_question_ids = {
        hypothesis.question_id
        for hypothesis in hypotheses
        if hypothesis.question_id not in linked
    }
    if missing_question_ids:
        extra_questions = list(
            db.scalars(
                select(ResearchQuestion)
                .where(ResearchQuestion.id.in_(missing_question_ids))
                .order_by(ResearchQuestion.created_at, ResearchQuestion.id)
            )
        )
        for question in extra_questions:
            paper_ids = link(question)
            folded = f"{question.question}\n{question.scope}".casefold()
            if any(term in folded for term in terms):
                for paper_id in paper_ids:
                    bump(paper_id, 2.0, "question")
    for hypothesis in hypotheses:
        folded = f"{hypothesis.statement}\n{hypothesis.falsification}".casefold()
        if not any(term in folded for term in terms):
            continue
        for paper_id in linked.get(hypothesis.question_id, []):
            bump(paper_id, 2.0, "hypothesis")

    # Only title/outline/draft participate in the match, the same fields the previous
    # in-Python check used. Content is still fetched only for the capped candidate rows.
    manuscript_text = func.concat_ws(
        " ",
        ManuscriptVersion.content["title"].astext,
        ManuscriptVersion.content["outline"].astext,
        ManuscriptVersion.content["draft"].astext,
    )
    manuscript_stmt = (
        select(Manuscript, ManuscriptVersion, ResearchQuestion)
        .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
        .join(
            ManuscriptVersion,
            (ManuscriptVersion.manuscript_id == Manuscript.id)
            & (ManuscriptVersion.version_no == Manuscript.latest_version),
        )
        .where(
            ResearchQuestion.project_id == project_id,
            or_(
                *[
                    manuscript_text.ilike(pattern, escape="\\")
                    for pattern in patterns
                ]
            ),
        )
        .order_by(Manuscript.question_id, Manuscript.id)
    )
    manuscripts, omitted = _bounded_rows(
        db, manuscript_stmt, MAX_SIGNAL_MANUSCRIPTS
    )
    diag.bounded("manuscripts", MAX_SIGNAL_MANUSCRIPTS, omitted)
    contents: dict[uuid.UUID, dict] = {}
    version_ids = [version.id for _manuscript, version, _question in manuscripts]
    if version_ids:
        for version in db.scalars(
            select(ManuscriptVersion)
            .where(ManuscriptVersion.id.in_(version_ids))
            .options(undefer(ManuscriptVersion.content))
        ):
            contents[version.id] = (
                version.content if isinstance(version.content, dict) else {}
            )
    for _manuscript, version, question in manuscripts:
        # The question joined by the manuscript may sit outside the capped question
        # candidates; its stored paper links are still required for draft_question.
        if question.id not in linked:
            paper_ids = link(question)
            folded = f"{question.question}\n{question.scope}".casefold()
            if any(term in folded for term in terms):
                for paper_id in paper_ids:
                    bump(paper_id, 2.0, "question")
        content = contents.get(version.id, {})
        text = "\n".join(
            str(content.get(key) or "") for key in ("title", "outline", "draft")
        )
        if not any(term in text.casefold() for term in terms):
            continue
        for paper_id in _content_paper_ids(content):
            bump(paper_id, 2.0, "draft")
        for paper_id in linked.get(question.id, []):
            bump(paper_id, 1.0, "draft_question")

    note_conditions: list = []
    for pattern in patterns:
        note_conditions.extend(
            (
                Note.body.ilike(pattern, escape="\\"),
                Note.anchor["quote"].astext.ilike(pattern, escape="\\"),
                Note.anchor["text"].astext.ilike(pattern, escape="\\"),
            )
        )
    note_stmt = (
        select(Note)
        .where(
            Note.project_id == project_id,
            Note.paper_id.is_not(None),
            or_(*note_conditions),
        )
        .order_by(Note.created_at, Note.id)
    )
    notes, omitted = _bounded_scalars(db, note_stmt, MAX_SIGNAL_NOTES)
    diag.bounded("notes", MAX_SIGNAL_NOTES, omitted)
    for note in notes:
        anchor = note.anchor if isinstance(note.anchor, dict) else {}
        quote = anchor.get("quote") or anchor.get("text") or ""
        text = f"{note.body}\n{quote}".casefold()
        if note.paper_id is not None and any(term in text for term in terms):
            bump(note.paper_id, 1.5, "note")

    return signals


def _span(text: str, terms: list[str], phrase: str) -> tuple[int, int]:
    """A bounded window around the first literal match (whole block when it is small)."""
    if len(text) <= SPAN_CHARS:
        return 0, len(text)
    folded = text.casefold()
    positions: list[int] = []
    if len(phrase) >= 4 and phrase in folded:
        positions.append(folded.find(phrase))
    positions.extend(folded.find(term) for term in terms if term in folded)
    position = min(index for index in positions if index >= 0)
    start = max(0, position - SPAN_BEFORE)
    end = min(len(text), start + SPAN_CHARS)
    if end <= start:
        return 0, min(len(text), SPAN_CHARS)
    return start, end


def rank_blocks(
    db: Session,
    project_id: uuid.UUID,
    usable: list[tuple[Paper, PaperVersion]],
    query: str,
    *,
    budget: int,
    limit: int = DEFAULT_LIMIT,
    diagnostics: RetrievalDiagnostics | None = None,
) -> list[GraphHit]:
    """Rank parsed blocks of ``usable`` versions with stored graph relations.

    Literal block matches are ranked first. Papers whose stored method/question/draft/
    note reference matches may also contribute a bounded block prefix when none of
    their blocks repeat the term. Ordering is fully deterministic: descending score,
    then the caller's paper order, block sequence and span start. Hits are returned
    only while they fit ``budget`` characters. Every source query is capped and its
    omitted row count is reported through ``diagnostics`` when supplied.
    """
    terms = query_terms(query)
    if not terms or budget <= 0 or limit <= 0:
        return []
    diag = diagnostics if diagnostics is not None else RetrievalDiagnostics()

    scoped = [(paper, version) for paper, version in usable if version.current_parse_job_id]
    if not scoped:
        return []
    order = {version.id: index for index, (_paper, version) in enumerate(scoped)}
    paper_of = {version.id: paper for paper, version in scoped}
    jobs = {version.current_parse_job_id for _paper, version in scoped}

    conditions = [
        PaperBlock.text.ilike(f"%{_escape_like(term)}%", escape="\\") for term in terms
    ]
    block_stmt = (
        select(PaperBlock)
        .where(
            PaperBlock.project_id == project_id,
            PaperBlock.paper_version_id.in_(list(order)),
            PaperBlock.parse_job_id.in_(list(jobs)),
            or_(*conditions),
        )
        .order_by(PaperBlock.paper_version_id, PaperBlock.seq)
    )
    candidates, omitted = _bounded_scalars(db, block_stmt, MAX_CANDIDATE_BLOCKS)
    diag.bounded("blocks", MAX_CANDIDATE_BLOCKS, omitted)
    signals = _paper_signals(db, project_id, terms, diag)
    if not candidates and not signals:
        return []

    phrase = query.strip().casefold()
    ranked: list[tuple[float, int, int, int, str, GraphHit]] = []
    literal_versions: set[uuid.UUID] = set()
    for block in candidates:
        folded = block.text.casefold()
        matched = [term for term in terms if term in folded]
        if not matched:
            continue
        text_score = 2.0 * len(matched)
        if len(phrase) >= 4 and phrase in folded:
            text_score += 3.0
        paper = paper_of[block.paper_version_id]
        signal = signals.get(paper.id)
        graph_score = signal.weight if signal else 0.0
        reasons = {"text"} | (signal.reasons if signal else set())
        start, end = _span(block.text, terms, phrase)
        hit = GraphHit(
            block=block,
            start=start,
            end=end,
            score=round(text_score + graph_score, 6),
            reason="+".join(sorted(reasons)),
        )
        literal_versions.add(block.paper_version_id)
        ranked.append(
            (
                -hit.score,
                order[block.paper_version_id],
                block.seq,
                start,
                str(block.id),
                hit,
            )
        )

    # A stored method/question/draft/note relation can make a paper relevant even when
    # none of its blocks repeats the query term. Draw a small, deterministic prefix of
    # those blocks; the reason names the stored relation and never claims a text match.
    version_of_paper = {paper.id: version for paper, version in scoped}
    relation_only_papers = sorted(
        (
            paper_id
            for paper_id in signals
            if paper_id in version_of_paper
            and version_of_paper[paper_id].id not in literal_versions
        ),
        key=lambda paper_id: (
            order[version_of_paper[paper_id].id],
            str(paper_id),
        ),
    )
    signal_papers = relation_only_papers[:MAX_SIGNAL_PAPERS]
    diag.bounded(
        "signal_papers",
        MAX_SIGNAL_PAPERS,
        len(relation_only_papers) - len(signal_papers),
    )
    extra = 0
    for paper_id in signal_papers:
        if extra >= MAX_SIGNAL_BLOCKS:
            break
        version = version_of_paper[paper_id]
        signal = signals[paper_id]
        blocks = list(
            db.scalars(
                select(PaperBlock)
                .where(
                    PaperBlock.paper_version_id == version.id,
                    PaperBlock.parse_job_id == version.current_parse_job_id,
                )
                .order_by(PaperBlock.seq)
                .limit(SIGNAL_BLOCKS_PER_PAPER)
            )
        )
        for block in blocks:
            if extra >= MAX_SIGNAL_BLOCKS:
                break
            end = min(len(block.text), SPAN_CHARS)
            if end <= 0:
                continue
            hit = GraphHit(
                block=block,
                start=0,
                end=end,
                score=round(signal.weight, 6),
                reason="+".join(sorted(signal.reasons)),
            )
            ranked.append(
                (-hit.score, order[version.id], block.seq, 0, str(block.id), hit)
            )
            extra += 1

    ranked.sort(key=lambda row: (row[0], row[1], row[2], row[3], row[4]))
    chosen: list[GraphHit] = []
    remaining = budget
    for *_, hit in ranked:
        if len(chosen) >= limit:
            break
        length = hit.end - hit.start
        if length <= 0 or length > remaining:
            continue
        chosen.append(hit)
        remaining -= length
    return chosen


# A short alias for callers that mirror ``researchos.knowledge.retrieve``.
retrieve = rank_blocks
