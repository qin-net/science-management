"""Version-scoped manuscript comments and Yjs collaboration rooms (WRITE-02).

The server never merges Yjs state. It validates authorization, bounds and base64
envelopes, then broadcasts and stores opaque bytes. Comments are anchored to exact
code-point ranges of one immutable manuscript version and re-checked server-side.
"""

import asyncio
import base64
import binascii
import hashlib
import json
import threading
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Response, WebSocket, WebSocketDisconnect
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, undefer

from researchos.config import get_settings
from researchos.db import get_db, session_factory
from researchos.errors import ApiError, not_found
from researchos.models import (
    AuthSession,
    Manuscript,
    ManuscriptCollabEvent,
    ManuscriptCollabSnapshot,
    ManuscriptComment,
    ManuscriptCommentThread,
    ManuscriptVersion,
    ResearchQuestion,
    User,
    utcnow,
)
from researchos.schemas import (
    CollabEventIn,
    CollabEventOut,
    CollabPollOut,
    CollabSnapshotIn,
    CollabSnapshotOut,
    CollabSnapshotPage,
    CollabStatusOut,
    ManuscriptCommentOut,
    ManuscriptCommentPatch,
    ManuscriptReplyCreate,
    ManuscriptThreadCreate,
    ManuscriptThreadOut,
    ManuscriptThreadPage,
    ManuscriptThreadPatch,
)
from researchos.security import (
    COOKIE_NAME,
    ROLE_RANK,
    current_user,
    require_project,
    require_writable_project,
    token_hash,
)

router = APIRouter(
    prefix="/projects/{project_id}/manuscripts/{manuscript_id}", tags=["write-collab"]
)
ws_router = APIRouter()

PRIVATE = "private, no-store"
MAX_COMMENT_BODY = 5000
MAX_QUOTE = 2000
MAX_THREADS = 500
MAX_REPLIES = 200
MAX_COLLAB_BYTES = 256 * 1024
MAX_SNAPSHOT_BYTES = 1024 * 1024
MAX_WS_FRAME = 512 * 1024
MAX_EVENTS = 2000
HTTP_RATE_LIMIT = 120
HTTP_RATE_WINDOW = 60.0
WS_RATE_LIMIT = 120
WS_RATE_WINDOW = 10.0

COMMENT_FIELDS = ("title", "outline", "draft")


class _RateLimiter:
    """Per-user fixed window for HTTP writes; the WS loop keeps its own deque."""

    def __init__(self) -> None:
        self._seen: dict[tuple[uuid.UUID, str], deque[float]] = {}
        self._lock = threading.Lock()

    def allow(
        self,
        user_id: uuid.UUID,
        action: str,
        limit: int = HTTP_RATE_LIMIT,
        window: float = HTTP_RATE_WINDOW,
    ) -> bool:
        now = time.monotonic()
        with self._lock:
            queue = self._seen.setdefault((user_id, action), deque())
            while queue and queue[0] <= now - window:
                queue.popleft()
            if len(queue) >= limit:
                return False
            queue.append(now)
            return True


_limit = _RateLimiter()
_rooms: dict[str, set[WebSocket]] = {}
# A plain lock is safe for these short dict/set operations and avoids binding to one event loop
# when the test client opens several WebSocket sessions on different loops.
_rooms_lock = threading.Lock()


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = PRIVATE


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _decode_base64(value: str, limit: int, code: str) -> bytes:
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise ApiError(422, "invalid_message", "data must be valid base64") from exc
    if not raw:
        raise ApiError(422, "invalid_message", "data must not be empty")
    if len(raw) > limit:
        raise ApiError(413, code, "payload is larger than the allowed size")
    return raw


def _encode_base64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _bounded(
    user_id: uuid.UUID, action: str, limit: int = HTTP_RATE_LIMIT, window: float = HTTP_RATE_WINDOW
) -> None:
    if not _limit.allow(user_id, action, limit, window):
        raise ApiError(429, "collab_rate_limited", "too many collaboration writes; retry later")


