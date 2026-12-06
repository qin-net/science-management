"""Read-only, deterministic Idea Galaxy assembly over existing project objects (EXTRA-05).

Every node traces to a recorded object. Claims that come from a paper's method matrix cell carry
a verbatim quote from the parsed block the cell cited; stale quotes are dropped, not rewritten.
No model, network or write is involved, and the graph has hard caps.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from researchos.agent_records import EvidenceStatus
from researchos.errors import ApiError
from researchos.models import (
    ExperimentInputVersion,
    LiteratureMatrixCell,
    Paper,
    PaperBlock,
    PaperVersion,
    ResearchHypothesis,
    ResearchPlan,
    ResearchPlanVersion,
    ResearchQuestion,
)

NodeType = Literal["problem", "hypothesis", "method", "technology"]
EdgeType = Literal["hypothesis_of", "method_for"]
RefType = Literal[
    "research_question",
    "research_hypothesis",
    "research_plan_version",
    "literature_matrix_cell",
    "paper",
    "paper_block",
    "experiment_input_version",
]

MAX_QUESTIONS = 40
MAX_HYPOTHESES = 80
MAX_PLANS = 40
MAX_METHOD_CELLS = 60
MAX_ENVIRONMENTS = 30
MAX_TECH_LINKS = 20
MAX_PAPERS = 200
MAX_GRAPH_NODES = 150
MAX_GRAPH_EDGES = 300
MAX_EXPAND_DEPTH = 2
MAX_CLAIM_CHARS = 2000
MAX_LABEL_CHARS = 120
MAX_QUOTE_CHARS = 500

TYPE_RANK: dict[str, int] = {"problem": 0, "hypothesis": 1, "method": 2, "technology": 3}

# Only hosts that identify a recorded code/model/archive resource become technology nodes.
TECH_LINK_HOSTS: dict[str, str] = {
    "github.com": "GitHub 代码仓库",
    "gitlab.com": "GitLab 代码仓库",
    "bitbucket.org": "Bitbucket 代码仓库",
    "huggingface.co": "Hugging Face 模型",
    "zenodo.org": "Zenodo 归档",
    "pypi.org": "PyPI 软件包",
}

EDGE_LABELS: dict[str, str] = {
    "hypothesis_of": "属于研究问题",
    "method_for": "方法针对问题",
}


class NodeRef(BaseModel):
    object_type: RefType
    object_id: uuid.UUID
    label: str
    route: str | None = None
    url: str | None = None
    detail: str | None = None


class EvidenceQuote(BaseModel):
    block_id: uuid.UUID
    paper_id: uuid.UUID
    version_id: uuid.UUID
    page_no: int
    content_hash: str
    status: EvidenceStatus
    quote: str | None
    quote_truncated: bool = False


class IdeaNode(BaseModel):
    id: str
    type: NodeType
    label: str
    claim: str | None = None
    detail: str | None = None
    created_at: datetime
    provenance: list[NodeRef]
    evidence: list[EvidenceQuote]


class IdeaEdge(BaseModel):
    id: str
    source: str
    target: str
    type: EdgeType
    label: str
    provenance: list[NodeRef]


class IdeaCounts(BaseModel):
    problem: int = 0
    hypothesis: int = 0
    method: int = 0
    technology: int = 0
    total: int = 0


class IdeaDropped(BaseModel):
    nodes: int = 0
    edges: int = 0
    evidence: int = 0


class IdeaLimits(BaseModel):
    nodes: int = MAX_GRAPH_NODES
    edges: int = MAX_GRAPH_EDGES
    questions: int = MAX_QUESTIONS
    hypotheses: int = MAX_HYPOTHESES
    plans: int = MAX_PLANS
    method_cells: int = MAX_METHOD_CELLS
    environments: int = MAX_ENVIRONMENTS
    depth: int = MAX_EXPAND_DEPTH


class IdeaGraph(BaseModel):
    project_id: uuid.UUID
    center: str | None = None
    nodes: list[IdeaNode]
    edges: list[IdeaEdge]
    counts: IdeaCounts
    dropped: IdeaDropped
    truncated: bool
    limits: IdeaLimits


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _collapse(value: str) -> str:
    return " ".join(value.split())


def _label(value: str) -> str:
    collapsed = _collapse(value)
    return collapsed[:MAX_LABEL_CHARS] if collapsed else "（无文本）"


def _clip(value: str, limit: int = MAX_CLAIM_CHARS) -> str:
    stripped = value.strip()
    return stripped[:limit]


def _paper_route(project_id: uuid.UUID, paper_id: uuid.UUID) -> str:
    return f"/projects/{project_id}/papers/{paper_id}"


def _question_route(project_id: uuid.UUID) -> str:
    return f"/projects/{project_id}#project-questions"


def _experiment_route(project_id: uuid.UUID) -> str:
    return f"/projects/{project_id}#project-experiments"


def _merge_refs(existing: list[NodeRef], extra: list[NodeRef]) -> list[NodeRef]:
    keys = {(ref.object_type, ref.object_id, ref.url) for ref in existing}
    for ref in extra:
        key = (ref.object_type, ref.object_id, ref.url)
        if key not in keys:
            existing.append(ref)
            keys.add(key)
    return existing


def _uuid(raw: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError, AttributeError):
        return None


class _Builder:
    def __init__(self, project_id: uuid.UUID) -> None:
        self.project_id = project_id
        self.nodes: dict[str, IdeaNode] = {}
        self.edges: dict[tuple[str, str, str], IdeaEdge] = {}
        self.dropped_nodes = 0
        self.dropped_edges = 0
        self.dropped_evidence = 0
        self.truncated = False

    def add_node(self, node: IdeaNode) -> None:
        if not node.provenance:
            self.dropped_nodes += 1
            return
        self.nodes.setdefault(node.id, node)

    def add_edge(
        self,
        source: str,
        target: str,
        edge_type: EdgeType,
        provenance: list[NodeRef],
    ) -> None:
        if source == target or source not in self.nodes or target not in self.nodes:
            self.dropped_edges += 1
            return
        key = (source, target, edge_type)
        if key in self.edges:
            _merge_refs(self.edges[key].provenance, provenance)
            return
        self.edges[key] = IdeaEdge(
            id=f"{source}|{edge_type}|{target}",
            source=source,
            target=target,
            type=edge_type,
            label=EDGE_LABELS[edge_type],
            provenance=provenance,
        )


def _block_state(
    raw: dict,
    blocks: dict[uuid.UUID, PaperBlock],
    paper_of_version: dict[uuid.UUID, uuid.UUID],
    paper_id: uuid.UUID,
    current_version_id: uuid.UUID | None,
    current_parse_job: uuid.UUID | None,
) -> tuple[EvidenceQuote | None, bool]:
    """Return (quote, dropped) for a matrix cell's recorded source snapshot."""
    block_id = _uuid(raw.get("block_id"))
    raw_version = _uuid(raw.get("version_id"))
    raw_parse = _uuid(raw.get("parse_job_id"))
    digest = str(raw.get("content_hash") or "")
    try:
        page_no = int(raw.get("page_no") or 0)
    except (TypeError, ValueError):
        return None, True
    if block_id is None or raw_version is None or raw_parse is None or page_no < 1:
        return None, True
    block = blocks.get(block_id)
    if (
        block is None
        or block.content_hash != digest
        or paper_of_version.get(block.paper_version_id) != paper_id
    ):
        status: EvidenceStatus = "missing"
    elif raw_version != current_version_id:
        status = "superseded_version"
    elif raw_parse != current_parse_job:
        status = "superseded_parse"
    else:
        status = "current"
    if status != "current":
        return (
            EvidenceQuote(
                block_id=block_id,
                paper_id=paper_id,
                version_id=raw_version,
                page_no=page_no,
                content_hash=digest,
                status=status,
                quote=None,
            ),
            True,
        )
    text = block.text if block is not None else ""
    return (
        EvidenceQuote(
            block_id=block_id,
            paper_id=paper_id,
            version_id=raw_version,
            page_no=page_no,
            content_hash=digest,
            status=status,
            quote=text[:MAX_QUOTE_CHARS] or None,
            quote_truncated=len(text) > MAX_QUOTE_CHARS,
        ),
        False,
    )


