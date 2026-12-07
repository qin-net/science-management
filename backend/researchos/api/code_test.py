"""Project test execution: fixed commands, external Runner bridge and TestRun records.

The API never spawns a test process. It binds one immutable code change set to a command
derived from that commit's files, submits a bounded request to an external bridge and
stores what the bridge reports. See specs/code-test-runs.md.
"""

import time
import uuid
from datetime import UTC
from typing import Literal, cast

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from researchos import code_test
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import CodeTestRun, Project, User, utcnow
from researchos.schemas import (
    CodeTestCommandOut,
    CodeTestCommandsOut,
    CodeTestRunOut,
    CodeTestRunPage,
    CodeTestRunRequest,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/code/test", tags=["code tests"])
PRIVATE = "private, no-store"


def _utc(value):
    return value.astimezone(UTC)


def _lock_writable_project(db: Session, user: User, project_id: uuid.UUID) -> Project:
    project = require_writable_project(db, user, project_id)
    locked = db.get_one(Project, project.id, with_for_update=True, populate_existing=True)
    if locked.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return locked


def _failed_cases_note(row: CodeTestRun) -> str | None:
    if row.status in {"failed", "timeout"} and not (row.failed_cases or []):
        return "未能从日志中安全解析出失败用例名称；请展开日志查看，服务端不推断名称。"
    if row.status == "failed" and row.failed_count is None:
        return "日志中没有可安全解析的失败计数，未填写任何推断数字；请查看日志。"
    return None


def _run_out(row: CodeTestRun) -> CodeTestRunOut:
    return CodeTestRunOut(
        id=row.id,
        project_id=row.project_id,
        change_set_id=row.change_set_id,
        commit=row.commit,
        input_file_count=row.input_file_count,
        command=cast('Literal["pytest", "npm_test", "cargo_test", "go_test"]', row.command_label),
        command_text=row.command_text,
        language=row.language,
        timeout_seconds=row.timeout_seconds,
        status=cast(
            'Literal["unavailable", "running", "succeeded", "failed", "timeout", "error"]',
            row.status,
        ),
        runner_name=row.runner_name,
        exit_code=row.exit_code,
        duration_ms=row.duration_ms,
        passed=row.passed_count,
        failed=row.failed_count,
        skipped=row.skipped_count,
        failed_cases=list(row.failed_cases or []),
        log=row.log,
        log_truncated=row.log_truncated,
        log_parsed=row.log_parsed,
        failed_cases_note=_failed_cases_note(row),
        error_code=row.error_code,
        error_message=row.error_message,
        requested_by=row.requested_by,
        created_at=_utc(row.created_at),
        started_at=_utc(row.started_at) if row.started_at else None,
        finished_at=_utc(row.finished_at) if row.finished_at else None,
        caveat=code_test.CAVEAT,
    )


def _finish(row: CodeTestRun, outcome: code_test.CodeTestOutcome, elapsed: int) -> None:
    status = outcome.status
    passed, failed, skipped, parsed_counts = code_test.combined_counts(
        outcome, row.command_label
    )
    cases = code_test.combined_failed_cases(outcome, row.command_label)
    log, truncated = code_test.bound_log(outcome.log)
    row.exit_code = outcome.exit_code
    row.duration_ms = outcome.duration_ms if outcome.duration_ms is not None else elapsed
    row.passed_count = passed
    row.failed_count = failed
    row.skipped_count = skipped
    row.failed_cases = cases
    row.log = log
    row.log_truncated = truncated
    row.log_parsed = parsed_counts or bool(cases)
    if status == "succeeded" and outcome.exit_code not in (None, 0):
        status = "failed"
    row.status = status
    row.error_code = outcome.error_code
    row.error_message = outcome.error_message
    if status == "timeout":
        row.error_code = row.error_code or code_test.TIMEOUT_CODE
        row.error_message = row.error_message or code_test.TIMEOUT_MESSAGE
    elif status == "error":
        row.error_code = row.error_code or code_test.RUNNER_ERROR_CODE
        row.error_message = row.error_message or code_test.RUNNER_ERROR_MESSAGE
    row.finished_at = utcnow()


@router.get("/commands", response_model=CodeTestCommandsOut)
def test_commands(
    project_id: uuid.UUID,
    response: Response,
    change_set_id: uuid.UUID = Query(),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeTestCommandsOut:
    require_project(db, user, project_id)
    rows, commit, _ = code_test.snapshot_at(db, project_id, change_set_id)
    options = code_test.detect_commands([row.path for row in rows])
    response.headers["Cache-Control"] = PRIVATE
    return CodeTestCommandsOut(
        change_set_id=change_set_id,
        commit=commit,
        items=[
            CodeTestCommandOut(
                label=cast(
                    'Literal["pytest", "npm_test", "cargo_test", "go_test"]',
                    option.label,
                ),
                command=option.command,
                language=option.language,
                available=option.available,
                reason=option.reason,
            )
            for option in options
        ],
        default_timeout_seconds=code_test.DEFAULT_TIMEOUT_SECONDS,
        max_timeout_seconds=code_test.MAX_TIMEOUT_SECONDS,
        caveat=code_test.CAVEAT,
    )


@router.post("/runs", response_model=CodeTestRunOut, status_code=201)
def start_run(
    project_id: uuid.UUID,
    payload: CodeTestRunRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CodeTestRunOut:
    _lock_writable_project(db, user, project_id)
    rows, commit, file_count = code_test.snapshot_at(
        db, project_id, payload.change_set_id
    )
    options = code_test.detect_commands([row.path for row in rows])
    chosen = next((option for option in options if option.label == payload.command), None)
    if chosen is None:
        raise ApiError(
            422,
            "code_test_command_invalid",
            "unknown test command label",
        )
    if not chosen.available:
        raise ApiError(
            422,
            "code_test_command_invalid",
            chosen.reason or "this test command is not available for the selected commit",
        )
    files, _ = code_test.snapshot_files(rows)
    row = CodeTestRun(
        project_id=project_id,
        change_set_id=payload.change_set_id,
        commit=commit,
        input_file_count=file_count,
        command_label=payload.command,
        command_text=chosen.command,
        language=chosen.language,
        timeout_seconds=payload.timeout_seconds,
        status="running",
        failed_cases=[],
        log_truncated=False,
        log_parsed=False,
        requested_by=user.id,
        started_at=utcnow(),
    )
    db.add(row)
    # Persist the running state before the bridge call so concurrent readers never see a
    # missing row while a long test runs.
    db.commit()

    adapter = code_test.get_adapter(settings)
    if adapter is None:
        row.status = "unavailable"
        row.error_code = code_test.UNAVAILABLE_CODE
        row.error_message = code_test.UNAVAILABLE_MESSAGE
        row.started_at = None
        row.duration_ms = 0
        row.finished_at = utcnow()
    else:
        row.runner_name = adapter.name
        job = code_test.CodeTestJob(
            project_id=project_id,
            change_set_id=payload.change_set_id,
            commit=commit,
            language=chosen.language,
            command_label=payload.command,
            command_text=chosen.command,
            timeout_seconds=payload.timeout_seconds,
            files=files,
        )
        started = time.monotonic()
        try:
            outcome = adapter.run(job)
        except code_test.CodeTestTimeout:
            outcome = code_test.CodeTestOutcome(status="timeout")
        except code_test.CodeTestRunnerError:
            outcome = code_test.CodeTestOutcome(status="error")
        except Exception:  # noqa: BLE001 - a bridge failure must become a recorded error
            outcome = code_test.CodeTestOutcome(
                status="error",
                error_message="the test runner raised an unexpected error",
            )
        _finish(row, outcome, code_test.elapsed_ms(started))
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return _run_out(row)


@router.get("/runs", response_model=CodeTestRunPage)
def list_runs(
    project_id: uuid.UUID,
    response: Response,
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeTestRunPage:
    require_project(db, user, project_id)
    rows = list(
        db.scalars(
            select(CodeTestRun)
            .where(CodeTestRun.project_id == project_id)
            .order_by(CodeTestRun.created_at.desc(), CodeTestRun.id.desc())
            .limit(limit + 1)
        )
    )
    response.headers["Cache-Control"] = PRIVATE
    return CodeTestRunPage(
        items=[_run_out(row) for row in rows[:limit]],
        has_more=len(rows) > limit,
    )


@router.get("/runs/{run_id}", response_model=CodeTestRunOut)
def get_run(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeTestRunOut:
    require_project(db, user, project_id)
    row = db.scalar(
        select(CodeTestRun).where(
            CodeTestRun.id == run_id, CodeTestRun.project_id == project_id
        )
    )
    if row is None:
        raise not_found("code test run")
    response.headers["Cache-Control"] = PRIVATE
    return _run_out(row)
