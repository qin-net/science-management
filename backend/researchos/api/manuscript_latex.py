"""Versioned LaTeX source, deterministic linting and completion catalogs (WRITE-03/04).

The editor saves immutable source versions per manuscript. Linting is offline and never
executes TeX. Compilation is an explicit adapter seam: because this slice has no sandboxed
compiler adapter, the endpoint reports ``compiler_unavailable`` and returns no PDF. It never
falls back to a local TeX binary, which would be arbitrary code execution.

Completion and template data are real project/catalog data: bibliography keys are read from
the project's persisted ``papers.citation_key`` values (never synthesized here), formulas and
templates come from fixed, tested catalogs.
"""

import uuid
from datetime import datetime
from typing import Literal, cast

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from researchos import events
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.latex_manuscript import (
    MAX_BIBLIOGRAPHY_COMPLETIONS,
    MAX_SOURCE_CHARS,
    MAX_TEMPLATE_PARAMETERS,
    LatexTemplateError,
    build_preamble,
    formula_catalog,
    get_template,
    lint_latex,
    switch_template,
    template_catalog,
    validate_parameters,
)
from researchos.models import (
    Manuscript,
    ManuscriptLatex,
    ManuscriptLatexVersion,
    Paper,
    ResearchQuestion,
    User,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(
    prefix="/projects/{project_id}/research-questions/{question_id}/manuscript/latex",
    tags=["manuscript latex"],
)
PRIVATE = "private, no-store"
COMPILER_UNAVAILABLE = (
    "未配置隔离的 LaTeX 编译器适配器；本切片不执行任意 TeX，也不生成 PDF。"
    "下列 lint 结果是离线、确定性的。"
)
COMPILER_NOT_IMPLEMENTED = (
    "服务器记录了沙箱编译器名称，但本切片没有可执行的隔离适配器；"
    "为避免任意代码执行，不启动本地进程，也不生成 PDF。"
)


class LatexSaveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=0, strict=True)
    source: str = Field(min_length=1, max_length=MAX_SOURCE_CHARS)
    template_id: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9-]+$")
    parameters: dict[str, str] = Field(default_factory=dict)

    @field_validator("source")
    @classmethod
    def valid_source(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("the source is not valid UTF-8 text") from error
        return value

    @field_validator("parameters")
    @classmethod
    def bounded_parameters(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_TEMPLATE_PARAMETERS:
            raise ValueError(f"at most {MAX_TEMPLATE_PARAMETERS} template parameters")
        for name, item in value.items():
            if not name or len(name) > 40 or not item or len(item) > 40:
                raise ValueError("template parameter names and values are bounded")
            if "\x00" in name or "\x00" in item:
                raise ValueError("NUL is not allowed")
        return value


class LatexSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version_no: int
    template_id: str
    created_at: datetime


class LatexVersionOut(LatexSummary):
    manuscript_id: uuid.UUID
    parameters: dict
    source: str


class LatexPage(BaseModel):
    manuscript_id: uuid.UUID | None
    latest: LatexVersionOut | None
    versions: list[LatexSummary]
    has_more: bool


class DraftInput(BaseModel):
    """Either unsaved ``source`` or the number of one saved version, never both."""

    model_config = ConfigDict(extra="forbid")

    source: str | None = Field(default=None, max_length=MAX_SOURCE_CHARS)
    version_no: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    template_id: str | None = Field(default=None, max_length=40)
    parameters: dict[str, str] = Field(default_factory=dict)

    @field_validator("source")
    @classmethod
    def valid_source(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("the source is not valid UTF-8 text") from error
        return value

    @model_validator(mode="after")
    def exactly_one_source(self):
        if (self.source is None) == (self.version_no is None):
            raise ValueError("give either source or version_no, not both")
        return self


class DiagnosticOut(BaseModel):
    rule: str
    severity: Literal["error", "warning"]
    line: int
    column: int
    message: str


class LintOut(BaseModel):
    question_id: uuid.UUID
    manuscript_id: uuid.UUID | None
    version_no: int | None
    diagnostics: list[DiagnosticOut]
    total: int
    truncated: bool


class CompileOut(BaseModel):
    question_id: uuid.UUID
    manuscript_id: uuid.UUID | None
    version_no: int | None
    status: Literal["compiler_unavailable"]
    available: Literal[False]
    configured: bool
    reason: str
    diagnostics: list[DiagnosticOut]
    total: int
    truncated: bool


class BibliographyCompletionOut(BaseModel):
    key: str
    title: str
    authors: list[str]
    year: int | None
    paper_id: uuid.UUID
    insert_text: str


class FormulaOut(BaseModel):
    id: str
    label: str
    description: str
    snippet: str


class TemplateParameterOut(BaseModel):
    name: str
    values: list[str]
    default: str


class TemplateOut(BaseModel):
    id: str
    label: str
    description: str
    document_class: str
    parameters: list[TemplateParameterOut]


class CompletionsOut(BaseModel):
    bibliography: list[BibliographyCompletionOut]
    bibliography_truncated: bool
    formulas: list[FormulaOut]
    templates: list[TemplateOut]


class TemplatePreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: str = Field(min_length=1, max_length=40)
    parameters: dict[str, str] = Field(default_factory=dict)


class TemplateSwitchInput(TemplatePreviewInput):
    from_template: str = Field(min_length=1, max_length=40)


class TemplatePreviewOut(BaseModel):
    template_id: str
    label: str
    parameters: dict[str, str]
    preamble: str


class TemplateSwitchOut(BaseModel):
    from_template: str
    to_template: str
    parameters: dict[str, str]
    preamble: str
    notes: list[str]


def _question(db: Session, project_id: uuid.UUID, question_id: uuid.UUID) -> uuid.UUID:
    """The question must belong to the addressed project; existence does not leak."""
    row = db.scalar(
        select(ResearchQuestion.id).where(
            ResearchQuestion.id == question_id,
            ResearchQuestion.project_id == project_id,
        )
    )
    if row is None:
        raise not_found("research question")
    return row


def _manuscript_id(db: Session, question_id: uuid.UUID) -> uuid.UUID | None:
    return db.scalar(select(Manuscript.id).where(Manuscript.question_id == question_id))


def _family(db: Session, manuscript_id: uuid.UUID, *, lock: bool = False) -> ManuscriptLatex | None:
    query = select(ManuscriptLatex).where(ManuscriptLatex.manuscript_id == manuscript_id)
    return db.scalar(query.with_for_update() if lock else query)


def _saved(
    db: Session, manuscript_id: uuid.UUID, number: int
) -> ManuscriptLatexVersion:
    row = db.scalar(
        select(ManuscriptLatexVersion)
        .options(undefer(ManuscriptLatexVersion.source))
        .where(
            ManuscriptLatexVersion.manuscript_id == manuscript_id,
            ManuscriptLatexVersion.version_no == number,
        )
    )
    if row is None:
        raise not_found("manuscript LaTeX version")
    return row


def _show(row: ManuscriptLatexVersion) -> LatexVersionOut:
    return LatexVersionOut(
        id=row.id,
        manuscript_id=row.manuscript_id,
        version_no=row.version_no,
        template_id=row.template_id,
        parameters=row.parameters or {},
        source=row.source,
        created_at=row.created_at,
    )


def _keys(db: Session, project_id: uuid.UUID) -> set[str]:
    return {
        key
        for key in db.scalars(
            select(Paper.citation_key).where(
                Paper.project_id == project_id,
                Paper.citation_key.is_not(None),
            )
        )
        if key
    }


def _resolve_draft(
    db: Session,
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: DraftInput,
) -> tuple[str, ManuscriptLatexVersion | None]:
    """Return the text to check and the saved row it came from, if any."""
    _question(db, project_id, question_id)
    if payload.source is not None:
        if payload.template_id is not None:
            try:
                validate_parameters(payload.template_id, payload.parameters)
            except LatexTemplateError as error:
                raise ApiError(422, error.code, error.message) from None
        return payload.source, None
    manuscript_id = _manuscript_id(db, question_id)
    if manuscript_id is None:
        raise not_found("manuscript")
    row = _saved(db, manuscript_id, payload.version_no or 1)
    return row.source, row


def _template_error(error: LatexTemplateError) -> ApiError:
    return ApiError(422, error.code, error.message)


@router.get("", response_model=LatexPage)
def read_latex(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=30),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> LatexPage:
    require_project(db, user, project_id)
    _question(db, project_id, question_id)
    response.headers["Cache-Control"] = PRIVATE
    manuscript_id = _manuscript_id(db, question_id)
    if manuscript_id is None:
        return LatexPage(manuscript_id=None, latest=None, versions=[], has_more=False)
    family = _family(db, manuscript_id)
    if family is None:
        return LatexPage(manuscript_id=manuscript_id, latest=None, versions=[], has_more=False)
    versions = list(
        db.scalars(
            select(ManuscriptLatexVersion)
            .where(
                ManuscriptLatexVersion.manuscript_id == manuscript_id,
                ManuscriptLatexVersion.version_no <= family.latest_version,
            )
            .order_by(ManuscriptLatexVersion.version_no.desc())
            .offset(offset)
            .limit(limit + 1)
        )
    )
    return LatexPage(
        manuscript_id=manuscript_id,
        latest=_show(_saved(db, manuscript_id, family.latest_version)),
        versions=[LatexSummary.model_validate(row) for row in versions[:limit]],
        has_more=len(versions) > limit,
    )


@router.get("/versions/{number}", response_model=LatexVersionOut)
def read_latex_version(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    response: Response,
    number: int = Path(ge=1, le=2147483647),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> LatexVersionOut:
    require_project(db, user, project_id)
    _question(db, project_id, question_id)
    response.headers["Cache-Control"] = PRIVATE
    manuscript_id = _manuscript_id(db, question_id)
    if manuscript_id is None:
        raise not_found("manuscript")
    return _show(_saved(db, manuscript_id, number))


@router.put("", response_model=LatexVersionOut)
def save_latex(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: LatexSaveInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> LatexVersionOut:
    project = require_writable_project(db, user, project_id)
    _question(db, project_id, question_id)
    try:
        effective = validate_parameters(payload.template_id, payload.parameters)
    except LatexTemplateError as error:
        raise _template_error(error) from None
    manuscript_id = _manuscript_id(db, question_id)
    if manuscript_id is None:
        raise ApiError(
            422,
            "manuscript_not_saved",
            "save a manuscript draft first; LaTeX versions belong to that manuscript",
        )
    # Lock the manuscript row so two first saves cannot both create the family.
    db.scalar(select(Manuscript.id).where(Manuscript.id == manuscript_id).with_for_update())
    family = _family(db, manuscript_id, lock=True)
    latest = family.latest_version if family else 0
    if latest != payload.expected_version:
        raise ApiError(409, "version_conflict", "LaTeX changed; refresh before saving")
    if family is None:
        family = ManuscriptLatex(manuscript_id=manuscript_id, latest_version=1)
        db.add(family)
        db.flush()
    else:
        family.latest_version = latest + 1
    row = ManuscriptLatexVersion(
        manuscript_id=manuscript_id,
        version_no=latest + 1,
        created_by=user.id,
        template_id=payload.template_id,
        parameters=effective,
        source=payload.source,
    )
    db.add(row)
    events.record(
        db,
        event_type="manuscript.latex_saved",
        object_type="manuscript",
        object_id=manuscript_id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={
            "version": latest + 1,
            "template_id": payload.template_id,
            "source_chars": len(payload.source),
        },
    )
    db.commit()
    db.refresh(row)
    response.headers["Cache-Control"] = PRIVATE
    return _show(row)


@router.get("/completions", response_model=CompletionsOut)
def completions(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CompletionsOut:
    """Only real, persisted project data: no bibliography key is synthesized here."""
    require_project(db, user, project_id)
    _question(db, project_id, question_id)
    response.headers["Cache-Control"] = PRIVATE
    rows = list(
        db.scalars(
            select(Paper)
            .where(
                Paper.project_id == project_id,
                Paper.citation_key.is_not(None),
                Paper.title.is_not(None),
            )
            .order_by(Paper.created_at.asc(), Paper.id.asc())
            .limit(MAX_BIBLIOGRAPHY_COMPLETIONS + 1)
        )
    )
    bibliography: list[BibliographyCompletionOut] = []
    for paper in rows:
        key = (paper.citation_key or "").strip()
        title = (paper.title or "").strip()
        if not key or not title:
            continue
        bibliography.append(
            BibliographyCompletionOut(
                key=key,
                title=title,
                authors=[author for author in paper.authors if author.strip()],
                year=paper.year,
                paper_id=paper.id,
                insert_text=rf"\cite{{{key}}}",
            )
        )
    return CompletionsOut(
        bibliography=bibliography[:MAX_BIBLIOGRAPHY_COMPLETIONS],
        bibliography_truncated=len(rows) > MAX_BIBLIOGRAPHY_COMPLETIONS,
        formulas=cast(list[FormulaOut], formula_catalog()),
        templates=cast(list[TemplateOut], template_catalog()),
    )


@router.post("/lint", response_model=LintOut)
def lint(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: DraftInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> LintOut:
    """Deterministic offline lint of unsaved text or one exact saved version."""
    require_project(db, user, project_id)
    source, row = _resolve_draft(db, project_id, question_id, payload)
    result = lint_latex(source, _keys(db, project_id))
    response.headers["Cache-Control"] = PRIVATE
    return LintOut(
        question_id=question_id,
        manuscript_id=row.manuscript_id if row else _manuscript_id(db, question_id),
        version_no=row.version_no if row else None,
        diagnostics=[DiagnosticOut(**item.as_dict()) for item in result.diagnostics],
        total=len(result.diagnostics),
        truncated=result.truncated,
    )


@router.post("/compile", response_model=CompileOut)
def compile_preview(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: DraftInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CompileOut:
    """Never fakes a PDF: without a sandboxed adapter this is an explicit unavailable state."""
    require_project(db, user, project_id)
    source, row = _resolve_draft(db, project_id, question_id, payload)
    result = lint_latex(source, _keys(db, project_id))
    configured = bool(settings.manuscript_latex_sandbox_compiler.strip())
    response.headers["Cache-Control"] = PRIVATE
    return CompileOut(
        question_id=question_id,
        manuscript_id=row.manuscript_id if row else _manuscript_id(db, question_id),
        version_no=row.version_no if row else None,
        status="compiler_unavailable",
        available=False,
        configured=configured,
        reason=COMPILER_NOT_IMPLEMENTED if configured else COMPILER_UNAVAILABLE,
        diagnostics=[DiagnosticOut(**item.as_dict()) for item in result.diagnostics],
        total=len(result.diagnostics),
        truncated=result.truncated,
    )


@router.post("/templates/preview", response_model=TemplatePreviewOut)
def preview_template(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: TemplatePreviewInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TemplatePreviewOut:
    require_project(db, user, project_id)
    _question(db, project_id, question_id)
    try:
        parameters = validate_parameters(payload.template_id, payload.parameters)
        preamble = build_preamble(payload.template_id, parameters)
    except LatexTemplateError as error:
        raise _template_error(error) from None
    response.headers["Cache-Control"] = PRIVATE
    return TemplatePreviewOut(
        template_id=payload.template_id,
        label=get_template(payload.template_id).label,
        parameters=parameters,
        preamble=preamble,
    )


@router.post("/templates/switch", response_model=TemplateSwitchOut)
def switch_manuscript_template(
    project_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: TemplateSwitchInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TemplateSwitchOut:
    require_project(db, user, project_id)
    _question(db, project_id, question_id)
    try:
        result = switch_template(
            payload.from_template, payload.template_id, payload.parameters
        )
    except LatexTemplateError as error:
        raise _template_error(error) from None
    response.headers["Cache-Control"] = PRIVATE
    return TemplateSwitchOut(
        from_template=result["from_template"],
        to_template=result["to_template"],
        parameters=result["parameters"],
        preamble=result["preamble"],
        notes=result["notes"],
    )
