"""Consent-gated recording, transcript, minutes and virtual advisor (MEET-07/08/09/12).

Audio never leaves the deployment: there is no ASR/TTS adapter here (see meeting_recording),
chunks are bounded and kept as bytes in the database, and every response is private/no-store.
"""

import base64
import hashlib
import tempfile
import uuid
from datetime import UTC
from pathlib import Path
from typing import cast

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, load_only
from starlette.requests import ClientDisconnect

from researchos import events, media, meeting_recording, model
from researchos.config import Settings, get_settings
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import (
    MAX_ADVISOR_TURNS,
    MAX_MINUTES_REVISIONS,
    MAX_RECORDING_CHUNK_BYTES,
    MAX_RECORDING_CHUNKS,
    MAX_RECORDING_SESSION_BYTES,
    MAX_TRANSCRIPT_SEGMENTS,
    Meeting,
    MeetingAdvisorTurn,
    MeetingConsent,
    MeetingMinutesRevision,
    MeetingRecordingChunk,
    MeetingRecordingSession,
    MeetingSpeakerLabel,
    MeetingTranscriptSegment,
    ModelCall,
    Project,
    User,
    utcnow,
)
from researchos.schemas import (
    AdapterStatusOut,
    AdvisorAskIn,
    AdvisorCitationOut,
    AdvisorTurnOut,
    AdvisorTurnsOut,
    MinutesDraftIn,
    MinutesFinalizeIn,
    MinutesItemIn,
    MinutesItemOut,
    MinutesOut,
    MinutesRevisionOut,
    RecordingChunkOut,
    RecordingConsentIn,
    RecordingConsentOut,
    RecordingSessionOut,
    RecordingStatusOut,
    SpeakerLabelOut,
    SpeakerRenameIn,
    TranscriptAppendIn,
    TranscriptionOut,
    TranscriptOut,
    TranscriptSegmentOut,
    TranscriptSpeakerOut,
    TtsArtifactOut,
    TtsRequestIn,
)
from researchos.security import ROLE_RANK, current_user, require_project

router = APIRouter(
    prefix="/projects/{project_id}/meetings/{meeting_id}", tags=["meeting recording"]
)

PRIVATE = "private, no-store"
SESSION_LIST_LIMIT = 20
TRANSCRIPT_READ_LIMIT = 500
TRANSCRIPT_READ_MAX = 2000
MINUTES_READ_LIMIT = 50
ADVISOR_READ_LIMIT = 50
MAX_ADVISOR_CITATIONS = 10
ALLOWED_AUDIO_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/wav",
    "audio/x-wav",
    "audio/mp4",
    "audio/mpeg",
    "audio/aac",
}


class TranscriptPageOut(TranscriptOut):
    """Transcript plus additive offset/cursor paging metadata.

    ``items`` stays the same shape as before, so existing clients keep working; the new
    fields let callers walk every segment instead of silently stopping at the first page.
    """

    offset: int = 0
    limit: int = TRANSCRIPT_READ_LIMIT
    has_more: bool = False
    next_offset: int | None = None
    next_cursor: str | None = None


class TranscriptSummarySegmentOut(BaseModel):
    """Lightweight projection for minute/advisor indexes: location, not the text body."""

    id: uuid.UUID
    sequence: int
    start_ms: int
    end_ms: int
    speaker_id: str | None
    speaker_name: str | None
    source: str


class TranscriptSummaryOut(BaseModel):
    items: list[TranscriptSummarySegmentOut]
    speakers: list[TranscriptSpeakerOut]
    total: int
    offset: int
    limit: int
    has_more: bool
    next_offset: int | None = None
    next_cursor: str | None = None
    view: str = "summary"


def _event(db: Session, kind: str, project: Project, meeting: Meeting, user: User, payload=None):
    events.record(
        db,
        event_type=f"meeting.{kind}",
        object_type="meeting",
        object_id=meeting.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload=payload or {},
    )


def _meeting(
    db: Session, project_id: uuid.UUID, meeting_id: uuid.UUID, *, lock: bool = False
) -> Meeting:
    query = select(Meeting).where(
        Meeting.id == meeting_id, Meeting.project_id == project_id
    )
    meeting = db.scalar(query.with_for_update() if lock else query)
    if meeting is None:
        raise not_found("meeting")
    return meeting


def _writable(
    db: Session, user: User, project_id: uuid.UUID
) -> tuple[Project, str]:
    project, role = require_project(db, user, project_id, "member")
    db.refresh(project, with_for_update=True)
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    return project, role


def _user_names(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.display_name).where(User.id.in_(ids))).all())


def _active_consent(
    db: Session, meeting_id: uuid.UUID, user_id: uuid.UUID
) -> MeetingConsent | None:
    return db.scalar(
        select(MeetingConsent)
        .where(
            MeetingConsent.meeting_id == meeting_id,
            MeetingConsent.user_id == user_id,
            MeetingConsent.revoked_at.is_(None),
        )
        .order_by(MeetingConsent.granted_at.desc())
        .limit(1)
    )


def _consent_out(db: Session, consent: MeetingConsent | None) -> RecordingConsentOut | None:
    if consent is None:
        return None
    name = db.scalar(select(User.display_name).where(User.id == consent.user_id))
    return RecordingConsentOut(
        granted=consent.revoked_at is None,
        granted_at=consent.granted_at.astimezone(UTC),
        revoked_at=consent.revoked_at.astimezone(UTC) if consent.revoked_at else None,
        granted_by=consent.user_id,
        granted_by_name=name,
        note=consent.note,
    )


def _adapter(status: meeting_recording.ProviderStatus) -> AdapterStatusOut:
    return AdapterStatusOut(
        available=status.available,
        provider=status.provider,
        reason=status.reason,
        fallback=status.fallback,
    )


def _media_failure(exc: media.MediaUnavailable) -> ApiError:
    """Map a backend failure without ever turning it into fake text or fake audio."""

    status = 503 if exc.code.endswith("unavailable") else 502
    details = {"provider": exc.provider, **exc.details}
    return ApiError(status, exc.code, exc.message, details)


