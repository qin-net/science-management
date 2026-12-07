"""Paper submission and publication outcomes with an append-only status history (WRITE-16).

The status can only change through the transition endpoint; every transition appends a history
row. Details are filled in Chinese, but all names here stay English. Only Crossref-shaped DOI
metadata is ever shown, and only when an explicitly injected connector returns the same DOI.
"""

import uuid
from collections.abc import Callable, Mapping
from datetime import UTC
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.literature.ids import normalize_doi
from researchos.models import (
    Manuscript,
    ManuscriptVersion,
    Project,
    ProjectOutcome,
    ProjectOutcomeHistory,
    ResearchQuestion,
    User,
)
from researchos.schemas import (
    DoiVerificationOut,
    ManuscriptVersionOption,
    ManuscriptVersionOptions,
    OutcomeHistoryOut,
    OutcomeManuscriptOut,
    OutcomeStage,
    ProjectOutcomeCreate,
    ProjectOutcomeOut,
    ProjectOutcomePatch,
    ProjectOutcomesPage,
    ProjectOutcomeTransition,
)
from researchos.security import ROLE_RANK, current_user, require_project

router = APIRouter(prefix="/projects/{project_id}/outcomes", tags=["outcomes"])

LIST_LIMIT = 100
MANUSCRIPT_OPTION_LIMIT = 200
PRIVATE = "private, no-store"

STAGES = (
    "draft",
    "submitted",
    "under_review",
    "revision",
    "accepted",
    "published",
    "withdrawn",
)
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"submitted", "withdrawn"}),
    "submitted": frozenset({"under_review", "revision", "accepted", "withdrawn"}),
    "under_review": frozenset({"revision", "accepted", "withdrawn"}),
    "revision": frozenset({"submitted", "accepted", "withdrawn"}),
    "accepted": frozenset({"published", "withdrawn"}),
    "published": frozenset(),
    "withdrawn": frozenset(),
}
REQUIRED_BY_STAGE: dict[str, tuple[str, ...]] = {
    "submitted": ("submitted_on",),
    "under_review": ("submitted_on",),
    "revision": ("submitted_on", "revised_on"),
    "accepted": ("submitted_on", "accepted_on", "manuscript_version_id"),
    "published": (
        "submitted_on",
        "accepted_on",
        "published_on",
        "manuscript_version_id",
    ),
}
DATE_FIELDS = ("submitted_on", "revised_on", "accepted_on", "published_on")
OPTIONAL_FIELDS = (
    "manuscript_version_id",
    "submitted_on",
    "revised_on",
    "accepted_on",
    "published_on",
    "doi",
    "code_url",
    "data_url",
    "notes",
)
EDIT_FIELDS = ("title", "venue", *OPTIONAL_FIELDS)
CREATE_FIELDS = ("title", "venue", "stage", *OPTIONAL_FIELDS)

# The seam is disabled by default: no process makes an outbound call unless a caller injects a
# connector. A connector returns a mapping that must repeat the exact DOI before anything is
# labelled verified.
DoiLookup = Callable[[str], Mapping[str, Any] | None]
doi_lookup: DoiLookup | None = None
DOI_METADATA_FIELDS = ("title", "container_title", "publisher", "issued")


def _writable(db: Session, user: User, project_id: uuid.UUID) -> tuple[Project, str]:
    project, role = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project, role


def _load(
    db: Session, project_id: uuid.UUID, outcome_id: uuid.UUID, *, lock: bool = False
) -> ProjectOutcome:
    query = select(ProjectOutcome).where(
        ProjectOutcome.id == outcome_id,
        ProjectOutcome.project_id == project_id,
    )
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise not_found("outcome")
    return item


