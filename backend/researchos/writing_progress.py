"""Dashboard counts for current manuscript versions and their citation snapshots."""

import uuid
from collections import defaultdict

from sqlalchemy import Uuid, any_, bindparam, func, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from researchos.manuscript_chapters import saved_chapters
from researchos.models import (
    Manuscript,
    ManuscriptVersion,
    Paper,
    PaperBlock,
    PaperVersion,
    Project,
    ResearchQuestion,
)
from researchos.schemas import OverviewWritingProgress

CitationKey = tuple[uuid.UUID, uuid.UUID, str, str, str, str]


def _citation_key(project_id: uuid.UUID, value: object) -> CitationKey | None:
    if not isinstance(value, dict):
        return None
    block = value.get("block_id")
    paper = value.get("paper_id")
    version = value.get("version_id")
    job = value.get("parse_job_id")
    digest = value.get("content_hash")
    if not (
        isinstance(block, str)
        and isinstance(paper, str)
        and isinstance(version, str)
        and isinstance(job, str)
        and isinstance(digest, str)
    ):
        return None
    try:
        block_id = uuid.UUID(block)
    except ValueError:
        return None
    return project_id, block_id, paper, version, job, digest


def _current_citations(
    db: Session, workspace_id: uuid.UUID, snapshots: list[CitationKey]
) -> set[CitationKey]:
    if not snapshots:
        return set()
    block_ids = bindparam(
        "writing_block_ids", list({snapshot[1] for snapshot in snapshots}), type_=ARRAY(Uuid())
    )
    rows = db.execute(
        select(
            Paper.project_id,
            PaperBlock.id,
            Paper.id,
            PaperVersion.id,
            PaperBlock.parse_job_id,
            PaperBlock.content_hash,
        )
        .select_from(PaperBlock)
        .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
        .join(Paper, Paper.id == PaperVersion.paper_id)
        .join(Project, Project.id == Paper.project_id)
        .where(
            Project.workspace_id == workspace_id,
            Paper.project_id == PaperVersion.project_id,
            Paper.project_id == PaperBlock.project_id,
            Paper.workspace_id == workspace_id,
            PaperVersion.workspace_id == workspace_id,
            PaperBlock.workspace_id == workspace_id,
            Paper.current_version_id == PaperVersion.id,
            PaperVersion.current_parse_job_id == PaperBlock.parse_job_id,
            PaperBlock.id == any_(block_ids),
        )
    )
    return {
        (project_id, block, str(paper), str(version), str(job), digest)
        for project_id, block, paper, version, job, digest in rows
    }


def by_project(db: Session, workspace_id: uuid.UUID) -> dict[uuid.UUID, OverviewWritingProgress]:
    content = ManuscriptVersion.content
    rows = db.execute(
        select(
            ResearchQuestion.project_id,
            ManuscriptVersion.created_at,
            (func.jsonb_typeof(content["outline"]) == "string")
            & (func.jsonb_typeof(content["draft"]) == "string"),
            content["outline"].astext.regexp_match(r"[^[:space:]]"),
            content["draft"].astext.regexp_match(r"[^[:space:]]"),
            content["chapters"],
            content["citations"],
        )
        .select_from(ResearchQuestion)
        .join(Project, Project.id == ResearchQuestion.project_id)
        .join(Manuscript, Manuscript.question_id == ResearchQuestion.id)
        .outerjoin(
            ManuscriptVersion,
            (ManuscriptVersion.manuscript_id == Manuscript.id)
            & (ManuscriptVersion.version_no == Manuscript.latest_version),
        )
        .where(Project.workspace_id == workspace_id)
    )
    progress: dict[uuid.UUID, OverviewWritingProgress] = defaultdict(OverviewWritingProgress)
    refs = []
    for project_id, created_at, recognizable, outline, draft, raw_chapters, citations in rows:
        card = progress[project_id]
        card.manuscripts += 1
        if recognizable and draft:
            card.drafted += 1
        elif recognizable and outline:
            card.outline_only += 1
        else:
            card.unknown += 1
            continue

        if card.latest_saved_at is None or created_at > card.latest_saved_at:
            card.latest_saved_at = created_at
        chapters = saved_chapters(raw_chapters)
        if chapters:
            confirmed = sum(chapter.status == "confirmed" for chapter in chapters)
            if draft or not confirmed:
                card.tracked_manuscripts += 1
                card.chapters += len(chapters)
                card.confirmed_chapters += confirmed
        if isinstance(citations, list):
            card.unchecked_citations += len(citations)
            for citation in citations:
                if key := _citation_key(project_id, citation):
                    refs.append(key)

    current = _current_citations(db, workspace_id, refs)
    for ref in refs:
        if ref in current:
            card = progress[ref[0]]
            card.current_citations += 1
            card.unchecked_citations -= 1
    return progress