def _sessions(db: Session, rows: list[MeetingRecordingSession]) -> list[RecordingSessionOut]:
    names = _user_names(db, {row.started_by for row in rows})
    return [
        RecordingSessionOut(
            id=row.id,
            status=row.status,
            started_at=row.started_at.astimezone(UTC),
            ended_at=row.ended_at.astimezone(UTC) if row.ended_at else None,
            started_by=row.started_by,
            started_by_name=names.get(row.started_by, ""),
            last_seq=row.last_seq,
            next_sequence=row.last_seq + 1,
            chunk_count=row.chunk_count,
            total_bytes=row.total_bytes,
        )
        for row in rows
    ]


def _session(db: Session, project_id: uuid.UUID, meeting_id: uuid.UUID,
             session_id: uuid.UUID, *, lock: bool = False) -> MeetingRecordingSession:
    query = select(MeetingRecordingSession).where(
        MeetingRecordingSession.id == session_id,
        MeetingRecordingSession.project_id == project_id,
        MeetingRecordingSession.meeting_id == meeting_id,
    )
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise not_found("recording session")
    return row


@router.get("/recording", response_model=RecordingStatusOut)
def recording_status(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecordingStatusOut:
    project, role = require_project(db, user, project_id, "viewer")
    meeting = _meeting(db, project_id, meeting_id)
    active_consent = _active_consent(db, meeting.id, user.id)
    consent = active_consent or db.scalar(
        select(MeetingConsent)
        .where(
            MeetingConsent.meeting_id == meeting.id,
            MeetingConsent.user_id == user.id,
        )
        .order_by(MeetingConsent.granted_at.desc())
        .limit(1)
    )
    rows = list(
        db.scalars(
            select(MeetingRecordingSession)
            .where(MeetingRecordingSession.meeting_id == meeting.id)
            .order_by(MeetingRecordingSession.started_at.desc(), MeetingRecordingSession.id)
            .limit(SESSION_LIST_LIMIT)
        )
    )
    active = next((row for row in rows if row.status == "recording"), None)
    response.headers["Cache-Control"] = PRIVATE
    can_record = (
        project.status == "active"
        and ROLE_RANK[role] >= ROLE_RANK["member"]
        and active_consent is not None
    )
    return RecordingStatusOut(
        consent=_consent_out(db, consent),
        asr=_adapter(meeting_recording.asr_status()),
        tts=_adapter(meeting_recording.tts_status()),
        active_session=_sessions(db, [active])[0] if active else None,
        sessions=_sessions(db, rows),
        can_record=can_record,
    )


@router.post("/recording/consent", response_model=RecordingConsentOut)
def record_consent(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: RecordingConsentIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecordingConsentOut:
    project, _ = _writable(db, user, project_id)
    meeting = _meeting(db, project_id, meeting_id)
    active = _active_consent(db, meeting.id, user.id)
    if payload.granted:
        if active is not None:
            response.headers["Cache-Control"] = PRIVATE
            return _consent_out(db, active)  # type: ignore[return-value]
        consent = MeetingConsent(
            workspace_id=project.workspace_id,
            project_id=project.id,
            meeting_id=meeting.id,
            user_id=user.id,
            note=payload.note,
            granted_at=utcnow(),
        )
        db.add(consent)
        db.flush()
        _event(db, "consent_granted", project, meeting, user, {"consent_id": str(consent.id)})
        db.commit()
        db.refresh(consent)
        response.headers["Cache-Control"] = PRIVATE
        return _consent_out(db, consent)  # type: ignore[return-value]

    if active is not None:
        active.revoked_at = utcnow()
        # Revoking consent stops the sessions this user started; others keep their own consent.
        for session in db.scalars(
            select(MeetingRecordingSession).where(
                MeetingRecordingSession.meeting_id == meeting.id,
                MeetingRecordingSession.started_by == user.id,
                MeetingRecordingSession.status == "recording",
            )
        ):
            session.status = "stopped"
            session.ended_at = utcnow()
        _event(db, "consent_revoked", project, meeting, user)
        db.commit()
        response.headers["Cache-Control"] = PRIVATE
        return _consent_out(db, active)  # type: ignore[return-value]

    latest = db.scalar(
        select(MeetingConsent)
        .where(MeetingConsent.meeting_id == meeting.id, MeetingConsent.user_id == user.id)
        .order_by(MeetingConsent.granted_at.desc())
        .limit(1)
    )
    response.headers["Cache-Control"] = PRIVATE
    if latest is None:
        return RecordingConsentOut(
            granted=False,
            granted_at=None,
            revoked_at=None,
            granted_by=None,
            granted_by_name=None,
            note=None,
        )
    return _consent_out(db, latest)  # type: ignore[return-value]


@router.post("/recording/sessions", response_model=RecordingSessionOut, status_code=201)
def start_session(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecordingSessionOut:
    project, _ = _writable(db, user, project_id)
    meeting = _meeting(db, project_id, meeting_id)
    if meeting.cancelled_at is not None:
        raise ApiError(409, "meeting_cancelled", "the meeting has been cancelled")
    consent = _active_consent(db, meeting.id, user.id)
    if consent is None:
        raise ApiError(
            409, "consent_required", "record consent before starting a recording session"
        )
    active = db.scalar(
        select(MeetingRecordingSession).where(
            MeetingRecordingSession.meeting_id == meeting.id,
            MeetingRecordingSession.status == "recording",
        )
    )
    if active is not None:
        raise ApiError(
            409,
            "session_already_active",
            "a recording session is already running for this meeting",
            {"session_id": str(active.id)},
        )
    session = MeetingRecordingSession(
        workspace_id=project.workspace_id,
        project_id=project.id,
        meeting_id=meeting.id,
        consent_id=consent.id,
        started_by=user.id,
        status="recording",
        last_seq=0,
        chunk_count=0,
        total_bytes=0,
        started_at=utcnow(),
    )
    db.add(session)
    db.flush()
    _event(db, "recording_started", project, meeting, user, {"session_id": str(session.id)})
    db.commit()
    db.refresh(session)
    response.headers["Cache-Control"] = PRIVATE
    return _sessions(db, [session])[0]


@router.get("/recording/sessions/{session_id}", response_model=RecordingSessionOut)
def get_session(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    session_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecordingSessionOut:
    require_project(db, user, project_id, "viewer")
    session = _session(db, project_id, meeting_id, session_id)
    response.headers["Cache-Control"] = PRIVATE
    return _sessions(db, [session])[0]


@router.post("/recording/sessions/{session_id}/stop", response_model=RecordingSessionOut)
def stop_session(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    session_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecordingSessionOut:
    project, _ = _writable(db, user, project_id)
    meeting = _meeting(db, project_id, meeting_id)
    session = _session(db, project_id, meeting_id, session_id, lock=True)
    if session.status == "recording":
        session.status = "stopped"
        session.ended_at = utcnow()
        _event(db, "recording_stopped", project, meeting, user, {"session_id": str(session.id)})
        db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return _sessions(db, [session])[0]


def _chunk_out(
    session: MeetingRecordingSession, chunk: MeetingRecordingChunk, *, duplicate: bool
) -> RecordingChunkOut:
    return RecordingChunkOut(
        sequence=chunk.sequence,
        size_bytes=chunk.size_bytes,
        sha256=chunk.sha256,
        duplicate=duplicate,
        next_sequence=session.last_seq + 1,
        chunk_count=session.chunk_count,
        total_bytes=session.total_bytes,
    )


def _insert_chunk(
    db: Session,
    user: User,
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    session_id: uuid.UUID,
    sequence: int,
    idempotency_key: str,
    content_type: str,
    body: bytes,
) -> RecordingChunkOut:
    _writable(db, user, project_id)
    _meeting(db, project_id, meeting_id)
    session = _session(db, project_id, meeting_id, session_id, lock=True)
    if session.status != "recording":
        raise ApiError(409, "recording_stopped", "this recording session has stopped")
    consent = db.scalar(
        select(MeetingConsent).where(
            MeetingConsent.id == session.consent_id, MeetingConsent.revoked_at.is_(None)
        )
    )
    if consent is None:
        raise ApiError(409, "consent_revoked", "consent has been revoked; recording is blocked")

    digest = hashlib.sha256(body).hexdigest()
    existing = db.scalar(
        select(MeetingRecordingChunk).where(
            MeetingRecordingChunk.session_id == session.id,
            MeetingRecordingChunk.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        if (
            existing.sequence == sequence
            and existing.sha256 == digest
            and existing.content_type == content_type
        ):
            return _chunk_out(session, existing, duplicate=True)
        raise ApiError(
            409,
            "idempotency_conflict",
            "this idempotency key was used for different bytes or content type",
        )

    expected = session.last_seq + 1
    if sequence != expected:
        raise ApiError(
            409,
            "chunk_out_of_order",
            f"expected chunk {expected} next",
            {"expected_sequence": expected, "next_sequence": expected},
        )
    # Check the byte ceiling first: it is the more specific failure when both limits are
    # configured very low, and it keeps the 413/409 contract deterministic.
    if session.total_bytes + len(body) > MAX_RECORDING_SESSION_BYTES:
        raise ApiError(413, "session_too_large", "this session has reached its size limit")
    if session.chunk_count >= MAX_RECORDING_CHUNKS:
        raise ApiError(409, "chunk_limit", "this session has reached its chunk limit")

    chunk = MeetingRecordingChunk(
        session_id=session.id,
        meeting_id=session.meeting_id,
        project_id=session.project_id,
        sequence=sequence,
        idempotency_key=idempotency_key,
        content_type=content_type,
        size_bytes=len(body),
        sha256=digest,
        content=body,
        created_at=utcnow(),
    )
    db.add(chunk)
    session.last_seq = sequence
    session.chunk_count += 1
    session.total_bytes += len(body)
    db.flush()
    result = _chunk_out(session, chunk, duplicate=False)
    db.commit()
    return result


@router.post(
    "/recording/sessions/{session_id}/chunks", response_model=RecordingChunkOut
)
async def upload_chunk(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    session_id: uuid.UUID,
    request: Request,
    response: Response,
    sequence: int = Query(ge=1),
    idempotency_key: str = Query(min_length=8, max_length=128,
                                 pattern=r"^[A-Za-z0-9_-]+$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RecordingChunkOut:
    await run_in_threadpool(_writable, db, user, project_id)
    await run_in_threadpool(db.rollback)
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in ALLOWED_AUDIO_TYPES:
        raise ApiError(
            415,
            "chunk_type_not_allowed",
            "audio chunks must be webm, ogg, wav, mp4, mpeg or aac",
        )
    declared = request.headers.get("content-length", "")
    if (
        declared.isascii()
        and declared.isdecimal()
        and (len(declared) > 10 or int(declared) > MAX_RECORDING_CHUNK_BYTES)
    ):
        raise ApiError(413, "chunk_too_large", "an audio chunk may not exceed 2 MiB")
    body = bytearray()
    try:
        async for part in request.stream():
            if len(body) + len(part) > MAX_RECORDING_CHUNK_BYTES:
                raise ApiError(413, "chunk_too_large", "an audio chunk may not exceed 2 MiB")
            body.extend(part)
    except ClientDisconnect as exc:
        raise ApiError(400, "upload_aborted", "the client disconnected during upload") from exc
    if not body:
        raise ApiError(422, "empty_chunk", "an audio chunk cannot be empty")
    response.headers["Cache-Control"] = PRIVATE
    return await run_in_threadpool(
        _insert_chunk,
        db,
        user,
        project_id,
        meeting_id,
        session_id,
        sequence,
        idempotency_key,
        content_type,
        bytes(body),
    )


def _speaker_names(db: Session, meeting_id: uuid.UUID) -> dict[str, str]:
    return dict(
        db.execute(
            select(MeetingSpeakerLabel.speaker_id, MeetingSpeakerLabel.display_name).where(
                MeetingSpeakerLabel.meeting_id == meeting_id
            )
        ).all()
    )


def _transcript(
    db: Session,
    meeting: Meeting,
    limit: int,
    offset: int = 0,
    cursor: int | None = None,
    *,
    view: str = "full",
) -> TranscriptPageOut | TranscriptSummaryOut:
    """One stable page of a meeting transcript.

    ``total`` always covers the whole meeting. Pages are ordered by ``(sequence, id)`` so a
    client can walk them without duplicates or gaps; ``has_more``/``next_offset`` expose the
    remainder instead of silently truncating at ``limit``. ``cursor`` is the last sequence of
    the previous page and is an alternative to ``offset``. ``view="summary"`` omits segment
    text for minute/advisor index reads that only need segment locations.
    """

    total = db.scalar(
        select(func.count())
        .select_from(MeetingTranscriptSegment)
        .where(MeetingTranscriptSegment.meeting_id == meeting.id)
    ) or 0
    filters = [MeetingTranscriptSegment.meeting_id == meeting.id]
    page_offset = offset
    if cursor is not None:
        filters.append(MeetingTranscriptSegment.sequence > cursor)
        # Do not combine offset with a cursor: the cursor already determines the start.
        page_offset = 0
        # Report the effective offset so offset- and cursor-based clients agree on has_more.
        offset = db.scalar(
            select(func.count())
            .select_from(MeetingTranscriptSegment)
            .where(
                MeetingTranscriptSegment.meeting_id == meeting.id,
                MeetingTranscriptSegment.sequence <= cursor,
            )
        ) or 0

    order = (MeetingTranscriptSegment.sequence, MeetingTranscriptSegment.id)
    if view == "summary":
        rows = db.execute(
            select(
                MeetingTranscriptSegment.id,
                MeetingTranscriptSegment.sequence,
                MeetingTranscriptSegment.start_ms,
                MeetingTranscriptSegment.end_ms,
                MeetingTranscriptSegment.speaker_id,
                MeetingTranscriptSegment.source,
            )
            .where(*filters)
            .order_by(*order)
            .offset(page_offset)
            .limit(limit)
        ).all()
    else:
        rows = list(
            db.scalars(
                select(MeetingTranscriptSegment)
                .where(*filters)
                .order_by(*order)
                .offset(page_offset)
                .limit(limit)
            )
        )

    labels = _speaker_names(db, meeting.id)
    counts = dict(
        db.execute(
            select(
                MeetingTranscriptSegment.speaker_id,
                func.count(),
            )
            .where(MeetingTranscriptSegment.meeting_id == meeting.id)
            .group_by(MeetingTranscriptSegment.speaker_id)
            .order_by(MeetingTranscriptSegment.speaker_id)
        ).all()
    )
    # Rows without a speaker (ASR without diarization) are listed as items with
    # speaker_id=null; they are not turned into a synthetic speaker. Counts always cover the
    # whole meeting so paging never changes them.
    speakers = [
        TranscriptSpeakerOut(
            speaker_id=speaker_id,
            display_name=labels.get(speaker_id),
            segment_count=count,
        )
        for speaker_id, count in counts.items()
        if speaker_id is not None
    ]
    has_more = offset + len(rows) < total
    next_offset = offset + len(rows) if has_more else None
    next_cursor = str(rows[-1].sequence) if has_more and rows else None

    if view == "summary":
        return TranscriptSummaryOut(
            items=[
                TranscriptSummarySegmentOut(
                    id=row.id,
                    sequence=row.sequence,
                    start_ms=row.start_ms,
                    end_ms=row.end_ms,
                    speaker_id=row.speaker_id,
                    speaker_name=labels.get(row.speaker_id) if row.speaker_id else None,
                    source=row.source,
                )
                for row in rows
            ],
            speakers=speakers,
            total=total,
            offset=offset,
            limit=limit,
            has_more=has_more,
            next_offset=next_offset,
            next_cursor=next_cursor,
        )

    return TranscriptPageOut(
        items=[
            TranscriptSegmentOut(
                id=row.id,
                sequence=row.sequence,
                start_ms=row.start_ms,
                end_ms=row.end_ms,
                text=row.text,
                speaker_id=row.speaker_id,
                speaker_name=labels.get(row.speaker_id) if row.speaker_id else None,
                source=row.source,
                created_at=row.created_at.astimezone(UTC),
            )
            for row in rows
        ],
        speakers=speakers,
        total=total,
        offset=offset,
        limit=limit,
        has_more=has_more,
        next_offset=next_offset,
        next_cursor=next_cursor,
    )


@router.post(
    "/recording/sessions/{session_id}/segments", response_model=TranscriptOut, status_code=201
)
def append_transcript(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    session_id: uuid.UUID,
    payload: TranscriptAppendIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TranscriptOut:
    project, _ = _writable(db, user, project_id)
    meeting = db.scalar(
        select(Meeting)
        .where(Meeting.id == meeting_id, Meeting.project_id == project_id)
        .with_for_update()
    )
    if meeting is None:
        raise not_found("meeting")
    _session(db, project_id, meeting_id, session_id)
    existing = db.scalar(
        select(func.count())
        .select_from(MeetingTranscriptSegment)
        .where(MeetingTranscriptSegment.meeting_id == meeting.id)
    ) or 0
    if existing + len(payload.segments) > MAX_TRANSCRIPT_SEGMENTS:
        raise ApiError(409, "transcript_limit", "this meeting has reached its transcript limit")
    last = db.scalar(
        select(func.coalesce(func.max(MeetingTranscriptSegment.sequence), 0)).where(
            MeetingTranscriptSegment.meeting_id == meeting.id
        )
    ) or 0
    for offset, item in enumerate(payload.segments, start=1):
        db.add(
            MeetingTranscriptSegment(
                workspace_id=project.workspace_id,
                project_id=project.id,
                meeting_id=meeting.id,
                session_id=session_id,
                sequence=last + offset,
                start_ms=item.start_ms,
                end_ms=item.end_ms,
                text=item.text,
                speaker_id=item.speaker_id,
                source=item.source,
                created_by=user.id,
                created_at=utcnow(),
            )
        )
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return cast(TranscriptOut, _transcript(db, meeting, TRANSCRIPT_READ_LIMIT))


@router.get("/transcript", response_model=TranscriptPageOut | TranscriptSummaryOut)
def get_transcript(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    response: Response,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=TRANSCRIPT_READ_LIMIT, ge=1, le=TRANSCRIPT_READ_MAX),
    cursor: int | None = Query(default=None, ge=0),
    view: str = Query(default="full", pattern=r"^(full|summary)$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TranscriptPageOut | TranscriptSummaryOut:
    require_project(db, user, project_id, "viewer")
    meeting = _meeting(db, project_id, meeting_id)
    if cursor is not None and offset:
        raise ApiError(
            422,
            "ambiguous_paging",
            "provide either offset or cursor, not both",
        )
    response.headers["Cache-Control"] = PRIVATE
    return _transcript(db, meeting, limit, offset, cursor, view=view)


@router.put("/speakers/{speaker_id}", response_model=SpeakerLabelOut)
def name_speaker(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    speaker_id: str,
    payload: SpeakerRenameIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SpeakerLabelOut:
    project, _ = _writable(db, user, project_id)
    meeting = _meeting(db, project_id, meeting_id)
    if (
        db.scalar(
            select(MeetingTranscriptSegment.id)
            .where(
                MeetingTranscriptSegment.meeting_id == meeting.id,
                MeetingTranscriptSegment.speaker_id == speaker_id,
            )
            .limit(1)
        )
        is None
    ):
        raise not_found("speaker")
    label = db.scalar(
        select(MeetingSpeakerLabel).where(
            MeetingSpeakerLabel.meeting_id == meeting.id,
            MeetingSpeakerLabel.speaker_id == speaker_id,
        )
    )
    if label is None:
        label = MeetingSpeakerLabel(
            workspace_id=project.workspace_id,
            project_id=project.id,
            meeting_id=meeting.id,
            speaker_id=speaker_id,
            display_name=payload.display_name,
            updated_by=user.id,
        )
        db.add(label)
    else:
        label.display_name = payload.display_name
        label.updated_by = user.id
        label.updated_at = utcnow()
    _event(db, "speaker_named", project, meeting, user, {"speaker_id": speaker_id})
    db.commit()
    db.refresh(label)
    response.headers["Cache-Control"] = PRIVATE
    return SpeakerLabelOut(
        speaker_id=label.speaker_id,
        display_name=label.display_name,
        updated_at=label.updated_at.astimezone(UTC),
    )


@router.delete("/speakers/{speaker_id}", status_code=204)
def unname_speaker(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    speaker_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    project, _ = _writable(db, user, project_id)
    meeting = _meeting(db, project_id, meeting_id)
    label = db.scalar(
        select(MeetingSpeakerLabel).where(
            MeetingSpeakerLabel.meeting_id == meeting.id,
            MeetingSpeakerLabel.speaker_id == speaker_id,
        )
    )
    if label is not None:
        db.delete(label)
        _event(db, "speaker_unnamed", project, meeting, user, {"speaker_id": speaker_id})
        db.commit()


def _minutes_items(
    db: Session, meeting: Meeting, items: list[MinutesItemIn]
) -> list[dict]:
    result: list[dict] = []
    for item in items:
        segment: MeetingTranscriptSegment | None = None
        at_ms: int
        if item.segment_id is not None:
            # Minute items only need the segment location, so load no text or audit columns.
            segment = db.scalar(
                select(MeetingTranscriptSegment)
                .options(
                    load_only(
                        MeetingTranscriptSegment.id,
                        MeetingTranscriptSegment.start_ms,
                        MeetingTranscriptSegment.end_ms,
                    )
                )
                .where(
                    MeetingTranscriptSegment.id == item.segment_id,
                    MeetingTranscriptSegment.meeting_id == meeting.id,
                )
            )
            if segment is None:
                raise ApiError(
                    422, "invalid_segment_reference", "the segment is not part of this meeting"
                )
            at_ms = item.at_ms if item.at_ms is not None else segment.start_ms
            if not segment.start_ms <= at_ms <= segment.end_ms:
                raise ApiError(
                    422, "timestamp_not_in_transcript",
                    "the timestamp is not inside the referenced segment",
                )
        else:
            raw_at_ms = item.at_ms
            if raw_at_ms is None:
                raise ApiError(
                    422,
                    "timestamp_required",
                    "each item needs a timestamp or a transcript segment",
                )
            at_ms = raw_at_ms
            segment = db.scalar(
                select(MeetingTranscriptSegment)
                .options(
                    load_only(
                        MeetingTranscriptSegment.id,
                        MeetingTranscriptSegment.start_ms,
                        MeetingTranscriptSegment.end_ms,
                    )
                )
                .where(
                    MeetingTranscriptSegment.meeting_id == meeting.id,
                    MeetingTranscriptSegment.start_ms <= at_ms,
                    MeetingTranscriptSegment.end_ms >= at_ms,
                )
                .order_by(MeetingTranscriptSegment.sequence, MeetingTranscriptSegment.id)
                .limit(1)
            )
            if segment is None:
                raise ApiError(
                    422,
                    "timestamp_not_in_transcript",
                    "the timestamp does not fall inside any transcript segment",
                )
        result.append(
            {
                "text": item.text,
                "at_ms": at_ms,
                "segment_id": str(segment.id),
            }
        )
    return result


def _revision_out(
    db: Session, revision: MeetingMinutesRevision, names: dict[uuid.UUID, str] | None = None
) -> MinutesRevisionOut:
    name = (names or {}).get(revision.created_by)
    if name is None:
        name = db.scalar(select(User.display_name).where(User.id == revision.created_by)) or ""
    return MinutesRevisionOut(
        revision_no=revision.revision_no,
        status=revision.status,
        immutable=revision.status == "final",
        minutes=revision.minutes,
        key_questions=[MinutesItemOut(**item) for item in revision.key_questions],
        highlights=[MinutesItemOut(**item) for item in revision.highlights],
        created_by=revision.created_by,
        created_by_name=name,
        created_at=revision.created_at.astimezone(UTC),
        finalized_at=revision.finalized_at.astimezone(UTC) if revision.finalized_at else None,
    )


def _minutes(db: Session, meeting: Meeting) -> MinutesOut:
    revisions = list(
        db.scalars(
            select(MeetingMinutesRevision)
            .where(MeetingMinutesRevision.meeting_id == meeting.id)
            .order_by(MeetingMinutesRevision.revision_no.desc())
            .limit(MINUTES_READ_LIMIT)
        )
    )
    names = _user_names(db, {row.created_by for row in revisions})
    latest = revisions[0] if revisions else None
    final = next((row for row in revisions if row.status == "final"), None)
    provisional = latest if latest is not None and latest.status == "provisional" else None
    return MinutesOut(
        provisional=_revision_out(db, provisional, names) if provisional else None,
        final=_revision_out(db, final, names) if final else None,
        revisions=[_revision_out(db, row, names) for row in revisions],
    )


def _latest_revision(db: Session, meeting_id: uuid.UUID) -> MeetingMinutesRevision | None:
    return db.scalar(
        select(MeetingMinutesRevision)
        .where(MeetingMinutesRevision.meeting_id == meeting_id)
        .order_by(MeetingMinutesRevision.revision_no.desc())
        .limit(1)
    )


def _new_revision(
    db: Session,
    project: Project,
    meeting: Meeting,
    user: User,
    revision_no: int,
    status: str,
    minutes: str,
    questions: list[dict],
    highlights: list[dict],
    *,
    finalize: bool = False,
) -> MeetingMinutesRevision:
    if revision_no > MAX_MINUTES_REVISIONS:
        raise ApiError(409, "minutes_revision_limit", "this meeting has too many revisions")
    row = MeetingMinutesRevision(
        workspace_id=project.workspace_id,
        project_id=project.id,
        meeting_id=meeting.id,
        revision_no=revision_no,
        status=status,
        minutes=minutes,
        key_questions=questions,
        highlights=highlights,
        created_by=user.id,
        created_at=utcnow(),
        finalized_at=utcnow() if finalize else None,
    )
    db.add(row)
    return row


def _check_expected(latest: MeetingMinutesRevision | None, expected: int | None) -> None:
    current = latest.revision_no if latest is not None else 0
    if expected is not None and expected != current:
        raise ApiError(
            409, "version_conflict", "the minutes changed since they were loaded",
            {"current_revision": current},
        )


@router.get("/minutes", response_model=MinutesOut)
def get_minutes(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MinutesOut:
    require_project(db, user, project_id, "viewer")
    meeting = _meeting(db, project_id, meeting_id)
    response.headers["Cache-Control"] = PRIVATE
    return _minutes(db, meeting)


@router.put("/minutes/draft", response_model=MinutesRevisionOut)
def save_draft(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: MinutesDraftIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MinutesRevisionOut:
    project, _ = _writable(db, user, project_id)
    meeting = _meeting(db, project_id, meeting_id, lock=True)
    questions = _minutes_items(db, meeting, payload.key_questions)
    highlights = _minutes_items(db, meeting, payload.highlights)
    latest = _latest_revision(db, meeting.id)
    _check_expected(latest, payload.expected_revision)
    if latest is not None and latest.status == "provisional":
        latest.minutes = payload.minutes
        latest.key_questions = questions
        latest.highlights = highlights
        row = latest
    else:
        row = _new_revision(
            db,
            project,
            meeting,
            user,
            (latest.revision_no if latest else 0) + 1,
            "provisional",
            payload.minutes,
            questions,
            highlights,
        )
    _event(db, "minutes_drafted", project, meeting, user, {"revision_no": row.revision_no})
    db.commit()
    db.refresh(row)
    response.headers["Cache-Control"] = PRIVATE
    return _revision_out(db, row)


@router.post("/minutes/finalize", response_model=MinutesRevisionOut)
def finalize_minutes(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: MinutesFinalizeIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MinutesRevisionOut:
    project, _ = _writable(db, user, project_id)
    meeting = _meeting(db, project_id, meeting_id, lock=True)
    provisional = db.scalar(
        select(MeetingMinutesRevision)
        .where(MeetingMinutesRevision.meeting_id == meeting.id)
        .order_by(MeetingMinutesRevision.revision_no.desc())
        .limit(1)
        .with_for_update()
    )
    # Only the current draft can be finalized; an older provisional kept in history must not
    # turn into a duplicate final revision.
    if provisional is None or provisional.status != "provisional":
        raise ApiError(409, "no_minutes_draft", "save a draft before finalizing")
    if provisional.revision_no != payload.expected_revision:
        raise ApiError(
            409,
            "version_conflict",
            "the draft changed since it was loaded",
            {"current_revision": provisional.revision_no},
        )
    row = _new_revision(
        db,
        project,
        meeting,
        user,
        provisional.revision_no + 1,
        "final",
        provisional.minutes,
        list(provisional.key_questions),
        list(provisional.highlights),
        finalize=True,
    )
    db.flush()
    _event(db, "minutes_finalized", project, meeting, user, {"revision_no": row.revision_no})
    db.commit()
    db.refresh(row)
    response.headers["Cache-Control"] = PRIVATE
    return _revision_out(db, row)


@router.patch("/minutes/revisions/{revision_no}", response_model=MinutesRevisionOut)
def edit_revision(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    revision_no: int,
    payload: MinutesDraftIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MinutesRevisionOut:
    project, _ = _writable(db, user, project_id)
    meeting = _meeting(db, project_id, meeting_id, lock=True)
    target = db.scalar(
        select(MeetingMinutesRevision)
        .where(
            MeetingMinutesRevision.meeting_id == meeting.id,
            MeetingMinutesRevision.revision_no == revision_no,
        )
        .with_for_update()
    )
    if target is None:
        raise not_found("minutes revision")
    questions = _minutes_items(db, meeting, payload.key_questions)
    highlights = _minutes_items(db, meeting, payload.highlights)
    if target.status == "provisional":
        if payload.expected_revision is not None and payload.expected_revision != revision_no:
            raise ApiError(
                409, "version_conflict", "the draft changed since it was loaded",
                {"current_revision": revision_no},
            )
        target.minutes = payload.minutes
        target.key_questions = questions
        target.highlights = highlights
        row = target
    else:
        # A final revision is immutable: editing it opens a new provisional revision.
        latest = _latest_revision(db, meeting.id)
        row = _new_revision(
            db,
            project,
            meeting,
            user,
            (latest.revision_no if latest else revision_no) + 1,
            "provisional",
            payload.minutes,
            questions,
            highlights,
        )
    _event(db, "minutes_drafted", project, meeting, user, {"revision_no": row.revision_no})
    db.commit()
    db.refresh(row)
    response.headers["Cache-Control"] = PRIVATE
    return _revision_out(db, row)


def _citation_out(item: dict) -> AdvisorCitationOut:
    return AdvisorCitationOut(
        segment_id=uuid.UUID(item["segment_id"]),
        sequence=item["sequence"],
        start_ms=item["start_ms"],
        end_ms=item["end_ms"],
        speaker_id=item["speaker_id"],
        quote=item["quote"],
    )


def _turn_out(turn: MeetingAdvisorTurn) -> AdvisorTurnOut:
    return AdvisorTurnOut(
        id=turn.id,
        question=turn.question,
        answer=turn.answer,
        answerable=turn.answerable,
        citations=[_citation_out(item) for item in turn.citations],
        dropped_citations=turn.dropped_citations,
        input_kind=turn.input_kind,
        input_note=meeting_recording.ASR_INPUT_NOTE if turn.input_kind == "asr" else None,
        tts_available=turn.tts_available,
        tts_fallback=turn.tts_fallback,
        label=meeting_recording.ADVISOR_LABEL,
        model=turn.model,
        created_at=turn.created_at.astimezone(UTC),
    )


@router.get("/advisor/turns", response_model=AdvisorTurnsOut)
def advisor_turns(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AdvisorTurnsOut:
    require_project(db, user, project_id, "viewer")
    meeting = _meeting(db, project_id, meeting_id)
    total = db.scalar(
        select(func.count())
        .select_from(MeetingAdvisorTurn)
        .where(MeetingAdvisorTurn.meeting_id == meeting.id)
    ) or 0
    rows = list(
        db.scalars(
            select(MeetingAdvisorTurn)
            .where(MeetingAdvisorTurn.meeting_id == meeting.id)
            .order_by(MeetingAdvisorTurn.created_at.desc(), MeetingAdvisorTurn.id)
            .limit(ADVISOR_READ_LIMIT)
        )
    )
    response.headers["Cache-Control"] = PRIVATE
    return AdvisorTurnsOut(items=[_turn_out(row) for row in reversed(rows)], total=total)


@router.post("/advisor/ask", response_model=AdvisorTurnOut, status_code=201)
def ask_advisor(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: AdvisorAskIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AdvisorTurnOut:
    project, _ = _writable(db, user, project_id)
    meeting = _meeting(db, project_id, meeting_id)
    count = db.scalar(
        select(func.count())
        .select_from(MeetingAdvisorTurn)
        .where(MeetingAdvisorTurn.meeting_id == meeting.id)
    ) or 0
    if count >= MAX_ADVISOR_TURNS:
        raise ApiError(409, "advisor_turn_limit", "this meeting has reached its question limit")

    # The advisor only reads text, timing and speaker; skip unrelated audit columns.
    segments = list(
        db.scalars(
            select(MeetingTranscriptSegment)
            .options(
                load_only(
                    MeetingTranscriptSegment.id,
                    MeetingTranscriptSegment.sequence,
                    MeetingTranscriptSegment.start_ms,
                    MeetingTranscriptSegment.end_ms,
                    MeetingTranscriptSegment.text,
                    MeetingTranscriptSegment.speaker_id,
                )
            )
            .where(MeetingTranscriptSegment.meeting_id == meeting.id)
            .order_by(MeetingTranscriptSegment.sequence, MeetingTranscriptSegment.id)
        )
    )
    if not segments:
        raise ApiError(
            422, "no_transcript", "there is no transcript to answer from yet"
        )
    characters = sum(len(segment.text) for segment in segments) + len(payload.question)
    if characters > settings.model_context_chars:
        raise ApiError(
            422,
            "transcript_too_long",
            "the transcript is too long for one question; choose a shorter range later",
            {"characters": characters, "limit": settings.model_context_chars},
        )
    numbered = list(enumerate(segments, start=1))
    by_number = {number: segment for number, segment in numbered}
    prompt = meeting_recording.build_advisor_prompt(numbered, payload.question)
    model.require_configured(settings)
    call: ModelCall | None = None
    try:
        call = model.charge(
            db,
            settings,
            user_id=user.id,
            workspace_id=project.workspace_id,
            project_id=project.id,
            kind="meeting_advisor",
        )
        result = meeting_recording.advisor(settings, prompt)
    except model.ModelFailure as failure:
        if call is not None:
            model.finish(db, call, result=None, failure=failure)
        raise failure.error from None
    assert call is not None
    model.finish(db, call, result=result)

    answer = result.answer.answer.strip()
    if result.answer.answerable and not answer:
        raise ApiError(
            502, "model_bad_output", "the model returned an answer that cannot be used"
        )
    if not answer:
        answer = "转写中没有足够信息回答这个问题。"
    answer = answer[:8000]
    citations: list[dict] = []
    dropped = 0
    for raw in result.answer.citations:
        segment = by_number.get(raw.segment_id)
        if (
            segment is None
            or not meeting_recording.quote_found(segment.text, raw.quote)
            or len(citations) >= MAX_ADVISOR_CITATIONS
        ):
            dropped += 1
            continue
        citations.append(
            {
                "segment_id": str(segment.id),
                "sequence": segment.sequence,
                "start_ms": segment.start_ms,
                "end_ms": segment.end_ms,
                "speaker_id": segment.speaker_id,
                "quote": raw.quote.strip(),
            }
        )

    active = db.scalar(
        select(MeetingRecordingSession.id)
        .where(MeetingRecordingSession.meeting_id == meeting.id)
        .order_by(MeetingRecordingSession.started_at.desc())
        .limit(1)
    )
    tts = meeting_recording.tts_status()
    turn = MeetingAdvisorTurn(
        workspace_id=project.workspace_id,
        project_id=project.id,
        meeting_id=meeting.id,
        session_id=active,
        question=payload.question,
        answer=answer,
        answerable=result.answer.answerable,
        citations=citations,
        input_kind=payload.input_kind,
        tts_available=tts.available,
        tts_fallback=tts.fallback or "browser",
        dropped_citations=dropped,
        model=result.model[:64],
        created_by=user.id,
        created_at=utcnow(),
    )
    db.add(turn)
    _event(
        db,
        "advisor_asked",
        project,
        meeting,
        user,
        {"answerable": result.answer.answerable, "citations": len(citations)},
    )
    db.commit()
    db.refresh(turn)
    response.headers["Cache-Control"] = PRIVATE
    return _turn_out(turn)


def _persist_asr_segments(
    db: Session,
    project: Project,
    meeting: Meeting,
    session: MeetingRecordingSession,
    user: User,
    result: media.TranscriptResult,
) -> int:
    segments, diarized = media.normalize_speaker_labels(result.segments)
    usable = [segment for segment in segments if segment.text.strip()]
    if not usable:
        raise ApiError(
            502, "asr_empty_result", "the ASR backend returned no usable transcript segments"
        )
    existing = db.scalar(
        select(func.count())
        .select_from(MeetingTranscriptSegment)
        .where(MeetingTranscriptSegment.meeting_id == meeting.id)
    ) or 0
    if existing + len(usable) > MAX_TRANSCRIPT_SEGMENTS:
        raise ApiError(409, "transcript_limit", "this meeting has reached its transcript limit")
    last = db.scalar(
        select(func.coalesce(func.max(MeetingTranscriptSegment.sequence), 0)).where(
            MeetingTranscriptSegment.meeting_id == meeting.id
        )
    ) or 0
    for offset, segment in enumerate(usable, start=1):
        text = segment.text.strip()[:2000]
        start_ms = min(86_400_000, max(0, segment.start_ms))
        end_ms = min(86_400_000, max(start_ms, segment.end_ms))
        db.add(
            MeetingTranscriptSegment(
                workspace_id=project.workspace_id,
                project_id=project.id,
                meeting_id=meeting.id,
                session_id=session.id,
                sequence=last + offset,
                start_ms=start_ms,
                end_ms=end_ms,
                text=text,
                speaker_id=segment.speaker,
                source="asr",
                created_by=user.id,
                created_at=utcnow(),
            )
        )
    return len(usable)


@router.post(
    "/recording/sessions/{session_id}/transcribe", response_model=TranscriptionOut
)
def transcribe_session(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    session_id: uuid.UUID,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TranscriptionOut:
    """Run the configured real ASR backend over this session's stored chunks.

    The selected backend is used exactly as configured. When it is disabled or its
    package/model/service is absent the request returns ``asr_unavailable`` and writes no
    transcript rows; no placeholder text is ever persisted.
    """

    _writable(db, user, project_id)
    # Release the project row lock before a possibly long transcription call.
    db.rollback()
    project = db.get(Project, project_id)
    assert project is not None
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    meeting = _meeting(db, project_id, meeting_id)
    session = _session(db, project_id, meeting_id, session_id)
    consent = db.scalar(
        select(MeetingConsent).where(
            MeetingConsent.id == session.consent_id,
            MeetingConsent.revoked_at.is_(None),
        )
    )
    if consent is None:
        raise ApiError(409, "consent_revoked", "consent has been revoked; transcription is blocked")

    chunks = list(
        db.scalars(
            select(MeetingRecordingChunk)
            .where(MeetingRecordingChunk.session_id == session.id)
            .order_by(MeetingRecordingChunk.sequence)
        )
    )
    if not chunks:
        raise ApiError(422, "no_audio", "this session has no audio chunks to transcribe")
    total = sum(chunk.size_bytes for chunk in chunks)
    if total > settings.media_asr_max_audio_bytes:
        raise ApiError(
            413,
            "audio_too_large",
            "the session audio exceeds the configured transcription limit",
            {"bytes": total, "limit": settings.media_asr_max_audio_bytes},
        )

    backend = media.build_asr_backend(settings)
    status = backend.status()
    if not status.available:
        raise ApiError(
            503,
            "asr_unavailable",
            status.reason or "the configured ASR backend is unavailable",
            {"provider": status.provider},
        )

    content_type = chunks[0].content_type
    with tempfile.TemporaryDirectory(prefix="researchos-asr-") as tmp:
        audio_path = Path(tmp) / f"session-{session.id}{media.audio_suffix(content_type)}"
        with audio_path.open("wb") as handle:
            for chunk in chunks:
                handle.write(chunk.content)
        try:
            result = backend.transcribe(audio_path)
        except media.MediaUnavailable as exc:
            raise _media_failure(exc) from None

    persisted = _persist_asr_segments(db, project, meeting, session, user, result)
    db.commit()
    response.headers["Cache-Control"] = PRIVATE
    return TranscriptionOut(
        provider=result.provider,
        model=result.model,
        language=result.language,
        diarized=bool(result.diarized),
        persisted=persisted,
        transcript=cast(TranscriptOut, _transcript(db, meeting, TRANSCRIPT_READ_LIMIT)),
    )


@router.post("/advisor/turns/{turn_id}/tts", response_model=TtsArtifactOut)
def synthesize_advisor_turn(
    project_id: uuid.UUID,
    meeting_id: uuid.UUID,
    turn_id: uuid.UUID,
    payload: TtsRequestIn,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TtsArtifactOut:
    """Synthesize an already-saved advisor answer with the configured CosyVoice server.

    Returns the real WAV bytes as base64 plus artifact metadata. A disabled backend or a
    non-audio/invalid response is an explicit error, never a fake success.
    """

    _writable(db, user, project_id)
    db.rollback()
    _meeting(db, project_id, meeting_id)
    turn = db.scalar(
        select(MeetingAdvisorTurn).where(
            MeetingAdvisorTurn.id == turn_id,
            MeetingAdvisorTurn.meeting_id == meeting_id,
        )
    )
    if turn is None:
        raise not_found("advisor turn")
    text = turn.answer.strip()
    if not text:
        raise ApiError(422, "no_answer", "this advisor turn has no answer to synthesize")
    if len(text) > settings.media_tts_max_text_chars:
        raise ApiError(
            422,
            "text_too_long",
            "the answer exceeds the configured TTS text limit",
            {"characters": len(text), "limit": settings.media_tts_max_text_chars},
        )

    backend = media.build_tts_backend(settings)
    status = backend.status()
    if not status.available:
        raise ApiError(
            503,
            "tts_unavailable",
            status.reason or "the configured TTS backend is unavailable",
            {"provider": status.provider, "fallback": status.fallback},
        )
    try:
        audio = backend.synthesize(text, voice=payload.voice, speed=payload.speed)
    except media.MediaUnavailable as exc:
        raise _media_failure(exc) from None
    if not audio.data:
        raise ApiError(502, "tts_empty_audio", "the TTS backend returned no audio")

    response.headers["Cache-Control"] = PRIVATE
    return TtsArtifactOut(
        turn_id=turn.id,
        provider=audio.provider,
        content_type=audio.content_type,
        size_bytes=len(audio.data),
        sha256=hashlib.sha256(audio.data).hexdigest(),
        voice=audio.voice,
        speed=audio.speed,
        audio_base64=base64.b64encode(audio.data).decode("ascii"),
    )
