"""Notes and block-anchored annotations (specs/003-p0-notes-annotations.md)."""

import uuid
from collections import defaultdict

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Select, func, select, tuple_
from sqlalchemy.orm import Session, undefer

from researchos import events
from researchos.db import get_db
from researchos.errors import ApiError, not_found
from researchos.models import Note, Paper, PaperBlock, PaperVersion, Project, User
from researchos.pdf_geometry import range_box
from researchos.schemas import (
    NoteAnchorOut,
    NoteAnchorSegmentOut,
    NoteCreate,
    NoteOut,
    NotePatch,
    NotesPage,
)
from researchos.security import ROLE_RANK, current_user, require_project

router = APIRouter(prefix="/projects/{project_id}", tags=["notes"])
MAX_SELECTION_BLOCKS = 16
MAX_SELECTION_CHARS = 20_000
# (version, current parse job, page, content hash) and its hash-free fallback key.
BlockLocation = tuple[uuid.UUID, uuid.UUID, int, str]
PageLocation = tuple[uuid.UUID, uuid.UUID, int]


def _kind(note: Note) -> str:
    if note.anchor is not None:
        return "annotation"
    return "paper" if note.paper_id is not None else "project"


def _event_payload(note: Note) -> dict:
    # No body and no quoted text: the activity log is read by people who may not need either.
    return {"kind": _kind(note), "paper_id": str(note.paper_id) if note.paper_id else None}


def _snapshot(note: Note) -> dict:
    """Project-visible note state for the time machine, never the activity payload."""
    return {
        "body": note.body,
        "body_format": note.body_format,
        "version": note.version,
        "paper_id": str(note.paper_id) if note.paper_id else None,
        "anchor": note.anchor,
    }


def _match_block(matches: list[PaperBlock], snapshot: dict) -> PaperBlock | None:
    # Candidates may come from the page-level fallback when a re-parse changed the content
    # hash. The stored text is still the strongest signal; a different text means stale.
    text = snapshot.get("text")
    if text is not None:
        same_text = [block for block in matches if block.text == text]
        if not same_text:
            return None
        matches = same_text
    if not snapshot.get("range"):
        # Historical whole-block anchors keep pointing at the first duplicate, as before.
        return min(matches, key=lambda block: block.seq, default=None)
    previous_box = snapshot.get("bbox")
    if len(matches) == 1 and not previous_box:
        return matches[0]
    same_position = [block for block in matches if previous_box and block.bbox == previous_box]
    return same_position[0] if len(same_position) == 1 else None


def _location(version: PaperVersion, snapshot: dict) -> BlockLocation:
    assert version.current_parse_job_id is not None
    return (version.id, version.current_parse_job_id, snapshot["page_no"], snapshot["content_hash"])


def _page_location(version: PaperVersion, snapshot: dict) -> PageLocation:
    assert version.current_parse_job_id is not None
    return (version.id, version.current_parse_job_id, snapshot["page_no"])


def _match_segment(matches: list[PaperBlock], snapshot: dict) -> PaperBlock | None:
    candidates = [block for block in matches if block.text == snapshot["text"]]
    for block in candidates:
        if str(block.id) == snapshot["source_block_id"]:
            return block
    return _match_block(candidates, snapshot)


def _segment_out(snapshot: dict, block: PaperBlock | None) -> NoteAnchorSegmentOut:
    span = snapshot.get("range")
    return NoteAnchorSegmentOut(
        page_no=snapshot["page_no"],
        text=snapshot["text"],
        block_id=block.id if block else None,
        bbox=block.bbox if block else None,
        granularity=block.granularity if block else snapshot["granularity"],
        range=span,
        quote=snapshot.get("quote"),
        range_bbox=range_box(block, span) if block else None,
    )


