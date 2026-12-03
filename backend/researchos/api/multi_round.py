"""Research-question-driven bounded multi-round retrieval (LIT-09)."""

import re
import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from researchos.config import get_settings
from researchos.db import get_db
from researchos.errors import ApiError
from researchos.literature import multi_round
from researchos.literature.types import DEFAULT_SOURCES, SOURCES
from researchos.models import User
from researchos.schemas import MultiRoundSearchIn
from researchos.security import current_user, require_writable_project

router = APIRouter(prefix="/projects/{project_id}", tags=["literature"])

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MAX_QUESTION_CHARS = 500


def _invalid(message: str, field: str) -> ApiError:
    return ApiError(422, "validation_error", message, {"fields": [{"loc": field, "msg": message}]})


def _validated(payload: MultiRoundSearchIn) -> dict:
    question = payload.question.strip()
    if not question or len(question) > MAX_QUESTION_CHARS:
        raise _invalid(
            f"question must be 1 to {MAX_QUESTION_CHARS} characters", "question"
        )
    if _CONTROL.search(question):
        raise _invalid("question must not contain control characters", "question")
    sources = list(DEFAULT_SOURCES) if payload.sources is None else payload.sources
    if not sources or len(set(sources)) != len(sources) or not set(sources) <= set(SOURCES):
        raise _invalid("sources must be a non-empty list of distinct known sources", "sources")
    return {
        "question": question,
        "sources": sources,
        "language": payload.language,
        "max_rounds": payload.max_rounds,
        "max_results": payload.max_results,
    }


@router.post("/papers/multi-round-search")
def multi_round_search(
    project_id: uuid.UUID,
    payload: MultiRoundSearchIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    params = _validated(payload)
    project = require_writable_project(db, user, project_id)
    settings = get_settings()
    result = multi_round.search(db, settings, user, project, params)
    response.headers["Cache-Control"] = "private, no-store"
    return result
