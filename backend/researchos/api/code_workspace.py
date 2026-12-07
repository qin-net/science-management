"""Project code workspace: immutable file versions, diffs and a Git patch seam (LAB-06/07/10).

Nothing here executes code or a Git binary. The Git endpoint exports a standard patch that an
external host may apply; model output is grounded against one exact file version and is never
treated as proof that the code is correct.
"""

import uuid
from datetime import UTC

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from researchos import code_workspace as code
from researchos import model
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import CodeFileVersion, Project, User
from researchos.schemas import (
    CodeAssistOut,
    CodeAssistRequest,
    CodeDiffOut,
    CodeFileContent,
    CodeFileCreate,
    CodeFileRestore,
    CodeFileSummary,
    CodeFileTree,
    CodeFileUpdate,
    CodeGitCommit,
    CodeGitCommitPage,
    CodeGitStatus,
    CodeSuggestionOut,
    CodeUsageOut,
    CodeVersionItem,
    CodeVersionPage,
    RawCodeAssist,
)
from researchos.security import current_user, require_project, require_writable_project

router = APIRouter(prefix="/projects/{project_id}/code", tags=["code workspace"])
PRIVATE = "private, no-store"


def _summary(row: CodeFileVersion) -> CodeFileSummary:
    return CodeFileSummary(
        path=row.path,
        language=row.language,
        version=row.version,
        sha256=row.sha256,
        size_bytes=row.size_bytes,
        source_url=row.source_url,
        updated_at=row.created_at.astimezone(UTC),
        updated_by=row.created_by,
    )


def _content(row: CodeFileVersion) -> CodeFileContent:
    return CodeFileContent(
        **_summary(row).model_dump(),
        content=row.content,
        message=row.message,
        change_set_id=row.change_set_id,
        created_at=row.created_at.astimezone(UTC),
    )


def _version_item(row: CodeFileVersion) -> CodeVersionItem:
    return CodeVersionItem(
        version=row.version,
        sha256=row.sha256,
        size_bytes=row.size_bytes,
        message=row.message,
        source_url=row.source_url,
        change_set_id=row.change_set_id,
        created_at=row.created_at.astimezone(UTC),
        created_by=row.created_by,
    )