def _normalize_doi(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    normalized = normalize_doi(value)
    if (
        normalized is None
        or len(normalized) > 255
        or any(ord(c) < 32 or ord(c) == 127 for c in normalized)
    ):
        raise ApiError(422, "invalid_doi", "DOI must look like 10.1234/abc")
    return normalized


def _require_manuscript_version(
    db: Session, project_id: uuid.UUID, version_id: uuid.UUID | None
) -> None:
    if version_id is None:
        return
    found = db.scalar(
        select(ManuscriptVersion.id)
        .join(Manuscript, Manuscript.id == ManuscriptVersion.manuscript_id)
        .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
        .where(
            ManuscriptVersion.id == version_id,
            ResearchQuestion.project_id == project_id,
        )
    )
    if found is None:
        raise ApiError(
            422,
            "invalid_manuscript_version",
            "the final manuscript version does not exist in this project",
        )


def _ensure_complete(item: ProjectOutcome, stage: str) -> None:
    missing = [
        name for name in REQUIRED_BY_STAGE.get(stage, ()) if getattr(item, name) is None
    ]
    if missing:
        raise ApiError(
            422,
            "outcome_fields_required",
            "this stage requires more information",
            {"missing": missing},
        )
    values = [getattr(item, name) for name in DATE_FIELDS if getattr(item, name) is not None]
    if values != sorted(values):
        raise ApiError(
            422,
            "invalid_date_order",
            "submitted, revised, accepted and published dates must be in order",
        )


def _apply(item: ProjectOutcome, values: dict[str, Any], fields: tuple[str, ...]) -> list[str]:
    changed: list[str] = []
    for name in fields:
        if name not in values:
            continue
        value = values[name]
        if getattr(item, name) != value:
            setattr(item, name, value)
            changed.append(name)
    return changed


def _event(
    db: Session,
    kind: str,
    project: Project,
    item: ProjectOutcome,
    user: User,
    payload: dict[str, Any],
) -> None:
    # Stages and field names only: never the title, notes, DOI or links.
    events.record(
        db,
        event_type=f"outcome.{kind}",
        object_type="outcome",
        object_id=item.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload=payload,
    )


def _append_history(
    db: Session,
    item: ProjectOutcome,
    *,
    from_stage: str | None,
    actor_id: uuid.UUID,
    reason: str | None,
) -> None:
    db.add(
        ProjectOutcomeHistory(
            outcome_id=item.id,
            from_stage=from_stage,
            to_stage=item.stage,
            actor_id=actor_id,
            reason=reason,
        )
    )


def _manuscript_map(
    db: Session, project_id: uuid.UUID, ids: set[uuid.UUID]
) -> dict[uuid.UUID, OutcomeManuscriptOut]:
    if not ids:
        return {}
    rows = db.execute(
        select(
            ManuscriptVersion.id,
            ManuscriptVersion.manuscript_id,
            ManuscriptVersion.version_no,
            ResearchQuestion.id.label("question_id"),
            ManuscriptVersion.content["title"].as_string().label("title"),
        )
        .join(Manuscript, Manuscript.id == ManuscriptVersion.manuscript_id)
        .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
        .where(
            ManuscriptVersion.id.in_(list(ids)),
            ResearchQuestion.project_id == project_id,
        )
    ).mappings()
    return {
        row["id"]: OutcomeManuscriptOut(
            manuscript_id=row["manuscript_id"],
            question_id=row["question_id"],
            version_no=row["version_no"],
            title=row["title"] or "",
        )
        for row in rows
    }


def _render(
    db: Session,
    project: Project,
    role: str,
    items: list[ProjectOutcome],
) -> list[ProjectOutcomeOut]:
    writable = project.status == "active" and ROLE_RANK[role] >= ROLE_RANK["member"]
    outcome_ids = {item.id for item in items}
    manuscript_ids = {
        item.manuscript_version_id
        for item in items
        if item.manuscript_version_id is not None
    }
    manuscripts = _manuscript_map(db, project.id, manuscript_ids)
    history_rows = (
        list(
            db.scalars(
                select(ProjectOutcomeHistory)
                .where(ProjectOutcomeHistory.outcome_id.in_(list(outcome_ids)))
                .order_by(
                    ProjectOutcomeHistory.created_at,
                    ProjectOutcomeHistory.id,
                )
            )
        )
        if outcome_ids
        else []
    )
    actor_ids = {row.actor_id for row in history_rows}
    names = dict(
        db.execute(
            select(User.id, User.display_name).where(User.id.in_(list(actor_ids)))
        ).all()
    ) if actor_ids else {}
    history: dict[uuid.UUID, list[OutcomeHistoryOut]] = {item_id: [] for item_id in outcome_ids}
    for row in history_rows:
        history[row.outcome_id].append(
            OutcomeHistoryOut(
                id=row.id,
                from_stage=row.from_stage,
                to_stage=row.to_stage,
                actor_id=row.actor_id,
                actor_name=names.get(row.actor_id, ""),
                reason=row.reason,
                created_at=row.created_at.astimezone(UTC),
            )
        )
    return [
        ProjectOutcomeOut(
            id=item.id,
            project_id=item.project_id,
            title=item.title,
            venue=item.venue,
            stage=item.stage,
            manuscript_version_id=item.manuscript_version_id,
            manuscript=(
                manuscripts.get(item.manuscript_version_id)
                if item.manuscript_version_id is not None
                else None
            ),
            submitted_on=item.submitted_on,
            revised_on=item.revised_on,
            accepted_on=item.accepted_on,
            published_on=item.published_on,
            doi=item.doi,
            doi_status="not_registered" if item.doi is None else "unverified",
            code_url=item.code_url,
            data_url=item.data_url,
            notes=item.notes,
            version=item.version,
            created_by=item.created_by,
            updated_by=item.updated_by,
            editable=writable,
            created_at=item.created_at.astimezone(UTC),
            updated_at=item.updated_at.astimezone(UTC),
            history=history.get(item.id, []),
        )
        for item in items
    ]


@router.get("", response_model=ProjectOutcomesPage)
def list_outcomes(
    project_id: uuid.UUID,
    response: Response,
    stage: OutcomeStage | None = Query(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectOutcomesPage:
    project, role = require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = PRIVATE
    query = select(ProjectOutcome).where(ProjectOutcome.project_id == project.id)
    if stage is not None:
        query = query.where(ProjectOutcome.stage == stage)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = list(
        db.scalars(
            query.order_by(
                ProjectOutcome.updated_at.desc(),
                ProjectOutcome.created_at.desc(),
                ProjectOutcome.id,
            ).limit(LIST_LIMIT)
        )
    )
    return ProjectOutcomesPage(
        items=_render(db, project, role, rows),
        total=total,
        truncated=total > len(rows),
    )


@router.get("/manuscript-options", response_model=ManuscriptVersionOptions)
def manuscript_options(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ManuscriptVersionOptions:
    project, _ = require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = PRIVATE
    rows = list(
        db.execute(
            select(
                ManuscriptVersion.id,
                ManuscriptVersion.manuscript_id,
                ManuscriptVersion.version_no,
                ManuscriptVersion.created_at,
                ResearchQuestion.id.label("question_id"),
                ResearchQuestion.question,
                ManuscriptVersion.content["title"].as_string().label("title"),
            )
            .join(Manuscript, Manuscript.id == ManuscriptVersion.manuscript_id)
            .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
            .where(ResearchQuestion.project_id == project.id)
            .order_by(
                ManuscriptVersion.created_at.desc(),
                ManuscriptVersion.id.desc(),
            )
            .limit(MANUSCRIPT_OPTION_LIMIT)
        ).mappings()
    )
    return ManuscriptVersionOptions(
        items=[
            ManuscriptVersionOption(
                id=row["id"],
                manuscript_id=row["manuscript_id"],
                question_id=row["question_id"],
                question=row["question"],
                version_no=row["version_no"],
                title=row["title"] or "",
                created_at=row["created_at"].astimezone(UTC),
            )
            for row in rows
        ],
        total=len(rows),
    )


@router.get("/{outcome_id}/doi-verification", response_model=DoiVerificationOut)
def verify_doi(
    project_id: uuid.UUID,
    outcome_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DoiVerificationOut:
    project, _ = require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = PRIVATE
    item = _load(db, project.id, outcome_id)
    return _verify_doi(item.doi)


def _verify_doi(doi: str | None) -> DoiVerificationOut:
    if doi is None:
        return DoiVerificationOut(
            doi=None,
            status="not_registered",
            source=None,
            metadata=None,
            message="未登记 DOI",
        )
    if doi_lookup is None:
        return DoiVerificationOut(
            doi=doi,
            status="unverified",
            source=None,
            metadata=None,
            message="未核验（默认关闭外部 Crossref 查询）",
        )
    try:
        found = doi_lookup(doi)
    except Exception:  # A connector must never break the page or leak its error.
        return DoiVerificationOut(
            doi=doi,
            status="unverified",
            source=None,
            metadata=None,
            message="未核验（DOI 元数据查询失败）",
        )
    if not isinstance(found, Mapping):
        return DoiVerificationOut(
            doi=doi,
            status="unverified",
            source=None,
            metadata=None,
            message="未核验（连接器没有返回记录）",
        )
    returned = found.get("doi")
    if not isinstance(returned, str) or normalize_doi(returned) != doi:
        return DoiVerificationOut(
            doi=doi,
            status="unverified",
            source=None,
            metadata=None,
            message="未核验（连接器返回的 DOI 与登记不一致）",
        )
    metadata: dict[str, str] = {}
    for name in DOI_METADATA_FIELDS:
        value = found.get(name)
        if isinstance(value, (str, int)) and str(value).strip():
            metadata[name] = str(value).strip()[:500]
    if not metadata:
        return DoiVerificationOut(
            doi=doi,
            status="unverified",
            source=None,
            metadata=None,
            message="未核验（连接器没有返回可用元数据）",
        )
    source = found.get("source")
    return DoiVerificationOut(
        doi=doi,
        status="verified",
        source=str(source)[:100] if isinstance(source, str) and source.strip() else "crossref",
        metadata=metadata,
        message="已核验（元数据仅按连接器返回展示）",
    )


@router.get("/{outcome_id}", response_model=ProjectOutcomeOut)
def read_outcome(
    project_id: uuid.UUID,
    outcome_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectOutcomeOut:
    project, role = require_project(db, user, project_id, "viewer")
    response.headers["Cache-Control"] = PRIVATE
    item = _load(db, project.id, outcome_id)
    return _render(db, project, role, [item])[0]


@router.post("", response_model=ProjectOutcomeOut, status_code=201)
def create_outcome(
    project_id: uuid.UUID,
    payload: ProjectOutcomeCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectOutcomeOut:
    project, role = _writable(db, user, project_id)
    _require_manuscript_version(db, project.id, payload.manuscript_version_id)
    item = ProjectOutcome(
        workspace_id=project.workspace_id,
        project_id=project.id,
        title=payload.title,
        venue=payload.venue,
        stage=payload.stage,
        manuscript_version_id=payload.manuscript_version_id,
        submitted_on=payload.submitted_on,
        revised_on=payload.revised_on,
        accepted_on=payload.accepted_on,
        published_on=payload.published_on,
        doi=_normalize_doi(payload.doi),
        code_url=payload.code_url,
        data_url=payload.data_url,
        notes=payload.notes,
        version=1,
        created_by=user.id,
        updated_by=user.id,
    )
    _ensure_complete(item, item.stage)
    db.add(item)
    db.flush()
    _append_history(db, item, from_stage=None, actor_id=user.id, reason=None)
    sent = sorted(payload.model_fields_set & set(CREATE_FIELDS))
    _event(db, "created", project, item, user, {"stage": item.stage, "changed": sent})
    db.commit()
    db.refresh(item)
    return _render(db, project, role, [item])[0]


@router.patch("/{outcome_id}", response_model=ProjectOutcomeOut)
def edit_outcome(
    project_id: uuid.UUID,
    outcome_id: uuid.UUID,
    payload: ProjectOutcomePatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectOutcomeOut:
    project, role = _writable(db, user, project_id)
    item = _load(db, project.id, outcome_id, lock=True)
    if item.version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the outcome changed since it was loaded",
            {"current_version": item.version},
        )
    values = payload.model_dump(exclude_unset=True)
    values.pop("expected_version", None)
    if "doi" in values:
        values["doi"] = _normalize_doi(values["doi"])
    _require_manuscript_version(db, project.id, values.get("manuscript_version_id"))
    changed = _apply(item, values, EDIT_FIELDS)
    if not changed:
        return _render(db, project, role, [item])[0]
    _ensure_complete(item, item.stage)
    item.version += 1
    item.updated_by = user.id
    _event(db, "updated", project, item, user, {"changed": changed})
    db.commit()
    db.refresh(item)
    return _render(db, project, role, [item])[0]


@router.post("/{outcome_id}/transitions", response_model=ProjectOutcomeOut)
def transition_outcome(
    project_id: uuid.UUID,
    outcome_id: uuid.UUID,
    payload: ProjectOutcomeTransition,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ProjectOutcomeOut:
    project, role = _writable(db, user, project_id)
    item = _load(db, project.id, outcome_id, lock=True)
    if item.version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the outcome changed since it was loaded",
            {"current_version": item.version},
        )
    previous = item.stage
    allowed = ALLOWED_TRANSITIONS[previous]
    if payload.stage not in allowed:
        raise ApiError(
            422,
            "invalid_transition",
            "the requested status change is not allowed",
            {
                "from_stage": previous,
                "to_stage": payload.stage,
                "allowed": sorted(allowed),
            },
        )
    values = payload.model_dump(exclude_unset=True)
    values.pop("expected_version", None)
    values.pop("stage", None)
    values.pop("reason", None)
    if "doi" in values:
        values["doi"] = _normalize_doi(values["doi"])
    _require_manuscript_version(db, project.id, values.get("manuscript_version_id"))
    changed = _apply(item, values, OPTIONAL_FIELDS)
    item.stage = payload.stage
    _ensure_complete(item, item.stage)
    item.version += 1
    item.updated_by = user.id
    _append_history(
        db,
        item,
        from_stage=previous,
        actor_id=user.id,
        reason=payload.reason,
    )
    _event(
        db,
        "transitioned",
        project,
        item,
        user,
        {
            "from_stage": previous,
            "to_stage": item.stage,
            "changed": changed,
        },
    )
    db.commit()
    db.refresh(item)
    return _render(db, project, role, [item])[0]
