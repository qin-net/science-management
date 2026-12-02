"""Retry deletion of unreferenced S3 data without removing another PDF version."""

import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import storage
from researchos.errors import ApiError
from researchos.models import StorageCleanup, utcnow

logger = logging.getLogger(__name__)


def process_one(db: Session) -> bool:
    pending = db.scalar(
        select(StorageCleanup)
        .where(StorageCleanup.next_attempt_at <= utcnow())
        .order_by(StorageCleanup.next_attempt_at, StorageCleanup.key)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if pending is None:
        return False
    try:
        storage.delete(pending.key)
        if storage.delete_tree(storage.version_dir(pending.key)):
            db.delete(pending)
    except ApiError as exc:
        pending.next_attempt_at = utcnow() + timedelta(seconds=30)
        logger.warning("stored paper cleanup will retry (%s)", exc.code)
    db.commit()
    return True
