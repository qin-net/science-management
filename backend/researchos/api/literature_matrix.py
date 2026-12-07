"""Project-scoped, manually maintained literature comparison cells."""

import re
import uuid
from datetime import datetime
from typing import Literal, cast

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos.agent_records import EvidenceStatus
from researchos.api.matrix_dimensions import DimensionOut, list_for_project, render_dimension
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    LiteratureMatrixCell,
    MatrixDimension,
    Paper,
    PaperBlock,
    PaperVersion,
    ResearchHypothesis,
    ResearchQuestion,
    User,
)
from researchos.related_work import generate as generate_related_work
from researchos.schemas import RelatedWorkOut, RelatedWorkRequest
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/literature-matrix", tags=["literature matrix"])
Dimension = Literal["question", "method", "dataset", "innovation", "limitations"]


class CellInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(max_length=2000)
    expected_version: int = Field(ge=0, strict=True)
    block_id: uuid.UUID | None = None

    @field_validator("text")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("text cannot contain NUL")
        value.encode("utf-8")  # reject lone surrogate code points before reaching PostgreSQL
        return value


class CellSource(BaseModel):
    block_id: uuid.UUID
    version_id: uuid.UUID
    parse_job_id: uuid.UUID
    page_no: int
    content_hash: str
    status: EvidenceStatus


class CellOut(BaseModel):
    # Fixed dimensions keep their key; custom cells use 'custom:<dimension_id>'.
    dimension: str
    text: str
    version: int
    source: CellSource | None


class MatrixRow(BaseModel):
    paper_id: uuid.UUID
    title: str | None
    version_id: uuid.UUID | None
    page_count: int | None
    cells: list[CellOut]


class MatrixPage(BaseModel):
    rows: list[MatrixRow]
    has_more: bool
    dimensions: list[DimensionOut]


TIMELINE_LIMIT = 300
# Labels are display summaries of manually entered cells, never generated trend claims.
LABEL_CHARS = 200
TIMELINE_DIMENSIONS = ("method", "dataset", "innovation")
TrendDimension = Literal["method", "dataset", "innovation"]


class TrendSource(BaseModel):
    block_id: uuid.UUID
    version_id: uuid.UUID
    page_no: int
    status: EvidenceStatus


class TrendLabel(BaseModel):
    dimension: TrendDimension
    text: str
    truncated: bool
    cell_version: int
    source: TrendSource | None


class TrendPaper(BaseModel):
    paper_id: uuid.UUID
    title: str | None
    year: int | None
    venue: str | None
    labels: list[TrendLabel]


class TrendBucket(BaseModel):
    year: int | None
    count: int
    papers: list[TrendPaper]


class FirstAppearance(BaseModel):
    text: str
    year: int


class TrendFirstAppearances(BaseModel):
    method: list[FirstAppearance]
    dataset: list[FirstAppearance]


class TrendTimeline(BaseModel):
    buckets: list[TrendBucket]
    first_appearances: TrendFirstAppearances
    total_papers: int
    included_papers: int
    limit: int
    truncated: bool
    # Explicit empty/partial states: no papers at all, or papers but no known year.
    empty_reason: Literal["no_papers", "no_years"] | None


def _source_state(
    raw: dict,
    version_id: uuid.UUID | None,
    parse_job: uuid.UUID | None,
    known: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, str]],
) -> EvidenceStatus:
    """Shared by the matrix view and the sentence endpoint; never trusts stored fields."""
    block = known.get(uuid.UUID(raw["block_id"]))
    expected = (
        uuid.UUID(raw["version_id"]),
        uuid.UUID(raw["parse_job_id"]),
        raw["content_hash"],
    )
    if block != expected:
        return "missing"
    if raw["version_id"] != str(version_id):
        return "superseded_version"
    if raw["parse_job_id"] != str(parse_job):
        return "superseded_parse"
    return "current"


def _output(
    cell: LiteratureMatrixCell,
    version_id: uuid.UUID | None,
    parse_job: uuid.UUID | None,
    known: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, str]],
) -> CellOut:
    source = None
    raw = cell.source
    if raw is not None:
        source = CellSource(
            **raw, status=_source_state(raw, version_id, parse_job, known)
        )
    return CellOut(
        dimension=cell.dimension,
        text=cell.text,
        version=cell.version,
        source=source,
    )


