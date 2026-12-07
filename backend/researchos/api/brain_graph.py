"""Read-only research knowledge graph assembled from stored project objects.

Covers BRAIN-01/03/04 (graph, relations, table), BRAIN-02 (manuscript draft nodes and
explicit experiment references) and BRAIN-08 (graph search and graph-relation retrieval
evidence). Author and direction nodes are derived from stored paper metadata and project
text with the same deterministic term extractor the overview uses; they are not model
inference. The graph is computed per request. Nothing is inferred by a model and nothing
is persisted. Nodes exist only for real rows in this project; edges exist only where a
stored reference (foreign key, JSON id list, or a manually entered matrix cell) resolves
to another real row. References that are missing, foreign or of an unsupported type are
counted as dropped evidence instead of being guessed.
"""

import hashlib
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, undefer

from researchos import collaboration, graph_retrieval
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    Decision,
    ExperimentInputVersion,
    ExperimentRun,
    LiteratureMatrixCell,
    Manuscript,
    ManuscriptVersion,
    Meeting,
    Note,
    Paper,
    PaperVersion,
    Project,
    ProjectMemory,
    ResearchHypothesis,
    ResearchPlan,
    ResearchPlanVersion,
    ResearchQuestion,
    User,
)
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}/brain-graph", tags=["brain graph"])

PRIVATE = "private, no-store"
NODE_CAP = 300
EDGE_CAP = 600
EXPANSION_NODE_CAP = 200
SEARCH_NODE_CAP = 50
RELATION_BUDGET = 4000
RELATION_LIMIT = 24
MAX_DEPTH = 3
TITLE_CHARS = 160
DETAIL_CHARS = 500
QUOTE_CHARS = 500
MAX_DRAFT_REFERENCES = 50
# Derived-node bounds. The same terms extractor (collaboration.terms) and per-paper limit that
# the overview's reading topics use keep direction nodes identical to that view.
TOPIC_TERMS_PER_PAPER = 12
AUTHOR_CAP = 200
DIRECTION_CAP = 60
# Per-source caps. A project may hold thousands of papers and notes and dozens of drafts;
# the graph must not materialize every row (or every full draft) only to trim it to
# NODE_CAP afterwards. Rows beyond a cap are reported in GraphCoverage.omitted_by_source.
PAPER_CAP = 500
QUESTION_CAP = 300
HYPOTHESIS_CAP = 300
PLAN_CAP = 300
MANUSCRIPT_CAP = 100
NOTE_CAP = 500
MEETING_CAP = 300
DECISION_CAP = 300
EXPERIMENT_CAP = 300
INPUT_CAP = 300
METHOD_CELL_CAP = 500
MEMORY_CAP = 300
RELATION_PAPER_CAP = 500

NodeType = Literal[
    "paper", "method", "experiment", "dataset", "note", "decision", "meeting",
    "question", "hypothesis", "technique", "draft", "author", "direction",
]
Relation = Literal[
    "支持", "反驳", "改进", "派生", "验证", "复用", "对比", "冲突", "依赖"
]

NODE_TYPES: tuple[tuple[NodeType, str], ...] = (
    ("paper", "论文"),
    ("method", "方法"),
    ("experiment", "实验"),
    ("dataset", "数据集"),
    ("note", "笔记"),
    ("decision", "决策"),
    ("meeting", "会议"),
    ("question", "问题"),
    ("hypothesis", "假设"),
    ("technique", "技术"),
    ("draft", "草稿"),
    # Derived node types are appended so the rank of every existing type is unchanged.
    ("author", "作者"),
    ("direction", "方向"),
)
RELATIONS: tuple[Relation, ...] = (
    "支持", "反驳", "改进", "派生", "验证", "复用", "对比", "冲突", "依赖",
)
NODE_RANK = {name: index for index, (name, _) in enumerate(NODE_TYPES)}
NODE_LABEL = dict(NODE_TYPES)
RELATION_RANK: dict[str, int] = {
    name: index for index, name in enumerate(RELATIONS)
}


class Provenance(BaseModel):
    object_type: str
    object_id: uuid.UUID
    field: str
    quote: str | None = None


class GraphNode(BaseModel):
    id: str
    type: NodeType
    type_label: str
    title: str
    detail: str | None
    created_at: datetime | None
    updated_at: datetime | None
    link: str
    provenance: list[Provenance]


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    relation: Relation
    relation_label: str
    provenance: list[Provenance]


class GraphRow(BaseModel):
    node_id: str
    type: NodeType
    type_label: str
    title: str
    relation: str | None
    relation_label: str | None
    target_id: str | None
    target_title: str | None
    source: Provenance


class TypeSpec(BaseModel):
    type: NodeType
    label: str


class RelationSpec(BaseModel):
    relation: Relation
    label: str


class GraphCounts(BaseModel):
    nodes: int
    edges: int
    table_rows: int


class GraphCoverage(BaseModel):
    source_objects: dict[str, int]
    candidate_edges: int
    accepted_edges: int
    dropped_edges: int
    dropped_by_reason: dict[str, int]
    truncated: bool
    node_cap: int
    edge_cap: int
    notes: str
    # Additive bounded-read accounting: rows actually loaded per source, the cap applied
    # and how many rows the cap omitted. Empty caps to the source totals when complete.
    source_caps: dict[str, int] = Field(default_factory=dict)
    omitted_by_source: dict[str, int] = Field(default_factory=dict)


class ExpansionInfo(BaseModel):
    root: str
    depth: int
    visited: int
    truncated: bool