def build_graph(db: Session, project_id: uuid.UUID) -> IdeaGraph:
    """Assemble the bounded project graph. Deterministic for a fixed database state."""
    builder = _Builder(project_id)

    paper_rows = list(
        db.execute(
            select(
                Paper.id,
                Paper.title,
                Paper.created_at,
                Paper.source_links,
                Paper.current_version_id,
            )
            .where(Paper.project_id == project_id)
            .order_by(Paper.created_at, Paper.id)
            .limit(MAX_PAPERS + 1)
        ).all()
    )
    if len(paper_rows) > MAX_PAPERS:
        builder.truncated = True
        paper_rows = paper_rows[:MAX_PAPERS]
    papers = {
        row.id: {
            "title": row.title,
            "created_at": row.created_at,
            "source_links": row.source_links,
            "current_version_id": row.current_version_id,
        }
        for row in paper_rows
    }

    question_rows = list(
        db.scalars(
            select(ResearchQuestion)
            .where(ResearchQuestion.project_id == project_id)
            .order_by(ResearchQuestion.created_at, ResearchQuestion.id)
            .limit(MAX_QUESTIONS + 1)
        )
    )
    if len(question_rows) > MAX_QUESTIONS:
        builder.truncated = True
        builder.dropped_nodes += len(question_rows) - MAX_QUESTIONS
        question_rows = question_rows[:MAX_QUESTIONS]

    question_nodes: dict[uuid.UUID, str] = {}
    question_papers: dict[uuid.UUID, set[uuid.UUID]] = {}
    for question in question_rows:
        node_id = f"problem:{question.id}"
        linked: set[uuid.UUID] = set()
        refs = [
            NodeRef(
                object_type="research_question",
                object_id=question.id,
                label="研究问题",
                route=_question_route(project_id),
            )
        ]
        for raw in question.paper_ids or []:
            paper_id = _uuid(raw)
            if paper_id is None or paper_id not in papers:
                continue
            linked.add(paper_id)
            refs.append(
                NodeRef(
                    object_type="paper",
                    object_id=paper_id,
                    label=papers[paper_id]["title"] or "未命名文献",
                    route=_paper_route(project_id, paper_id),
                )
            )
        node = IdeaNode(
            id=node_id,
            type="problem",
            label=_label(question.question),
            claim=_clip(question.question),
            detail=_clip(question.scope) or None,
            created_at=_utc(question.created_at),
            provenance=refs,
            evidence=[],
        )
        builder.add_node(node)
        if node_id in builder.nodes:
            question_nodes[question.id] = node_id
            question_papers[question.id] = linked

    if question_nodes:
        hypothesis_rows = list(
            db.scalars(
                select(ResearchHypothesis)
                .where(ResearchHypothesis.question_id.in_(list(question_nodes)))
                .order_by(ResearchHypothesis.created_at, ResearchHypothesis.id)
                .limit(MAX_HYPOTHESES + 1)
            )
        )
        if len(hypothesis_rows) > MAX_HYPOTHESES:
            builder.truncated = True
            builder.dropped_nodes += len(hypothesis_rows) - MAX_HYPOTHESES
            hypothesis_rows = hypothesis_rows[:MAX_HYPOTHESES]
        for hypothesis in hypothesis_rows:
            question_id = hypothesis.question_id
            if question_id not in question_nodes:
                builder.dropped_nodes += 1
                continue
            node = IdeaNode(
                id=f"hypothesis:{hypothesis.id}",
                type="hypothesis",
                label=_label(hypothesis.statement),
                claim=_clip(hypothesis.statement),
                detail=_clip(hypothesis.falsification),
                created_at=_utc(hypothesis.created_at),
                provenance=[
                    NodeRef(
                        object_type="research_hypothesis",
                        object_id=hypothesis.id,
                        label="可证伪假设",
                        route=_question_route(project_id),
                    ),
                    NodeRef(
                        object_type="research_question",
                        object_id=question_id,
                        label="所属研究问题",
                        route=_question_route(project_id),
                    ),
                ],
                evidence=[],
            )
            builder.add_node(node)
            if node.id in builder.nodes:
                builder.add_edge(
                    node.id,
                    question_nodes[question_id],
                    "hypothesis_of",
                    [
                        NodeRef(
                            object_type="research_hypothesis",
                            object_id=hypothesis.id,
                            label="可证伪假设",
                            route=_question_route(project_id),
                        )
                    ],
                )

        plan_rows = list(
            db.execute(
                select(ResearchPlanVersion, ResearchPlan)
                .join(ResearchPlan, ResearchPlan.id == ResearchPlanVersion.plan_id)
                .where(
                    ResearchPlan.question_id.in_(list(question_nodes)),
                    ResearchPlanVersion.version_no == ResearchPlan.latest_version,
                )
                .order_by(ResearchPlanVersion.created_at, ResearchPlanVersion.id)
                .options(undefer(ResearchPlanVersion.content))
                .limit(MAX_PLANS + 1)
            ).all()
        )
        if len(plan_rows) > MAX_PLANS:
            builder.truncated = True
            builder.dropped_nodes += len(plan_rows) - MAX_PLANS
            plan_rows = plan_rows[:MAX_PLANS]
        for version, plan in plan_rows:
            content = version.content or {}
            method = str(content.get("method") or "").strip()
            question_id = plan.question_id
            if not method or question_id not in question_nodes:
                builder.dropped_nodes += 1
                continue
            refs = [
                NodeRef(
                    object_type="research_plan_version",
                    object_id=version.id,
                    label="研究方案版本",
                    route=_question_route(project_id),
                    detail=f"第 {version.version_no} 版",
                ),
                NodeRef(
                    object_type="research_question",
                    object_id=question_id,
                    label="方案所属问题",
                    route=_question_route(project_id),
                ),
            ]
            for item in content.get("papers") or []:
                paper_id = _uuid(item.get("id") if isinstance(item, dict) else None)
                if paper_id is None or paper_id not in papers:
                    continue
                refs.append(
                    NodeRef(
                        object_type="paper",
                        object_id=paper_id,
                        label=papers[paper_id]["title"] or "未命名文献",
                        route=_paper_route(project_id, paper_id),
                    )
                )
            node = IdeaNode(
                id=f"method:plan:{version.id}",
                type="method",
                label=_label(method.splitlines()[0] if method.splitlines() else method),
                claim=_clip(method),
                detail=_clip(str(content.get("validation") or "")) or None,
                created_at=_utc(version.created_at),
                provenance=refs,
                evidence=[],
            )
            builder.add_node(node)
            if node.id in builder.nodes:
                builder.add_edge(
                    node.id,
                    question_nodes[question_id],
                    "method_for",
                    [
                        NodeRef(
                            object_type="research_plan_version",
                            object_id=version.id,
                            label="研究方案版本",
                            route=_question_route(project_id),
                        )
                    ],
                )

    _add_matrix_methods(db, builder, question_papers, question_nodes)
    _add_technologies(db, builder, papers)

    ordered = sorted(
        builder.nodes.values(),
        key=lambda node: (TYPE_RANK.get(node.type, 99), node.created_at, node.id),
    )
    if len(ordered) > MAX_GRAPH_NODES:
        builder.truncated = True
        builder.dropped_nodes += len(ordered) - MAX_GRAPH_NODES
        ordered = ordered[:MAX_GRAPH_NODES]
    kept = {node.id for node in ordered}
    edge_list = [
        edge
        for edge in builder.edges.values()
        if edge.source in kept and edge.target in kept
    ]
    builder.dropped_edges += len(builder.edges) - len(edge_list)
    edge_list.sort(key=lambda edge: (edge.source, edge.target, edge.type))
    if len(edge_list) > MAX_GRAPH_EDGES:
        builder.truncated = True
        builder.dropped_edges += len(edge_list) - MAX_GRAPH_EDGES
        edge_list = edge_list[:MAX_GRAPH_EDGES]

    counts = IdeaCounts(total=len(ordered))
    for node in ordered:
        setattr(counts, node.type, getattr(counts, node.type) + 1)
    return IdeaGraph(
        project_id=project_id,
        nodes=ordered,
        edges=edge_list,
        counts=counts,
        dropped=IdeaDropped(
            nodes=builder.dropped_nodes,
            edges=builder.dropped_edges,
            evidence=builder.dropped_evidence,
        ),
        truncated=builder.truncated,
        limits=IdeaLimits(
            nodes=MAX_GRAPH_NODES,
            edges=MAX_GRAPH_EDGES,
            questions=MAX_QUESTIONS,
            hypotheses=MAX_HYPOTHESES,
            plans=MAX_PLANS,
            method_cells=MAX_METHOD_CELLS,
            environments=MAX_ENVIRONMENTS,
        ),
    )