def _anchor_out(
    snapshot: dict,
    version: PaperVersion,
    found: dict[BlockLocation, list[PaperBlock]],
    by_page: dict[PageLocation, list[PaperBlock]],
) -> NoteAnchorOut:
    snapshots = [snapshot, *snapshot.get("continuations", [])]
    composite = len(snapshots) > 1
    blocks: list[PaperBlock] = []
    status = "unparsed"
    if version.current_parse_job_id is not None:
        for item in snapshots:
            # A changed content hash means the anchor's original block is gone. Re-binding
            # from a same-page lookalike would hide that change, so only the exact hash counts.
            candidates = found.get(_location(version, item), [])
            block = (
                _match_segment(candidates, item) if composite else _match_block(candidates, item)
            )
            if block is None:
                break
            if composite:
                start, end = item["range"]
                if (
                    not 0 <= start < end <= len(block.text)
                    or block.text[start:end] != item["quote"]
                ):
                    break
                if blocks and block.seq != blocks[-1].seq + 1:
                    break
            blocks.append(block)
        status = "located" if len(blocks) == len(snapshots) else "stale"
    segments = [
        _segment_out(item, blocks[index] if status == "located" else None)
        for index, item in enumerate(snapshots)
    ]
    return NoteAnchorOut(
        **segments[0].model_dump(),
        version_id=version.id,
        version_no=version.version_no,
        status=status,
        parse_job_id=version.current_parse_job_id,
        segments=segments if composite else None,
    )


def _render(
    db: Session, notes: list[Note], user: User, project: Project, role: str
) -> list[NoteOut]:
    """Turn rows into responses. Anchor status is worked out here, against the version's current
    parse, so it is always as fresh as the blocks."""
    paper_ids = {n.paper_id for n in notes if n.paper_id}
    titles = {}
    if paper_ids:
        query = select(Paper.id, Paper.title).where(Paper.id.in_(paper_ids))
        titles = dict(db.execute(query).all())
    authors = {}
    author_ids = {n.author_id for n in notes}
    if author_ids:
        authors = dict(
            db.execute(select(User.id, User.display_name).where(User.id.in_(author_ids))).all()
        )
    version_ids = {n.version_id for n in notes if n.version_id}
    versions: dict[uuid.UUID, PaperVersion] = {}
    if version_ids:
        found_versions = db.scalars(select(PaperVersion).where(PaperVersion.id.in_(version_ids)))
        versions = {v.id: v for v in found_versions}
    pages: set[PageLocation] = set()
    for n in notes:
        version = versions[n.version_id] if n.version_id else None
        if n.anchor and version and version.current_parse_job_id:
            for item in [n.anchor, *n.anchor.get("continuations", [])]:
                pages.add(_page_location(version, item))
    found: dict[BlockLocation, list[PaperBlock]] = defaultdict(list)
    by_page: dict[PageLocation, list[PaperBlock]] = defaultdict(list)
    if pages:
        # Query by page rather than by hash so a re-parse that changes block hashes can still
        # re-bind by text and reliable block position. Blocks are grouped by both keys below.
        location = tuple_(
            PaperBlock.paper_version_id,
            PaperBlock.parse_job_id,
            PaperBlock.page_no,
        )
        blocks_query = (
            select(PaperBlock)
            .where(
                location.in_(pages),
                PaperBlock.project_id == project.id,
                PaperBlock.workspace_id == project.workspace_id,
            )
            .order_by(PaperBlock.seq)
        )
        if any(note.anchor and note.anchor.get("range") for note in notes):
            blocks_query = blocks_query.options(undefer(PaperBlock.char_boxes))
        rows = db.scalars(blocks_query)
        for block in rows:
            page_key = (block.paper_version_id, block.parse_job_id, block.page_no)
            found[(*page_key, block.content_hash)].append(block)
            by_page[page_key].append(block)

    writable = project.status == "active" and ROLE_RANK[role] >= ROLE_RANK["member"]
    manager = ROLE_RANK[role] >= ROLE_RANK["admin"]
    out = []
    for note in notes:
        anchor = None
        if note.anchor is not None and note.version_id is not None:
            anchor = _anchor_out(note.anchor, versions[note.version_id], found, by_page)
        mine = note.author_id == user.id
        out.append(
            NoteOut(
                id=note.id,
                kind=_kind(note),
                paper_id=note.paper_id,
                paper_title=titles.get(note.paper_id) if note.paper_id else None,
                author_id=note.author_id,
                author_name=authors.get(note.author_id, ""),
                body=note.body,
                body_format=note.body_format,
                version=note.version,
                editable=writable and mine,
                deletable=writable and (mine or manager),
                anchor=anchor,
                created_at=note.created_at,
                updated_at=note.updated_at,
            )
        )
    return out


