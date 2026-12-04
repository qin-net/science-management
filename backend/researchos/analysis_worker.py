"""Advance only explicitly opted-in literature runs. Run independently of the PDF worker."""

import logging
import time

from sqlalchemy import func, or_, select
from sqlalchemy.exc import OperationalError

from researchos import literature_analysis as analysis
from researchos import radar_schedule
from researchos.config import get_settings
from researchos.db import session_factory
from researchos.errors import ApiError
from researchos.logs import configure_logging
from researchos.models import AgentExecution, AnalysisCheckpoint, ModelCall, User, utcnow

log = logging.getLogger(__name__)
TERMINAL_ERRORS = {
    "model_not_configured",
    "model_rate_limited",
    "project_archived",
    "forbidden",
    "not_found",
}


def run_once() -> bool:
    with session_factory()() as db:
        candidate = db.execute(
            select(
                AgentExecution.id,
                AgentExecution.project_id,
                AgentExecution.created_by,
                AnalysisCheckpoint.step,
            )
            .join(AnalysisCheckpoint)
            .where(
                AnalysisCheckpoint.automatic.is_(True),
                AgentExecution.status.in_(["queued", "running"]),
                or_(
                    AnalysisCheckpoint.call_id.is_(None), AnalysisCheckpoint.deadline <= func.now()
                ),
                or_(
                    AnalysisCheckpoint.external_deadline.is_(None),
                    AnalysisCheckpoint.external_deadline <= func.now(),
                ),
            )
            .order_by(AgentExecution.created_at, AgentExecution.id)
            .limit(1)
        ).one_or_none()
        if candidate is None:
            return False
        ident, project_id, creator, step = candidate
        actor = db.get_one(User, creator)
        try:
            if not actor.is_active:
                raise ApiError(403, "forbidden", "account is not active")
            analysis.advance(db, actor, project_id, ident, step, automatic=True)
        except ApiError as exc:
            db.rollback()
            if exc.code not in TERMINAL_ERRORS:
                return False
            run, point = analysis.lock_run(db, project_id, ident)
            if run.status not in ("queued", "running") or point.step != step:
                return False
            deadline = point.deadline or point.external_deadline
            if deadline is not None and deadline > utcnow():
                return False
            # A revoked actor must not keep a paid reservation open indefinitely after expiry.
            if point.call_id is not None:
                call = db.get_one(ModelCall, point.call_id)
                call.status = "failed"
                call.error_class = "outcome_unknown"
                call.finished_at = utcnow()
            analysis.end_run(run, point, "failed", exc.code)
            db.commit()
        return True


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    while True:
        worked = False
        try:
            worked = run_once()
        except OperationalError:
            log.warning("analysis database unavailable")
        except Exception as exc:
            # Exception text could contain a question or paper content.
            log.error("analysis worker error: %s", type(exc).__name__)
        try:
            worked = radar_schedule.run_once() or worked
        except OperationalError:
            log.warning("Radar database unavailable")
        except Exception as exc:
            log.error("Radar scheduler error: %s", type(exc).__name__)
        if not worked:
            time.sleep(settings.worker_poll_seconds)


if __name__ == "__main__":
    main()