def _add_matrix_methods(
    db: Session,
    builder: _Builder,
    question_papers: dict[uuid.UUID, set[uuid.UUID]],
    question_nodes: dict[uuid.UUID, str],
) -> None:
    rows = list(
        db.execute(
            select(
                LiteratureMatrixCell,
                Paper.title,
                Paper.created_at,
                Paper.current_version_id,
            )
            .join(Paper, Paper.id == LiteratureMatrixCell.paper_id)
            .where(
                Paper.project_id == builder.project_id,
                LiteratureMatrixCell.dimension == "method",
            )
            .order_by(Paper.created_at, Paper.id)
            .limit(MAX_METHOD_CELLS + 1)
        ).all()
    )
    if len(rows) > MAX_METHOD_CELLS:
        builder.truncated = True
        builder.dropped_nodes += len(rows) - MAX_METHOD_CELLS
        rows = rows[:MAX_METHOD_CELLS]

    raw_sources = [raw for cell, *_ in rows if (raw := cell.source) is not None]
    block_ids = [ident for raw in raw_sources if (ident := _uuid(raw.get("block_id")))]
    blocks = {
        block.id: block
        for block in db.scalars(
            select(PaperBlock).where(
                PaperBlock.project_id == builder.project_id,
                PaperBlock.id.in_(block_ids),
            )
        )
    }
    version_ids = [ident for raw in raw_sources if (ident := _uuid(raw.get("version_id")))]
    paper_of_version = {
        version_id: paper_id
        for version_id, paper_id in db.execute(
            select(PaperVersion.id, PaperVersion.paper_id).where(
                PaperVersion.project_id == builder.project_id,
                PaperVersion.id.in_(version_ids),
            )
        )
    }
    current_versions = [
        row[3] for row in rows if row[3] is not None
    ]
    parse_by_version = {
        version_id: parse_job
        for version_id, parse_job in db.execute(
            select(PaperVersion.id, PaperVersion.current_parse_job_id).where(
                PaperVersion.project_id == builder.project_id,
                PaperVersion.id.in_(current_versions),
            )
        )
    }

    for cell, title, created_at, current_version_id in rows:
        text = cell.text.strip()
        if not text:
            builder.dropped_nodes += 1
            continue
        paper_id = cell.paper_id
        evidence: list[EvidenceQuote] = []
        if cell.source:
            quote, was_dropped = _block_state(
                cell.source,
                blocks,
                paper_of_version,
                paper_id,
                current_version_id,
                (
                    parse_by_version.get(current_version_id)
                    if current_version_id is not None
                    else None
                ),
            )
            if was_dropped:
                builder.dropped_evidence += 1
            if quote is not None:
                evidence.append(quote)
        refs = [
            NodeRef(
                object_type="literature_matrix_cell",
                object_id=paper_id,
                label="文献矩阵方法单元",
                route=_paper_route(builder.project_id, paper_id),
                detail="method",
            ),
            NodeRef(
                object_type="paper",
                object_id=paper_id,
                label=title or "未命名文献",
                route=_paper_route(builder.project_id, paper_id),
            ),
        ]
        if cell.source and evidence and evidence[0].status == "current":
            refs.append(
                NodeRef(
                    object_type="paper_block",
                    object_id=evidence[0].block_id,
                    label=f"原文第 {evidence[0].page_no} 页",
                    route=_paper_route(builder.project_id, paper_id),
                )
            )
        node = IdeaNode(
            id=f"method:cell:{paper_id}",
            type="method",
            label=_label(text.splitlines()[0] if text.splitlines() else text),
            claim=_clip(text),
            detail=None,
            created_at=_utc(created_at),
            provenance=refs,
            evidence=evidence,
        )
        builder.add_node(node)
        if node.id not in builder.nodes:
            continue
        for question_id, linked in question_papers.items():
            if paper_id not in linked or question_id not in question_nodes:
                continue
            builder.add_edge(
                node.id,
                question_nodes[question_id],
                "method_for",
                [
                    NodeRef(
                        object_type="literature_matrix_cell",
                        object_id=paper_id,
                        label="文献矩阵方法单元",
                        route=_paper_route(builder.project_id, paper_id),
                        detail="method",
                    )
                ],
            )


