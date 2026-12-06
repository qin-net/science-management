"""Related Work drafts assembled only from selected literature-matrix cells (MATRIX-04).

The client selects 2-8 project papers and 1-8 matrix dimensions. The server reads those cells
from PostgreSQL, derives a stable citation key per paper, and either asks the configured model
to synthesize the draft or builds an honest deterministic template. Every paragraph in either
mode is tied to selected cell ids. Model output is checked against the same selection: unknown
cell ids drop the claim, unknown citation keys are counted and removed. Nothing is persisted;
the client explicitly copies or appends the draft through the existing manuscript API.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import model
from researchos.agent_records import EvidenceStatus
from researchos.config import Settings
from researchos.errors import ApiError, not_found
from researchos.models import (
    LiteratureMatrixCell,
    MatrixDimension,
    Paper,
    PaperBlock,
    PaperVersion,
    Project,
    User,
    utcnow,
)
from researchos.schemas import (
    AskUsageOut,
    RelatedWorkCellOut,
    RelatedWorkDraftOut,
    RelatedWorkEvidenceOut,
    RelatedWorkOut,
    RelatedWorkParagraphOut,
    RelatedWorkReferenceOut,
    RelatedWorkRequest,
    RelatedWorkSectionOut,
    RelatedWorkUnavailableOut,
)

FIXED_DIMENSIONS = ("question", "method", "dataset", "innovation", "limitations")
LABELS_ZH = {
    "question": "研究问题",
    "method": "方法",
    "dataset": "数据集",
    "innovation": "创新",
    "limitations": "局限",
}
LABELS_EN = {
    "question": "Research question",
    "method": "Method",
    "dataset": "Dataset",
    "innovation": "Contribution",
    "limitations": "Limitations",
}
# The model's allowance is audited as an existing kind; no schema migration is allowed here.
RELATED_WORK_CALL_KIND = "summary"
# Bounded output: the draft is meant to be appended to a manuscript whose draft is capped at
# 16000 characters, so this stays below that and is trimmed deterministically.
MAX_OUTPUT_CHARS = 12000
MAX_PARAGRAPH_CHARS = 2000
TEMPLATE_CELL_CHARS = 500
# Manuscript citation markers accept 1-32 characters. A persisted citation key may be longer;
# such a paper falls back to a documented key derived from its DOI or arXiv id.
CITE_KEY = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}$")
# Broad on purpose: a malformed marker is still removed, not left looking like a citation.
MARKER = re.compile(r"\[\[cite:([^\]\n]{0,96})\]\]")


@dataclass(frozen=True)
class Dimension:
    key: str
    label: str
    custom_id: uuid.UUID | None = None


@dataclass
class PaperKey:
    paper: Paper
    key: str | None
    source: Literal["citation_key", "doi", "arxiv_id"] | None


@dataclass
class SelectedCell:
    cell: LiteratureMatrixCell
    paper: Paper
    key: str
    dimension: str
    label: str
    cell_id: str
    source: RelatedWorkEvidenceOut | None


@dataclass
class DraftParagraph:
    text: str
    citation_keys: list[str]
    cells: list[RelatedWorkCellOut]


@dataclass
class DraftSection:
    heading: str
    paragraphs: list[DraftParagraph]


def _plain(value: str | None) -> str:
    return " ".join((value or "").split())


def _sanitize(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", value.strip().lower())
    return re.sub(r"-+", "-", cleaned).strip("-_")


def _fallback_key(prefix: str, value: str, used: set[str]) -> str | None:
    base = f"{prefix}-{_sanitize(value)}"[:32].rstrip("-_")
    if not base or base == prefix:
        return None
    key = base
    suffix = 2
    while key in used:
        tail = f"-{suffix}"
        key = base[: 32 - len(tail)].rstrip("-_") + tail
        suffix += 1
    used.add(key)
    return key


def paper_keys(papers: list[Paper]) -> list[PaperKey]:
    """One stable key per paper, or None when there is no usable citation metadata.

    A persisted key wins when it already fits a manuscript marker. Otherwise a key is derived
    from the DOI, then the arXiv id; a paper with neither is not citable and is reported as an
    unavailable paper rather than invented.
    """
    reserved: set[str] = set()
    for paper in papers:
        stored = paper.citation_key
        if stored is not None and CITE_KEY.fullmatch(stored):
            reserved.add(stored)
    used = set(reserved)
    result: list[PaperKey] = []
    for paper in papers:
        stored = paper.citation_key
        if stored is not None and CITE_KEY.fullmatch(stored):
            result.append(PaperKey(paper=paper, key=stored, source="citation_key"))
            continue
        if paper.doi and (key := _fallback_key("doi", paper.doi, used)):
            result.append(PaperKey(paper=paper, key=key, source="doi"))
            continue
        if paper.arxiv_id and (key := _fallback_key("arxiv", paper.arxiv_id, used)):
            result.append(PaperKey(paper=paper, key=key, source="arxiv_id"))
            continue
        result.append(PaperKey(paper=paper, key=None, source=None))
    return result


def _fixed_label(key: str, language: str) -> str:
    return (LABELS_ZH if language == "zh" else LABELS_EN)[key]


def _dimensions(
    db: Session, project_id: uuid.UUID, keys: list[str], language: str
) -> list[Dimension]:
    custom_ids: list[uuid.UUID] = []
    for key in keys:
        if key in FIXED_DIMENSIONS:
            continue
        if not key.startswith("custom:"):
            raise ApiError(422, "invalid_dimension", "unknown matrix dimension")
        try:
            custom_ids.append(uuid.UUID(key.removeprefix("custom:")))
        except ValueError:
            raise ApiError(422, "invalid_dimension", "unknown matrix dimension") from None
    custom = {
        item.id: item
        for item in db.scalars(
            select(MatrixDimension).where(
                MatrixDimension.project_id == project_id,
                MatrixDimension.id.in_(custom_ids),
            )
        )
    }
    dimensions: list[Dimension] = []
    for key in keys:
        if key in FIXED_DIMENSIONS:
            dimensions.append(Dimension(key=key, label=_fixed_label(key, language)))
            continue
        ident = uuid.UUID(key.removeprefix("custom:"))
        item = custom.get(ident)
        if item is None:
            # A dimension from another project does not leak its existence.
            raise ApiError(422, "invalid_dimension", "unknown matrix dimension")
        dimensions.append(
            Dimension(key=f"custom:{item.id}", label=_plain(item.name), custom_id=ident)
        )
    return dimensions


def _load_papers(
    db: Session, project_id: uuid.UUID, ids: list[uuid.UUID]
) -> list[Paper]:
    found = {
        paper.id: paper
        for paper in db.scalars(
            select(Paper).where(Paper.project_id == project_id, Paper.id.in_(ids))
        )
    }
    if len(found) != len(ids):
        # A foreign or unknown id refuses the whole request, so nothing leaks about it.
        raise not_found("paper")
    return [found[ident] for ident in ids]


def _current_versions(db: Session, papers: list[Paper]) -> dict[uuid.UUID, PaperVersion]:
    ids = [paper.current_version_id for paper in papers if paper.current_version_id]
    if not ids:
        return {}
    return {
        version.id: version
        for version in db.scalars(select(PaperVersion).where(PaperVersion.id.in_(ids)))
    }


def _known_blocks(
    db: Session, project_id: uuid.UUID, cells: list[LiteratureMatrixCell]
) -> dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, str]]:
    block_ids = [uuid.UUID(cell.source["block_id"]) for cell in cells if cell.source]
    if not block_ids:
        return {}
    return {
        block.id: (block.paper_version_id, block.parse_job_id, block.content_hash)
        for block in db.scalars(
            select(PaperBlock).where(
                PaperBlock.project_id == project_id, PaperBlock.id.in_(block_ids)
            )
        )
    }


def _evidence(
    cell: LiteratureMatrixCell,
    version: PaperVersion | None,
    known: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, str]],
) -> RelatedWorkEvidenceOut | None:
    raw = cell.source
    if raw is None:
        return None
    version_id = version.id if version else None
    parse_job = version.current_parse_job_id if version else None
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
    return RelatedWorkEvidenceOut(
        block_id=uuid.UUID(raw["block_id"]),
        version_id=uuid.UUID(raw["version_id"]),
        page_no=raw["page_no"],
        status=state,
    )


def _cell_output(selected: SelectedCell) -> RelatedWorkCellOut:
    return RelatedWorkCellOut(
        cell_id=selected.cell_id,
        paper_id=selected.paper.id,
        paper_title=selected.paper.title,
        dimension=selected.dimension,
        dimension_label=selected.label,
        text=selected.cell.text,
        version=selected.cell.version,
        source=selected.source,
    )


def _title(project: Project, language: str) -> str:
    name = _plain(project.name)
    if language == "zh":
        text = f"{name} · 相关工作初稿" if name else "相关工作初稿"
    else:
        text = f"{name} · Related Work Draft" if name else "Related Work Draft"
    return text[:200]


def _template_sections(
    selected: list[SelectedCell],
    dimensions: list[Dimension],
    papers: list[PaperKey],
    language: str,
) -> tuple[list[DraftSection], bool]:
    by_pair = {(item.paper.id, item.dimension): item for item in selected}
    sections: list[DraftSection] = []
    total = 0
    truncated = False
    for dimension in dimensions:
        paragraphs: list[DraftParagraph] = []
        for paper_key in papers:
            item = by_pair.get((paper_key.paper.id, dimension.key))
            if item is None or paper_key.key is None:
                continue
            excerpt = _plain(item.cell.text)[:TEMPLATE_CELL_CHARS]
            if not excerpt:
                continue
            title = _plain(paper_key.paper.title) or (
                "（无标题）" if language == "zh" else "(untitled)"
            )
            if language == "zh":
                text = (
                    f"《{title}》在「{dimension.label}」方面记录：{excerpt} "
                    f"[[cite:{paper_key.key}]]"
                )
            else:
                text = (
                    f'"{title}" on {dimension.label}: {excerpt} '
                    f"[[cite:{paper_key.key}]]"
                )
            text = text[:MAX_PARAGRAPH_CHARS]
            cost = len(text) + 20
            if total + cost > MAX_OUTPUT_CHARS:
                truncated = True
                break
            total += cost
            paragraphs.append(
                DraftParagraph(
                    text=text,
                    citation_keys=[paper_key.key],
                    cells=[_cell_output(item)],
                )
            )
        if truncated:
            break
        if paragraphs:
            sections.append(DraftSection(heading=dimension.label, paragraphs=paragraphs))
    return sections, truncated


def _model_prompt(
    selected: list[SelectedCell], dimensions: list[Dimension], papers: list[PaperKey], language: str
) -> str:
    lines = ["<papers>"]
    for number, item in enumerate(papers, start=1):
        if item.key is None:
            continue
        title = model.xml_attr(_plain(item.paper.title) or "(untitled)")
        lines.append(
            f'<paper n="{number}" title="{title}" key="{model.xml_attr(item.key)}"/>'
        )
    lines.append("</papers>")
    lines.append("<cells>")
    order = {item.paper.id: index for index, item in enumerate(papers)}
    for cell in selected:
        page = f' page="{cell.source.page_no}"' if cell.source else ""
        lines.append(
            f'<cell id="{model.xml_attr(cell.cell_id)}" '
            f'paper="{order[cell.paper.id] + 1}" '
            f'dimension="{model.xml_attr(cell.label)}" '
            f'key="{model.xml_attr(cell.key)}"{page}>'
            f"{model.xml_text(cell.cell.text)}</cell>"
        )
    lines.append("</cells>")
    language_name = "Simplified Chinese" if language == "zh" else "English"
    dimensions_text = ", ".join(dimension.label for dimension in dimensions)
    lines.append(
        "<instructions>Write in "
        f"{language_name}. Cover these dimensions in order: {model.xml_text(dimensions_text)}. "
        "Every paragraph must draw on at least one provided cell id and cite only provided "
        "keys.</instructions>"
    )
    return "\n".join(lines)


def _clean_markers(text: str, keys: set[str]) -> tuple[str, list[str], int]:
    """Keep selected citation keys; remove every other marker and count each removal."""
    kept: list[str] = []
    dropped = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal dropped
        key = match.group(1)
        if key in keys:
            kept.append(key)
            return match.group(0)
        dropped += 1
        return ""

    return MARKER.sub(replace, text), kept, dropped


def _ordered_keys(candidates: set[str], key_order: dict[str, int]) -> list[str]:
    return sorted(candidates, key=lambda key: (key_order.get(key, 10_000), key))


def _model_sections(
    answer: model.RawRelatedWork,
    selected_by_id: dict[str, SelectedCell],
    key_order: dict[str, int],
) -> tuple[list[DraftSection], int, int]:
    """Validated sections, dropped citation keys and dropped claims. Empty means fallback."""
    keys = set(key_order)
    dropped_citations = 0
    dropped_claims = 0
    sections: list[DraftSection] = []
    for raw_section in answer.sections:
        heading = _plain(raw_section.heading)
        if not heading:
            continue
        paragraphs: list[DraftParagraph] = []
        for raw_paragraph in raw_section.paragraphs:
            cells: list[RelatedWorkCellOut] = []
            seen_cells: set[str] = set()
            for cell_id in raw_paragraph.cell_ids:
                item = selected_by_id.get(cell_id)
                if item is None or item.cell_id in seen_cells:
                    continue
                seen_cells.add(item.cell_id)
                cells.append(_cell_output(item))
            if not cells:
                dropped_claims += 1
                continue
            text, marker_keys, marker_drops = _clean_markers(raw_paragraph.text.strip(), keys)
            dropped_citations += marker_drops
            candidates: set[str] = set(marker_keys)
            for key in raw_paragraph.citation_keys:
                if key in keys:
                    candidates.add(key)
                else:
                    dropped_citations += 1
            # The cited cells themselves prove which papers support this paragraph.
            candidates.update(_cell_key(item, selected_by_id) for item in cells)
            candidates.discard("")
            text = text.strip()[:MAX_PARAGRAPH_CHARS]
            if not text:
                dropped_claims += 1
                continue
            paragraphs.append(
                DraftParagraph(
                    text=text,
                    citation_keys=_ordered_keys(candidates, key_order),
                    cells=cells,
                )
            )
        if paragraphs:
            sections.append(DraftSection(heading=heading, paragraphs=paragraphs))
    return sections, dropped_citations, dropped_claims


def _cell_key(item: RelatedWorkCellOut, selected_by_id: dict[str, SelectedCell]) -> str:
    return selected_by_id[item.cell_id].key


def _trim(sections: list[DraftSection]) -> tuple[list[DraftSection], bool]:
    total = 0
    kept: list[DraftSection] = []
    truncated = False
    for section in sections:
        paragraphs: list[DraftParagraph] = []
        for paragraph in section.paragraphs:
            cost = len(paragraph.text) + sum(len(key) + 10 for key in paragraph.citation_keys)
            if total + cost > MAX_OUTPUT_CHARS:
                truncated = True
                break
            paragraphs.append(paragraph)
            total += cost
        if truncated:
            break
        if paragraphs:
            kept.append(DraftSection(heading=section.heading, paragraphs=paragraphs))
    return kept, truncated


def _references(
    sections: list[DraftSection], papers: list[PaperKey]
) -> list[RelatedWorkReferenceOut]:
    used = {
        key
        for section in sections
        for paragraph in section.paragraphs
        for key in paragraph.citation_keys
    }
    references: list[RelatedWorkReferenceOut] = []
    for item in papers:
        if item.key is None or item.key not in used or item.source is None:
            continue
        paper = item.paper
        references.append(
            RelatedWorkReferenceOut(
                key=item.key,
                key_source=item.source,
                paper_id=paper.id,
                paper_title=paper.title,
                authors=list(paper.authors or []),
                year=paper.year,
                doi=paper.doi,
                arxiv_id=paper.arxiv_id,
            )
        )
    return references


def _draft(title: str, sections: list[DraftSection], papers: list[PaperKey]) -> RelatedWorkDraftOut:
    return RelatedWorkDraftOut(
        title=title,
        sections=[
            RelatedWorkSectionOut(
                heading=section.heading,
                paragraphs=[
                    RelatedWorkParagraphOut(
                        text=paragraph.text,
                        citation_keys=paragraph.citation_keys,
                        cells=paragraph.cells,
                    )
                    for paragraph in section.paragraphs
                ],
            )
            for section in sections
        ],
        references=_references(sections, papers),
    )


def _empty(
    reason: Literal["no_cells", "empty_cells", "no_citation_key"],
    missing_cells: int,
    unavailable: list[RelatedWorkUnavailableOut],
) -> RelatedWorkOut:
    return RelatedWorkOut(
        status="empty",
        empty_reason=reason,
        missing_cells=missing_cells,
        unavailable=unavailable,
        draft=None,
        mode="template",
        generated_at=utcnow().astimezone(UTC),
    )


def generate(
    db: Session,
    settings: Settings,
    project: Project,
    body: RelatedWorkRequest,
    user: User,
) -> RelatedWorkOut:
    paper_ids = list(body.paper_ids)
    papers = _load_papers(db, project.id, paper_ids)
    dimensions = _dimensions(db, project.id, list(body.dimensions), body.language)
    paper_items = paper_keys(papers)
    versions: dict[uuid.UUID, tuple[PaperVersion | None, uuid.UUID | None]] = {}
    current = _current_versions(db, papers)
    for item in papers:
        version = current.get(item.current_version_id) if item.current_version_id else None
        versions[item.id] = (version, version.current_parse_job_id if version else None)

    cells = list(
        db.scalars(
            select(LiteratureMatrixCell).where(
                LiteratureMatrixCell.paper_id.in_(paper_ids),
                LiteratureMatrixCell.dimension.in_([dimension.key for dimension in dimensions]),
            )
        )
    )
    by_pair = {(cell.paper_id, cell.dimension): cell for cell in cells}
    known = _known_blocks(db, project.id, cells)

    selected: list[SelectedCell] = []
    unavailable: list[RelatedWorkUnavailableOut] = []
    total_pairs = len(papers) * len(dimensions)
    for paper_key in paper_items:
        non_empty = any(
            (cell := by_pair.get((paper_key.paper.id, dimension.key))) is not None
            and bool(cell.text.strip())
            for dimension in dimensions
        )
        if paper_key.key is None:
            unavailable.append(
                RelatedWorkUnavailableOut(
                    paper_id=paper_key.paper.id,
                    paper_title=paper_key.paper.title,
                    reason="no_citation_key",
                )
            )
            continue
        if not non_empty:
            unavailable.append(
                RelatedWorkUnavailableOut(
                    paper_id=paper_key.paper.id,
                    paper_title=paper_key.paper.title,
                    reason="no_cells",
                )
            )
        for dimension in dimensions:
            cell = by_pair.get((paper_key.paper.id, dimension.key))
            if cell is None or not cell.text.strip():
                continue
            version, _parse = versions[paper_key.paper.id]
            selected.append(
                SelectedCell(
                    cell=cell,
                    paper=paper_key.paper,
                    key=paper_key.key,
                    dimension=dimension.key,
                    label=dimension.label,
                    cell_id=f"{paper_key.paper.id}:{dimension.key}",
                    source=_evidence(cell, version, known),
                )
            )

    missing_cells = total_pairs - len(selected)
    if not selected:
        rows = len(by_pair)
        reason: Literal["no_cells", "empty_cells", "no_citation_key"]
        if rows == 0:
            reason = "no_cells"
        elif not any(cell.text.strip() for cell in by_pair.values()):
            reason = "empty_cells"
        else:
            reason = "no_citation_key"
        return _empty(reason, missing_cells, unavailable)

    sections, template_truncated = _template_sections(
        selected, dimensions, paper_items, body.language
    )
    title = _title(project, body.language)
    truncated = template_truncated
    mode: Literal["template", "model"] = "template"
    fallback_reason: Literal["model_not_configured", "model_error", "invalid_output"] | None = None
    dropped_citations = 0
    dropped_claims = 0
    model_name: str | None = None
    usage: AskUsageOut | None = None

    if not settings.anthropic_api_key:
        fallback_reason = "model_not_configured"
    else:
        prompt = _model_prompt(selected, dimensions, paper_items, body.language)
        try:
            call = model.charge(
                db,
                settings,
                user_id=user.id,
                workspace_id=project.workspace_id,
                project_id=project.id,
                kind=RELATED_WORK_CALL_KIND,
            )
        except ApiError as failure:
            # The local template costs nothing; a rate-limited or busy model must not block it.
            if failure.status not in (429, 503):
                raise
            fallback_reason = "model_error"
        else:
            try:
                result = model.related_work(settings, prompt)
            except model.ModelFailure as failure:
                model.finish(db, call, result=None, failure=failure)
                fallback_reason = (
                    "invalid_output"
                    if failure.error_class == "bad_output"
                    else "model_error"
                )
            else:
                model.finish(db, call, result=result)
                selected_by_id = {item.cell_id: item for item in selected}
                key_order = {
                    item.key: index
                    for index, item in enumerate(paper_items)
                    if item.key is not None
                }
                answer_sections, dropped_citations, dropped_claims = _model_sections(
                    result.answer, selected_by_id, key_order
                )
                answer_sections, model_truncated = _trim(answer_sections)
                model_title = _plain(result.answer.title)
                if answer_sections and model_title:
                    mode = "model"
                    title = model_title[:200]
                    sections = answer_sections
                    truncated = model_truncated
                    model_name = result.model
                    usage = AskUsageOut(
                        input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens,
                    )
                else:
                    fallback_reason = "invalid_output"

    status: Literal["completed", "partial", "empty"]
    if missing_cells == 0 and not unavailable:
        status = "completed"
    else:
        status = "partial"
    return RelatedWorkOut(
        status=status,
        empty_reason=None,
        missing_cells=missing_cells,
        unavailable=unavailable,
        draft=_draft(title, sections, paper_items),
        mode=mode,
        fallback_reason=fallback_reason,
        dropped_citations=dropped_citations,
        dropped_claims=dropped_claims,
        truncated=truncated,
        model=model_name,
        usage=usage,
        generated_at=utcnow().astimezone(UTC),
    )
