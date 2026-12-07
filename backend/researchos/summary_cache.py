"""Versioned result persistence and fenced, short-lived generation ownership."""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from researchos import model
from researchos.errors import ApiError
from researchos.models import PaperSummaryCache, PaperSummaryLease, utcnow


def in_progress() -> ApiError:
    return ApiError(409, "summary_in_progress", "a summary is being generated; try again shortly")


def reserve(db: Session, key: str, version_id: uuid.UUID, timeout: float) -> uuid.UUID:
    """Commit before contacting the model, without keeping a database transaction open."""
    token = uuid.uuid4()
    claim = insert(PaperSummaryLease).values(
        key=key,
        paper_version_id=version_id,
        token=token,
        expires_at=func.clock_timestamp() + timedelta(seconds=timeout + 30),
    )
    owned = db.scalar(
        claim.on_conflict_do_update(
            index_elements=[PaperSummaryLease.key],
            set_={"token": claim.excluded.token, "expires_at": claim.excluded.expires_at},
            where=PaperSummaryLease.expires_at <= func.clock_timestamp(),
        ).returning(PaperSummaryLease.token)
    )
    db.commit()
    if owned is None:
        raise in_progress()
    return owned


def get(db: Session, key: str) -> PaperSummaryCache | None:
    """A cached result, including the chunk-level entries the same table also holds."""
    return db.get(PaperSummaryCache, key, populate_existing=True)


def _upsert(
    db: Session,
    key: str,
    version_id: uuid.UUID,
    result: model.ModelResult[model.RawAnswer],
    generated_at: datetime,
) -> None:
    statement = insert(PaperSummaryCache).values(
        key=key,
        paper_version_id=version_id,
        answer=result.answer.model_dump(mode="json"),
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        generated_at=generated_at,
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[PaperSummaryCache.key],
            set_={
                "answer": statement.excluded.answer,
                "model": statement.excluded.model,
                "input_tokens": statement.excluded.input_tokens,
                "output_tokens": statement.excluded.output_tokens,
                "generated_at": statement.excluded.generated_at,
            },
        )
    )


def store(
    db: Session,
    key: str,
    version_id: uuid.UUID,
    result: model.ModelResult[model.RawAnswer],
) -> datetime:
    """Persist one successful chunk. No lease: the caller's whole-summary lease serializes it,
    and an idempotent upsert makes a race harmless. Committed so later chunks can fail without
    discarding this result."""
    generated_at = utcnow()
    _upsert(db, key, version_id, result, generated_at)
    db.commit()
    return generated_at


def publish(
    db: Session,
    key: str,
    version_id: uuid.UUID,
    token: uuid.UUID,
    result: model.ModelResult[model.RawAnswer],
) -> datetime:
    # Fence publication against an expired owner while holding only a short transaction.
    owner = db.scalar(
        select(PaperSummaryLease.token)
        .where(
            PaperSummaryLease.key == key,
            PaperSummaryLease.token == token,
            PaperSummaryLease.expires_at > func.clock_timestamp(),
        )
        .with_for_update()
    )
    if owner is None:
        raise in_progress()
    generated_at = utcnow()
    _upsert(db, key, version_id, result, generated_at)
    db.commit()
    return generated_at


def release(db: Session, key: str, token: uuid.UUID) -> None:
    # On failure an interrupted write might have left the request transaction unusable.
    db.rollback()
    db.execute(
        delete(PaperSummaryLease).where(
            PaperSummaryLease.key == key, PaperSummaryLease.token == token
        )
    )
    db.commit()