def _add_technologies(
    db: Session, builder: _Builder, papers: dict[uuid.UUID, dict]
) -> None:
    environment_rows = list(
        db.scalars(
            select(ExperimentInputVersion)
            .where(
                ExperimentInputVersion.project_id == builder.project_id,
                ExperimentInputVersion.kind == "environment",
            )
            .order_by(ExperimentInputVersion.created_at, ExperimentInputVersion.id)
            .limit(MAX_ENVIRONMENTS + 1)
        )
    )
    if len(environment_rows) > MAX_ENVIRONMENTS:
        builder.truncated = True
        builder.dropped_nodes += len(environment_rows) - MAX_ENVIRONMENTS
        environment_rows = environment_rows[:MAX_ENVIRONMENTS]
    for version in environment_rows:
        builder.add_node(
            IdeaNode(
                id=f"technology:env:{version.id}",
                type="technology",
                label=_label(f"{version.name} · {version.version}"),
                claim=_clip(version.name),
                detail=_clip(version.source) or None,
                created_at=_utc(version.created_at),
                provenance=[
                    NodeRef(
                        object_type="experiment_input_version",
                        object_id=version.id,
                        label=f"实验环境 {version.name} · {version.version}",
                        route=_experiment_route(builder.project_id),
                        detail=version.source or None,
                    )
                ],
                evidence=[],
            )
        )

    link_nodes: dict[str, IdeaNode] = {}
    for paper_id, paper in papers.items():
        links = paper["source_links"]
        if not isinstance(links, dict):
            continue
        for key in sorted(links):
            value = links[key]
            if not isinstance(value, str):
                continue
            try:
                host = (urlsplit(value).hostname or "").lower().removeprefix("www.")
            except ValueError:
                continue
            if host not in TECH_LINK_HOSTS:
                continue
            node_id = f"technology:link:{host}"
            ref = NodeRef(
                object_type="paper",
                object_id=paper_id,
                label=paper["title"] or "未命名文献",
                route=_paper_route(builder.project_id, paper_id),
                url=value,
                detail=key,
            )
            if node_id in link_nodes:
                _merge_refs(link_nodes[node_id].provenance, [ref])
                continue
            if len(link_nodes) >= MAX_TECH_LINKS:
                builder.truncated = True
                builder.dropped_nodes += 1
                continue
            node = IdeaNode(
                id=node_id,
                type="technology",
                label=TECH_LINK_HOSTS[host],
                claim=None,
                detail=f"论文记录的外部链接（{key}）",
                created_at=_utc(paper["created_at"]),
                provenance=[ref],
                evidence=[],
            )
            link_nodes[node_id] = node
            builder.add_node(node)