def _load_note(db: Session, project_id: uuid.UUID, note_id: uuid.UUID, lock: bool = False) -> Note:
    query = select(Note).where(Note.id == note_id, Note.project_id == project_id)
    note = db.scalar(query.with_for_update() if lock else query)
    if note is None:
        raise not_found("note")
    return note


def _anchor_snapshot(
    db: Session,
    project: Project,
    paper: Paper,
    version_id: uuid.UUID,
    block_id: uuid.UUID,
    requested_range: tuple[int, int] | None = None,
    end_block_id: uuid.UUID | None = None,
) -> tuple[PaperVersion, dict]:
    query = select(PaperVersion).where(
        PaperVersion.id == version_id, PaperVersion.project_id == project.id
    )
    # Hold the current-parse pointer in place until the new composite snapshot is stored.
    version = db.scalar(query.with_for_update(read=True) if end_block_id else query)
    if version is None:
        raise not_found("paper version")
    if version.paper_id != paper.id:
        raise ApiError(422, "invalid_anchor", "the version does not belong to this paper")
    block_query = select(PaperBlock).where(
        PaperBlock.workspace_id == project.workspace_id,
        PaperBlock.project_id == project.id,
        PaperBlock.paper_version_id == version.id,
        PaperBlock.parse_job_id == version.current_parse_job_id,
    )
    if end_block_id is not None:
        assert requested_range is not None
        return version, _composite_snapshot(
            db, block_query, block_id, end_block_id, requested_range
        )
    block = db.scalar(block_query.where(PaperBlock.id == block_id))
    if not block:
        raise ApiError(
            422,
            "invalid_anchor",
            "the block is not part of the current parse of this version",
        )
    return version, _block_snapshot(block, requested_range)


def _block_snapshot(block: PaperBlock, span: tuple[int, int] | None) -> dict:
    snapshot = {
        "page_no": block.page_no,
        "text": block.text,
        "content_hash": block.content_hash,
        "bbox": block.bbox,
        "granularity": block.granularity,
        "block_seq": block.seq,
    }
    if span is not None:
        start, end = span
        if not 0 <= start < end <= len(block.text):
            raise ApiError(
                422,
                "invalid_anchor",
                "the range does not fit inside the block's text",
                {"length": len(block.text)},
            )
        # The quote is cut here, from the block the server just read; a client cannot supply it.
        snapshot["range"] = [start, end]
        snapshot["quote"] = block.text[start:end]
    return snapshot


def _composite_snapshot(
    db: Session,
    query: Select[PaperBlock],
    first_id: uuid.UUID,
    last_id: uuid.UUID,
    span: tuple[int, int],
) -> dict:
    endpoints = dict(
        db.execute(
            query.with_only_columns(PaperBlock.id, PaperBlock.seq).where(
                PaperBlock.id.in_((first_id, last_id))
            )
        ).all()
    )
    if first_id not in endpoints or last_id not in endpoints:
        raise ApiError(422, "invalid_anchor", "both blocks must belong to the current parse")
    first_seq, last_seq = endpoints[first_id], endpoints[last_id]
    if not 1 <= last_seq - first_seq < MAX_SELECTION_BLOCKS:
        raise ApiError(422, "invalid_anchor", "the selection must cover 2 to 16 ordered blocks")

    blocks = list(
        db.scalars(
            query.where(PaperBlock.seq.between(first_seq, last_seq)).order_by(PaperBlock.seq)
        )
    )
    if len(blocks) != last_seq - first_seq + 1:
        raise ApiError(422, "invalid_anchor", "the selection must cover consecutive blocks")
    if sum(len(block.text) for block in blocks) > MAX_SELECTION_CHARS:
        raise ApiError(422, "invalid_anchor", "the selected blocks exceed 20000 characters")

    snapshots = []
    for index, block in enumerate(blocks):
        start = span[0] if index == 0 else 0
        end = span[1] if index == len(blocks) - 1 else len(block.text)
        snapshot = _block_snapshot(block, (start, end))
        if not snapshot["quote"].strip():
            raise ApiError(422, "invalid_anchor", "each selected block must contain text")
        snapshot["source_block_id"] = str(block.id)
        snapshots.append(snapshot)
    first, *continuations = snapshots
    first["continuations"] = continuations
    return first