def _lock_writable_project(db: Session, user: User, project_id: uuid.UUID) -> Project:
    require_writable_project(db, user, project_id)
    project = db.get_one(Project, project_id, with_for_update=True, populate_existing=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project


def _new_version(
    db: Session,
    project_id: uuid.UUID,
    user: User,
    *,
    path: str,
    content: str,
    version: int,
    message: str,
    source_url: str,
    on_conflict: str = "version",
) -> CodeFileVersion:
    # The exact text is stored; sanitising here would change the caller's bytes and hash.
    content = code.stored_text(content)
    row = CodeFileVersion(
        project_id=project_id,
        path=path,
        language=code.language_for(path),
        version=version,
        content=content,
        sha256=code.text_sha256(content),
        size_bytes=code.text_size(content),
        change_set_id=uuid.uuid4(),
        message=code.clean_message(message, f"保存 {path}"),
        source_url=code.clean_source_url(source_url),
        created_by=user.id,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        # The project-row lock serialises normal writers; this is the final guard for a
        # direct/concurrent insert. Report the actual state instead of a generic conflict.
        db.rollback()
        current = code.latest_snapshot(db, project_id, path)
        details = {"current_version": current.version} if current is not None else {}
        if on_conflict == "exists":
            raise ApiError(
                409,
                "code_file_exists",
                "a file already uses this path",
                details,
            ) from None
        raise ApiError(
            409,
            "code_version_conflict",
            "another member saved this file; refresh first",
            details,
        ) from None
    return row


@router.get("/files", response_model=CodeFileTree)
def list_files(
    project_id: uuid.UUID,
    response: Response,
    limit: int = Query(500, ge=1, le=code.MAX_FILES),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeFileTree:
    require_project(db, user, project_id)
    rows, has_more = code.latest_files(db, project_id, limit)
    response.headers["Cache-Control"] = PRIVATE
    return CodeFileTree(
        items=[_summary(row) for row in rows],
        limit=limit,
        has_more=has_more,
    )


@router.get("/files/content", response_model=CodeFileContent)
def read_file(
    project_id: uuid.UUID,
    response: Response,
    path: str = Query(min_length=1, max_length=code.MAX_PATH_CHARS),
    version: int | None = Query(None, ge=1),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeFileContent:
    require_project(db, user, project_id)
    normalized = code.normalize_path(path)
    row = (
        code.latest_snapshot(db, project_id, normalized)
        if version is None
        else code.scoped_snapshot(db, project_id, normalized, version)
    )
    if row is None:
        raise not_found("code file version")
    response.headers["Cache-Control"] = PRIVATE
    return _content(row)


@router.post("/files", response_model=CodeFileContent, status_code=201)
def create_file(
    project_id: uuid.UUID,
    payload: CodeFileCreate,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeFileContent:
    _lock_writable_project(db, user, project_id)
    path = code.normalize_path(payload.path)
    if code.latest_snapshot(db, project_id, path) is not None:
        raise ApiError(409, "code_file_exists", "a file already uses this path")
    if code.file_count(db, project_id) >= code.MAX_FILES:
        raise ApiError(422, "code_file_limit", "this project already has 500 code files")
    row = _new_version(
        db,
        project_id,
        user,
        path=path,
        content=payload.content,
        version=1,
        message=payload.message,
        source_url=payload.source_url,
        on_conflict="exists",
    )
    response.headers["Cache-Control"] = PRIVATE
    return _content(row)


@router.put("/files", response_model=CodeFileContent)
def update_file(
    project_id: uuid.UUID,
    payload: CodeFileUpdate,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeFileContent:
    _lock_writable_project(db, user, project_id)
    path = code.normalize_path(payload.path)
    current = code.latest_snapshot(db, project_id, path)
    if current is None:
        raise not_found("code file")
    if current.version != payload.expected_version:
        raise ApiError(
            409,
            "code_version_conflict",
            "the file changed since it was opened",
            {"current_version": current.version},
        )
    source_url = (
        current.source_url if payload.source_url is None else payload.source_url
    )
    row = _new_version(
        db,
        project_id,
        user,
        path=path,
        content=payload.content,
        version=current.version + 1,
        message=payload.message or f"更新 {path}",
        source_url=source_url,
    )
    response.headers["Cache-Control"] = PRIVATE
    return _content(row)


@router.get("/files/versions", response_model=CodeVersionPage)
def list_versions(
    project_id: uuid.UUID,
    response: Response,
    path: str = Query(min_length=1, max_length=code.MAX_PATH_CHARS),
    limit: int = Query(50, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeVersionPage:
    require_project(db, user, project_id)
    normalized = code.normalize_path(path)
    if code.latest_snapshot(db, project_id, normalized) is None:
        raise not_found("code file")
    rows, has_more = code.versions_for(db, project_id, normalized, limit)
    response.headers["Cache-Control"] = PRIVATE
    return CodeVersionPage(
        path=normalized,
        items=[_version_item(row) for row in rows],
        has_more=has_more,
    )


@router.post("/files/restore", response_model=CodeFileContent)
def restore_file(
    project_id: uuid.UUID,
    payload: CodeFileRestore,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeFileContent:
    _lock_writable_project(db, user, project_id)
    path = code.normalize_path(payload.path)
    current = code.latest_snapshot(db, project_id, path)
    if current is None:
        raise not_found("code file")
    if current.version != payload.expected_version:
        raise ApiError(
            409,
            "code_version_conflict",
            "the file changed since it was opened",
            {"current_version": current.version},
        )
    source = code.scoped_snapshot(db, project_id, path, payload.version)
    if source is None:
        raise not_found("code file version")
    missing = code.missing_version(db, project_id, path, 1, current.version)
    if missing is not None:
        # Restoring across a pruned parent would fabricate a lineage that never happened.
        raise ApiError(
            409,
            "code_parent_missing",
            "the version history has a gap; cannot restore safely",
            {"path": path, "missing_version": missing, "current_version": current.version},
        )
    row = _new_version(
        db,
        project_id,
        user,
        path=path,
        content=source.content,
        version=current.version + 1,
        message=payload.message or f"恢复 {path} 到 v{payload.version}",
        source_url=source.source_url,
    )
    response.headers["Cache-Control"] = PRIVATE
    return _content(row)


@router.get("/diff", response_model=CodeDiffOut)
def diff_versions(
    project_id: uuid.UUID,
    response: Response,
    path: str = Query(min_length=1, max_length=code.MAX_PATH_CHARS),
    from_version: int = Query(ge=1),
    to_version: int = Query(ge=1),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeDiffOut:
    require_project(db, user, project_id)
    normalized = code.normalize_path(path)
    old = code.scoped_snapshot(db, project_id, normalized, from_version)
    new = code.scoped_snapshot(db, project_id, normalized, to_version)
    if old is None or new is None:
        raise not_found("code file version")
    unified, added, removed = code.make_diff(normalized, old, new)
    response.headers["Cache-Control"] = PRIVATE
    if code.DIFF_TRUNCATION_MARKER in unified:
        response.headers["X-ResearchOS-Truncated"] = "true"
    return CodeDiffOut(
        path=normalized,
        from_version=old.version,
        to_version=new.version,
        from_sha256=old.sha256,
        to_sha256=new.sha256,
        unified_diff=unified,
        added_lines=added,
        removed_lines=removed,
    )


@router.get("/git/status", response_model=CodeGitStatus)
def git_status(
    project_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeGitStatus:
    require_project(db, user, project_id)
    commits, _ = code.list_commits(db, project_id, 1)
    latest = commits[0] if commits else None
    response.headers["Cache-Control"] = PRIVATE
    return CodeGitStatus(
        mode="patch_export",
        external_git_configured=False,
        note=(
            "服务端不执行 git 命令；每次保存是一个不可变变更集，可导出标准补丁，"
            "由外部 Git 托管或用户自行应用。"
        ),
        file_count=code.file_count(db, project_id),
        commit_count=code.commit_count(db, project_id),
        latest_commit=latest["commit"] if latest else None,
        latest_commit_at=latest["created_at"].astimezone(UTC) if latest else None,
        source_urls=code.source_urls(db, project_id),
    )


@router.get("/git/commits", response_model=CodeGitCommitPage)
def git_commits(
    project_id: uuid.UUID,
    response: Response,
    limit: int = Query(30, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CodeGitCommitPage:
    require_project(db, user, project_id)
    rows, has_more = code.list_commits(db, project_id, limit)
    response.headers["Cache-Control"] = PRIVATE
    return CodeGitCommitPage(
        items=[
            CodeGitCommit(
                commit=row["commit"],
                change_set_id=row["change_set_id"],
                message=row["message"],
                file_count=row["file_count"],
                created_at=row["created_at"].astimezone(UTC),
                created_by=row["created_by"],
            )
            for row in rows
        ],
        has_more=has_more,
    )


@router.get("/git/commits/{change_set_id}/patch")
def git_patch(
    project_id: uuid.UUID,
    change_set_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_project(db, user, project_id)
    exported = code.patch_for_commit(db, project_id, change_set_id)
    if exported is None:
        raise not_found("code change set")
    patch, commit = exported
    headers = {
        "Cache-Control": PRIVATE,
        "X-Content-Type-Options": "nosniff",
        "X-ResearchOS-Commit": commit,
        "Content-Disposition": f'attachment; filename="code-{change_set_id}.patch"',
    }
    if code.PATCH_TRUNCATION_MARKER in patch:
        headers["X-ResearchOS-Truncated"] = "true"
    return Response(patch, media_type="text/x-diff; charset=utf-8", headers=headers)


@router.post("/assist", response_model=CodeAssistOut)
def assist_code(
    project_id: uuid.UUID,
    payload: CodeAssistRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CodeAssistOut:
    project = require_writable_project(db, user, project_id)
    path = code.normalize_path(payload.path)
    snapshot = (
        code.latest_snapshot(db, project_id, path)
        if payload.version is None
        else code.scoped_snapshot(db, project_id, path, payload.version)
    )
    if snapshot is None:
        raise not_found("code file version")
    instruction = payload.instruction.strip()
    if not instruction:
        raise ApiError(422, "code_instruction_invalid", "describe what the assistant should do")
    prompt = code.build_code_prompt(snapshot, payload.action, instruction)
    if len(prompt) > settings.model_context_chars:
        raise ApiError(
            422,
            "context_too_large",
            "the file is too large for one model request",
            {"characters": len(prompt), "limit": settings.model_context_chars},
        )
    model.require_configured(settings)
    call = model.charge(
        db,
        settings,
        user_id=user.id,
        workspace_id=project.workspace_id,
        project_id=project_id,
        kind="summary",
    )
    try:
        result = model.call(
            settings,
            system=code.CODE_ASSIST_SYSTEM,
            user_message=prompt,
            schema=code.CODE_ASSIST_SCHEMA,
            parse=RawCodeAssist,
        )
        suggestions, proposed, caveats, dropped = code.ground_assist(
            result.answer, snapshot.content, payload.action
        )
    except model.ModelFailure as failure:
        model.finish(db, call, result=None, failure=failure)
        raise failure.error from None
    except ApiError as error:
        model.finish(
            db,
            call,
            result=None,
            failure=model.ModelFailure(error, "bad_output"),
        )
        raise
    output = CodeAssistOut(
        action=payload.action,
        path=snapshot.path,
        version=snapshot.version,
        sha256=snapshot.sha256,
        answerable=result.answer.answerable,
        summary=code.sanitize_text(result.answer.summary).strip()[:4000],
        suggestions=[CodeSuggestionOut(**item) for item in suggestions],
        proposed_content=proposed,
        caveats=[
            "文件内容与模型输出均未在 ResearchOS 中执行。",
            *caveats,
        ][: code.MAX_ASSIST_CAVEATS],
        dropped_evidence=dropped,
        disclaimer=code.CODE_DISCLAIMER,
        model=result.model,
        usage=CodeUsageOut(
            input_tokens=result.input_tokens, output_tokens=result.output_tokens
        ),
    )
    model.finish(db, call, result=result)
    response.headers["Cache-Control"] = PRIVATE
    return output