def neighbourhood_ids(
    root: str, edges: list[tuple[str, str]], depth: int
) -> set[str]:
    """Undirected, cycle-safe BFS. Neighbours are visited in id order for determinism."""
    adjacency: dict[str, set[str]] = defaultdict(set)
    for source, target in edges:
        adjacency[source].add(target)
        adjacency[target].add(source)
    visited = {root}
    frontier = [root]
    for _ in range(max(0, depth)):
        upcoming: list[str] = []
        for node in frontier:
            for neighbour in sorted(adjacency.get(node, set())):
                if neighbour not in visited:
                    visited.add(neighbour)
                    upcoming.append(neighbour)
        frontier = upcoming
        if not frontier:
            break
    return visited


def expand_graph(graph: IdeaGraph, node_id: str, depth: int) -> IdeaGraph:
    if all(node.id != node_id for node in graph.nodes):
        raise ApiError(404, "idea_node_not_found", "idea galaxy node not found")
    selected = neighbourhood_ids(
        node_id, [(edge.source, edge.target) for edge in graph.edges], depth
    )
    nodes = [node for node in graph.nodes if node.id in selected]
    edges = [
        edge
        for edge in graph.edges
        if edge.source in selected and edge.target in selected
    ]
    counts = IdeaCounts(total=len(nodes))
    for node in nodes:
        setattr(counts, node.type, getattr(counts, node.type) + 1)
    return IdeaGraph(
        project_id=graph.project_id,
        center=node_id,
        nodes=nodes,
        edges=edges,
        counts=counts,
        dropped=IdeaDropped(),
        truncated=graph.truncated,
        limits=graph.limits,
    )