@router.get("/notes", response_model=NotesPage)
def list_notes(
    project_id: uuid.UUID,
    paper_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NotesPage:
    project, role = require_project(db, user, project_id, "viewer")
    where = [Note.project_id == project.id]
    if paper_id is not None:
        where.append(Note.paper_id == paper_id)
    total = db.scalar(select(func.count()).select_from(Note).where(*where)) or 0
    rows = list(
        db.scalars(
            select(Note)
            .where(*where)
            .order_by(Note.created_at.desc(), Note.id)
            .limit(limit)
            .offset(offset)
        )
    )
    return NotesPage(
        items=_render(db, rows, user, project, role), total=total, offset=offset, limit=limit
    )


@router.post("/notes", response_model=NoteOut, status_code=201)
def create_note(
    project_id: uuid.UUID,
    payload: NoteCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NoteOut:
    project, role = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    if payload.anchor is not None and payload.paper_id is None:
        raise ApiError(422, "invalid_anchor", "an annotation needs the paper it belongs to")
    if payload.anchor is None and not payload.body:
        raise ApiError(422, "validation_error", "the note is empty", {"fields": [{"loc": "body"}]})
    paper = None
    if payload.paper_id is not None:
        paper = db.scalar(
            select(Paper).where(Paper.id == payload.paper_id, Paper.project_id == project.id)
        )
        if paper is None:
            raise not_found("paper")
    version_id = None
    anchor = None
    if payload.anchor is not None and paper is not None:
        wanted = None
        if (payload.anchor.start is None) != (payload.anchor.end is None):
            raise ApiError(422, "invalid_anchor", "start and end must be given together")
        if payload.anchor.start is not None and payload.anchor.end is not None:
            wanted = (payload.anchor.start, payload.anchor.end)
        if payload.anchor.end_block_id is not None and wanted is None:
            raise ApiError(422, "invalid_anchor", "a cross-block selection needs both offsets")
        version, anchor = _anchor_snapshot(
            db,
            project,
            paper,
            payload.anchor.version_id,
            payload.anchor.block_id,
            wanted,
            payload.anchor.end_block_id,
        )
        version_id = version.id
    note = Note(
        workspace_id=project.workspace_id,
        project_id=project.id,
        paper_id=paper.id if paper else None,
        version_id=version_id,
        author_id=user.id,
        body=payload.body,
        body_format=payload.body_format,
        anchor=anchor,
        version=1,
    )
    db.add(note)
    db.flush()
    events.record(
        db,
        event_type="note.created",
        object_type="note",
        object_id=note.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload=_event_payload(note),
        snapshot=_snapshot(note),
    )
    db.commit()
    db.refresh(note)
    return _render(db, [note], user, project, role)[0]


@router.patch("/notes/{note_id}", response_model=NoteOut)
def update_note(
    project_id: uuid.UUID,
    note_id: uuid.UUID,
    payload: NotePatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> NoteOut:
    project, role = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    note = _load_note(db, project_id, note_id, lock=True)
    if note.author_id != user.id:
        raise ApiError(403, "forbidden", "only the author can edit a note")
    if note.version != payload.expected_version:
        raise ApiError(
            409,
            "version_conflict",
            "the note changed since it was loaded",
            {"current_version": note.version},
        )
    if note.anchor is None and not payload.body:
        raise ApiError(422, "validation_error", "the note is empty", {"fields": [{"loc": "body"}]})
    note.body = payload.body
    if "body_format" in payload.model_fields_set:
        note.body_format = payload.body_format
    note.version += 1
    events.record(
        db,
        event_type="note.updated",
        object_type="note",
        object_id=note.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload=_event_payload(note),
        snapshot=_snapshot(note),
    )
    db.commit()
    db.refresh(note)
    return _render(db, [note], user, project, role)[0]


@router.delete("/notes/{note_id}", status_code=204)
def delete_note(
    project_id: uuid.UUID,
    note_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    project, role = require_project(db, user, project_id, "member")
    if project.status != "active":
        raise ApiError(409, "project_archived", "archived projects are read-only")
    note = _load_note(db, project_id, note_id, lock=True)
    if note.author_id != user.id and ROLE_RANK[role] < ROLE_RANK["admin"]:
        raise ApiError(403, "forbidden", "only the author or an admin can delete a note")
    events.record(
        db,
        event_type="note.deleted",
        object_type="note",
        object_id=note.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        actor_id=user.id,
        payload=_event_payload(note),
        snapshot=_snapshot(note),
    )
    db.delete(note)
    db.commit()