_SENTENCE_END = re.compile(r"[。！？!?；;]|\r?\n|\.(?=\s)")
# A period after these tokens is not a sentence boundary. This keeps "e.g. ..." and
# "Fig. 2" inside one sentence instead of emitting fragments that break offset evidence.
_ABBREVIATIONS = frozenset(
    {
        "al",
        "approx",
        "ca",
        "dr",
        "e.g",
        "eq",
        "eqs",
        "etc",
        "fig",
        "figs",
        "i.e",
        "mr",
        "mrs",
        "ms",
        "no",
        "pp",
        "prof",
        "ref",
        "refs",
        "sec",
        "vs",
        "vol",
    }
)
MAX_CELL_SENTENCES = 500
_LATIN_TERM = re.compile(r"[a-z0-9]{3,}")
_CJK_RUN = re.compile(r"[一-鿿]{2,}")
_STOP_TERMS = frozenset(
    """
    the and for with that this from are was were have has into using based study paper
    method methods approach results result data dataset our we their they these those
    can may also more than such not
    """.split()
)
_CJK_STOP = frozenset(
    "我们 本文 研究 方法 结果 数据 问题 一个 以及 可以 通过 进行 相关 不同 这些 那些".split()
)
MAX_SENTENCE_CLAIMS = 3
MAX_QUESTION_ROWS = 200
MAX_HYPOTHESIS_ROWS = 400


class MatrixClaimOut(BaseModel):
    claim_id: uuid.UUID
    kind: Literal["question", "hypothesis"]
    text: str
    # Project-page anchor; stored rows have no standalone detail route in the web app.
    link: str
    score: int


class MatrixSentenceOut(BaseModel):
    index: int
    text: str
    # Half-open character offsets into the block text, not the cell text.
    start: int
    end: int
    claims: list[MatrixClaimOut]
    claim_reason: str | None = None


class CellSentencesOut(BaseModel):
    paper_id: uuid.UUID
    dimension: str
    cell_version: int
    text: str
    source_status: Literal["located", "stale"]
    source_reason: str | None
    block_id: uuid.UUID | None
    page_no: int | None
    block_start: int | None
    sentences: list[MatrixSentenceOut]
    truncated: bool = False
    reason: str | None
    claims_reason: str | None


def _is_abbreviation(text: str, start: int, period_at: int) -> bool:
    """Whether the period at ``period_at`` closes an abbreviation or an initial, not a sentence."""
    prefix = text[start:period_at]
    if not prefix.strip():
        return False
    token = prefix.rsplit(None, 1)[-1].strip("([{\"'")
    if token.casefold() in _ABBREVIATIONS:
        return True
    # A single Latin letter with a period is an initial ("J. Smith"), never a sentence end.
    return len(token) == 1 and token.isalpha() and token.isascii()


def _sentence_spans(text: str, base: int = 0):
    """Sentence text with exact half-open offsets; punctuation stays in its sentence.

    Decimal points and common abbreviations do not split, and neither does a period after a
    single-letter initial. Kept empty on purpose: callers strip and may drop blank spans.
    """
    start = 0
    for match in _SENTENCE_END.finditer(text):
        if match.group() == "." and _is_abbreviation(text, start, match.start()):
            continue
        end = match.end()
        yield text[start:end], base + start, base + end
        start = end
    if start < len(text):
        yield text[start:], base + start, base + len(text)


def _claim_terms(text: str) -> list[str]:
    folded = text.casefold()
    terms: list[str] = []
    seen: set[str] = set()
    for term in _LATIN_TERM.findall(folded):
        if term in _STOP_TERMS or term in seen:
            continue
        seen.add(term)
        terms.append(term)
    for run in _CJK_RUN.findall(folded):
        for index in range(len(run) - 1):
            term = run[index : index + 2]
            if term in _CJK_STOP or term in seen:
                continue
            seen.add(term)
            terms.append(term)
    return terms


def _claim_candidates(db: Session, project_id: uuid.UUID):
    questions = db.scalars(
        select(ResearchQuestion)
        .where(ResearchQuestion.project_id == project_id)
        .order_by(ResearchQuestion.created_at, ResearchQuestion.id)
        .limit(MAX_QUESTION_ROWS)
    )
    hypotheses = db.scalars(
        select(ResearchHypothesis)
        .join(ResearchQuestion, ResearchQuestion.id == ResearchHypothesis.question_id)
        .where(ResearchQuestion.project_id == project_id)
        .order_by(ResearchHypothesis.created_at, ResearchHypothesis.id)
        .limit(MAX_HYPOTHESIS_ROWS)
    )
    rows = [
        (
            str(question.id),
            "question",
            question.question,
            set(_claim_terms(question.question)),
        )
        for question in questions
    ]
    rows.extend(
        (
            str(hypothesis.id),
            "hypothesis",
            hypothesis.statement,
            set(_claim_terms(hypothesis.statement)),
        )
        for hypothesis in hypotheses
    )
    return rows


