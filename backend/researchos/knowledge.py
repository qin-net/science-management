"""On-device embedding and scoped pgvector retrieval for PDF text (specs/044)."""

import logging
import threading
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from researchos.errors import ApiError
from researchos.literature.ranking import _load, _vectors
from researchos.models import PaperBlock, PaperChunk, PaperIndex, PaperVersion

DIMENSIONS = 384
WINDOW_CHARS = 1000
OVERLAP_CHARS = 80
TOKEN_LIMIT = 512
PASSAGE_PREFIX = "passage: "
_worker_slot = threading.BoundedSemaphore(1)
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Hit:
    block: PaperBlock
    start: int
    end: int
    similarity: float


def _encoder(model_dir: str):
    try:
        return _load(model_dir, TOKEN_LIMIT, memory_arena=False)
    except Exception as error:
        raise RuntimeError("the local embedding runtime could not load") from error


def passages(model_dir: str, text: str) -> Iterator[tuple[int, int, str]]:
    tokenizer, _, _ = _encoder(model_dir)
    start = 0
    while start < len(text):
        end = min(start + WINDOW_CHARS, len(text))
        encoded = tokenizer.encode(PASSAGE_PREFIX + text[start:end])
        if encoded.overflowing:
            end = start + max(end for _, end in encoded.offsets) - len(PASSAGE_PREFIX)
            if end <= start:
                raise ValueError("tokenizer produced an empty passage")
        excerpt = text[start:end]
        if excerpt.strip():
            yield start, end, PASSAGE_PREFIX + excerpt
        if end == len(text):
            break
        # Keep some text on both sides of a boundary so split phrases can still match.
        start = max(start + 1, end - OVERLAP_CHARS)


def embed(model_dir: str, texts: list[str]) -> list[list[float]]:
    import numpy as np

    tokenizer, padding, model = _encoder(model_dir)
    try:
        vectors = _vectors(tokenizer, padding, model, texts)
    except Exception as error:
        raise RuntimeError("local embedding inference failed") from error
    if (
        vectors.shape != (len(texts), DIMENSIONS)
        or not np.isfinite(vectors).all()
        or np.any(np.linalg.norm(vectors, axis=1) == 0)
    ):
        raise ValueError("invalid private embedding")
    return vectors.tolist()


def retrieve(
    db: Session,
    project_id: uuid.UUID,
    versions: list[PaperVersion],
    model_dir: str,
    question: str,
    limit: int,
) -> list[Hit]:
    if not model_dir:
        raise ApiError(503, "retrieval_disabled", "private full-text retrieval is disabled")
    scope = [
        (version.id, job) for version in versions if (job := version.current_parse_job_id)
    ]
    index_rows = db.execute(
        select(PaperIndex.parse_job_id, PaperIndex.status).where(
            PaperIndex.parse_job_id.in_(job for _, job in scope)
        )
    )
    indexes = {job_id: status for job_id, status in index_rows}
    unready = {
        str(version_id): indexes.get(job_id, "pending")
        for version_id, job_id in scope
        if indexes.get(job_id) != "ready"
    }
    if unready:
        raise ApiError(
            409, "retrieval_not_ready", "some paper versions are not indexed", {"versions": unready}
        )
    if not scope:
        return []
    if not _worker_slot.acquire(blocking=False):
        raise ApiError(503, "retrieval_busy", "the local embedding model is busy")
    try:
        vector = embed(model_dir, ["query: " + question])[0]
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        log.warning("private retrieval unavailable (%s)", type(error).__name__)
        raise ApiError(503, "retrieval_unavailable", "the local embedding model failed") from None
    finally:
        _worker_slot.release()
    ready = (
        select(func.count())
        .select_from(PaperVersion)
        .join(PaperIndex, PaperIndex.parse_job_id == PaperVersion.current_parse_job_id)
        .where(
            PaperVersion.project_id == project_id,
            PaperIndex.status == "ready",
            tuple_(PaperVersion.id, PaperVersion.current_parse_job_id).in_(scope),
        )
        .correlate(None)
        .scalar_subquery()
    )
    distance = PaperChunk.embedding.cosine_distance(vector)
    rows = db.execute(
        select(PaperBlock, PaperChunk.start_char, PaperChunk.end_char, distance)
        .join(PaperChunk, PaperChunk.block_id == PaperBlock.id)
        .join(PaperVersion, PaperVersion.id == PaperBlock.paper_version_id)
        .where(
            PaperBlock.project_id == project_id,
            PaperVersion.project_id == project_id,
            PaperChunk.parse_job_id == PaperBlock.parse_job_id,
            PaperBlock.parse_job_id == PaperVersion.current_parse_job_id,
            tuple_(PaperBlock.paper_version_id, PaperBlock.parse_job_id).in_(scope),
            ready == len(scope),
        )
        .order_by(distance, PaperChunk.block_id, PaperChunk.start_char)
        .limit(limit)
    ).all()
    if not rows:
        raise ApiError(409, "retrieval_not_ready", "the selected parse changed or has no text")
    return [
        Hit(block, start, end, max(-1.0, min(1.0, 1.0 - cosine_distance)))
        for block, start, end, cosine_distance in rows
    ]