class GraphResponse(BaseModel):
    project_id: uuid.UUID
    generated_at: datetime
    empty: bool
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    table: list[GraphRow]
    node_types: list[TypeSpec]
    relation_types: list[RelationSpec]
    counts: GraphCounts
    coverage: GraphCoverage
    expansion: ExpansionInfo | None


class RelationHitOut(BaseModel):
    """One graph-ranked block span and the stored relations that selected it."""

    paper_id: uuid.UUID
    paper_title: str | None
    version_id: uuid.UUID
    block_id: uuid.UUID
    page_no: int
    seq: int
    start: int
    end: int
    text: str
    score: float
    reason: str


class RelationHitCounts(BaseModel):
    hits: int
    papers: int


class RelationCandidateCoverage(BaseModel):
    """Evidence that graph-relation retrieval was bounded, and by how much."""

    truncated: bool = False
    caps: dict[str, int] = Field(default_factory=dict)
    omitted: dict[str, int] = Field(default_factory=dict)


class GraphRelationsResponse(BaseModel):
    project_id: uuid.UUID
    generated_at: datetime
    query: str
    hits: list[RelationHitOut]
    counts: RelationHitCounts
    limit: int
    budget: int
    notes: str
    candidates: RelationCandidateCoverage = Field(
        default_factory=RelationCandidateCoverage
    )


class _MutableNode(BaseModel):
    id: str
    type: NodeType
    title: str
    detail: str | None
    created_at: datetime | None
    updated_at: datetime | None
    provenance: list[Provenance]


class _MutableEdge(BaseModel):
    source: str
    target: str
    relation: Relation
    provenance: list[Provenance]


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _collapse(value: str) -> str:
    return " ".join(value.split())