def _manuscript(db: Session, project_id: uuid.UUID, manuscript_id: uuid.UUID) -> Manuscript:
    row = db.scalar(
        select(Manuscript)
        .join(ResearchQuestion, ResearchQuestion.id == Manuscript.question_id)
        .where(Manuscript.id == manuscript_id, ResearchQuestion.project_id == project_id)
    )
    if row is None:
        raise not_found("manuscript")
    return row


def _version(
    db: Session, manuscript_id: uuid.UUID, version_no: int, *, lock: bool = False
) -> ManuscriptVersion:
    query = (
        select(ManuscriptVersion)
        .options(undefer(ManuscriptVersion.content))
        .where(
            ManuscriptVersion.manuscript_id == manuscript_id,
            ManuscriptVersion.version_no == version_no,
        )
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise not_found("manuscript version")
    return row


def _thread(
    db: Session,
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    thread_id: uuid.UUID,
    *,
    lock: bool = False,
) -> ManuscriptCommentThread:
    query = select(ManuscriptCommentThread).where(
        ManuscriptCommentThread.id == thread_id,
        ManuscriptCommentThread.project_id == project_id,
        ManuscriptCommentThread.manuscript_id == manuscript_id,
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise not_found("comment thread")
    return row


def _comment_out(row: ManuscriptComment, author_name: str) -> ManuscriptCommentOut:
    return ManuscriptCommentOut(
        id=row.id,
        thread_id=row.thread_id,
        author_id=row.author_id,
        author_name=author_name,
        body=row.body,
        version=row.version,
        created_at=row.created_at,
        edited_at=row.edited_at,
    )


def _thread_payload(
    db: Session, rows: list[ManuscriptCommentThread]
) -> list[ManuscriptThreadOut]:
    if not rows:
        return []
    creator_ids = {row.created_by for row in rows}
    names = dict(
        db.execute(select(User.id, User.display_name).where(User.id.in_(creator_ids))).all()
    )
    comments: dict[uuid.UUID, list[tuple[ManuscriptComment, str]]] = {
        row.id: [] for row in rows
    }
    for comment, author_name in db.execute(
        select(ManuscriptComment, User.display_name)
        .join(User, User.id == ManuscriptComment.author_id)
        .where(ManuscriptComment.thread_id.in_([row.id for row in rows]))
        .order_by(ManuscriptComment.created_at, ManuscriptComment.id)
    ):
        comments[comment.thread_id].append((comment, author_name))
    out = []
    for row in rows:
        out.append(
            ManuscriptThreadOut(
                id=row.id,
                manuscript_id=row.manuscript_id,
                version_no=row.version_no,
                field=row.field,  # type: ignore[arg-type]
                start=row.start_offset,
                end=row.end_offset,
                quote=row.quote,
                status=row.status,  # type: ignore[arg-type]
                version=row.version,
                created_by=row.created_by,
                created_by_name=names.get(row.created_by, ""),
                created_at=row.created_at,
                updated_at=row.updated_at,
                resolved_by=row.resolved_by,
                resolved_at=row.resolved_at,
                comments=[_comment_out(item, name) for item, name in comments[row.id]],
            )
        )
    return out


def _check_anchor(
    version: ManuscriptVersion, field: str, start: int, end: int, quote: str
) -> str:
    content = version.content if isinstance(version.content, dict) else {}
    text = _text(content.get(field))
    if field not in COMMENT_FIELDS or start >= end or end > len(text):
        raise ApiError(422, "invalid_anchor_quote", "the range is outside this version")
    found = text[start:end]
    if found != quote:
        raise ApiError(
            422,
            "invalid_anchor_quote",
            "the quote does not match the selected range in this version",
        )
    return found


# --- comments ---------------------------------------------------------------------------------


@router.get("/comments", response_model=ManuscriptThreadPage)
def list_threads(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    response: Response,
    version_no: int | None = Query(default=None, ge=1, le=2147483647),
    status: Literal["open", "resolved"] | None = Query(default=None),
    field: Literal["title", "outline", "draft"] | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ManuscriptThreadPage:
    require_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    query = select(ManuscriptCommentThread).where(
        ManuscriptCommentThread.project_id == project_id,
        ManuscriptCommentThread.manuscript_id == manuscript_id,
    )
    if version_no is not None:
        query = query.where(ManuscriptCommentThread.version_no == version_no)
    if status is not None:
        query = query.where(ManuscriptCommentThread.status == status)
    if field is not None:
        query = query.where(ManuscriptCommentThread.field == field)
    rows = list(
        db.scalars(
            query.order_by(
                ManuscriptCommentThread.created_at.desc(), ManuscriptCommentThread.id.desc()
            ).limit(limit)
        )
    )
    _private(response)
    return ManuscriptThreadPage(items=_thread_payload(db, rows), total=len(rows))


@router.post("/comments", response_model=ManuscriptThreadOut, status_code=201)
def create_thread(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    payload: ManuscriptThreadCreate,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ManuscriptThreadOut:
    require_writable_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    version = _version(db, manuscript_id, payload.version_no)
    quote = _check_anchor(version, payload.field, payload.start, payload.end, payload.quote)
    # Serialize thread creation per manuscript so the hard cap cannot be raced past.
    db.execute(select(Manuscript.id).where(Manuscript.id == manuscript_id).with_for_update())
    count = db.scalar(
        select(func.count())
        .select_from(ManuscriptCommentThread)
        .where(ManuscriptCommentThread.manuscript_id == manuscript_id)
    )
    if (count or 0) >= MAX_THREADS:
        raise ApiError(409, "comment_limit", "this manuscript has too many comment threads")
    now = utcnow()
    thread = ManuscriptCommentThread(
        project_id=project_id,
        manuscript_id=manuscript_id,
        version_no=payload.version_no,
        field=payload.field,
        start_offset=payload.start,
        end_offset=payload.end,
        quote=quote,
        status="open",
        version=1,
        created_by=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(thread)
    db.flush()
    db.add(
        ManuscriptComment(
            thread_id=thread.id,
            project_id=project_id,
            author_id=user.id,
            body=payload.body,
            version=1,
            created_at=now,
        )
    )
    db.commit()
    _private(response)
    return _thread_payload(db, [thread])[0]


@router.post("/comments/{thread_id}/replies", response_model=ManuscriptCommentOut, status_code=201)
def create_reply(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    thread_id: uuid.UUID,
    payload: ManuscriptReplyCreate,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ManuscriptCommentOut:
    require_writable_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    thread = _thread(db, project_id, manuscript_id, thread_id, lock=True)
    if thread.status == "resolved":
        raise ApiError(409, "comment_thread_resolved", "reopen the thread before replying")
    count = db.scalar(
        select(func.count())
        .select_from(ManuscriptComment)
        .where(ManuscriptComment.thread_id == thread.id)
    )
    if (count or 0) >= MAX_REPLIES:
        raise ApiError(409, "reply_limit", "this thread has too many replies")
    row = ManuscriptComment(
        thread_id=thread.id,
        project_id=project_id,
        author_id=user.id,
        body=payload.body,
        version=1,
        created_at=utcnow(),
    )
    db.add(row)
    db.commit()
    _private(response)
    return _comment_out(row, user.display_name)


@router.patch("/comments/{thread_id}", response_model=ManuscriptThreadOut)
def update_thread(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    thread_id: uuid.UUID,
    payload: ManuscriptThreadPatch,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ManuscriptThreadOut:
    require_writable_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    thread = _thread(db, project_id, manuscript_id, thread_id, lock=True)
    if thread.version != payload.expected_version:
        raise ApiError(409, "version_conflict", "this thread changed; reload it")
    now = utcnow()
    thread.status = payload.status
    thread.version += 1
    thread.updated_at = now
    if payload.status == "resolved":
        thread.resolved_by = user.id
        thread.resolved_at = now
    else:
        thread.resolved_by = None
        thread.resolved_at = None
    db.commit()
    _private(response)
    return _thread_payload(db, [thread])[0]


@router.patch("/comments/{thread_id}/comments/{comment_id}", response_model=ManuscriptCommentOut)
def edit_comment(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    thread_id: uuid.UUID,
    comment_id: uuid.UUID,
    payload: ManuscriptCommentPatch,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ManuscriptCommentOut:
    require_writable_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    _thread(db, project_id, manuscript_id, thread_id)
    row = db.scalar(
        select(ManuscriptComment)
        .where(
            ManuscriptComment.id == comment_id,
            ManuscriptComment.thread_id == thread_id,
            ManuscriptComment.project_id == project_id,
        )
        .with_for_update()
    )
    if row is None:
        raise not_found("comment")
    if row.author_id != user.id:
        raise ApiError(403, "comment_not_author", "only the author can edit this comment")
    if row.version != payload.expected_version:
        raise ApiError(409, "version_conflict", "this comment changed; reload it")
    row.body = payload.body
    row.version += 1
    row.edited_at = utcnow()
    db.commit()
    _private(response)
    return _comment_out(row, user.display_name)


# --- collaboration events ---------------------------------------------------------------------


def _event_payload(row: ManuscriptCollabEvent, actor_name: str) -> dict:
    # JSON-safe primitives: the same payload is sent through HTTP and WebSocket.
    return {
        "seq": row.seq,
        "kind": row.kind,
        "actor_id": str(row.actor_id),
        "actor_name": actor_name,
        "data": _encode_base64(row.payload),
        "created_at": row.created_at.isoformat(),
    }


def _cursor(db: Session, manuscript_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.max(ManuscriptCollabEvent.seq)).where(
                ManuscriptCollabEvent.manuscript_id == manuscript_id
            )
        )
        or 0
    )


def _latest_snapshot(db: Session, manuscript_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.max(ManuscriptCollabSnapshot.version_no)).where(
                ManuscriptCollabSnapshot.manuscript_id == manuscript_id
            )
        )
        or 0
    )


def _record_event(
    db: Session,
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    user_id: uuid.UUID,
    user_name: str,
    kind: str,
    raw: bytes,
) -> dict:
    # The manuscript row is the per-room mutex for the sequence number.
    db.execute(select(Manuscript.id).where(Manuscript.id == manuscript_id).with_for_update())
    seq = _cursor(db, manuscript_id) + 1
    now = utcnow()
    row = ManuscriptCollabEvent(
        project_id=project_id,
        manuscript_id=manuscript_id,
        seq=seq,
        kind=kind,
        actor_id=user_id,
        size_bytes=len(raw),
        payload=raw,
        created_at=now,
    )
    db.add(row)
    db.flush()
    db.execute(
        delete(ManuscriptCollabEvent).where(
            ManuscriptCollabEvent.manuscript_id == manuscript_id,
            ManuscriptCollabEvent.seq <= seq - MAX_EVENTS,
        )
    )
    db.commit()
    return {
        "seq": seq,
        "kind": kind,
        "actor_id": str(user_id),
        "actor_name": user_name,
        "data": _encode_base64(raw),
        "created_at": now.isoformat(),
    }


def _read_events(
    db: Session, manuscript_id: uuid.UUID, after: int, limit: int
) -> tuple[list[dict], int, bool, bool]:
    minimum = db.scalar(
        select(func.min(ManuscriptCollabEvent.seq)).where(
            ManuscriptCollabEvent.manuscript_id == manuscript_id
        )
    )
    truncated = after > 0 and minimum is not None and after < minimum - 1
    rows = list(
        db.execute(
            select(ManuscriptCollabEvent, User.display_name)
            .options(undefer(ManuscriptCollabEvent.payload))
            .join(User, User.id == ManuscriptCollabEvent.actor_id)
            .where(
                ManuscriptCollabEvent.manuscript_id == manuscript_id,
                ManuscriptCollabEvent.seq > after,
            )
            .order_by(ManuscriptCollabEvent.seq)
            .limit(limit + 1)
        ).all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    events = [_event_payload(row, name) for row, name in rows]
    cursor = events[-1]["seq"] if events else after
    return events, cursor, has_more, truncated


@router.get("/collab", response_model=CollabStatusOut)
def collab_status(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CollabStatusOut:
    require_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    _private(response)
    base = f"/api/v1/projects/{project_id}/manuscripts/{manuscript_id}/collab"
    return CollabStatusOut(
        transport="websocket+poll",
        websocket_path=f"{base}/ws",
        poll_path=f"{base}/events",
        cursor=_cursor(db, manuscript_id),
        snapshot_version=_latest_snapshot(db, manuscript_id),
    )


@router.get("/collab/events", response_model=CollabPollOut)
def poll_events(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    response: Response,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CollabPollOut:
    require_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    events, cursor, has_more, truncated = _read_events(db, manuscript_id, after, limit)
    _private(response)
    return CollabPollOut(
        transport="poll",
        events=[CollabEventOut(**event) for event in events],
        cursor=cursor,
        has_more=has_more,
        truncated=truncated,
    )


@router.post("/collab/events", response_model=CollabEventOut, status_code=201)
def post_event(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    payload: CollabEventIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CollabEventOut:
    require_writable_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    _bounded(user.id, payload.kind)
    raw = _decode_base64(payload.data, MAX_COLLAB_BYTES, "collab_update_too_large")
    event = _record_event(
        db, project_id, manuscript_id, user.id, user.display_name, payload.kind, raw
    )
    _private(response)
    return CollabEventOut(**event)


# --- collaboration snapshots ------------------------------------------------------------------


def _snapshot_out(
    row: ManuscriptCollabSnapshot, author_name: str, data: str | None = None
) -> CollabSnapshotOut:
    return CollabSnapshotOut(
        version_no=row.version_no,
        manuscript_id=row.manuscript_id,
        sha256=row.sha256,
        size_bytes=row.size_bytes,
        created_by=row.created_by,
        created_by_name=author_name,
        created_at=row.created_at,
        data=data,
    )


def _snapshot(db: Session, manuscript_id: uuid.UUID, version_no: int) -> ManuscriptCollabSnapshot:
    row = db.scalar(
        select(ManuscriptCollabSnapshot)
        .options(undefer(ManuscriptCollabSnapshot.content))
        .where(
            ManuscriptCollabSnapshot.manuscript_id == manuscript_id,
            ManuscriptCollabSnapshot.version_no == version_no,
        )
    )
    if row is None:
        raise not_found("collaboration snapshot")
    return row


@router.get("/collab/snapshots", response_model=CollabSnapshotPage)
def list_snapshots(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CollabSnapshotPage:
    require_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    rows = list(
        db.execute(
            select(ManuscriptCollabSnapshot, User.display_name)
            .join(User, User.id == ManuscriptCollabSnapshot.created_by)
            .where(ManuscriptCollabSnapshot.manuscript_id == manuscript_id)
            .order_by(ManuscriptCollabSnapshot.version_no.desc())
            .limit(100)
        ).all()
    )
    _private(response)
    return CollabSnapshotPage(
        items=[_snapshot_out(row, name) for row, name in rows],
        latest_version=_latest_snapshot(db, manuscript_id),
    )


@router.get("/collab/snapshots/{version_no}", response_model=CollabSnapshotOut)
def read_snapshot(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    version_no: int,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CollabSnapshotOut:
    require_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    row = _snapshot(db, manuscript_id, version_no)
    author = db.get(User, row.created_by)
    _private(response)
    return _snapshot_out(row, author.display_name if author else "", _encode_base64(row.content))


@router.post("/collab/snapshots", response_model=CollabSnapshotOut, status_code=201)
def create_snapshot(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    payload: CollabSnapshotIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CollabSnapshotOut:
    require_writable_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    _bounded(user.id, "snapshot")
    raw = _decode_base64(payload.data, MAX_SNAPSHOT_BYTES, "collab_snapshot_too_large")
    db.execute(select(Manuscript.id).where(Manuscript.id == manuscript_id).with_for_update())
    version_no = _latest_snapshot(db, manuscript_id) + 1
    row = ManuscriptCollabSnapshot(
        project_id=project_id,
        manuscript_id=manuscript_id,
        version_no=version_no,
        created_by=user.id,
        created_at=utcnow(),
        sha256=hashlib.sha256(raw).hexdigest(),
        size_bytes=len(raw),
        content=raw,
    )
    db.add(row)
    db.commit()
    _private(response)
    return _snapshot_out(row, user.display_name)


@router.post("/collab/snapshots/{version_no}/restore", response_model=CollabSnapshotOut, status_code=201)
def restore_snapshot(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    version_no: int,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CollabSnapshotOut:
    require_writable_project(db, user, project_id)
    _manuscript(db, project_id, manuscript_id)
    _bounded(user.id, "snapshot")
    source = _snapshot(db, manuscript_id, version_no)
    db.execute(select(Manuscript.id).where(Manuscript.id == manuscript_id).with_for_update())
    next_version = _latest_snapshot(db, manuscript_id) + 1
    row = ManuscriptCollabSnapshot(
        project_id=project_id,
        manuscript_id=manuscript_id,
        version_no=next_version,
        created_by=user.id,
        created_at=utcnow(),
        sha256=source.sha256,
        size_bytes=source.size_bytes,
        content=source.content,
    )
    db.add(row)
    db.commit()
    _private(response)
    return _snapshot_out(row, user.display_name)


# --- WebSocket room ---------------------------------------------------------------------------


def _origin_allowed(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    origin = origin.rstrip("/")
    same_host = urlsplit(origin).netloc == websocket.headers.get("host", "")
    return same_host or origin in get_settings().origin_allowlist


def _websocket_user(websocket: WebSocket, db: Session) -> User | None:
    token = websocket.cookies.get(COOKIE_NAME)
    if not token:
        return None
    row = db.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(token)))
    if row is None or row.revoked_at is not None or row.expires_at <= datetime.now(UTC):
        return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    return user


def _persist_event(
    project_id: uuid.UUID,
    manuscript_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_name: str,
    kind: str,
    raw: bytes,
) -> dict:
    with session_factory()() as db:
        return _record_event(
            db, project_id, manuscript_id, actor_id, actor_name, kind, raw
        )


def _load_events(manuscript_id: uuid.UUID, after: int, limit: int) -> dict:
    with session_factory()() as db:
        events, cursor, has_more, truncated = _read_events(db, manuscript_id, after, limit)
        return {
            "type": "sync",
            "transport": "websocket",
            "events": events,
            "cursor": cursor,
            "has_more": has_more,
            "truncated": truncated,
        }


def _current_cursor(manuscript_id: uuid.UUID) -> int:
    with session_factory()() as db:
        return _cursor(db, manuscript_id)


async def _broadcast(room: str, message: dict, skip: WebSocket | None = None) -> None:
    with _rooms_lock:
        peers = set(_rooms.get(room, ()))
    for peer in peers:
        if peer is skip:
            continue
        try:
            await peer.send_json(message)
        except Exception:  # noqa: BLE001 - a dead peer is removed below
            with _rooms_lock:
                _rooms.get(room, set()).discard(peer)


def _ws_rate_ok(seen: deque[float]) -> bool:
    now = time.monotonic()
    while seen and seen[0] <= now - WS_RATE_WINDOW:
        seen.popleft()
    if len(seen) >= WS_RATE_LIMIT:
        return False
    seen.append(now)
    return True


@ws_router.websocket(
    "/projects/{project_id}/manuscripts/{manuscript_id}/collab/ws"
)
async def collab_websocket(
    websocket: WebSocket, project_id: uuid.UUID, manuscript_id: uuid.UUID
) -> None:
    if not _origin_allowed(websocket):
        await websocket.close(code=4403)
        return

    with session_factory()() as db:
        user = _websocket_user(websocket, db)
        if user is None:
            await websocket.close(code=4401)
            return
        try:
            project, role = require_project(db, user, project_id, "viewer")
            _manuscript(db, project_id, manuscript_id)
        except ApiError as exc:
            await websocket.close(code=4404 if exc.status == 404 else 4403)
            return
        can_write = ROLE_RANK[role] >= ROLE_RANK["member"] and project.status == "active"
        actor = {"id": str(user.id), "name": user.display_name}
        user_id = user.id
        user_name = user.display_name

    room = str(manuscript_id)
    await websocket.accept()
    with _rooms_lock:
        _rooms.setdefault(room, set()).add(websocket)
    try:
        cursor = await asyncio.to_thread(_current_cursor, manuscript_id)
        await websocket.send_json(
            {
                "type": "sync",
                "transport": "websocket",
                "events": [],
                "cursor": cursor,
                "has_more": False,
                "truncated": False,
                "can_write": can_write,
                "actor": actor,
            }
        )
        await _broadcast(
            room, {"type": "presence", "event": "join", "actor": actor}, skip=websocket
        )
        seen: deque[float] = deque()
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            text = message.get("text")
            if text is None:
                await websocket.send_json({"type": "error", "code": "invalid_message"})
                continue
            if len(text.encode("utf-8")) > MAX_WS_FRAME:
                await websocket.send_json({"type": "error", "code": "update_too_large"})
                await websocket.close(code=1009)
                break
            if not _ws_rate_ok(seen):
                await websocket.send_json({"type": "error", "code": "rate_limited"})
                await websocket.close(code=4429)
                break
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "code": "invalid_message"})
                continue
            if not isinstance(payload, dict):
                await websocket.send_json({"type": "error", "code": "invalid_message"})
                continue
            kind = payload.get("type")
            if kind == "ping":
                await websocket.send_json(
                    {"type": "pong", "server_time": datetime.now(UTC).isoformat()}
                )
            elif kind == "sync":
                after = payload.get("after", 0)
                if not isinstance(after, int) or isinstance(after, bool) or after < 0:
                    await websocket.send_json({"type": "error", "code": "invalid_message"})
                    continue
                result = await asyncio.to_thread(_load_events, manuscript_id, after, 500)
                await websocket.send_json(result)
            elif kind in {"update", "awareness"}:
                if not can_write:
                    await websocket.send_json({"type": "error", "code": "forbidden"})
                    continue
                data = payload.get("data")
                if not isinstance(data, str):
                    await websocket.send_json({"type": "error", "code": "invalid_message"})
                    continue
                try:
                    raw = _decode_base64(data, MAX_COLLAB_BYTES, "update_too_large")
                except ApiError as exc:
                    await websocket.send_json({"type": "error", "code": exc.code})
                    continue
                event = await asyncio.to_thread(
                    _persist_event,
                    project_id,
                    manuscript_id,
                    user_id,
                    user_name,
                    kind,
                    raw,
                )
                await _broadcast(
                    room,
                    {
                        "type": "event",
                        "seq": event["seq"],
                        "kind": event["kind"],
                        "actor": {"id": event["actor_id"], "name": event["actor_name"]},
                        "data": event["data"],
                        "created_at": event["created_at"],
                    },
                )
            else:
                await websocket.send_json({"type": "error", "code": "invalid_message"})
    except WebSocketDisconnect:
        pass
    finally:
        with _rooms_lock:
            _rooms.get(room, set()).discard(websocket)
            if not _rooms.get(room):
                _rooms.pop(room, None)
        await _broadcast(room, {"type": "presence", "event": "leave", "actor": actor})
