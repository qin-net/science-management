"""A project's fixed wording for terms, used when translating (specs/014)."""

import csv
import io
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import GlossaryTerm, Project, User, utcnow
from researchos.schemas import GlossaryPage, GlossaryTermCreate, GlossaryTermOut, GlossaryTermPatch
from researchos.security import current_user, require_project

router = APIRouter(prefix="/projects/{project_id}", tags=["glossary"])

MAX_TERMS = 500
# Bulk import is bounded so one request cannot hold the project row for long. 1000 rows is the
# full glossary for both languages; content is measured as UTF-8 bytes after decoding.
IMPORT_MAX_ROWS = 1000
IMPORT_MAX_BYTES = 1024 * 1024
# A check response names at most this many terms per list; counts say how many matched overall.
CHECK_MAX_TERMS = 200
CHECK_MAX_CHARS = 200_000

CSV_HEADER = ("language", "source", "target")


class GlossaryExportTerm(BaseModel):
    language: str
    source: str
    target: str


class GlossaryImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["csv", "json"]
    content: str


class GlossaryImportResult(BaseModel):
    created: int
    updated: int
    unchanged: int
    total: int


class GlossaryCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=CHECK_MAX_CHARS)
    target_language: Literal["zh", "en"]


class GlossaryCheckResult(BaseModel):
    used: list[str]
    missing: list[str]
    used_total: int
    missing_total: int
    truncated: bool


def _writable_project(db: Session, user: User, project_id: uuid.UUID) -> Project:
    project, _ = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project


def _load(db: Session, project_id: uuid.UUID, term_id: uuid.UUID) -> GlossaryTerm:
    term = db.scalar(
        select(GlossaryTerm)
        .where(GlossaryTerm.id == term_id, GlossaryTerm.project_id == project_id)
        .with_for_update()
    )
    if term is None:
        raise not_found("term")
    return term


def _event(db: Session, kind: str, project: Project, term: GlossaryTerm, user: User) -> None:
    # No wording in the event, as with the other activity events.
    events.record(
        db,
        event_type=f"glossary.{kind}",
        object_type="glossary_term",
        object_id=term.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload={"language": term.language},
    )