def _clip(value: str, limit: int) -> str:
    text = _collapse(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _link(project_id: uuid.UUID, object_type: str, object_id: uuid.UUID) -> str:
    base = f"/projects/{project_id}"
    if object_type == "paper":
        return f"{base}/papers/{object_id}"
    if object_type in {"research_question", "research_hypothesis", "manuscript_version"}:
        return f"{base}#project-questions"
    if object_type in {"experiment_run", "experiment_input_version", "literature_matrix_cell"}:
        return f"{base}#project-experiments"
    if object_type == "note":
        return f"{base}#notes"
    if object_type == "decision":
        return f"{base}#project-decisions"
    if object_type == "meeting":
        return f"{base}#project-meetings"
    return base


def _prov(
    object_type: str, object_id: uuid.UUID, field: str, quote: str | None = None
) -> Provenance:
    return Provenance(
        object_type=object_type,
        object_id=object_id,
        field=field,
        quote=quote,
    )


class _Builder:
    def __init__(self, project_id: uuid.UUID) -> None:
        self.project_id = project_id
        self.nodes: dict[str, _MutableNode] = {}
        self.edges: dict[tuple[str, str, Relation], _MutableEdge] = {}
        self.dropped: Counter[str] = Counter()
        # One candidate pair can fail for more than one reason (for example an unsupported
        # entity type whose row is also missing). It is still a single dropped candidate, so
        # pair dedupe ignores the reason while keeping every reason for the coverage report.
        self._dropped_pairs: dict[tuple[str, str], set[str]] = {}
        self.source_objects: dict[str, int] = {}
        self.source_caps: dict[str, int] = {}
        self.omitted_by_source: dict[str, int] = {}

    def limited(self, source: str, cap: int, omitted: int) -> None:
        self.source_caps[source] = cap
        if omitted > 0:
            self.omitted_by_source[source] = omitted

    def node(
        self,
        node_type: NodeType,
        object_id: uuid.UUID | str,
        title: str,
        detail: str | None,
        created_at: datetime | None,
        updated_at: datetime | None,
        provenance: Provenance,
    ) -> str:
        ident = f"{node_type}:{object_id}"
        current = self.nodes.get(ident)
        if current is None:
            self.nodes[ident] = _MutableNode(
                id=ident,
                type=node_type,
                title=_clip(title, TITLE_CHARS) or "（未命名）",
                detail=_clip(detail, DETAIL_CHARS) if detail else None,
                created_at=_utc(created_at),
                updated_at=_utc(updated_at),
                provenance=[provenance],
            )
        elif provenance not in current.provenance:
            current.provenance.append(provenance)
        return ident

    def edge(self, source: str, target: str, relation: Relation, prov: Provenance) -> None:
        key = (source, target, relation)
        current = self.edges.get(key)
        if current is None:
            self.edges[key] = _MutableEdge(
                source=source, target=target, relation=relation, provenance=[prov]
            )
        elif prov not in current.provenance:
            current.provenance.append(prov)

    def drop(self, reason: str, source: str, target: str) -> None:
        key = (source, target)
        reasons = self._dropped_pairs.get(key)
        if reasons is None:
            self._dropped_pairs[key] = {reason}
            self.dropped[reason] += 1
        elif reason not in reasons:
            reasons.add(reason)
            self.dropped[reason] += 1

    def dropped_pairs(self) -> set[tuple[str, str]]:
        """Distinct source/target pairs that could not be drawn, independent of reason."""
        return set(self._dropped_pairs)

    def candidate_pairs(self) -> set[tuple[str, str]]:
        """Distinct source/target pairs considered, accepted or dropped."""
        return {(edge.source, edge.target) for edge in self.edges.values()} | set(
            self._dropped_pairs
        )


def _parse_uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _digest(value: str) -> str:
    """Stable, bounded id fragment for a normalized derived label (same scheme as methods)."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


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


def _build(db: Session, project_id: uuid.UUID) -> _Builder:
    builder = _Builder(project_id)

    papers, omitted = _bounded_scalars(
        db,
        select(Paper)
        .where(Paper.project_id == project_id)
        .order_by(Paper.created_at, Paper.id),
        PAPER_CAP,
    )
    builder.limited("papers", PAPER_CAP, omitted)
    for paper in papers:
        detail = ", ".join(paper.authors or [])
        if paper.year is not None:
            detail = f"{detail} ({paper.year})" if detail else str(paper.year)
        builder.node(
            "paper", paper.id, paper.title or "（未命名文献）", detail,
            paper.created_at, paper.updated_at,
            _prov("paper", paper.id, "title"),
        )

    # BRAIN-01: author nodes derive only from the stored paper.authors list. Names are
    # NFKC/case-folded and whitespace-collapsed so the same person across papers becomes one
    # node; blank or non-string entries are skipped instead of becoming junk nodes.
    author_sources: dict[str, list[tuple[Paper, str]]] = {}
    for paper in papers:
        seen: set[str] = set()
        for candidate in paper.authors or []:
            if not isinstance(candidate, str):
                continue
            display = _collapse(candidate)
            key = collaboration.normalize(display)
            if not key or key in seen:
                continue
            seen.add(key)
            author_sources.setdefault(key, []).append((paper, display))
    author_rows = sorted(
        author_sources.items(), key=lambda item: (-len(item[1]), item[0])
    )[:AUTHOR_CAP]
    for key, sources in author_rows:
        for paper, display in sources:
            builder.node(
                "author", _digest(key), display, None, None, None,
                _prov("paper", paper.id, "authors", _clip(display, QUOTE_CHARS)),
            )

    # BRAIN-01: direction nodes reuse the overview's deterministic topic extractor
    # (collaboration.terms over visible paper title/abstract) and add the project's own
    # goal/background text. No tokenizer model, network call or subject taxonomy is involved.
    direction_sources: dict[str, list[Provenance]] = {}
    for paper in papers:
        title = paper.title or ""
        abstract = paper.abstract or ""
        text = f"{title} {abstract}".strip()
        if not text:
            continue
        title_terms = set(collaboration.terms(title, limit=TOPIC_TERMS_PER_PAPER))
        for term in collaboration.terms(text, limit=TOPIC_TERMS_PER_PAPER):
            field = "title" if term in title_terms else "abstract"
            direction_sources.setdefault(term, []).append(_prov("paper", paper.id, field))
    project = db.get(Project, project_id)
    if project is not None:
        for field_name, value in (("goal", project.goal), ("background", project.background)):
            if not value:
                continue
            for term in collaboration.terms(value, limit=TOPIC_TERMS_PER_PAPER):
                direction_sources.setdefault(term, []).append(
                    _prov("project", project.id, field_name)
                )
    direction_rows = sorted(
        direction_sources.items(), key=lambda item: (-len(item[1]), item[0])
    )[:DIRECTION_CAP]
    for term, provenances in direction_rows:
        for provenance in provenances:
            builder.node("direction", _digest(term), term, None, None, None, provenance)

    questions, omitted = _bounded_scalars(
        db,
        select(ResearchQuestion)
        .where(ResearchQuestion.project_id == project_id)
        .order_by(ResearchQuestion.created_at, ResearchQuestion.id),
        QUESTION_CAP,
    )
    builder.limited("questions", QUESTION_CAP, omitted)
    for question in questions:
        builder.node(
            "question", question.id, question.question, question.scope,
            question.created_at, question.updated_at,
            _prov("research_question", question.id, "question"),
        )
        for paper_ref in question.paper_ids or []:
            paper_id = _parse_uuid(paper_ref)
            target = f"paper:{paper_id}" if paper_id else ""
            if paper_id is None:
                builder.drop("invalid_reference", f"question:{question.id}", str(paper_ref))
            elif target not in builder.nodes:
                builder.drop("missing_target", f"question:{question.id}", target)
            else:
                builder.edge(
                    f"question:{question.id}", target, "依赖",
                    _prov("research_question", question.id, "paper_ids"),
                )

    question_ids = [question.id for question in questions]
    if question_ids:
        hypotheses, omitted = _bounded_scalars(
            db,
            select(ResearchHypothesis)
            .where(ResearchHypothesis.question_id.in_(question_ids))
            .order_by(ResearchHypothesis.created_at, ResearchHypothesis.id),
            HYPOTHESIS_CAP,
        )
    else:
        hypotheses, omitted = [], 0
    builder.limited("hypotheses", HYPOTHESIS_CAP, omitted)
    for hypothesis in hypotheses:
        builder.node(
            "hypothesis", hypothesis.id, hypothesis.statement, hypothesis.falsification,
            hypothesis.created_at, hypothesis.updated_at,
            _prov("research_hypothesis", hypothesis.id, "statement"),
        )
        question_node = f"question:{hypothesis.question_id}"
        if question_node in builder.nodes:
            builder.edge(
                question_node, f"hypothesis:{hypothesis.id}", "派生",
                _prov("research_hypothesis", hypothesis.id, "question_id"),
            )
        else:
            builder.drop(
                "missing_target", f"hypothesis:{hypothesis.id}", question_node
            )

    # Plans are not graph nodes; only their stored references become question edges. The
    # deferred content is fetched for the capped candidate ids, never for every plan.
    plan_key_stmt = (
        select(
            ResearchPlan.id,
            ResearchPlan.question_id,
            ResearchPlanVersion.id,
        )
        .join(ResearchPlanVersion, ResearchPlanVersion.plan_id == ResearchPlan.id)
        .join(ResearchQuestion, ResearchQuestion.id == ResearchPlan.question_id)
        .where(
            ResearchQuestion.project_id == project_id,
            ResearchPlanVersion.version_no == ResearchPlan.latest_version,
        )
        .order_by(ResearchPlan.question_id, ResearchPlan.id)
    )
    plan_keys, omitted = _bounded_rows(db, plan_key_stmt, PLAN_CAP)
    builder.limited("plans", PLAN_CAP, omitted)
    plan_contents: dict[uuid.UUID, dict] = {}
    plan_version_ids = [row[2] for row in plan_keys]
    if plan_version_ids:
        for version in db.scalars(
            select(ResearchPlanVersion)
            .where(ResearchPlanVersion.id.in_(plan_version_ids))
            .options(undefer(ResearchPlanVersion.content))
        ):
            plan_contents[version.id] = (
                version.content if isinstance(version.content, dict) else {}
            )
    plan_rows = [
        (plan_id, question_id, version_id, plan_contents.get(version_id, {}))
        for plan_id, question_id, version_id in plan_keys
    ]
    for plan_id, question_id, version_id, content in plan_rows:
        question_node = f"question:{question_id}"
        for item in content.get("papers", []):
            paper_id = _parse_uuid(item.get("id") if isinstance(item, dict) else item)
            if paper_id is None:
                builder.drop("invalid_reference", f"plan:{plan_id}", str(item))
                continue
            target = f"paper:{paper_id}"
            if target not in builder.nodes:
                builder.drop("missing_target", f"plan:{plan_id}", target)
                continue
            if question_node in builder.nodes:
                builder.edge(
                    question_node, target, "依赖",
                    _prov("research_plan_version", version_id, "papers"),
                )
        for item in content.get("hypotheses", []):
            hypothesis_id = _parse_uuid(item.get("id") if isinstance(item, dict) else item)
            if hypothesis_id is None:
                builder.drop("invalid_reference", f"plan:{plan_id}", str(item))
                continue
            target = f"hypothesis:{hypothesis_id}"
            if target not in builder.nodes:
                builder.drop("missing_target", f"plan:{plan_id}", target)
                continue
            if question_node in builder.nodes:
                builder.edge(
                    question_node, target, "派生",
                    _prov("research_plan_version", version_id, "hypotheses"),
                )

    # BRAIN-02: the latest stored manuscript version of each question is a draft node.
    # Its title and detail come from saved content; citations are only drawn when they
    # resolve to a paper row of this project, and unresolved refs are counted as dropped.
    paper_by_citation_key = {
        paper.citation_key: paper for paper in papers if paper.citation_key
    }
    manuscript_stmt = (
        select(Manuscript, ManuscriptVersion, ResearchQuestion)
        .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
        .join(
            ManuscriptVersion,
            (ManuscriptVersion.manuscript_id == Manuscript.id)
            & (ManuscriptVersion.version_no == Manuscript.latest_version),
        )
        .where(ResearchQuestion.project_id == project_id)
        .order_by(Manuscript.question_id, Manuscript.id)
    )
    manuscript_rows, omitted = _bounded_rows(db, manuscript_stmt, MANUSCRIPT_CAP)
    builder.limited("manuscripts", MANUSCRIPT_CAP, omitted)
    manuscript_contents: dict[uuid.UUID, dict] = {}
    manuscript_version_ids = [
        manuscript_version.id for _m, manuscript_version, _q in manuscript_rows
    ]
    if manuscript_version_ids:
        for manuscript_row in db.scalars(
            select(ManuscriptVersion)
            .where(ManuscriptVersion.id.in_(manuscript_version_ids))
            .options(undefer(ManuscriptVersion.content))
        ):
            manuscript_contents[manuscript_row.id] = (
                manuscript_row.content
                if isinstance(manuscript_row.content, dict)
                else {}
            )
    for manuscript, manuscript_version, question in manuscript_rows:
        content = manuscript_contents.get(manuscript_version.id, {})
        base = str(content.get("title") or question.question).strip() or "（未命名草稿）"
        title = f"{base} 草稿 v{manuscript_version.version_no}"
        draft_detail = content.get("outline") or content.get("draft") or None
        draft_node = builder.node(
            "draft", manuscript.id, title, str(draft_detail) if draft_detail else None,
            manuscript_version.created_at, manuscript_version.created_at,
            _prov("manuscript_version", manuscript_version.id, "content"),
        )
        question_node = f"question:{question.id}"
        if question_node in builder.nodes:
            builder.edge(
                draft_node, question_node, "派生",
                _prov("manuscript_version", manuscript_version.id, "content"),
            )
        else:
            builder.drop("missing_target", draft_node, question_node)

        references: list[tuple[str, object]] = []
        for field_name, key in (
            ("content.citations", "citations"),
            ("content.references", "references"),
            ("content.citation_keys", "citation_keys"),
        ):
            items = content.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                references.append((field_name, item))
                if len(references) >= MAX_DRAFT_REFERENCES:
                    break
            if len(references) >= MAX_DRAFT_REFERENCES:
                break
        for field_name, item in references[:MAX_DRAFT_REFERENCES]:
            raw = (
                item.get("paper_id") or item.get("id")
                if isinstance(item, dict)
                else item
            )
            paper_id = _parse_uuid(raw)
            if paper_id is None and isinstance(raw, str):
                matched = paper_by_citation_key.get(raw)
                paper_id = matched.id if matched else None
            target = f"paper:{paper_id}" if paper_id else ""
            if paper_id is None:
                builder.drop("invalid_reference", draft_node, str(raw))
            elif target not in builder.nodes:
                builder.drop("missing_target", draft_node, target)
            else:
                builder.edge(
                    draft_node, target, "依赖",
                    _prov("manuscript_version", manuscript_version.id, field_name),
                )

    notes, omitted = _bounded_scalars(
        db,
        select(Note)
        .where(Note.project_id == project_id)
        .order_by(Note.created_at, Note.id),
        NOTE_CAP,
    )
    builder.limited("notes", NOTE_CAP, omitted)
    for note in notes:
        anchor = note.anchor if isinstance(note.anchor, dict) else None
        quote = None
        field = "body"
        if anchor:
            quote = anchor.get("quote") or anchor.get("text")
            if quote:
                field = "anchor.quote"
        body = _collapse(note.body) if note.body else ""
        title = body or (quote or "笔记")
        builder.node(
            "note", note.id, title, note.body or quote,
            note.created_at, note.updated_at,
            _prov("note", note.id, field, _clip(quote, QUOTE_CHARS) if quote else None),
        )
        if note.paper_id is not None:
            target = f"paper:{note.paper_id}"
            if target in builder.nodes:
                builder.edge(
                    f"note:{note.id}", target, "依赖",
                    _prov("note", note.id, "paper_id"),
                )
            else:
                builder.drop("missing_target", f"note:{note.id}", target)

    meetings, omitted = _bounded_scalars(
        db,
        select(Meeting)
        .where(Meeting.project_id == project_id)
        .order_by(Meeting.created_at, Meeting.id),
        MEETING_CAP,
    )
    builder.limited("meetings", MEETING_CAP, omitted)
    for meeting in meetings:
        builder.node(
            "meeting", meeting.id, meeting.title, meeting.location,
            meeting.created_at, meeting.updated_at,
            _prov("meeting", meeting.id, "title"),
        )

    decisions, omitted = _bounded_scalars(
        db,
        select(Decision)
        .where(Decision.project_id == project_id)
        .order_by(Decision.created_at, Decision.id),
        DECISION_CAP,
    )
    builder.limited("decisions", DECISION_CAP, omitted)
    for decision in decisions:
        builder.node(
            "decision", decision.id, decision.title, decision.decision,
            decision.created_at, decision.updated_at,
            _prov("decision", decision.id, "title"),
        )

    inputs, omitted = _bounded_scalars(
        db,
        select(ExperimentInputVersion)
        .where(ExperimentInputVersion.project_id == project_id)
        .order_by(ExperimentInputVersion.created_at, ExperimentInputVersion.id),
        INPUT_CAP,
    )
    builder.limited("inputs", INPUT_CAP, omitted)
    input_by_id = {item.id: item for item in inputs}
    for item in inputs:
        if item.kind == "dataset":
            builder.node(
                "dataset", item.id, f"{item.name} · {item.version}", item.source or None,
                item.created_at, item.created_at,
                _prov("experiment_input_version", item.id, "name"),
            )

    # Plan rows loaded above are the latest stored version of each plan; this lets an
    # explicit record.plan_id become a dependency on the plan's real question node.
    plan_question = {plan_id: question_id for plan_id, question_id, _v, _c in plan_rows}
    runs, omitted = _bounded_scalars(
        db,
        select(ExperimentRun)
        .where(ExperimentRun.project_id == project_id)
        .order_by(ExperimentRun.created_at, ExperimentRun.id),
        EXPERIMENT_CAP,
    )
    builder.limited("experiments", EXPERIMENT_CAP, omitted)
    for run in runs:
        record = run.record if isinstance(run.record, dict) else {}
        builder.node(
            "experiment", run.id, str(record.get("title") or "（未命名实验）"),
            str(record.get("result")) if record.get("result") else None,
            run.created_at, run.created_at,
            _prov("experiment_run", run.id, "record.title"),
        )
        if run.dataset_input_id is not None:
            target = f"dataset:{run.dataset_input_id}"
            if target in builder.nodes:
                builder.edge(
                    f"experiment:{run.id}", target, "复用",
                    _prov("experiment_run", run.id, "dataset_input_id"),
                )
            else:
                builder.drop("missing_target", f"experiment:{run.id}", target)
        if run.environment_input_id is not None:
            target = f"environment:{run.environment_input_id}"
            if run.environment_input_id in input_by_id:
                # Environment versions are real rows, but the BRAIN node vocabulary for this
                # slice has no environment type, so the link is reported as dropped, not drawn.
                builder.drop("unsupported_entity_type", f"experiment:{run.id}", target)
            else:
                builder.drop("missing_target", f"experiment:{run.id}", target)
        # RunInput forbids undeclared fields, so these ids cannot be written through the
        # current API. Legacy/directly-stored records may still carry an explicit ref; we
        # draw it only when it resolves inside this project, otherwise it is counted.
        record_relations: tuple[tuple[str, Relation], ...] = (
            ("hypothesis_id", "验证"),
            ("question_id", "依赖"),
            ("plan_id", "依赖"),
        )
        for field_name, relation in record_relations:
            if field_name not in record:
                continue
            reference = _parse_uuid(record.get(field_name))
            if reference is None:
                builder.drop(
                    "invalid_reference", f"experiment:{run.id}", str(record.get(field_name))
                )
                continue
            if field_name == "hypothesis_id":
                target = f"hypothesis:{reference}"
            elif field_name == "question_id":
                target = f"question:{reference}"
            else:
                question_id = plan_question.get(reference)
                target = f"question:{question_id}" if question_id else ""
            if not target or target not in builder.nodes:
                builder.drop(
                    "missing_target", f"experiment:{run.id}", target or f"plan:{reference}"
                )
                continue
            builder.edge(
                f"experiment:{run.id}", target, relation,
                _prov("experiment_run", run.id, f"record.{field_name}"),
            )

    cells, omitted = _bounded_scalars(
        db,
        select(LiteratureMatrixCell)
        .join(Paper, Paper.id == LiteratureMatrixCell.paper_id)
        .where(
            Paper.project_id == project_id,
            LiteratureMatrixCell.dimension == "method",
        )
        .order_by(LiteratureMatrixCell.paper_id, LiteratureMatrixCell.dimension),
        METHOD_CELL_CAP,
    )
    builder.limited("method_cells", METHOD_CELL_CAP, omitted)
    for cell in cells:
        text = cell.text.strip()
        line = next((part.strip() for part in text.splitlines() if part.strip()), "")
        if not line:
            continue
        # Normalize before hashing so full-width/case/spacing variants of the same method
        # collapse to one node; the original first line stays the display title (BRAIN-01).
        normalized = collaboration.normalize(line)
        method_id = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
        source = f"paper:{cell.paper_id}"
        if source not in builder.nodes:
            builder.drop("missing_target", f"matrix_cell:{cell.paper_id}:method", source)
            continue
        builder.node(
            "method", method_id, line, text, None, None,
            _prov(
                "literature_matrix_cell", cell.paper_id, "method",
                _clip(text, QUOTE_CHARS),
            ),
        )
        builder.edge(
            source, f"method:{method_id}", "依赖",
            _prov(
                "literature_matrix_cell", cell.paper_id, "method",
                _clip(text, QUOTE_CHARS),
            ),
        )

    memories, omitted = _bounded_scalars(
        db,
        select(ProjectMemory)
        .where(ProjectMemory.project_id == project_id)
        .order_by(ProjectMemory.created_at, ProjectMemory.id),
        MEMORY_CAP,
    )
    builder.limited("memories", MEMORY_CAP, omitted)
    for memory in memories:
        for item in memory.source_refs or []:
            ref_type = str(item.get("object_type", "")) if isinstance(item, dict) else ""
            ref_id = _parse_uuid(item.get("object_id")) if isinstance(item, dict) else None
            target = f"{ref_type}:{ref_id}" if ref_id else f"{ref_type}:?"
            if ref_id is None or ref_type not in NODE_RANK:
                builder.drop("unsupported_entity_type", f"memory:{memory.id}", target)
            elif target not in builder.nodes:
                builder.drop("missing_target", f"memory:{memory.id}", target)
            else:
                # A project memory has no graph node in this slice, so the reference cannot be
                # drawn as a typed edge from a memory node. Counted, never guessed.
                builder.drop("unsupported_entity_type", f"memory:{memory.id}", target)

    builder.source_objects = {
        "papers": len(papers),
        "questions": len(questions),
        "hypotheses": len(hypotheses),
        "plans": len(plan_rows),
        "notes": len(notes),
        "meetings": len(meetings),
        "decisions": len(decisions),
        "experiments": len(runs),
        "datasets": sum(1 for item in inputs if item.kind == "dataset"),
        "method_cells": len(cells),
        "memories": len(memories),
        "manuscripts": len(manuscript_rows),
        "author_names": len(author_rows),
        "direction_terms": len(direction_rows),
    }
    return builder


def _node_sort_key(node: _MutableNode) -> tuple[int, str, str]:
    return (NODE_RANK[node.type], node.title.casefold(), node.id)


def _edge_sort_key(edge: _MutableEdge) -> tuple[int, str, str]:
    return (RELATION_RANK[edge.relation], edge.source, edge.target)


def _public_node(builder: _Builder, node: _MutableNode) -> GraphNode:
    return GraphNode(
        id=node.id,
        type=node.type,
        type_label=NODE_LABEL[node.type],
        title=node.title,
        detail=node.detail,
        created_at=node.created_at,
        updated_at=node.updated_at,
        link=_link(
            builder.project_id,
            node.provenance[0].object_type,
            node.provenance[0].object_id,
        ),
        provenance=node.provenance,
    )


def _public_edge(edge: _MutableEdge) -> GraphEdge:
    return GraphEdge(
        id=f"{edge.source}|{edge.relation}|{edge.target}",
        source=edge.source,
        target=edge.target,
        relation=edge.relation,
        relation_label=edge.relation,
        provenance=edge.provenance,
    )


def _table(
    nodes: list[_MutableNode], edges: list[_MutableEdge]
) -> list[GraphRow]:
    outgoing: dict[str, list[_MutableEdge]] = {}
    for edge in edges:
        outgoing.setdefault(edge.source, []).append(edge)
    rows: list[GraphRow] = []
    for node in nodes:
        selected = outgoing.get(node.id)
        if selected:
            for edge in selected:
                target = next((item for item in nodes if item.id == edge.target), None)
                rows.append(
                    GraphRow(
                        node_id=node.id,
                        type=node.type,
                        type_label=NODE_LABEL[node.type],
                        title=node.title,
                        relation=edge.relation,
                        relation_label=edge.relation,
                        target_id=edge.target,
                        target_title=target.title if target else None,
                        source=edge.provenance[0],
                    )
                )
        else:
            rows.append(
                GraphRow(
                    node_id=node.id,
                    type=node.type,
                    type_label=NODE_LABEL[node.type],
                    title=node.title,
                    relation=None,
                    relation_label=None,
                    target_id=None,
                    target_title=None,
                    source=node.provenance[0],
                )
            )
    rows.sort(
        key=lambda row: (
            NODE_RANK[row.type],
            row.title.casefold(),
            row.node_id,
            RELATION_RANK.get(row.relation, 99) if row.relation else 99,
            row.target_id or "",
        )
    )
    return rows


def _expand(
    nodes: dict[str, _MutableNode],
    edges: dict[tuple[str, str, Relation], _MutableEdge],
    root: str,
    depth: int,
) -> tuple[list[_MutableNode], list[_MutableEdge], ExpansionInfo]:
    adjacency: dict[str, set[str]] = {ident: set() for ident in nodes}
    for edge in edges.values():
        adjacency.setdefault(edge.source, set()).add(edge.target)
        adjacency.setdefault(edge.target, set()).add(edge.source)
    included = {root}
    frontier = [root]
    truncated = False
    for _ in range(depth):
        following: list[str] = []
        for ident in frontier:
            for neighbour in sorted(adjacency.get(ident, ())):
                if neighbour in included:
                    continue
                if len(included) >= EXPANSION_NODE_CAP:
                    truncated = True
                    continue
                included.add(neighbour)
                following.append(neighbour)
        frontier = sorted(following)
        if not frontier:
            break
    selected_nodes = sorted(
        (nodes[ident] for ident in included if ident in nodes), key=_node_sort_key
    )
    picked_edges = []
    for edge in edges.values():
        if edge.source in included and edge.target in included:
            picked_edges.append(edge)
    picked_edges.sort(key=_edge_sort_key)
    if len(picked_edges) > EDGE_CAP:
        picked_edges = picked_edges[:EDGE_CAP]
        truncated = True
    info = ExpansionInfo(
        root=root, depth=depth, visited=len(selected_nodes), truncated=truncated
    )
    return selected_nodes, picked_edges, info


def _response(
    db: Session,
    project_id: uuid.UUID,
    *,
    node_id: str | None,
    depth: int,
) -> GraphResponse:
    builder = _build(db, project_id)
    full_nodes = builder.nodes
    full_edges = builder.edges
    source_truncated = bool(builder.omitted_by_source)

    expansion: ExpansionInfo | None = None
    if node_id is not None:
        if node_id not in full_nodes:
            raise not_found("graph node")
        selected_nodes, selected_edges, expansion = _expand(
            full_nodes, full_edges, node_id, depth
        )
        truncated = expansion.truncated or source_truncated
    else:
        ordered_nodes = sorted(full_nodes.values(), key=_node_sort_key)
        truncated = len(ordered_nodes) > NODE_CAP or source_truncated
        selected_nodes = ordered_nodes[:NODE_CAP]
        selected_ids = {node.id for node in selected_nodes}
        available_edges = sorted(
            (
                edge
                for edge in full_edges.values()
                if edge.source in selected_ids and edge.target in selected_ids
            ),
            key=_edge_sort_key,
        )
        if len(available_edges) > EDGE_CAP:
            available_edges = available_edges[:EDGE_CAP]
            truncated = True
        selected_edges = available_edges

    nodes = [_public_node(builder, node) for node in selected_nodes]
    edges = [_public_edge(edge) for edge in selected_edges]
    accepted = len(builder.edges)
    dropped = len(builder.dropped_pairs())
    coverage = GraphCoverage(
        source_objects=builder.source_objects,
        # Distinct source/target pairs, so a pair dropped for two reasons is counted once.
        candidate_edges=len(builder.candidate_pairs()),
        accepted_edges=accepted,
        dropped_edges=dropped,
        dropped_by_reason=dict(sorted(builder.dropped.items())),
        truncated=truncated,
        node_cap=EXPANSION_NODE_CAP if node_id is not None else NODE_CAP,
        edge_cap=EDGE_CAP,
        notes=(
            "Only stored references are drawn. Model inference, text similarity and "
            "unpersisted citation-provider edges are omitted; unresolved references are "
            "counted as dropped. Per-source caps bound the rows loaded and any omitted "
            "rows are reported in omitted_by_source."
        ),
        source_caps=builder.source_caps,
        omitted_by_source=builder.omitted_by_source,
    )
    return GraphResponse(
        project_id=project_id,
        generated_at=datetime.now(UTC),
        empty=not nodes,
        nodes=nodes,
        edges=edges,
        table=_table(selected_nodes, selected_edges),
        node_types=[TypeSpec(type=name, label=label) for name, label in NODE_TYPES],
        relation_types=[RelationSpec(relation=name, label=name) for name in RELATIONS],
        counts=GraphCounts(nodes=len(nodes), edges=len(edges), table_rows=0),
        coverage=coverage,
        expansion=expansion,
    )


def _search_response(db: Session, project_id: uuid.UUID, query: str) -> GraphResponse:
    """A bounded graph of nodes whose stored title or detail contains ``query``."""
    builder = _build(db, project_id)
    needle = query.casefold()
    matched = [
        node
        for node in builder.nodes.values()
        if needle in node.title.casefold()
        or (node.detail is not None and needle in node.detail.casefold())
    ]
    matched.sort(key=_node_sort_key)
    truncated = len(matched) > SEARCH_NODE_CAP or bool(builder.omitted_by_source)
    selected_nodes = matched[:SEARCH_NODE_CAP]
    selected_ids = {node.id for node in selected_nodes}
    selected_edges = sorted(
        (
            edge
            for edge in builder.edges.values()
            if edge.source in selected_ids and edge.target in selected_ids
        ),
        key=_edge_sort_key,
    )
    if len(selected_edges) > EDGE_CAP:
        selected_edges = selected_edges[:EDGE_CAP]
        truncated = True
    selected_pairs = {(edge.source, edge.target) for edge in selected_edges}
    dropped = len(builder.dropped_pairs())
    coverage = GraphCoverage(
        source_objects=builder.source_objects,
        candidate_edges=len(selected_pairs | builder.dropped_pairs()),
        accepted_edges=len(selected_edges),
        dropped_edges=dropped,
        dropped_by_reason=dict(sorted(builder.dropped.items())),
        truncated=truncated,
        node_cap=SEARCH_NODE_CAP,
        edge_cap=EDGE_CAP,
        notes=(
            "Case-insensitive substring search over stored node titles and details. "
            "Only edges whose two ends match are shown; dropped evidence from the full "
            "graph assembly is reported unchanged. Per-source caps bound the rows loaded "
            "and any omitted rows are reported in omitted_by_source."
        ),
        source_caps=builder.source_caps,
        omitted_by_source=builder.omitted_by_source,
    )
    return GraphResponse(
        project_id=project_id,
        generated_at=datetime.now(UTC),
        empty=not selected_nodes,
        nodes=[_public_node(builder, node) for node in selected_nodes],
        edges=[_public_edge(edge) for edge in selected_edges],
        table=_table(selected_nodes, selected_edges),
        node_types=[TypeSpec(type=name, label=label) for name, label in NODE_TYPES],
        relation_types=[RelationSpec(relation=name, label=name) for name in RELATIONS],
        counts=GraphCounts(nodes=len(selected_nodes), edges=len(selected_edges), table_rows=0),
        coverage=coverage,
        expansion=None,
    )


def _parsed_papers(
    db: Session, project_id: uuid.UUID
) -> tuple[list[tuple[Paper, PaperVersion]], int]:
    """Capped papers whose current version has a successful parse, plus omitted count."""
    stmt = (
        select(Paper, PaperVersion)
        .join(PaperVersion, PaperVersion.id == Paper.current_version_id)
        .where(
            Paper.project_id == project_id,
            PaperVersion.project_id == project_id,
            PaperVersion.current_parse_job_id.is_not(None),
        )
        .order_by(Paper.created_at, Paper.id)
    )
    return _bounded_rows(db, stmt, RELATION_PAPER_CAP)


def _finish(response: GraphResponse) -> GraphResponse:
    response.counts.table_rows = len(response.table)
    return response


@router.get("", response_model=GraphResponse)
def get_graph(
    project_id: uuid.UUID,
    response: Response,
    node_id: str | None = Query(default=None, min_length=3, max_length=200),
    depth: int = Query(default=1, ge=1, le=MAX_DEPTH),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GraphResponse:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return _finish(_response(db, project_id, node_id=node_id, depth=depth))


@router.get("/search", response_model=GraphResponse)
def search_graph(
    project_id: uuid.UUID,
    response: Response,
    q: str = Query(min_length=1, max_length=200),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GraphResponse:
    """BRAIN-04: bounded case-insensitive node search over stored titles/details."""
    require_project(db, user, project_id)
    query = q.strip()
    if not query:
        raise ApiError(422, "empty_query", "q must not be empty")
    response.headers["Cache-Control"] = PRIVATE
    return _finish(_search_response(db, project_id, query))


@router.get("/relations", response_model=GraphRelationsResponse)
def graph_relations(
    project_id: uuid.UUID,
    response: Response,
    q: str = Query(min_length=1, max_length=200),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GraphRelationsResponse:
    """BRAIN-08 evidence: graph-ranked block spans for one query (read-only debug view)."""
    require_project(db, user, project_id)
    query = q.strip()
    if not query:
        raise ApiError(422, "empty_query", "q must not be empty")
    usable, omitted_papers = _parsed_papers(db, project_id)
    diagnostics = graph_retrieval.RetrievalDiagnostics()
    diagnostics.bounded("papers", RELATION_PAPER_CAP, omitted_papers)
    hits = graph_retrieval.rank_blocks(
        db,
        project_id,
        usable,
        query,
        budget=RELATION_BUDGET,
        limit=RELATION_LIMIT,
        diagnostics=diagnostics,
    )
    papers = {version.id: paper for paper, version in usable}
    response.headers["Cache-Control"] = PRIVATE
    return GraphRelationsResponse(
        project_id=project_id,
        generated_at=datetime.now(UTC),
        query=query,
        hits=[
            RelationHitOut(
                paper_id=papers[hit.block.paper_version_id].id,
                paper_title=papers[hit.block.paper_version_id].title,
                version_id=hit.block.paper_version_id,
                block_id=hit.block.id,
                page_no=hit.block.page_no,
                seq=hit.block.seq,
                start=hit.start,
                end=hit.end,
                text=hit.text,
                score=hit.score,
                reason=hit.reason,
            )
            for hit in hits
        ],
        counts=RelationHitCounts(
            hits=len(hits),
            papers=len({hit.block.paper_version_id for hit in hits}),
        ),
        limit=RELATION_LIMIT,
        budget=RELATION_BUDGET,
        notes=(
            "Only stored rows are used: literal block terms, manually entered matrix "
            "methods, question/hypothesis text, manuscript citations and notes anchored "
            "to papers. No model, network or inferred edge is involved. Per-source caps "
            "bound candidate reads; omitted rows are reported in candidates.omitted."
        ),
        candidates=RelationCandidateCoverage(
            truncated=diagnostics.truncated,
            caps=diagnostics.caps,
            omitted=diagnostics.omitted,
        ),
    )


@router.get("/nodes/{node_id}", response_model=GraphResponse)
def expand_node(
    project_id: uuid.UUID,
    node_id: str,
    response: Response,
    depth: int = Query(default=1, ge=1, le=MAX_DEPTH),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GraphResponse:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return _finish(_response(db, project_id, node_id=node_id, depth=depth))
