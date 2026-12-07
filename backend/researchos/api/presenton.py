"""Generate editable meeting decks through Presenton (MEET-03/AUDIT-04).

The endpoint submits ResearchOS slide content, polls the real self-hosted API, downloads the
PPTX, verifies it with the existing OOXML reader, and stores the bytes privately with a
SHA-256. When Presenton is not configured the endpoint answers 503; a failed upstream
generation is an error and no artifact is stored.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import events, meeting_ppt, presenton
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import GeneratedPresentation, Project, User, utcnow
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/presentations", tags=["presentations"])
PRIVATE = "private, no-store"
PPTX_MEDIA = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
MAX_SLIDES = 60
MAX_SLIDE_BODY = 8_000
MAX_CONTENT_CHARS = 200_000


def _clean(value: str) -> str:
    if "\x00" in value:
        raise ValueError("NUL is not allowed")
    value.encode("utf-8")
    return value


class SlideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=MAX_SLIDE_BODY)

    @field_validator("title", "body")
    @classmethod
    def valid_text(cls, value: str) -> str:
        return _clean(value)


class GenerateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=300)
    slides: list[SlideIn] = Field(default_factory=list, max_length=MAX_SLIDES)
    markdown: str = Field(default="", max_length=MAX_CONTENT_CHARS)
    n_slides: int | None = Field(default=None, ge=1, le=40)
    template: str | None = Field(default=None, min_length=1, max_length=64)
    language: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("title", "markdown", "template", "language")
    @classmethod
    def valid_text(cls, value: str | None) -> str | None:
        return _clean(value) if isinstance(value, str) else value

    def content(self) -> str:
        if bool(self.slides) == bool(self.markdown.strip()):
            raise ValueError("provide either slides or markdown, not both or neither")
        if self.slides:
            lines: list[str] = []
            if self.title.strip():
                lines.append(f"# {self.title.strip()}")
            for slide in self.slides:
                if slide.title.strip():
                    lines.append(f"## {slide.title.strip()}")
                lines.append(slide.body)
            value = "\n\n".join(lines).strip()
        else:
            value = self.markdown.strip()
            if self.title.strip() and not value.startswith("#"):
                value = f"# {self.title.strip()}\n\n{value}"
        if len(value) > MAX_CONTENT_CHARS:
            raise ValueError(f"slide content exceeds {MAX_CONTENT_CHARS} characters")
        return value


class PresentationOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    provider: str
    title: str
    template: str
    language: str
    sha256: str
    size_bytes: int
    slide_count: int
    created_at: datetime
    download_path: str


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _lock_writable_project(db: Session, user: User, project_id: uuid.UUID) -> Project:
    project = require_writable_project(db, user, project_id)
    locked = db.get_one(Project, project.id, with_for_update=True, populate_existing=True)
    if locked.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return locked


def _require_client(settings: Settings) -> presenton.PresentonClient:
    client = presenton.client(settings)
    if client is None:
        raise ApiError(
            503,
            "presenton_unavailable",
            "Presenton is not configured; no presentation was generated",
        )
    return client


def _out(row: GeneratedPresentation) -> PresentationOut:
    return PresentationOut(
        id=row.id,
        project_id=row.project_id,
        provider=row.provider,
        title=row.title,
        template=row.template,
        language=row.language,
        sha256=row.sha256,
        size_bytes=row.size_bytes,
        slide_count=row.slide_count,
        created_at=_utc(row.created_at),
        download_path=(
            f"/api/v1/projects/{row.project_id}/presentations/{row.id}/file"
        ),
    )


def _presentation(
    db: Session, project_id: uuid.UUID, presentation_id: uuid.UUID
) -> GeneratedPresentation:
    row = db.scalar(
        select(GeneratedPresentation).where(
            GeneratedPresentation.id == presentation_id,
            GeneratedPresentation.project_id == project_id,
        )
    )
    if row is None:
        raise not_found("presentation")
    return row


@router.post("/generate", response_model=PresentationOut, status_code=201)
def generate(
    project_id: uuid.UUID,
    payload: GenerateInput,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PresentationOut:
    project = _lock_writable_project(db, user, project_id)
    client = _require_client(settings)
    try:
        content = payload.content()
    except ValueError as exc:
        raise ApiError(422, "invalid_presentation_content", str(exc)) from exc
    if not content.strip():
        raise ApiError(422, "invalid_presentation_content", "the slide content is empty")
    template = payload.template or settings.presenton_template
    language = payload.language or settings.presenton_language
    n_slides = payload.n_slides or (len(payload.slides) or settings.presenton_default_slides)
    try:
        with client:
            _presentation_id, data = client.generate_and_wait(
                content,
                n_slides=n_slides,
                language=language,
                template=template,
                poll_seconds=settings.presenton_poll_seconds,
                max_wait_seconds=settings.presenton_max_wait_seconds,
                max_retries=settings.presenton_max_retries,
            )
    except presenton.PresentonError as error:
        status = 503 if error.code in {"presenton_unavailable", "presenton_timeout"} else 502
        raise ApiError(status, error.code, error.message, {"provider": "presenton"}) from error
    try:
        slides = meeting_ppt.parse_presentation(data, "pptx")
    except meeting_ppt.PresentationError as error:
        raise ApiError(
            502,
            "presenton_invalid_pptx",
            "Presenton returned bytes that are not a readable editable deck",
            {"reason": error.code},
        ) from error
    row = GeneratedPresentation(
        project_id=project_id,
        created_by=user.id,
        provider="presenton",
        title=payload.title.strip()[:300],
        template=template[:64],
        language=language[:64],
        source_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        slide_count=len(slides),
        content=data,
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    # EXTRA-04 expression dimension counts ``meeting.pptx`` events. Record one in the same
    # transaction as the stored deck so the generated-file activity is auditable.
    events.record(
        db,
        event_type="meeting.pptx",
        object_type="generated_presentation",
        object_id=row.id,
        workspace_id=project.workspace_id,
        project_id=project_id,
        actor_id=user.id,
        payload={"title": row.title, "slide_count": row.slide_count},
    )
    result = _out(row)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return result


@router.get("", response_model=list[PresentationOut])
def list_presentations(
    project_id: uuid.UUID,
    response: Response,
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[PresentationOut]:
    require_project(db, user, project_id)
    rows = db.scalars(
        select(GeneratedPresentation)
        .where(GeneratedPresentation.project_id == project_id)
        .order_by(GeneratedPresentation.created_at.desc(), GeneratedPresentation.id.desc())
        .limit(limit)
    )
    response.headers["Cache-Control"] = PRIVATE
    return [_out(row) for row in rows]


@router.get("/{presentation_id}", response_model=PresentationOut)
def get_presentation(
    project_id: uuid.UUID,
    presentation_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PresentationOut:
    require_project(db, user, project_id)
    response.headers["Cache-Control"] = PRIVATE
    return _out(_presentation(db, project_id, presentation_id))


@router.get("/{presentation_id}/file")
def download_presentation(
    project_id: uuid.UUID,
    presentation_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    row = _presentation(db, project_id, presentation_id)
    filename = f"meeting-{row.created_at.astimezone(UTC).date().isoformat()}.pptx"
    return Response(
        row.content,
        media_type=PPTX_MEDIA,
        headers={
            "Cache-Control": PRIVATE,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
