"""Immutable drafts with checked source anchors; the workbench does not execute content."""

import uuid
from difflib import unified_diff
from itertools import islice
from typing import Literal, Self

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from researchos.agent_records import EvidenceStatus
from researchos.api.research_plans import VersionSummary
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.manuscript_chapters import ManuscriptChapters, carry_chapters, saved_chapters
from researchos.manuscript_export import MEDIA_TYPES, ExportFormat, Paragraph, render
from researchos.manuscript_format import CITE, RULES, lint_manuscript
from researchos.models import (
    Manuscript,
    ManuscriptVersion,
    Paper,
    PaperBlock,
    PaperVersion,
    ResearchPlan,
    ResearchPlanVersion,
    ResearchQuestion,
    User,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(
    prefix="/projects/{project_id}/research-questions/{question_id}/manuscript",
    tags=["manuscripts"],
)
# A second view: linting is addressed by manuscript id so viewers can check the current
# version without knowing its research-question path.
project_router = APIRouter(prefix="/projects/{project_id}/manuscripts", tags=["manuscripts"])
PRIVATE = "private, no-store"


class ManuscriptFields(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    outline: str = Field(default="", max_length=8000)
    draft: str = Field(default="", max_length=16000)
    plan_version: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    chapters: ManuscriptChapters | None = None


class CitationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    block_id: uuid.UUID


class ManuscriptInput(ManuscriptFields):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_version: int = Field(ge=0, strict=True)
    citations: list[CitationInput] = Field(default_factory=list, max_length=10)

    @field_validator("title", "outline", "draft")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value

    @model_validator(mode="after")
    def check_citations(self) -> Self:
        if not self.outline and not self.draft:
            raise ValueError("outline or draft is required")
        if not self.draft and any(chapter.status == "confirmed" for chapter in self.chapters or []):
            raise ValueError("a draft is required to confirm chapters")
        keys = [item.key for item in self.citations]
        text = self.outline + "\n" + self.draft
        if (
            len(keys) != len(set(keys))
            or set(keys) != set(CITE.findall(text))
            or "[[cite:" in CITE.sub("", text)
        ):
            raise ValueError("each citation key must be valid and have exactly one matching source")
        return self


class CitationOut(CitationInput):
    paper_id: uuid.UUID
    paper_title: str | None
    version_id: uuid.UUID
    parse_job_id: uuid.UUID
    page_no: int
    content_hash: str
    status: EvidenceStatus


class ManuscriptOut(ManuscriptFields, VersionSummary):
    manuscript_id: uuid.UUID
    citations: list[CitationOut]


class ManuscriptPage(BaseModel):
    latest: ManuscriptOut | None
    versions: list[VersionSummary]
    has_more: bool


class DiffOut(BaseModel):
    lines: list[str]
    truncated: bool


def _scope(db: Session, project: uuid.UUID, question: uuid.UUID, *, lock: bool = False):
    query = select(ResearchQuestion.id).where(
        ResearchQuestion.id == question, ResearchQuestion.project_id == project
    )
    if db.scalar(query.with_for_update() if lock else query) is None:
        raise not_found("research question")
    return db.scalar(select(Manuscript).where(Manuscript.question_id == question))


def _version(db: Session, manuscript: Manuscript | None, number: int) -> ManuscriptVersion:
    if manuscript is None:
        raise not_found("manuscript")
    item = db.scalar(
        select(ManuscriptVersion)
        .options(undefer(ManuscriptVersion.content))
        .where(
            ManuscriptVersion.manuscript_id == manuscript.id,
            ManuscriptVersion.version_no == number,
        )
    )
    if item is None:
        raise not_found("manuscript version")
    return item


def _inputs(db: Session, project: uuid.UUID, block_ids: list[uuid.UUID]):
    return {
        block.id: (block, version, paper)
        for block, version, paper in db.execute(
            select(PaperBlock, PaperVersion, Paper)
            .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
            .join(Paper, Paper.id == PaperVersion.paper_id)
            .where(
                PaperBlock.id.in_(block_ids),
                Paper.project_id == project,
                PaperVersion.project_id == project,
                PaperBlock.project_id == project,
            )
        )
    }


def _show(db: Session, project: uuid.UUID, version: ManuscriptVersion) -> ManuscriptOut:
    data = version.content
    saved = data["citations"]
    live = _inputs(db, project, [uuid.UUID(item["block_id"]) for item in saved])
    citations = []
    for item in saved:
        row = live.get(uuid.UUID(item["block_id"]))
        status: EvidenceStatus = "missing"
        if row:
            block, pdf, paper = row
            if (
                block.content_hash == item["content_hash"]
                and str(pdf.id) == item["version_id"]
                and str(block.parse_job_id) == item["parse_job_id"]
                and str(paper.id) == item["paper_id"]
            ):
                if pdf.id != paper.current_version_id:
                    status = "superseded_version"
                elif block.parse_job_id != pdf.current_parse_job_id:
                    status = "superseded_parse"
                else:
                    status = "current"
        citations.append({**item, "status": status})
    return ManuscriptOut.model_validate(
        {
            **data,
            "chapters": saved_chapters(data.get("chapters")),
            "citations": citations,
            "id": version.id,
            "version_no": version.version_no,
            "manuscript_id": version.manuscript_id,
            "created_at": version.created_at,
        }
    )


@router.get("", response_model=ManuscriptPage)
def read_manuscript(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=30),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ManuscriptPage:
    require_project(db, user, project_id)
    manuscript = _scope(db, project_id, question_id)
    response.headers["Cache-Control"] = PRIVATE
    if manuscript is None:
        return ManuscriptPage(latest=None, versions=[], has_more=False)
    versions = list(
        db.scalars(
            select(ManuscriptVersion)
            .where(
                ManuscriptVersion.manuscript_id == manuscript.id,
                ManuscriptVersion.version_no <= manuscript.latest_version,
            )
            .order_by(ManuscriptVersion.version_no.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    )
    return ManuscriptPage(
        latest=_show(db, project_id, _version(db, manuscript, manuscript.latest_version)),
        versions=[VersionSummary.model_validate(row) for row in versions[:limit]],
        has_more=len(versions) > limit,
    )


@router.get("/versions/{number}", response_model=ManuscriptOut)
def read_version(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    response: Response,
    number: int = Path(ge=1, le=2147483647),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ManuscriptOut:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return _show(db, project_id, _version(db, _scope(db, project_id, question_id), number))


@router.get("/versions/{number}/export")
def export_version(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    number: int = Path(ge=1, le=2147483647),
    format: ExportFormat = Query(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    revision = _show(db, project_id, _version(db, _scope(db, project_id, question_id), number))
    subtitle = f"稿件第 {revision.version_no} 版"
    if revision.plan_version is not None:
        subtitle += f" · 研究方案第 {revision.plan_version} 版"
    content: list[Paragraph] = [
        ("Title", revision.title),
        ("Subtitle", subtitle),
        ("Heading1", "大纲"),
        ("Normal", revision.outline or "未填写"),
        ("Heading1", "草稿"),
        ("Normal", revision.draft or "未填写"),
        ("Heading1", "引用来源"),
    ]
    states = {
        "current": "当前",
        "superseded_version": "PDF 已换版",
        "superseded_parse": "PDF 已重新解析",
        "missing": "来源已不可用",
    }
    if not revision.citations:
        content.append(("Normal", "未附证据。"))
    for citation in revision.citations:
        title = citation.paper_title or "未命名文献"
        content.extend([
            ("Normal", f"[[cite:{citation.key}]] · {title} · 第 {citation.page_no} 页"),
            ("Normal", f"核对状态：{states[citation.status]}"),
            ("Normal", f"文献 ID：{citation.paper_id} · PDF 版本：{citation.version_id}"),
            ("Normal", f"解析 ID：{citation.parse_job_id} · 片段 ID：{citation.block_id}"),
            ("Normal", f"原文哈希：{citation.content_hash}"),
        ])
    filename = f"manuscript-{str(revision.manuscript_id)[:8]}-v{number}.{format}"
    db.rollback()
    return Response(
        render(content, format),
        media_type=MEDIA_TYPES[format],
        headers={
            "Cache-Control": PRIVATE,
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/compare", response_model=DiffOut)
def compare(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    response: Response,
    before: int = Query(ge=1, le=2147483647),
    after: int = Query(ge=1, le=2147483647),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DiffOut:
    require_project(db, user, project_id)
    manuscript = _scope(db, project_id, question_id)
    if before == after:
        raise ApiError(422, "same_version", "choose two different manuscript versions")
    left, right = _version(db, manuscript, before).content, _version(db, manuscript, after).content

    def diff():
        for name in ("outline", "draft"):
            yield from unified_diff(
                left[name].splitlines(),
                right[name].splitlines(),
                f"{name}/v{before}",
                f"{name}/v{after}",
                lineterm="",
            )

    lines = list(islice(diff(), 501))
    response.headers["Cache-Control"] = PRIVATE
    return DiffOut(lines=lines[:500], truncated=len(lines) > 500)


@router.put("", response_model=ManuscriptOut)
def append_version(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: ManuscriptInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ManuscriptOut:
    require_writable_project(db, user, project_id)
    manuscript = _scope(db, project_id, question_id, lock=True)
    latest = manuscript.latest_version if manuscript else 0
    if latest != payload.expected_version:
        raise ApiError(409, "version_conflict", "manuscript changed; refresh before saving")
    if (
        payload.plan_version is not None
        and db.scalar(
            select(ResearchPlanVersion.id)
            .join(ResearchPlan, ResearchPlanVersion.plan_id == ResearchPlan.id)
            .where(
                ResearchPlan.question_id == question_id,
                ResearchPlanVersion.version_no == payload.plan_version,
            )
        )
        is None
    ):
        raise not_found("plan version")
    live = _inputs(db, project_id, [item.block_id for item in payload.citations])
    citations = []
    for item in payload.citations:
        row = live.get(item.block_id)
        if (
            row is None
            or row[0].parse_job_id != row[1].current_parse_job_id
            or row[1].id != row[2].current_version_id
        ):
            raise not_found("current citation block")
        block, pdf, paper = row
        citations.append(
            {
                "key": item.key,
                "block_id": str(block.id),
                "paper_id": str(paper.id),
                "paper_title": paper.title,
                "version_id": str(pdf.id),
                "parse_job_id": str(block.parse_job_id),
                "page_no": block.page_no,
                "content_hash": block.content_hash,
            }
        )
    content = payload.model_dump(exclude={"chapters", "citations", "expected_version"})
    content["citations"] = citations
    chapters = payload.chapters
    if chapters is None and manuscript is not None:
        previous = db.scalar(
            select(ManuscriptVersion.content).where(
                ManuscriptVersion.manuscript_id == manuscript.id,
                ManuscriptVersion.version_no == latest,
            )
        )
        if previous is not None:
            chapters = carry_chapters(previous, content)
    if chapters is not None:
        content["chapters"] = [chapter.model_dump() for chapter in chapters]

    if manuscript is None:
        manuscript = Manuscript(question_id=question_id, latest_version=1)
        db.add(manuscript)
        db.flush()
    else:
        manuscript.latest_version = latest + 1
    saved_version = ManuscriptVersion(
        manuscript_id=manuscript.id,
        version_no=latest + 1,
        created_by=user.id,
        content=content,
    )
    db.add(saved_version)
    db.commit()
    db.refresh(saved_version)
    return _show(db, project_id, saved_version)


class FormatFindingOut(BaseModel):
    rule: str
    severity: Literal["info", "warning"]
    path: list[str]
    paragraph_index: int
    excerpt: str
    message: str


class FormatCoverageOut(BaseModel):
    rule: str
    label: str
    status: Literal["ran", "not_checkable"]
    findings: int
    note: str | None


class FormatCheckOut(BaseModel):
    manuscript_id: uuid.UUID
    question_id: uuid.UUID
    version_no: int | None
    available: bool
    reason: str | None
    findings: list[FormatFindingOut]
    total_findings: int
    truncated: bool
    coverage: list[FormatCoverageOut]


def _unavailable_coverage(reason: str) -> list[FormatCoverageOut]:
    return [
        FormatCoverageOut(
            rule=rule, label=label, status="not_checkable", findings=0, note=reason
        )
        for rule, label in RULES
    ]


@project_router.get("/{manuscript_id}/format-check", response_model=FormatCheckOut)
def format_check(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FormatCheckOut:
    """Lint the current version without writing or storing any result."""
    require_project(db, user, project_id)
    manuscript = db.scalar(
        select(Manuscript)
        .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
        .where(Manuscript.id == manuscript_id, ResearchQuestion.project_id == project_id)
    )
    if manuscript is None:
        raise not_found("manuscript")
    response.headers["Cache-Control"] = PRIVATE
    version = db.scalar(
        select(ManuscriptVersion)
        .options(undefer(ManuscriptVersion.content))
        .where(
            ManuscriptVersion.manuscript_id == manuscript.id,
            ManuscriptVersion.version_no == manuscript.latest_version,
        )
    )
    reason = "当前稿件版本不存在"
    if version is None:
        return FormatCheckOut(
            manuscript_id=manuscript.id,
            question_id=manuscript.question_id,
            version_no=None,
            available=False,
            reason=reason,
            findings=[],
            total_findings=0,
            truncated=False,
            coverage=_unavailable_coverage(reason),
        )
    content = version.content if isinstance(version.content, dict) else {}
    chapters = content.get("chapters")
    chapter_rows = chapters if isinstance(chapters, list) else []
    citations = content.get("citations")
    bound_keys: set[str] = set()
    if isinstance(citations, list):
        for citation in citations:
            if isinstance(citation, dict) and isinstance(citation.get("key"), str):
                bound_keys.add(citation["key"])
    result = lint_manuscript(
        title=str(content.get("title") or ""),
        outline=content.get("outline") if isinstance(content.get("outline"), str) else "",
        draft=content.get("draft") if isinstance(content.get("draft"), str) else "",
        chapters=chapter_rows,
        bound_keys=bound_keys,
    )
    return FormatCheckOut(
        manuscript_id=manuscript.id,
        question_id=manuscript.question_id,
        version_no=version.version_no,
        available=True,
        reason=None,
        findings=[
            FormatFindingOut(
                rule=finding.rule,
                severity=finding.severity,
                path=list(finding.path),
                paragraph_index=finding.paragraph_index,
                excerpt=finding.excerpt,
                message=finding.message,
            )
            for finding in result.findings
        ],
        total_findings=result.total_findings,
        truncated=result.truncated,
        coverage=[
            FormatCoverageOut(
                rule=row.rule,
                label=row.label,
                status=row.status,
                findings=row.findings,
                note=row.note,
            )
            for row in result.coverage
        ],
    )