@router.get("/glossary", response_model=GlossaryPage)
def list_terms(
    project_id: uuid.UUID,
    language: Literal["zh", "en"] = Query(default="zh"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GlossaryPage:
    project, _ = require_project(db, user, project_id)
    rows = list(
        db.scalars(
            select(GlossaryTerm)
            .where(GlossaryTerm.project_id == project.id, GlossaryTerm.language == language)
            .order_by(GlossaryTerm.source_key)
        )
    )
    return GlossaryPage(
        items=[GlossaryTermOut.model_validate(row, from_attributes=True) for row in rows],
        total=len(rows),
    )


@router.post("/glossary", response_model=GlossaryTermOut, status_code=201)
def create_term(
    project_id: uuid.UUID,
    payload: GlossaryTermCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GlossaryTerm:
    # The row lock makes the count below safe against concurrent additions.
    project = _writable_project(db, user, project_id)
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    count = db.scalar(
        select(func.count())
        .select_from(GlossaryTerm)
        .where(GlossaryTerm.project_id == project.id, GlossaryTerm.language == payload.language)
    )
    if (count or 0) >= MAX_TERMS:
        raise ApiError(422, "glossary_full", "this glossary is full", {"limit": MAX_TERMS})
    term_id = db.scalar(
        insert(GlossaryTerm)
        .values(
            workspace_id=project.workspace_id,
            project_id=project.id,
            language=payload.language,
            source=payload.source,
            source_key=payload.source.casefold(),
            target=payload.target,
            created_by=user.id,
        )
        .on_conflict_do_nothing(constraint="uq_glossary_project_language_source")
        .returning(GlossaryTerm.id)
    )
    if term_id is None:
        raise ApiError(409, "term_exists", "this term is already in the glossary")
    term = db.get_one(GlossaryTerm, term_id)
    _event(db, "created", project, term, user)
    db.commit()
    return term


@router.patch("/glossary/{term_id}", response_model=GlossaryTermOut)
def update_term(
    project_id: uuid.UUID,
    term_id: uuid.UUID,
    payload: GlossaryTermPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GlossaryTerm:
    project = _writable_project(db, user, project_id)
    term = _load(db, project.id, term_id)
    term.target = payload.target
    term.updated_at = utcnow()
    _event(db, "updated", project, term, user)
    db.commit()
    db.refresh(term)
    return term


@router.delete("/glossary/{term_id}", status_code=204)
def delete_term(
    project_id: uuid.UUID,
    term_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    project = _writable_project(db, user, project_id)
    term = _load(db, project.id, term_id)
    _event(db, "deleted", project, term, user)
    db.delete(term)
    db.commit()
    return Response(status_code=204)


def _invalid_file(message: str, **details: object) -> ApiError:
    return ApiError(422, "invalid_glossary_file", message, details or None)


def _csv_rows(content: str) -> list[tuple[int, object, object, object]]:
    reader = csv.reader(io.StringIO(content, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        raise _invalid_file("the file is empty") from None
    names = [cell.strip().casefold().lstrip("﻿") for cell in header]
    if len(names) != len(CSV_HEADER) or set(names) != set(CSV_HEADER):
        raise _invalid_file("the header must name language, source and target exactly once")
    index = {name: position for position, name in enumerate(names)}
    rows: list[tuple[int, object, object, object]] = []
    for row in reader:
        line = reader.line_num
        if not row:  # a completely blank physical line is not a row
            continue
        if len(row) != len(names):
            raise ApiError(
                422,
                "invalid_glossary_row",
                f"the row at line {line} has the wrong number of columns",
                {"row": line},
            )
        rows.append((line, row[index["language"]], row[index["source"]], row[index["target"]]))
    return rows


def _json_rows(content: str) -> list[tuple[int, object, object, object]]:
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise _invalid_file("the file is not valid JSON") from exc
    if isinstance(data, dict):
        for key in ("items", "terms", "glossary"):
            value = data.get(key)
            if isinstance(value, list):
                data = value
                break
    if not isinstance(data, list):
        raise _invalid_file("the document must be a list of terms")
    rows: list[tuple[int, object, object, object]] = []
    for number, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            raise ApiError(
                422, "invalid_glossary_row", f"row {number} is not an object", {"row": number}
            )
        rows.append((number, item.get("language"), item.get("source"), item.get("target")))
    return rows


def _validate_row(
    line: int, language: object, source: object, target: object
) -> tuple[str, str, str]:
    if not (isinstance(language, str) and isinstance(source, str) and isinstance(target, str)):
        raise ApiError(
            422, "invalid_glossary_row", f"row {line} must have text fields", {"row": line}
        )
    try:
        term = GlossaryTermCreate.model_validate(
            {"language": language, "source": source, "target": target}
        )
    except ValidationError as exc:
        raise ApiError(
            422, "invalid_glossary_row", f"row {line} is invalid", {"row": line}
        ) from exc
    return term.language, term.source, term.target


@router.get("/glossary/export")
def export_terms(
    project_id: uuid.UUID,
    format: Literal["csv", "json"] = Query(default="csv"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Export every term in the project, for one person to edit and re-import."""
    project, _ = require_project(db, user, project_id)
    rows = list(
        db.scalars(
            select(GlossaryTerm)
            .where(GlossaryTerm.project_id == project.id)
            .order_by(GlossaryTerm.language, GlossaryTerm.source_key, GlossaryTerm.source)
        )
    )
    items = [
        GlossaryExportTerm(language=row.language, source=row.source, target=row.target)
        for row in rows
    ]
    if format == "csv":
        output = io.StringIO(newline="")
        # Explicit LF and csv.writer quoting keep commas, quotes, newlines and CJK intact.
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(CSV_HEADER)
        for item in items:
            writer.writerow([item.language, item.source, item.target])
        body = output.getvalue()
        media_type, filename = "text/csv; charset=utf-8", "glossary.csv"
    else:
        body = json.dumps(
            [item.model_dump() for item in items], ensure_ascii=False, separators=(",", ":")
        )
        media_type, filename = "application/json; charset=utf-8", "glossary.json"
    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/glossary/import", response_model=GlossaryImportResult)
def import_terms(
    project_id: uuid.UUID,
    payload: GlossaryImportRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GlossaryImportResult:
    """Upsert terms by case-insensitive (source, target language).

    The whole file is validated before anything is written: a bad row, an in-file duplicate or
    an exceed limit rejects the request instead of dropping or partially applying rows.
    """
    project = _writable_project(db, user, project_id)
    if len(payload.content.encode("utf-8")) > IMPORT_MAX_BYTES:
        raise ApiError(
            422,
            "glossary_file_too_large",
            f"the file may not exceed {IMPORT_MAX_BYTES} bytes",
            {"limit": IMPORT_MAX_BYTES},
        )
    raw = _csv_rows(payload.content) if payload.format == "csv" else _json_rows(payload.content)
    if len(raw) > IMPORT_MAX_ROWS:
        raise ApiError(
            422,
            "glossary_too_many_rows",
            f"a file may not contain more than {IMPORT_MAX_ROWS} rows",
            {"limit": IMPORT_MAX_ROWS, "rows": len(raw)},
        )
    parsed = [
        (line, *_validate_row(line, language, source, target))
        for line, language, source, target in raw
    ]
    seen: dict[tuple[str, str], int] = {}
    for line, language, source, _target in parsed:
        key = (language, source.casefold())
        first = seen.get(key)
        if first is not None:
            raise ApiError(
                422,
                "duplicate_term_in_file",
                f"rows {first} and {line} name the same term",
                {"row": line, "first_row": first},
            )
        seen[key] = line

    # Serialize with ordinary creates so the per-language count below stays accurate.
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    languages = {language for _, language, _, _ in parsed}
    existing: dict[tuple[str, str], GlossaryTerm] = {}
    if languages:
        existing = {
            (term.language, term.source_key): term
            for term in db.scalars(
                select(GlossaryTerm).where(
                    GlossaryTerm.project_id == project.id,
                    GlossaryTerm.language.in_(languages),
                )
            )
        }
    added: dict[str, int] = {}
    for _, language, source, _target in parsed:
        if (language, source.casefold()) not in existing:
            added[language] = added.get(language, 0) + 1
    if added:
        counts = dict(
            db.execute(
                select(GlossaryTerm.language, func.count())
                .where(GlossaryTerm.project_id == project.id)
                .group_by(GlossaryTerm.language)
            ).all()
        )
        for language, count in added.items():
            if counts.get(language, 0) + count > MAX_TERMS:
                raise ApiError(
                    422,
                    "glossary_full",
                    f"the {language} glossary would exceed its limit",
                    {"limit": MAX_TERMS, "language": language},
                )

    created = updated = unchanged = 0
    for _, language, source, target in parsed:
        key = (language, source.casefold())
        term = existing.get(key)
        if term is None:
            term = GlossaryTerm(
                workspace_id=project.workspace_id,
                project_id=project.id,
                language=language,
                source=source,
                source_key=source.casefold(),
                target=target,
                created_by=user.id,
            )
            db.add(term)
            existing[key] = term
            created += 1
        elif term.target != target:
            term.target = target
            term.updated_at = utcnow()
            updated += 1
        else:
            unchanged += 1
    if created or updated:
        # One event for one bulk operation; like the other glossary events it names no wording.
        events.record(
            db,
            event_type="glossary.imported",
            object_type="project",
            object_id=project.id,
            workspace_id=project.workspace_id,
            project_id=project.id,
            actor_id=user.id,
            payload={"created": created, "updated": updated, "unchanged": unchanged},
        )
    db.commit()
    return GlossaryImportResult(
        created=created, updated=updated, unchanged=unchanged, total=len(parsed)
    )


@router.post("/glossary/check", response_model=GlossaryCheckResult)
def check_terms(
    project_id: uuid.UUID,
    payload: GlossaryCheckRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> GlossaryCheckResult:
    """Report which project terms occur in some text.

    Matching is case-insensitive substring (CJK has no word boundaries): `net` matches
    `network`. Order is the same as the glossary list, and each list is bounded.
    """
    project, _ = require_project(db, user, project_id)
    folded = payload.text.casefold()
    rows = list(
        db.scalars(
            select(GlossaryTerm)
            .where(
                GlossaryTerm.project_id == project.id,
                GlossaryTerm.language == payload.target_language,
            )
            .order_by(GlossaryTerm.source_key, GlossaryTerm.source)
        )
    )
    used = [row.source for row in rows if row.source_key in folded]
    missing = [row.source for row in rows if row.source_key not in folded]
    return GlossaryCheckResult(
        used=used[:CHECK_MAX_TERMS],
        missing=missing[:CHECK_MAX_TERMS],
        used_total=len(used),
        missing_total=len(missing),
        truncated=len(used) > CHECK_MAX_TERMS or len(missing) > CHECK_MAX_TERMS,
    )
