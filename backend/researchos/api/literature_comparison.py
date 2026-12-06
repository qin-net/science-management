"""Side-by-side comparison of 2-5 project papers, built only from stored matrix cells.

READ-18 (specs/literature-comparison.md). The endpoint never calls a model and never ranks
papers: it reports recorded values with their evidence, and says whether the recorded
experimental conditions (dataset, evaluation protocol, metric, subject) are compatible.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, NamedTuple

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos.agent_records import EvidenceStatus  # noqa: F401  (documented in CellSource)
from researchos.api.literature_matrix import CellSource, _output
from researchos.api.matrix_dimensions import list_for_project
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    LiteratureMatrixCell,
    Paper,
    PaperBlock,
    PaperVersion,
    User,
    utcnow,
)
from researchos.security import current_user, require_project

router = APIRouter(
    prefix="/projects/{project_id}/literature-comparison",
    tags=["literature comparison"],
)

MAX_PAPERS = 5
MIN_PAPERS = 2

ComparabilityStatus = Literal["comparable", "not_comparable", "needs_manual_review"]
ConditionKind = Literal["dataset", "protocol", "metric", "subject"]

STATUS_LABELS: dict[str, str] = {
    "comparable": "可比",
    "not_comparable": "不可比",
    "needs_manual_review": "需人工确认",
}

# The five fixed dimensions, in the order 021 established.
FIXED_DIMENSIONS: tuple[tuple[str, str], ...] = (
    ("question", "研究问题"),
    ("method", "方法"),
    ("dataset", "数据集"),
    ("innovation", "创新"),
    ("limitations", "局限"),
)

CONDITION_ORDER: tuple[ConditionKind, ...] = ("dataset", "protocol", "metric", "subject")
CONDITION_LABELS: dict[str, str] = {
    "dataset": "数据集",
    "protocol": "评价协议",
    "metric": "评价指标",
    "subject": "研究对象",
}
# Deterministic name recognition; the matrix has no structured condition field and this slice
# may not migrate. The first matching kind wins, in CONDITION_ORDER.
CONDITION_TOKENS: dict[str, tuple[str, ...]] = {
    "dataset": ("数据集", "数据", "语料", "dataset"),
    "protocol": (
        "评价协议",
        "评估协议",
        "评测协议",
        "实验协议",
        "评估方案",
        "评价方案",
        "protocol",
    ),
    "metric": ("评价指标", "指标", "度量", "metric"),
    "subject": (
        "研究对象",
        "受试对象",
        "受试者",
        "被试",
        "实验对象",
        "样本",
        "subject",
        "population",
    ),
}

NOTICE = "仅依据已保存的矩阵单元格组装，不调用模型，不排序、不打分、不做数值聚合。"


class DimensionSpec(NamedTuple):
    key: str
    label: str
    kind: Literal["fixed", "custom"]
    condition_kind: ConditionKind | None


def _condition_kind(key: str, label: str, kind: str) -> ConditionKind | None:
    # Only the fixed `dataset` column is a condition; question/method/innovation/limitations
    # are comparison content, never conditions.
    if key == "dataset":
        return "dataset"
    if kind != "custom":
        return None
    folded = label.casefold()
    for condition in CONDITION_ORDER:
        if any(token in folded for token in CONDITION_TOKENS[condition]):
            return condition
    return None


def _all_specs(db: Session, project_id: uuid.UUID) -> list[DimensionSpec]:
    specs = [
        DimensionSpec(key, label, "fixed", _condition_kind(key, label, "fixed"))
        for key, label in FIXED_DIMENSIONS
    ]
    for item in list_for_project(db, project_id):
        key = f"custom:{item.id}"
        specs.append(
            DimensionSpec(key, item.name, "custom", _condition_kind(key, item.name, "custom"))
        )
    return specs


class ComparisonCellOut(BaseModel):
    paper_id: uuid.UUID
    # The stored text, verbatim; null when this paper has no recorded value.
    text: str | None
    missing: bool
    source: CellSource | None


class ComparisonPaperOut(BaseModel):
    paper_id: uuid.UUID
    title: str | None
    year: int | None
    version_id: uuid.UUID | None


class ComparabilityOut(BaseModel):
    status: ComparabilityStatus
    status_label: str
    reason: str
    condition_keys: list[str]
    # The cells that led to the verdict, so differing records can be checked against evidence.
    differences: list[ComparisonCellOut]


class DimensionComparisonOut(BaseModel):
    key: str
    label: str
    kind: Literal["fixed", "custom"]
    is_condition: bool
    condition_kind: ConditionKind | None
    missing_count: int
    cells: list[ComparisonCellOut]
    comparability: ComparabilityOut


class ConditionOut(BaseModel):
    kind: ConditionKind
    label: str
    dimension_key: str
    dimension_label: str
    status: ComparabilityStatus
    status_label: str
    reason: str
    cells: list[ComparisonCellOut]


class ComparisonOut(BaseModel):
    project_id: uuid.UUID
    generated_at: datetime
    state: Literal["no_cells", "partial", "complete"]
    state_label: str
    paper_count: int
    papers: list[ComparisonPaperOut]
    dimensions: list[DimensionComparisonOut]
    conditions: list[ConditionOut]
    ranking: Literal["none"]
    notice: str


STATE_LABELS = {
    "no_cells": "矩阵尚未填写",
    "partial": "部分维度未提取",
    "complete": "全部维度已提取",
}


@dataclass
class _ConditionSummary:
    spec: DimensionSpec
    cells: list[ComparisonCellOut]
    status: ComparabilityStatus
    reason: str
    differences: list[ComparisonCellOut]


def _normalized(text: str) -> str:
    # Recorded equality only: trim, collapse whitespace and casefold. Not semantic equivalence.
    return " ".join(text.split()).casefold()


def _cell_out(
    cell: LiteratureMatrixCell | None,
    paper_id: uuid.UUID,
    version_id: uuid.UUID | None,
    parse_job: uuid.UUID | None,
    known: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, str]],
) -> ComparisonCellOut:
    if cell is None or not cell.text.strip():
        return ComparisonCellOut(paper_id=paper_id, text=None, missing=True, source=None)
    rendered = _output(cell, version_id, parse_job, known)
    return ComparisonCellOut(
        paper_id=paper_id,
        text=cell.text,
        missing=False,
        source=rendered.source,
    )


def _spec_summary(
    spec: DimensionSpec,
    paper_rows: list[tuple[Paper, PaperVersion | None]],
    cells: dict[tuple[uuid.UUID, str], LiteratureMatrixCell],
    known: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, str]],
) -> _ConditionSummary:
    rendered = [
        _cell_out(
            cells.get((paper.id, spec.key)),
            paper.id,
            paper.current_version_id,
            version.current_parse_job_id if version is not None else None,
            known,
        )
        for paper, version in paper_rows
    ]
    present = [cell for cell in rendered if not cell.missing]
    total = len(rendered)
    if not present:
        status: ComparabilityStatus = "needs_manual_review"
        reason = f"所有文献都没有记录{spec.label}，无法判断可比性。"
        differences = rendered
    elif len(present) < total:
        missing = total - len(present)
        status = "needs_manual_review"
        reason = f"有 {missing} 篇文献未记录{spec.label}，需人工确认是否可比。"
        differences = rendered
    elif len({_normalized(cell.text or "") for cell in present}) == 1:
        status = "comparable"
        reason = f"已记录的{spec.label}一致，可在同一条件下对照。"
        differences = []
    else:
        status = "not_comparable"
        reason = f"{spec.label}记录不一致，不能把这些结果当作同一条件。"
        differences = rendered
    return _ConditionSummary(
        spec=spec,
        cells=rendered,
        status=status,
        reason=reason,
        differences=differences,
    )


def _comparability(
    spec: DimensionSpec,
    summaries: dict[str, _ConditionSummary],
    conditions: list[DimensionSpec],
    missing_count: int,
) -> ComparabilityOut:
    if spec.condition_kind is not None:
        own = summaries[spec.key]
        return ComparabilityOut(
            status=own.status,
            status_label=STATUS_LABELS[own.status],
            reason=own.reason,
            condition_keys=[spec.key],
            differences=own.differences,
        )

    if not conditions:
        return ComparabilityOut(
            status="needs_manual_review",
            status_label=STATUS_LABELS["needs_manual_review"],
            reason="矩阵没有记录可识别的实验条件（数据集、评价协议、指标、研究对象），需人工确认是否可比。",
            condition_keys=[],
            differences=[],
        )

    values = [summaries[item.key] for item in conditions]
    incompatible = [item for item in values if item.status == "not_comparable"]
    review = [item for item in values if item.status == "needs_manual_review"]
    condition_keys = [item.key for item in conditions]
    if incompatible:
        labels = "、".join(item.spec.label for item in incompatible)
        return ComparabilityOut(
            status="not_comparable",
            status_label=STATUS_LABELS["not_comparable"],
            reason=f"记录的条件不同（{labels}），本维度不可直接比较。",
            condition_keys=condition_keys,
            differences=[cell for item in incompatible for cell in item.differences],
        )
    if review:
        labels = "、".join(item.spec.label for item in review)
        return ComparabilityOut(
            status="needs_manual_review",
            status_label=STATUS_LABELS["needs_manual_review"],
            reason=f"部分条件的记录缺失或不完整（{labels}），需人工确认是否可比。",
            condition_keys=condition_keys,
            differences=[cell for item in review for cell in item.differences],
        )
    if missing_count:
        # Conditions match, but this dimension itself lacks records: do not call it comparable.
        return ComparabilityOut(
            status="needs_manual_review",
            status_label=STATUS_LABELS["needs_manual_review"],
            reason=f"本维度有 {missing_count} 处未提取，需人工确认是否可比。",
            condition_keys=condition_keys,
            differences=[],
        )
    labels = "、".join(item.spec.label for item in values)
    return ComparabilityOut(
        status="comparable",
        status_label=STATUS_LABELS["comparable"],
        reason=f"已记录的条件（{labels}）一致，可在同一条件下对照。",
        condition_keys=condition_keys,
        differences=[],
    )


def _selected_specs(requested: list[str], specs: list[DimensionSpec]) -> list[DimensionSpec]:
    if not requested:
        return specs
    by_key = {spec.key: spec for spec in specs}
    seen: set[str] = set()
    for raw in requested:
        if raw in seen:
            raise ApiError(
                422, "duplicate_comparison_dimension", "each dimension may appear only once"
            )
        seen.add(raw)
        if raw not in by_key:
            raise ApiError(
                422,
                "invalid_comparison_dimension",
                "that dimension does not belong to this project",
            )
    # Canonical order, independent of the client's order.
    return [spec for spec in specs if spec.key in seen]


def _paper_rows(
    db: Session, project_id: uuid.UUID, paper_ids: list[uuid.UUID]
) -> list[tuple[Paper, PaperVersion | None]]:
    if not MIN_PAPERS <= len(paper_ids) <= MAX_PAPERS:
        raise ApiError(
            422,
            "invalid_comparison_papers",
            f"choose between {MIN_PAPERS} and {MAX_PAPERS} papers",
        )
    if len(set(paper_ids)) != len(paper_ids):
        raise ApiError(
            422, "duplicate_comparison_papers", "each paper may appear only once"
        )
    rows = db.execute(
        select(Paper, PaperVersion)
        .outerjoin(PaperVersion, PaperVersion.id == Paper.current_version_id)
        .where(Paper.id.in_(paper_ids), Paper.project_id == project_id)
        .order_by(Paper.created_at, Paper.id)
    ).all()
    # Unknown and cross-project identifiers get the same answer; existence does not leak.
    if len(rows) != len(paper_ids):
        raise not_found("paper")
    return [(paper, version) for paper, version in rows]


@router.get("", response_model=ComparisonOut)
def compare(
    project_id: uuid.UUID,
    response: Response,
    paper_ids: list[uuid.UUID] = Query(default=[]),
    dimensions: list[str] = Query(default=[]),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ComparisonOut:
    project, _ = require_project(db, user, project_id)
    response.headers["Cache-Control"] = "private, no-store"

    paper_rows = _paper_rows(db, project.id, paper_ids)
    specs = _all_specs(db, project.id)
    selected = _selected_specs(dimensions, specs)
    condition_specs = [spec for spec in specs if spec.condition_kind is not None]

    wanted = {spec.key for spec in selected} | {spec.key for spec in condition_specs}
    cells = {
        (cell.paper_id, cell.dimension): cell
        for cell in db.scalars(
            select(LiteratureMatrixCell).where(
                LiteratureMatrixCell.paper_id.in_([paper.id for paper, _ in paper_rows]),
                LiteratureMatrixCell.dimension.in_(wanted),
            )
        )
    }
    block_ids = [uuid.UUID(cell.source["block_id"]) for cell in cells.values() if cell.source]
    known = {
        ident: (version, parse, digest)
        for ident, version, parse, digest in db.execute(
            select(
                PaperBlock.id,
                PaperBlock.paper_version_id,
                PaperBlock.parse_job_id,
                PaperBlock.content_hash,
            ).where(PaperBlock.project_id == project.id, PaperBlock.id.in_(block_ids))
        )
    }

    summaries = {
        spec.key: _spec_summary(spec, paper_rows, cells, known) for spec in condition_specs
    }
    rendered: dict[str, list[ComparisonCellOut]] = {
        spec.key: [
            _cell_out(
                cells.get((paper.id, spec.key)),
                paper.id,
                paper.current_version_id,
                version.current_parse_job_id if version is not None else None,
                known,
            )
            for paper, version in paper_rows
        ]
        for spec in selected
    }

    dimension_out = []
    for spec in selected:
        missing_count = sum(1 for cell in rendered[spec.key] if cell.missing)
        dimension_out.append(
            DimensionComparisonOut(
                key=spec.key,
                label=spec.label,
                kind=spec.kind,
                is_condition=spec.condition_kind is not None,
                condition_kind=spec.condition_kind,
                missing_count=missing_count,
                cells=rendered[spec.key],
                comparability=_comparability(
                    spec, summaries, condition_specs, missing_count
                ),
            )
        )

    total = len(paper_rows) * len(selected)
    filled = sum(
        1 for spec in selected for cell in rendered[spec.key] if not cell.missing
    )
    if filled == 0:
        state: Literal["no_cells", "partial", "complete"] = "no_cells"
    elif filled == total:
        state = "complete"
    else:
        state = "partial"

    return ComparisonOut(
        project_id=project.id,
        generated_at=utcnow(),
        state=state,
        state_label=STATE_LABELS[state],
        paper_count=len(paper_rows),
        papers=[
            ComparisonPaperOut(
                paper_id=paper.id,
                title=paper.title,
                year=paper.year,
                version_id=paper.current_version_id,
            )
            for paper, _ in paper_rows
        ],
        dimensions=dimension_out,
        conditions=[
            ConditionOut(
                kind=summary.spec.condition_kind or "dataset",
                label=CONDITION_LABELS[summary.spec.condition_kind or "dataset"],
                dimension_key=summary.spec.key,
                dimension_label=summary.spec.label,
                status=summary.status,
                status_label=STATUS_LABELS[summary.status],
                reason=summary.reason,
                cells=summary.cells,
            )
            for summary in summaries.values()
        ],
        ranking="none",
        notice=NOTICE,
    )