def _mapped_claims(
    sentence: str, candidates: list[tuple[str, str, str, set[str]]], project_id: uuid.UUID
) -> tuple[list[MatrixClaimOut], str | None]:
    terms = set(_claim_terms(sentence))
    if not terms:
        return [], "no_content_terms"
    scored = []
    for ident, kind, text, candidate_terms in candidates:
        score = len(terms & candidate_terms)
        if score:
            scored.append((score, kind, ident, text))
    if not scored:
        return [], "no_term_overlap"
    scored.sort(key=lambda row: (-row[0], row[1], row[2]))
    link = f"/projects/{project_id}#project-questions"
    return (
        [
            MatrixClaimOut(
                claim_id=uuid.UUID(ident),
                kind=cast(Literal["question", "hypothesis"], kind),
                text=text,
                link=link,
                score=score,
            )
            for score, kind, ident, text in scored[:MAX_SENTENCE_CLAIMS]
        ],
        None,
    )


@router.get("/{paper_id}/{dimension}/sentences", response_model=CellSentencesOut)
def get_cell_sentences(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    dimension: str,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CellSentencesOut:
    """Locate one matrix cell in its stored block and map it to stored claims (MATRIX-05).

    The cell text is matched literally and deterministically. A stale source still shows the
    stored block text when the block row survives, but it is labelled stale and never rebound
    to a new version or parse. Claim mapping is lexical overlap with stored questions and
    hypotheses only; it is not a claim that the source supports the statement.
    """
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    paper = db.scalar(
        select(Paper).where(Paper.id == paper_id, Paper.project_id == project_id)
    )
    if paper is None:
        raise not_found("paper")
    cell = db.get(LiteratureMatrixCell, (paper.id, dimension))
    if cell is None:
        raise not_found("matrix cell")

    empty = CellSentencesOut(
        paper_id=paper.id,
        dimension=cell.dimension,
        cell_version=cell.version,
        text=cell.text,
        source_status="stale",
        source_reason=None,
        block_id=None,
        page_no=None,
        block_start=None,
        sentences=[],
        reason=None,
        claims_reason=None,
    )
    raw = cell.source
    if not isinstance(raw, dict):
        return empty.model_copy(update={"source_reason": "no_source", "reason": "no_source"})
    try:
        block_id = uuid.UUID(str(raw["block_id"]))
    except (KeyError, ValueError):
        return empty.model_copy(
            update={"source_reason": "invalid_source", "reason": "invalid_source"}
        )
    block = db.scalar(
        select(PaperBlock).where(
            PaperBlock.id == block_id, PaperBlock.project_id == project_id
        )
    )
    known = (
        {block.id: (block.paper_version_id, block.parse_job_id, block.content_hash)}
        if block is not None
        else {}
    )
    try:
        state = _source_state(
            raw,
            paper.current_version_id,
            db.scalar(
                select(PaperVersion.current_parse_job_id).where(
                    PaperVersion.id == paper.current_version_id
                )
            )
            if paper.current_version_id is not None
            else None,
            known,
        )
    except (KeyError, ValueError):
        return empty.model_copy(
            update={"source_reason": "invalid_source", "reason": "invalid_source"}
        )
    source_status: Literal["located", "stale"] = (
        "located" if state == "current" else "stale"
    )
    source_reason = None if state == "current" else state
    if block is None:
        return empty.model_copy(
            update={
                "source_reason": source_reason,
                "reason": "source_block_missing",
            }
        )

    found = block.text.find(cell.text)
    if found < 0:
        return empty.model_copy(
            update={
                "source_reason": source_reason,
                "block_id": block.id,
                "page_no": block.page_no,
                "reason": "cell_text_not_found",
            }
        )

    candidates = _claim_candidates(db, project_id)
    sentences: list[MatrixSentenceOut] = []
    any_claims = False
    truncated = False
    for index, (raw_sentence, start, end) in enumerate(
        _sentence_spans(cell.text, found)
    ):
        if len(sentences) >= MAX_CELL_SENTENCES:
            truncated = True
            break
        text = raw_sentence.strip()
        if not text:
            continue
        lead = len(raw_sentence) - len(raw_sentence.lstrip())
        trail = len(raw_sentence) - len(raw_sentence.rstrip())
        start += lead
        end -= trail
        claims, claim_reason = _mapped_claims(text, candidates, project_id)
        any_claims = any_claims or bool(claims)
        sentences.append(
            MatrixSentenceOut(
                index=index,
                text=text,
                start=start,
                end=end,
                claims=claims,
                claim_reason=claim_reason,
            )
        )
    return CellSentencesOut(
        paper_id=paper.id,
        dimension=cell.dimension,
        cell_version=cell.version,
        text=cell.text,
        source_status=source_status,
        source_reason=source_reason,
        block_id=block.id,
        page_no=block.page_no,
        block_start=found,
        sentences=sentences,
        truncated=truncated,
        reason=None if sentences else "no_sentences",
        claims_reason=(
            None if any_claims else ("no_claims" if not candidates else "no_term_overlap")
        ),
    )


@router.get("", response_model=MatrixPage)
def get_matrix(
    project_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MatrixPage:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    rows = db.execute(
        select(
            Paper.id,
            Paper.title,
            Paper.current_version_id,
            PaperVersion.page_count,
            PaperVersion.current_parse_job_id,
        )
        .outerjoin(PaperVersion, PaperVersion.id == Paper.current_version_id)
        .where(Paper.project_id == project_id)
        .order_by(Paper.created_at, Paper.id)
        .offset(offset)
        .limit(limit + 1)
    ).all()
    selected = rows[:limit]
    cells = list(
        db.scalars(
            select(LiteratureMatrixCell)
            .where(LiteratureMatrixCell.paper_id.in_([item[0] for item in selected]))
            .order_by(LiteratureMatrixCell.dimension)
        )
    )
    block_ids = [uuid.UUID(cell.source["block_id"]) for cell in cells if cell.source]
    known = {
        ident: (version, parse, digest)
        for ident, version, parse, digest in db.execute(
            select(
                PaperBlock.id,
                PaperBlock.paper_version_id,
                PaperBlock.parse_job_id,
                PaperBlock.content_hash,
            ).where(PaperBlock.project_id == project_id, PaperBlock.id.in_(block_ids))
        )
    }
    by_paper: dict[uuid.UUID, list[LiteratureMatrixCell]] = {}
    for cell in cells:
        by_paper.setdefault(cell.paper_id, []).append(cell)
    return MatrixPage(
        rows=[
            MatrixRow(
                paper_id=ident,
                title=title,
                version_id=version,
                page_count=pages,
                cells=[_output(cell, version, parse, known) for cell in by_paper.get(ident, [])],
            )
            for ident, title, version, pages, parse in selected
        ],
        has_more=len(rows) > limit,
        dimensions=[
            render_dimension(item) for item in list_for_project(db, project_id)
        ],
    )


@router.post("/related-work", response_model=RelatedWorkOut)
def generate_related_work_draft(
    project_id: uuid.UUID,
    payload: RelatedWorkRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RelatedWorkOut:
    """Compose a Related Work draft from selected matrix cells only.

    Viewers may generate because the response is read-only; appending is a manuscript write and
    stays behind the existing manuscript endpoint. Archived projects remain readable.
    """
    project, _ = require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    return generate_related_work(db, settings, project, payload, user)


def _trend_label(dimension: str, raw: str) -> tuple[str, str, bool] | None:
    """Return (display text, normalized key, truncated) or None for an empty cell.

    Method and dataset use the first non-empty line; innovation is collapsed to one line.
    The normalized key is the full text before display truncation, casefolded and trimmed,
    so two different long labels cannot be merged by a shared 200-character prefix.
    """
    text = raw.strip()
    if not text:
        return None
    if dimension in ("method", "dataset"):
        line = next((part.strip() for part in text.splitlines() if part.strip()), "")
        if not line:
            return None
        normalized = line.casefold()
        display = line
    else:
        collapsed = " ".join(text.split())
        if not collapsed:
            return None
        normalized = collapsed.casefold()
        display = collapsed
    return display[:LABEL_CHARS], normalized, len(display) > LABEL_CHARS


def _trend_source(
    cell: LiteratureMatrixCell,
    versions: dict[uuid.UUID, tuple[uuid.UUID | None, uuid.UUID | None]],
    known: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, str]],
) -> TrendSource | None:
    raw = cell.source
    if raw is None:
        return None
    version_id, parse_job = versions.get(cell.paper_id, (None, None))
    block = known.get(uuid.UUID(raw["block_id"]))
    expected = (
        uuid.UUID(raw["version_id"]),
        uuid.UUID(raw["parse_job_id"]),
        raw["content_hash"],
    )
    if block != expected:
        state: EvidenceStatus = "missing"
    elif raw["version_id"] != str(version_id):
        state = "superseded_version"
    elif raw["parse_job_id"] != str(parse_job):
        state = "superseded_parse"
    else:
        state = "current"
    return TrendSource(
        block_id=uuid.UUID(raw["block_id"]),
        version_id=uuid.UUID(raw["version_id"]),
        page_no=raw["page_no"],
        status=state,
    )


@router.get("/timeline", response_model=TrendTimeline)
def get_timeline(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TrendTimeline:
    """Chronology derived only from project papers and their manually entered matrix cells.

    Unknown years are a separate bucket at the end. A first-appearance year is the earliest
    known year in which a normalized cell text occurs; unknown-year papers do not contribute.
    """
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"
    total = (
        db.scalar(select(func.count()).select_from(Paper).where(Paper.project_id == project_id))
        or 0
    )
    rows = db.execute(
        select(
            Paper.id,
            Paper.title,
            Paper.year,
            Paper.venue,
            Paper.created_at,
            Paper.current_version_id,
        )
        .where(Paper.project_id == project_id)
        .order_by(Paper.created_at, Paper.id)
        .limit(TIMELINE_LIMIT + 1)
    ).all()
    truncated = len(rows) > TIMELINE_LIMIT
    selected = rows[:TIMELINE_LIMIT]
    paper_ids = [row.id for row in selected]
    versions: dict[uuid.UUID, tuple[uuid.UUID | None, uuid.UUID | None]] = {
        ident: (version, parse)
        for ident, version, parse in db.execute(
            select(PaperVersion.paper_id, PaperVersion.id, PaperVersion.current_parse_job_id)
            .join(Paper, Paper.current_version_id == PaperVersion.id)
            .where(Paper.project_id == project_id, Paper.id.in_(paper_ids))
        )
    }
    cells = list(
        db.scalars(
            select(LiteratureMatrixCell).where(
                LiteratureMatrixCell.paper_id.in_(paper_ids),
                LiteratureMatrixCell.dimension.in_(TIMELINE_DIMENSIONS),
            )
        )
    )
    by_cell = {(cell.paper_id, cell.dimension): cell for cell in cells}
    block_ids = [uuid.UUID(cell.source["block_id"]) for cell in cells if cell.source]
    known = {
        ident: (version, parse, digest)
        for ident, version, parse, digest in db.execute(
            select(
                PaperBlock.id,
                PaperBlock.paper_version_id,
                PaperBlock.parse_job_id,
                PaperBlock.content_hash,
            ).where(PaperBlock.project_id == project_id, PaperBlock.id.in_(block_ids))
        )
    }

    records: list[
        tuple[int | None, datetime, uuid.UUID, TrendPaper, dict[str, tuple[str, str]]]
    ] = []
    for ident, title, year, venue, created_at, _ in selected:
        labels: list[TrendLabel] = []
        keys: dict[str, tuple[str, str]] = {}
        for dimension in TIMELINE_DIMENSIONS:
            cell = by_cell.get((ident, dimension))
            if cell is None:
                continue
            parsed = _trend_label(dimension, cell.text)
            if parsed is None:
                continue
            display, normalized, clipped = parsed
            labels.append(
                TrendLabel(
                    dimension=cast(TrendDimension, dimension),
                    text=display,
                    truncated=clipped,
                    cell_version=cell.version,
                    source=_trend_source(cell, versions, known),
                )
            )
            if dimension in ("method", "dataset"):
                keys[dimension] = (display, normalized)
        records.append(
            (
                year,
                created_at,
                ident,
                TrendPaper(
                    paper_id=ident, title=title, year=year, venue=venue, labels=labels
                ),
                keys,
            )
        )

    buckets: dict[int | None, list[TrendPaper]] = {}
    for year, _, _, paper, _ in records:
        buckets.setdefault(year, []).append(paper)
    ordered_years: list[int | None] = []
    ordered_years.extend(sorted(year for year in buckets if year is not None))
    if None in buckets:
        ordered_years.append(None)
    bucket_out = [
        TrendBucket(year=year, count=len(buckets[year]), papers=buckets[year])
        for year in ordered_years
    ]

    # Earliest known year wins; ties follow the stable paper order (created_at, paper id).
    first: dict[str, dict[str, tuple[int, str]]] = {"method": {}, "dataset": {}}
    for year, _, _, _, keys in sorted(
        (record for record in records if record[0] is not None),
        key=lambda record: (record[0], record[1], record[2]),
    ):
        for dimension, (display, normalized) in keys.items():
            if normalized not in first[dimension] and year is not None:
                first[dimension][normalized] = (year, display)
    appearances = TrendFirstAppearances(
        method=_appearance_list(first["method"]),
        dataset=_appearance_list(first["dataset"]),
    )
    known_years = [year for year in buckets if year is not None]
    empty_reason: Literal["no_papers", "no_years"] | None = (
        "no_papers" if total == 0 else ("no_years" if not known_years else None)
    )
    return TrendTimeline(
        buckets=bucket_out,
        first_appearances=appearances,
        total_papers=total,
        included_papers=len(selected),
        limit=TIMELINE_LIMIT,
        truncated=truncated,
        empty_reason=empty_reason,
    )


def _appearance_list(items: dict[str, tuple[int, str]]) -> list[FirstAppearance]:
    return [
        FirstAppearance(text=text, year=year)
        for _, (year, text) in sorted(
            items.items(), key=lambda item: (item[1][0], item[1][1].casefold(), item[1][1])
        )
    ]


def _lock_paper(db: Session, project_id: uuid.UUID, paper_id: uuid.UUID) -> Paper:
    # Serialize first writes as well as updates; paper replacement/deletion takes the same lock.
    paper = db.scalar(
        select(Paper).where(Paper.id == paper_id, Paper.project_id == project_id).with_for_update()
    )
    if paper is None:
        raise not_found("paper")
    return paper


def _save_cell(
    db: Session,
    project_id: uuid.UUID,
    paper: Paper,
    dimension: str,
    dimension_id: uuid.UUID | None,
    payload: CellInput,
) -> CellOut:
    item = db.get(LiteratureMatrixCell, (paper.id, dimension))
    version = item.version if item else 0
    if payload.expected_version != version:
        raise ApiError(409, "version_conflict", "matrix cell changed; refresh before saving")
    snapshot = None
    known = {}
    parse = None
    if payload.block_id is not None:
        if not payload.text:
            raise ApiError(422, "invalid_matrix_cell", "empty cells cannot cite evidence")
        source = db.execute(
            select(PaperBlock, PaperVersion.current_parse_job_id)
            .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
            .where(
                PaperBlock.id == payload.block_id,
                PaperBlock.project_id == project_id,
                PaperVersion.id == paper.current_version_id,
                PaperVersion.paper_id == paper.id,
                PaperBlock.parse_job_id == PaperVersion.current_parse_job_id,
            )
        ).one_or_none()
        if source is None:
            raise not_found("current source block")
        block, parse = source
        snapshot = {
            "block_id": str(block.id),
            "version_id": str(block.paper_version_id),
            "parse_job_id": str(block.parse_job_id),
            "page_no": block.page_no,
            "content_hash": block.content_hash,
        }
        known[block.id] = (block.paper_version_id, block.parse_job_id, block.content_hash)
    if item is None:
        item = LiteratureMatrixCell(
            paper_id=paper.id, dimension=dimension, dimension_id=dimension_id
        )
        db.add(item)
    item.text, item.version, item.source = payload.text, version + 1, snapshot
    response = _output(item, paper.current_version_id, parse, known)
    db.commit()
    return response


@router.put("/{paper_id}/{dimension}", response_model=CellOut)
def put_cell(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    dimension: Dimension,
    payload: CellInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CellOut:
    require_writable_project(db, user, project_id)
    paper = _lock_paper(db, project_id, paper_id)
    return _save_cell(db, project_id, paper, dimension, None, payload)


@router.put("/{paper_id}/custom/{dimension_id}", response_model=CellOut)
def put_custom_cell(
    project_id: uuid.UUID,
    paper_id: uuid.UUID,
    dimension_id: uuid.UUID,
    payload: CellInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CellOut:
    require_writable_project(db, user, project_id)
    dimension = db.scalar(
        select(MatrixDimension)
        .where(
            MatrixDimension.id == dimension_id,
            MatrixDimension.project_id == project_id,
        )
        .with_for_update()
    )
    if dimension is None:
        raise not_found("matrix dimension")
    paper = _lock_paper(db, project_id, paper_id)
    return _save_cell(
        db, project_id, paper, f"custom:{dimension.id}", dimension.id, payload
    )
