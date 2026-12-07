"""Build the local index for existing and new PDF parses.

Run with python -m researchos.knowledge_worker using the API's model directory.
"""

import argparse
import json
import logging
import tempfile
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta
from itertools import batched
from typing import TextIO, cast

from sqlalchemy import func, insert, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from researchos import knowledge
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.logs import configure_logging
from researchos.models import PaperBlock, PaperChunk, PaperIndex, PaperVersion, utcnow

# One builder in each database, independent of the normal PDF parser leases.
ADVISORY_LOCK = 2044267844
BATCH_SIZE = 8
MAX_CHARS = 2_000_000
MAX_CHUNKS = 8000
log = logging.getLogger(__name__)


class IndexTooLarge(Exception):
    pass


def _passages(
    db: Session, parse_job_id: uuid.UUID, model_dir: str
) -> Iterator[tuple[uuid.UUID, int, int, str]]:
    rows = db.execute(
        select(PaperBlock.id, PaperBlock.text)
        .where(PaperBlock.parse_job_id == parse_job_id)
        .order_by(PaperBlock.seq)
        .execution_options(yield_per=24)
    )
    for block_id, text in rows:
        for start, end, text_for_embedding in knowledge.passages(model_dir, text):
            yield block_id, start, end, text_for_embedding


def _build(db: Session, parse_job_id: uuid.UUID, model_dir: str, spool: TextIO) -> None:
    total = db.scalar(
        select(func.sum(func.char_length(PaperBlock.text))).where(
            PaperBlock.parse_job_id == parse_job_id
        )
    )
    if total and total > MAX_CHARS:
        raise IndexTooLarge
    count = 0
    for batch in batched(_passages(db, parse_job_id, model_dir), BATCH_SIZE):
        count += len(batch)
        if count > MAX_CHUNKS:
            raise IndexTooLarge
        embeddings = knowledge.embed(model_dir, [text for _, _, _, text in batch])
        for (block_id, start, end, _), embedding in zip(batch, embeddings, strict=True):
            spool.write(json.dumps([str(block_id), start, end, embedding]) + "\n")


def _publish(db: Session, parse_job_id: uuid.UUID, spool: TextIO) -> None:
    db.flush()
    spool.seek(0)
    for batch in batched(map(json.loads, spool), BATCH_SIZE):
        db.execute(
            insert(PaperChunk),
            [
                {
                    "parse_job_id": parse_job_id,
                    "block_id": uuid.UUID(block_id),
                    "start_char": start,
                    "end_char": end,
                    "embedding": vector,
                }
                for block_id, start, end, vector in batch
            ],
        )


def index_one(db: Session, model_dir: str) -> bool:
    with db.begin():
        if not db.scalar(select(func.pg_try_advisory_xact_lock(ADVISORY_LOCK))):
            return False
        parse_job_id = db.scalar(
            select(PaperVersion.current_parse_job_id)
            .outerjoin(PaperIndex, PaperIndex.parse_job_id == PaperVersion.current_parse_job_id)
            .where(
                PaperVersion.current_parse_job_id.is_not(None),
                or_(
                    PaperIndex.parse_job_id.is_(None),
                    (PaperIndex.status == "retry") & (PaperIndex.next_attempt_at <= utcnow()),
                ),
            )
            .order_by(PaperVersion.created_at, PaperVersion.id)
            .limit(1)
        )
        if parse_job_id is None:
            return False
        # Encoding can take minutes. Spool bounded batches before taking source FK locks.
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as spool:
            status = "ready"
            try:
                _build(db, parse_job_id, model_dir, cast("TextIO", spool))
            except IndexTooLarge:
                status = "too_large"
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                log.warning("paper indexing failed (%s)", type(error).__name__)
                status = "retry"
            current = db.scalar(
                select(PaperVersion.id).where(PaperVersion.current_parse_job_id == parse_job_id)
            )
            if current is None:
                return True
            state = db.get(PaperIndex, parse_job_id)
            if state is None:
                state = PaperIndex(parse_job_id=parse_job_id, attempts=0)
                db.add(state)
            state.attempts += 1
            state.status = status
            state.next_attempt_at = None
            if status == "retry":
                delay = 30 * 2 ** min(state.attempts, 7)
                state.next_attempt_at = utcnow() + timedelta(seconds=delay)
            elif status == "ready":
                _publish(db, parse_job_id, cast("TextIO", spool))
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drain", action="store_true", help="index what is due, then exit")
    args = parser.parse_args()
    settings = get_settings()
    configure_logging(settings.log_level)
    if not settings.private_embedding_model_dir:
        raise SystemExit("set PRIVATE_EMBEDDING_MODEL_DIR before running the index worker")
    sessions = session_factory()
    try:
        while True:
            try:
                with sessions() as db:
                    worked = index_one(db, settings.private_embedding_model_dir)
            except (IntegrityError, OperationalError) as error:
                # A concurrent deletion can invalidate source FKs; the transaction rolls back.
                log.warning("paper indexing database operation failed (%s)", type(error).__name__)
                if args.drain:
                    raise SystemExit(1) from None
                worked = False
            if not worked:
                if args.drain:
                    return
                time.sleep(settings.worker_poll_seconds)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
