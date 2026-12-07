"""Request/response models. Unknown fields are rejected so silent typos surface as 422."""

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    PlainSerializer,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from researchos.models import NOTIFICATION_EVENT_TYPES, NoteBodyFormat


def _utc_iso(value: datetime) -> str:
    """Serialize an aware/naive timestamp as UTC with an explicit ``+00:00`` offset."""

    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


# Meeting responses promise UTC ISO 8601 with an explicit offset; pydantic's default writer
# emits ``Z`` for UTC, which some clients and the acceptance tests treat as a different form.
UtcDateTime = Annotated[datetime, PlainSerializer(_utc_iso, return_type=str)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RegisterRequest(Strict):
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    workspace_name: str | None = Field(default=None, min_length=1, max_length=200)


class LoginRequest(Strict):
    email: EmailStr
    password: str = Field(max_length=200)


class UserOut(Out):
    id: uuid.UUID
    email: str
    display_name: str


class WorkspaceIn(Strict):
    name: str = Field(min_length=1, max_length=200)


class WorkspaceOut(Out):
    id: uuid.UUID
    name: str
    role: str | None = None
    research_role: str | None = None
    capabilities: list[str] | None = None
    expires_at: datetime | None = None


_LEGACY_ROLE = "^(owner|admin|member|viewer)$"
_RESEARCH_ROLE = "^(student|advisor|admin|owner|external)$"


def _capability_list(value: list[str] | None) -> list[str] | None:
    """Reject malformed capability lists before endpoint-specific role checks."""
    if value is None:
        return None
    if not value:
        raise ValueError("capabilities must not be empty")
    if len(set(value)) != len(value):
        raise ValueError("capabilities must not contain duplicates")
    known = {"view", "edit", "run", "share", "manage"}
    unknown = sorted(set(value) - known)
    if unknown:
        raise ValueError(f"unknown capabilities: {', '.join(unknown)}")
    if "view" not in value:
        raise ValueError("capabilities must include view")
    return value


def _aware_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("expires_at must include a UTC offset")
    return value.astimezone(UTC)


class MemberIn(Strict):
    email: EmailStr
    role: str | None = Field(default=None, pattern=_LEGACY_ROLE)
    research_role: str | None = Field(default=None, pattern=_RESEARCH_ROLE)
    capabilities: list[str] | None = None
    expires_at: datetime | None = None

    @field_validator("capabilities")
    @classmethod
    def _capabilities(cls, value: list[str] | None) -> list[str] | None:
        return _capability_list(value)

    @field_validator("expires_at")
    @classmethod
    def _expires_at(cls, value: datetime | None) -> datetime | None:
        return _aware_utc(value)

    @model_validator(mode="after")
    def _role_present(self):
        if self.role is None and self.research_role is None:
            raise ValueError("role or research_role is required")
        return self


class RoleIn(Strict):
    role: str | None = Field(default=None, pattern=_LEGACY_ROLE)
    research_role: str | None = Field(default=None, pattern=_RESEARCH_ROLE)
    capabilities: list[str] | None = None
    expires_at: datetime | None = None

    @field_validator("capabilities")
    @classmethod
    def _capabilities(cls, value: list[str] | None) -> list[str] | None:
        return _capability_list(value)

    @field_validator("expires_at")
    @classmethod
    def _expires_at(cls, value: datetime | None) -> datetime | None:
        return _aware_utc(value)

    @model_validator(mode="after")
    def _change_present(self):
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        return self


class MemberOut(Out):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: str
    research_role: str
    capabilities: list[str]
    expires_at: datetime | None = None


class ProjectIn(Strict):
    name: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=20_000)
    background: str = Field(default="", max_length=20_000)


class ProjectPatch(Strict):
    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    goal: str | None = Field(default=None, max_length=20_000)
    background: str | None = Field(default=None, max_length=20_000)
    status: str | None = Field(default=None, pattern="^(active|archived)$")


class ProjectOut(Out):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    goal: str
    background: str
    status: str
    version: int
    created_at: datetime
    updated_at: datetime


class JobOut(Out):
    id: uuid.UUID
    kind: str
    subject_id: uuid.UUID
    status: str
    stage: str | None
    attempts: int
    max_attempts: int
    parser: str
    cancel_requested: bool
    error_code: str | None
    error_message: str | None
    result: dict
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class VersionOut(Out):
    id: uuid.UUID
    version_no: int
    sha256: str
    size_bytes: int
    original_filename: str
    page_count: int | None
    current_parse_job_id: uuid.UUID | None
    created_at: datetime


class PaperPatch(Strict):
    citation_key: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}$")
    expected_citation_key: str | None = Field(default=None, max_length=96)
    title: str | None = Field(default=None, max_length=2000)
    authors: list[str] | None = Field(default=None, max_length=500)
    year: int | None = Field(default=None, ge=1000, le=3000)
    doi: str | None = Field(default=None, max_length=255)
    arxiv_id: str | None = Field(default=None, max_length=64)


class PaperOut(BaseModel):
    citation_key: str | None
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    title: str | None
    authors: list[str]
    year: int | None
    doi: str | None
    arxiv_id: str | None
    abstract: str | None
    venue: str | None
    source_links: dict | None
    metadata_provenance: dict
    current_version: VersionOut | None
    parse_job: JobOut | None
    created_at: datetime


class PapersPage(BaseModel):
    items: list[PaperOut]
    total: int
    offset: int
    limit: int
    worker_online: bool


class BlockOut(Out):
    id: uuid.UUID
    seq: int
    page_no: int
    kind: str
    text: str
    bbox: list[float] | None
    granularity: str
    content_hash: str


class FigureOut(BaseModel):
    id: uuid.UUID
    kind: Literal["figure", "table"]
    label: str
    page_no: int
    caption: str
    caption_bbox: list[float] | None
    bbox: list[float] | None
    has_image: bool


class FiguresOut(BaseModel):
    parsed: bool
    extracted: bool
    items: list[FigureOut]


class BlocksPage(BaseModel):
    items: list[BlockOut]
    total: int
    offset: int
    limit: int
    # False means no parse has succeeded yet, as opposed to a parse that found nothing.
    parsed: bool


class PaperStructureItem(BaseModel):
    id: uuid.UUID
    seq: int
    kind: Literal["section_header", "table"]
    title: str | None
    page_no: int
    bbox: list[float] | None


class PaperStructure(BaseModel):
    version_id: uuid.UUID
    parse_job_id: uuid.UUID | None
    parser: str | None
    docling_available: bool
    truncated: bool = False
    items: list[PaperStructureItem]


class VersionReadingPatch(Strict):
    read: StrictBool


class VersionReadingState(BaseModel):
    version_id: uuid.UUID
    read: bool
    read_at: datetime | None


class SelectionGeometryItem(BaseModel):
    block_id: uuid.UUID
    boxes: list[list[float] | None]


class SelectionGeometry(BaseModel):
    version_id: uuid.UUID
    parse_job_id: uuid.UUID | None
    page_no: int
    items: list[SelectionGeometryItem]


class EventOut(Out):
    id: uuid.UUID
    event_type: str
    object_type: str
    object_id: uuid.UUID
    payload: dict
    created_at: datetime
    project_id: uuid.UUID | None
    actor_id: uuid.UUID | None


class SearchIn(Strict):
    query: str = Field(min_length=1, max_length=300)
    sources: list[str] | None = None
    year_from: int | None = Field(default=None, ge=1500)
    year_to: int | None = Field(default=None, ge=1500)
    limit: int = Field(default=20, ge=1, le=25)


class PublicSearchIn(SearchIn):
    remote_semantic: StrictBool = False


class MultiRoundSearchIn(Strict):
    """A research question turned into bounded rounds of sub-queries (LIT-09)."""

    question: str = Field(min_length=1, max_length=500)
    sources: list[str] | None = None
    language: Literal["zh", "en"] = "zh"
    max_rounds: int = Field(default=2, ge=1, le=4)
    max_results: int = Field(default=20, ge=1, le=50)


class ImportIn(Strict):
    doi: str | None = Field(default=None, max_length=255)
    arxiv_id: str | None = Field(default=None, max_length=200)


NOTE_MAX_CHARS = 20000


def _clean_note_body(value: str) -> str:
    value = value.strip()
    if len(value) > NOTE_MAX_CHARS:
        raise ValueError(f"the note is longer than {NOTE_MAX_CHARS} characters")
    if any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value):
        raise ValueError("the note contains control characters")
    return value


class NoteAnchorIn(Strict):
    version_id: uuid.UUID
    block_id: uuid.UUID
    # Code-point offsets are half-open. If end_block_id is provided, end measures that block.
    start: StrictInt | None = None
    end: StrictInt | None = None
    end_block_id: uuid.UUID | None = None


class NoteCreate(Strict):
    body: str
    body_format: NoteBodyFormat = "plain"
    paper_id: uuid.UUID | None = None
    anchor: NoteAnchorIn | None = None

    @field_validator("body")
    @classmethod
    def _body(cls, value: str) -> str:
        return _clean_note_body(value)


class NotePatch(Strict):
    body: str
    body_format: NoteBodyFormat = "plain"
    expected_version: int = Field(ge=1)

    @field_validator("body")
    @classmethod
    def _body(cls, value: str) -> str:
        return _clean_note_body(value)


class NoteAnchorSegmentOut(BaseModel):
    page_no: int
    text: str
    block_id: uuid.UUID | None
    bbox: list[float] | None
    granularity: str
    range: list[int] | None = None
    quote: str | None = None
    range_bbox: list[float] | None = None


class NoteAnchorOut(NoteAnchorSegmentOut):
    version_id: uuid.UUID
    version_no: int
    status: str  # located | stale | unparsed
    parse_job_id: uuid.UUID | None = None
    segments: list[NoteAnchorSegmentOut] | None = None


class NoteOut(BaseModel):
    id: uuid.UUID
    kind: str  # project | paper | annotation
    paper_id: uuid.UUID | None
    paper_title: str | None
    author_id: uuid.UUID
    author_name: str
    body: str
    body_format: NoteBodyFormat
    version: int
    editable: bool
    deletable: bool
    anchor: NoteAnchorOut | None
    created_at: datetime
    updated_at: datetime


class NotesPage(BaseModel):
    items: list[NoteOut]
    total: int
    offset: int
    limit: int


TaskStatus = Literal["todo", "doing", "blocked", "done", "cancelled"]
TaskPriority = Literal["low", "normal", "high"]


def _plain_text(value: str, *, limit: int, field: str) -> str:
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f"{field} is longer than {limit} characters")
    if any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value):
        raise ValueError(f"{field} contains control characters")
    return value


def _title(value: str) -> str:
    value = _plain_text(value, limit=200, field="the title")
    if not value:
        raise ValueError("the title is empty")
    return value


def _reason(value: str | None) -> str | None:
    if value is None:
        return None
    return _plain_text(value, limit=500, field="the reason") or None


class TaskRefOut(BaseModel):
    id: uuid.UUID
    title: str
    status: str


class TaskCreate(Strict):
    title: str
    description: str = ""
    status: Literal["todo", "doing", "blocked"] = "todo"
    priority: TaskPriority = "normal"
    blocked_reason: str | None = None
    assignee_id: uuid.UUID | None = None
    start_date: date | None = None
    due_date: date | None = None
    paper_id: uuid.UUID | None = None
    origin: Literal["user", "ai_draft"] = "user"
    dependency_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)

    _title_ok = field_validator("title")(lambda cls, v: _title(v))
    _description_ok = field_validator("description")(
        lambda cls, v: _plain_text(v, limit=5000, field="the description")
    )
    _reason_ok = field_validator("blocked_reason")(lambda cls, v: _reason(v))


class TaskPatch(Strict):
    expected_version: int = Field(ge=1)
    title: str | None = None
    description: str | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    blocked_reason: str | None = None
    assignee_id: uuid.UUID | None = None
    start_date: date | None = None
    due_date: date | None = None
    paper_id: uuid.UUID | None = None
    dependency_ids: list[uuid.UUID] | None = Field(default=None, max_length=20)

    @field_validator("title")
    @classmethod
    def _title_ok(cls, v: str | None) -> str | None:
        if v is None:
            raise ValueError("the title cannot be cleared")
        return _title(v)

    @field_validator("description")
    @classmethod
    def _description_ok(cls, v: str | None) -> str | None:
        if v is None:
            raise ValueError("the description cannot be cleared; send an empty string")
        return _plain_text(v, limit=5000, field="the description")

    @field_validator("status", "priority", "dependency_ids")
    @classmethod
    def _not_null(cls, v):
        if v is None:
            raise ValueError("this field cannot be cleared")
        return v

    _reason_ok = field_validator("blocked_reason")(lambda cls, v: _reason(v))


class TaskOut(BaseModel):
    id: uuid.UUID
    title: str
    description: str
    status: str
    priority: str
    blocked_reason: str | None
    assignee_id: uuid.UUID | None
    assignee_name: str | None
    assignee_active: bool | None
    start_date: date | None
    due_date: date | None
    overdue: bool
    paper_id: uuid.UUID | None
    paper_title: str | None
    origin: str
    created_by: uuid.UUID
    created_by_name: str
    completed_at: datetime | None
    version: int
    editable: bool
    deletable: bool
    dependencies: list[TaskRefOut]
    created_at: datetime
    updated_at: datetime


class TasksPage(BaseModel):
    items: list[TaskOut]
    total: int
    offset: int
    limit: int
    counts: dict[str, int]


def _place(value: str | None) -> str | None:
    if value is None:
        return None
    return _plain_text(value, limit=200, field="the location") or None


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("the time needs a time zone offset, for example +08:00 or Z")
    if not 2000 <= value.astimezone(UTC).year <= 2100:
        raise ValueError("the year must be between 2000 and 2100")
    return value.astimezone(UTC)


class MeetingScheduleFields(Strict):
    starts_at: datetime | None = None
    starts_local: datetime | None = None
    timezone: str | None = Field(None, min_length=1, max_length=128)
    repeat_weeks: StrictInt | None = None
    repeat_until: date | None = None
    duration_minutes: int | None = Field(None, strict=True, ge=1, le=1440)

    @field_validator("starts_at")
    @classmethod
    def _time_ok(cls, value: datetime | None) -> datetime:
        if value is None:
            raise ValueError("the time cannot be cleared")
        return _aware(value)

    @field_validator("starts_local")
    @classmethod
    def _local_ok(cls, value: datetime | None) -> datetime:
        if value is None or value.tzinfo is not None or not 2000 <= value.year <= 2100:
            raise ValueError("use a local date and time between 2000 and 2100 without an offset")
        return value

    @model_validator(mode="after")
    def _one_time(self):
        if self.starts_at is not None and self.starts_local is not None:
            raise ValueError("provide either starts_at or starts_local")
        return self


class MeetingCreate(MeetingScheduleFields):
    title: str
    location: str | None = None

    _title_ok = field_validator("title")(lambda cls, v: _title(v))
    _place_ok = field_validator("location")(lambda cls, v: _place(v))

    @model_validator(mode="after")
    def _start_required(self):
        if self.starts_at is None and self.starts_local is None:
            raise ValueError("the meeting needs a start time")
        return self


class MeetingPatch(MeetingScheduleFields):
    expected_version: int = Field(ge=1)
    title: str | None = None
    location: str | None = None

    @field_validator("title")
    @classmethod
    def _title_ok(cls, v: str | None) -> str | None:
        if v is None:
            raise ValueError("the title cannot be cleared")
        return _title(v)

    _place_ok = field_validator("location")(lambda cls, v: _place(v))


class MeetingCancel(Strict):
    expected_version: int = Field(ge=1)


class MeetingOccurrencePatch(MeetingCancel):
    action: Literal["cancel", "move"]
    starts_local: datetime | None = None

    @model_validator(mode="after")
    def _valid_move(self):
        if self.action == "move":
            if (
                self.starts_local is None
                or self.starts_local.tzinfo is not None
                or not (2000 <= self.starts_local.year <= 2100)
            ):
                raise ValueError("move requires a local date and time without an offset")
        elif self.starts_local is not None:
            raise ValueError("cancel does not accept a new time")
        return self


class MeetingOccurrenceOut(BaseModel):
    id: uuid.UUID
    original_starts_at: datetime
    starts_at: datetime
    ends_at: datetime | None


class MeetingOut(BaseModel):
    id: uuid.UUID
    title: str
    starts_at: datetime
    location: str | None
    timezone: str | None
    repeat_weeks: int | None
    repeat_until: date | None
    duration_minutes: int | None
    cancelled_at: datetime | None
    occurrences: list[MeetingOccurrenceOut]
    past: bool
    created_by: uuid.UUID
    created_by_name: str
    version: int
    editable: bool
    deletable: bool
    created_at: datetime
    updated_at: datetime


class MeetingsPage(BaseModel):
    items: list[MeetingOut]
    total: int


def _submission_zone(value: str) -> str:
    """Accept an IANA name, rejecting the aliases and prefixes that are not portable."""
    if value in {"localtime", "posixrules"} or value.startswith(("posix/", "right/")):
        raise ValueError("choose a valid IANA time zone")
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("choose a valid IANA time zone") from error
    return value


def _submission_text(value: str, *, limit: int, field: str) -> str:
    result = _plain_text(value, limit=limit, field=field)
    if not result:
        raise ValueError(f"{field} is empty")
    return result


class SubmissionDeadlineCreate(Strict):
    venue: str
    deadline_at: datetime
    timezone: str = Field(min_length=1, max_length=128)
    date_source: str
    verified_at: datetime | None = None

    @field_validator("venue")
    @classmethod
    def _venue_ok(cls, value: str) -> str:
        return _submission_text(value, limit=200, field="the venue")

    @field_validator("deadline_at")
    @classmethod
    def _deadline_ok(cls, value: datetime) -> datetime:
        return _aware(value)

    @field_validator("timezone")
    @classmethod
    def _timezone_ok(cls, value: str) -> str:
        return _submission_zone(value)

    @field_validator("date_source")
    @classmethod
    def _source_ok(cls, value: str) -> str:
        return _submission_text(value, limit=2000, field="the date source")

    @field_validator("verified_at")
    @classmethod
    def _verified_ok(cls, value: datetime | None) -> datetime | None:
        return None if value is None else _aware(value)


class SubmissionDeadlinePatch(Strict):
    expected_version: int = Field(ge=1)
    venue: str | None = None
    deadline_at: datetime | None = None
    timezone: str | None = None
    date_source: str | None = None
    verified_at: datetime | None = None

    @field_validator("venue")
    @classmethod
    def _venue_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the venue cannot be cleared")
        return _submission_text(value, limit=200, field="the venue")

    @field_validator("deadline_at")
    @classmethod
    def _deadline_ok(cls, value: datetime | None) -> datetime:
        if value is None:
            raise ValueError("the deadline cannot be cleared")
        return _aware(value)

    @field_validator("timezone")
    @classmethod
    def _timezone_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the timezone cannot be cleared")
        return _submission_zone(value)

    @field_validator("date_source")
    @classmethod
    def _source_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the date source cannot be cleared")
        return _submission_text(value, limit=2000, field="the date source")

    @field_validator("verified_at")
    @classmethod
    def _verified_ok(cls, value: datetime | None) -> datetime | None:
        return None if value is None else _aware(value)


class SubmissionDeadlineOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    venue: str
    deadline_at: datetime
    timezone: str
    date_source: str
    verified_at: datetime | None
    seconds_until: int
    past: bool
    created_by: uuid.UUID
    version: int
    editable: bool
    deletable: bool
    created_at: datetime
    updated_at: datetime


class SubmissionDeadlinesPage(BaseModel):
    items: list[SubmissionDeadlineOut]
    total: int


MemoryKindName = Literal["fact", "context", "preference", "constraint"]
DecisionStatusName = Literal["open", "superseded", "revisit"]
MemorySourceType = Literal[
    "paper", "note", "task", "meeting", "submission", "milestone", "decision"
]


def _memory_title(value: str) -> str:
    """One line, 1-200 characters; control characters never reach the database."""
    result = " ".join(value.split())
    if not 1 <= len(result) <= 200:
        raise ValueError("the title must be 1 to 200 characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in result):
        raise ValueError("the title contains control characters")
    return result


def _memory_body(value: str, *, field: str = "the body") -> str:
    result = _plain_text(value, limit=5000, field=field)
    if not result:
        raise ValueError(f"{field} is empty")
    return result


def _memory_optional_text(value: str, *, field: str) -> str:
    return _plain_text(value, limit=5000, field=field)


class MemorySourceRef(Strict):
    object_type: MemorySourceType
    object_id: uuid.UUID
    label: str | None = None

    @field_validator("label")
    @classmethod
    def _label_ok(cls, value: str | None) -> str | None:
        if value is None:
            return None
        result = " ".join(value.split())
        if len(result) > 200:
            raise ValueError("the source label is longer than 200 characters")
        return result or None


class MemorySourceRefOut(BaseModel):
    object_type: str
    object_id: uuid.UUID
    label: str | None = None


class ProjectMemoryCreate(Strict):
    kind: MemoryKindName
    title: str
    body: str
    source_refs: list[MemorySourceRef] = Field(default_factory=list, max_length=20)

    _title_ok = field_validator("title")(lambda cls, v: _memory_title(v))
    _body_ok = field_validator("body")(lambda cls, v: _memory_body(v))


class ProjectMemoryPatch(Strict):
    expected_version: int = Field(ge=1)
    kind: MemoryKindName | None = None
    title: str | None = None
    body: str | None = None
    source_refs: list[MemorySourceRef] | None = Field(default=None, max_length=20)

    @field_validator("kind")
    @classmethod
    def _kind_ok(cls, value: MemoryKindName | None) -> MemoryKindName:
        if value is None:
            raise ValueError("the kind cannot be cleared")
        return value

    @field_validator("title")
    @classmethod
    def _title_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the title cannot be cleared")
        return _memory_title(value)

    @field_validator("body")
    @classmethod
    def _body_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the body cannot be cleared")
        return _memory_body(value)

    @field_validator("source_refs")
    @classmethod
    def _refs_ok(cls, value: list[MemorySourceRef] | None) -> list[MemorySourceRef]:
        if value is None:
            raise ValueError("send an empty list to clear the sources")
        return value


class ProjectMemoryOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    kind: str
    title: str
    body: str
    source_refs: list[MemorySourceRefOut]
    created_by: uuid.UUID
    updated_by: uuid.UUID
    version: int
    editable: bool
    deletable: bool
    created_at: datetime
    updated_at: datetime


class ProjectMemoriesPage(BaseModel):
    items: list[ProjectMemoryOut]
    total: int
    offset: int
    limit: int


class ProjectMemoryContext(BaseModel):
    items: list[ProjectMemoryOut]
    total: int
    limit: int


class DecisionCreate(Strict):
    title: str
    decision: str
    rationale: str = ""
    alternatives: str = ""
    status: DecisionStatusName = "open"
    decided_at: datetime | None = None
    review_at: datetime | None = None

    _title_ok = field_validator("title")(lambda cls, v: _memory_title(v))
    _decision_ok = field_validator("decision")(lambda cls, v: _memory_body(v, field="the decision"))
    _rationale_ok = field_validator("rationale")(
        lambda cls, v: _memory_optional_text(v, field="the rationale")
    )
    _alternatives_ok = field_validator("alternatives")(
        lambda cls, v: _memory_optional_text(v, field="the alternatives")
    )

    @field_validator("decided_at", "review_at")
    @classmethod
    def _instant_ok(cls, value: datetime | None) -> datetime | None:
        return None if value is None else _aware(value)


class DecisionPatch(Strict):
    expected_version: int = Field(ge=1)
    title: str | None = None
    decision: str | None = None
    rationale: str | None = None
    alternatives: str | None = None
    status: DecisionStatusName | None = None
    decided_at: datetime | None = None
    review_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the title cannot be cleared")
        return _memory_title(value)

    @field_validator("decision")
    @classmethod
    def _decision_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the decision cannot be cleared")
        return _memory_body(value, field="the decision")

    @field_validator("rationale")
    @classmethod
    def _rationale_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the rationale cannot be cleared; send an empty string")
        return _memory_optional_text(value, field="the rationale")

    @field_validator("alternatives")
    @classmethod
    def _alternatives_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the alternatives cannot be cleared; send an empty string")
        return _memory_optional_text(value, field="the alternatives")

    @field_validator("status")
    @classmethod
    def _status_ok(cls, value: DecisionStatusName | None) -> DecisionStatusName:
        if value is None:
            raise ValueError("the status cannot be cleared")
        return value

    @field_validator("decided_at")
    @classmethod
    def _decided_ok(cls, value: datetime | None) -> datetime:
        if value is None:
            raise ValueError("the decided time cannot be cleared")
        return _aware(value)

    @field_validator("review_at")
    @classmethod
    def _review_ok(cls, value: datetime | None) -> datetime | None:
        # An explicit null clears the review date (the "mark reviewed" action).
        return None if value is None else _aware(value)


class DecisionOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    decision: str
    rationale: str
    alternatives: str
    status: str
    decided_at: datetime
    review_at: datetime | None
    due: bool
    created_by: uuid.UUID
    updated_by: uuid.UUID
    version: int
    editable: bool
    deletable: bool
    created_at: datetime
    updated_at: datetime


class DecisionsPage(BaseModel):
    items: list[DecisionOut]
    total: int
    offset: int
    limit: int


class RemindersPage(BaseModel):
    items: list[DecisionOut]
    total: int
    now: datetime
    horizon_days: int


class WorkspaceReminderOut(DecisionOut):
    project_name: str


class WorkspaceRemindersPage(BaseModel):
    items: list[WorkspaceReminderOut]
    total: int
    now: datetime
    horizon_days: int


def _acceptance_text(value: str | None) -> str:
    if value is None:
        raise ValueError("verification text is required")
    result = _plain_text(value, limit=2000, field="verification text")
    if not result:
        raise ValueError("verification text is required")
    return result


class MilestoneCreate(Strict):
    title: str
    criteria: str
    due_date: date | None = None

    _title_ok = field_validator("title")(lambda cls, v: _title(v))
    _criteria_ok = field_validator("criteria")(lambda cls, v: _acceptance_text(v))


class MilestonePatch(Strict):
    expected_version: int = Field(ge=1)
    title: str | None = None
    criteria: str | None = None
    due_date: date | None = None

    @field_validator("title")
    @classmethod
    def _title_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("title is required")
        return _title(value)

    _criteria_ok = field_validator("criteria")(lambda cls, v: _acceptance_text(v))


class MilestoneTransition(Strict):
    expected_version: int = Field(ge=1)
    action: Literal["accept", "reopen", "archive", "restore"]
    verification: str | None = None

    @model_validator(mode="after")
    def _verification_ok(self):
        if self.action == "accept":
            self.verification = _acceptance_text(self.verification)
        elif self.verification is not None:
            raise ValueError("verification is only used when accepting a milestone")
        return self


class MilestoneOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    version: int
    current_version: int
    title: str
    criteria: str
    due_date: date | None
    state: str
    verification: str | None
    updated_by: uuid.UUID
    updated_at: datetime


class MilestonesPage(BaseModel):
    items: list[MilestoneOut]
    total: int


class OverviewMeeting(BaseModel):
    id: uuid.UUID
    title: str
    starts_at: datetime
    location: str | None
    project_id: uuid.UUID
    project_name: str
    seconds_until: int
    timezone: str | None = None
    occurrence_id: uuid.UUID | None = None


class OverviewSubmission(BaseModel):
    id: uuid.UUID
    venue: str
    deadline_at: datetime
    project_id: uuid.UUID
    project_name: str
    seconds_until: int
    timezone: str
    date_source: str
    verified_at: datetime | None


class OverviewTotals(BaseModel):
    active_projects: int
    archived_projects: int
    papers: int
    open_tasks: int
    overdue_tasks: int
    parsed_papers: int
    noted_papers: int


class OverviewMilestoneProgress(BaseModel):
    accepted: int
    planned: int
    overdue: int


class OverviewProjectProgress(BaseModel):
    completed_tasks: int
    eligible_tasks: int
    percent: int | None
    waiting_tasks: int
    overdue_tasks: int
    empty_reason: Literal["no_tasks", "all_cancelled"] | None
    milestones: OverviewMilestoneProgress


class ReadingCoverage(BaseModel):
    current_versions: int
    read_versions: int


class OverviewWritingProgress(BaseModel):
    manuscripts: int = 0
    outline_only: int = 0
    drafted: int = 0
    unknown: int = 0
    tracked_manuscripts: int = 0
    chapters: int = 0
    confirmed_chapters: int = 0
    current_citations: int = 0
    unchecked_citations: int = 0
    latest_saved_at: datetime | None = None


class OverviewTopicCoverage(BaseModel):
    """One deterministic keyword topic and how many of its papers the viewer has read."""

    term: str
    papers: int
    read_papers: int


class OverviewProject(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    paper_count: int
    parsed_paper_count: int
    noted_paper_count: int
    tasks: dict[str, int]
    progress: OverviewProjectProgress | None
    reading_coverage: ReadingCoverage
    writing_progress: OverviewWritingProgress
    # Terms come from paper titles/abstracts only. Order is stable for the same rows.
    reading_topics: list[OverviewTopicCoverage] = []
    last_activity_at: datetime | None


class OverviewTask(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    priority: str
    due_date: date | None
    overdue: bool
    project_id: uuid.UUID
    project_name: str
    dependencies: list[TaskRefOut]


class OverviewMyTasks(BaseModel):
    total: int
    items: list[OverviewTask]


class OverviewEvent(BaseModel):
    id: uuid.UUID
    event_type: str
    project_id: uuid.UUID | None
    project_name: str | None
    actor_name: str | None
    created_at: datetime
    milestone_id: uuid.UUID | None = None
    milestone_version: int | None = None


class OverviewDay(BaseModel):
    date: date
    total: int
    papers: int
    notes: int
    tasks: int
    projects: int
    meetings: int


class Overview(BaseModel):
    today: date
    task_progress_at: datetime
    reading_coverage: ReadingCoverage
    totals: OverviewTotals
    projects: list[OverviewProject]
    my_tasks: OverviewMyTasks
    recent_events: list[OverviewEvent]
    activity: list[OverviewDay]
    next_meeting: OverviewMeeting | None
    next_submission: OverviewSubmission | None


class CapabilityWindow(BaseModel):
    """The exact data window a dimension was computed over."""

    since: datetime | None
    until: datetime
    basis: Literal["current_versions", "current_manuscripts", "current_tasks", "last_90_days"]


class CapabilityEvidence(BaseModel):
    key: str
    label: str
    count: int


class CapabilityDimension(BaseModel):
    """One transparent metric: no score, only values, denominator, window and rule."""

    key: Literal["reading", "notes", "writing", "tasks", "experiments", "collaboration"]
    label: str
    scope: Literal["user", "workspace"]
    status: Literal["ok", "insufficient"]
    reason: str | None
    numerator: int
    denominator: int
    percent: int | None
    sample_size: int
    minimum_sample: int
    unit: str
    window: CapabilityWindow
    rule: str
    evidence: list[CapabilityEvidence]


class CapabilitySummary(BaseModel):
    total: int
    measured: int
    insufficient: int
    headline: str
    rule: str


class CapabilityProfile(BaseModel):
    generated_at: datetime
    dimensions: list[CapabilityDimension]
    summary: CapabilitySummary


DnaDimensionKey = Literal[
    "reading", "experiment", "code", "writing", "expression", "management", "method"
]


class DnaWindow(BaseModel):
    """The documented data window a DNA dimension was computed over."""

    since: datetime | None
    until: datetime
    basis: Literal["current_pdfs", "current_manuscripts", "last_90_days"]


class DnaEvidence(BaseModel):
    """One contributing signal. IDs are bounded; `truncated` says more were counted."""

    key: str
    label: str
    count: int
    ids: list[uuid.UUID]
    truncated: bool


class DnaDimension(BaseModel):
    """An explanatory activity indicator, never an ability judgment or ranking."""

    key: DnaDimensionKey
    label: str
    scope: Literal["user", "workspace"]
    definition: str
    formula: str
    cap: int
    target: int
    raw: int
    value: int | None
    status: Literal["measured", "no_data"]
    data_coverage: bool
    empty_reason: str | None
    window: DnaWindow
    evidence: list[DnaEvidence]


class DnaSummary(BaseModel):
    total: int
    measured: int
    no_data: int
    headline: str
    rule: str


class DnaSelfAssessmentPolicy(BaseModel):
    """Response-only self-assessment contract; nothing is stored."""

    persisted: bool
    range_min: int
    range_max: int
    note: str


class DnaSelfAssessmentEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    key: DnaDimensionKey
    score: int = Field(ge=0, le=5, strict=True)
    note: str = Field(default="", max_length=500)


class DnaSelfAssessmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assessments: list[DnaSelfAssessmentEntry] = Field(default_factory=list, max_length=7)

    @model_validator(mode="after")
    def unique_keys(self) -> "DnaSelfAssessmentInput":
        keys = [item.key for item in self.assessments]
        if len(set(keys)) != len(keys):
            raise ValueError("each DNA dimension may be self-assessed at most once")
        return self


class DnaSelfAssessmentResult(DnaSelfAssessmentPolicy):
    assessments: list[DnaSelfAssessmentEntry]


class ResearchDna(BaseModel):
    generated_at: datetime
    scope: Literal["workspace", "project"]
    project_id: uuid.UUID | None
    dimensions: list[DnaDimension]
    summary: DnaSummary
    self_assessment: DnaSelfAssessmentPolicy
    disclaimer: str


NextStepKind = Literal["task", "milestone", "submission", "writing", "reading"]
NextStepPriority = Literal["high", "medium", "low"]


class NextStepEvidence(BaseModel):
    # The object a rule looked at: a task, its prerequisite, a milestone, a submission or a
    # project-level aggregate. Names are displayed; status is the stored state at read time.
    kind: Literal["task", "prerequisite", "milestone", "submission", "project"]
    id: uuid.UUID
    name: str
    status: str | None = None


class NextStep(BaseModel):
    kind: NextStepKind
    priority: NextStepPriority
    # The documented rule identifiers that fired, e.g. ["task.overdue", "task.blocked"].
    signals: list[str]
    title: str
    rationale: str
    project_id: uuid.UUID
    project_name: str
    link: str
    evidence: list[NextStepEvidence]
    due_date: date | None = None
    deadline_at: datetime | None = None


class NextSteps(BaseModel):
    generated_at: datetime
    today: date
    items: list[NextStep]


class CitedQuestion(Strict):
    question: str

    @field_validator("question")
    @classmethod
    def _question_ok(cls, v: str) -> str:
        v = _plain_text(v, limit=2000, field="the question")
        if not v:
            raise ValueError("the question is empty")
        return v


class AskTurn(Strict):
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(max_length=2400)


class ConversationQuestion(CitedQuestion):
    history: list[AskTurn] = Field(default_factory=list, max_length=4)


class AskRequest(ConversationQuestion):
    paper_ids: list[uuid.UUID] | None = Field(default=None, max_length=20)


class AskSelection(Strict):
    block_id: uuid.UUID
    start: StrictInt
    end: StrictInt


class ReaderQuestion(ConversationQuestion):
    selection: AskSelection | None = None


class EvidenceOut(BaseModel):
    block_id: uuid.UUID
    paper_id: uuid.UUID
    paper_title: str | None
    version_id: uuid.UUID
    seq: int
    page_no: int
    text: str
    range: tuple[int, int] | None = None
    range_bbox: list[float] | None = None


class KnowledgeQuery(CitedQuestion):
    paper_ids: list[uuid.UUID] | None = Field(default=None, max_length=20)
    limit: int = Field(default=8, ge=1, le=20)


class KnowledgeHitOut(BaseModel):
    evidence: EvidenceOut
    similarity: float


class AnswerSegmentOut(BaseModel):
    text: str
    supported: bool
    evidence: list[EvidenceOut]
    # Only a quote the server found verbatim in a cited block; fabricated quotes stay None.
    quote: str | None = None
    # The block and half-open offsets of `quote`, computed server-side (never model-trusted).
    quote_block_id: uuid.UUID | None = None
    quote_range: tuple[int, int] | None = None


class UnavailablePaperOut(BaseModel):
    paper_id: uuid.UUID
    paper_title: str | None
    reason: Literal["no_file", "not_parsed", "no_text"]


class AskUsageOut(BaseModel):
    input_tokens: int | None
    output_tokens: int | None


class AskOut(BaseModel):
    answerable: bool
    segments: list[AnswerSegmentOut]
    unavailable: list[UnavailablePaperOut]
    dropped_citations: int
    # Every discarded citation remains visible instead of silently disappearing.
    dropped_duplicates: int = 0
    truncated_evidence: int = 0
    dropped_quotes: int = 0
    model: str
    usage: AskUsageOut
    retrieved: bool = False


class SummaryRequest(Strict):
    language: Literal["zh", "en"] = "zh"
    refresh: StrictBool = False


class BatchSummaryRequest(SummaryRequest):
    paper_ids: list[uuid.UUID] = Field(min_length=1, max_length=4)

    @field_validator("paper_ids")
    @classmethod
    def distinct_papers(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(value) != len(set(value)):
            raise ValueError("paper IDs must be distinct")
        return value


class PaperSummaryOut(BaseModel):
    status: Literal["completed"] = "completed"
    paper_id: uuid.UUID
    paper_title: str | None
    version_id: uuid.UUID
    generated_at: datetime
    cached: bool
    answer: AskOut


class PaperSummaryError(BaseModel):
    status: int
    code: str
    message: str
    details: dict


class PaperSummaryFailure(BaseModel):
    status: Literal["failed"] = "failed"
    paper_id: uuid.UUID
    paper_title: str | None
    error: PaperSummaryError


class BatchSummaryOut(BaseModel):
    items: list[PaperSummaryOut | PaperSummaryFailure]


class SurveyPaper(Strict):
    """One explicitly selected paper, optionally pinned to the exact parsed version."""

    paper_id: uuid.UUID
    version_id: uuid.UUID | None = None


class SurveyRequest(Strict):
    papers: list[SurveyPaper] = Field(default_factory=list, max_length=12)
    topic: str
    language: Literal["zh", "en"] = "zh"
    # How many thematic sections to ask for; title, introduction, gaps and references are fixed.
    sections: int = Field(default=4, ge=1, le=6)

    @field_validator("topic")
    @classmethod
    def _topic_ok(cls, value: str) -> str:
        value = _plain_text(value, limit=500, field="the topic")
        # A survey topic is one line; unlike free-form text it allows no C0 (including
        # newlines/tabs) and no DEL.
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("the topic contains control characters")
        if not value:
            raise ValueError("the topic is empty")
        return value

    @field_validator("papers")
    @classmethod
    def distinct_papers(cls, value: list[SurveyPaper]) -> list[SurveyPaper]:
        ids = [item.paper_id for item in value]
        if len(ids) != len(set(ids)):
            raise ValueError("paper IDs must be distinct")
        return value


class SurveyReferenceOut(BaseModel):
    paper_id: uuid.UUID
    paper_title: str | None
    authors: list[str]
    year: int | None
    doi: str | None
    arxiv_id: str | None
    version_id: uuid.UUID


class SurveyEvidenceOut(BaseModel):
    paper_id: uuid.UUID
    paper_title: str | None
    version_id: uuid.UUID
    block_id: uuid.UUID
    seq: int
    page_no: int
    quote: str
    range: tuple[int, int]
    range_bbox: list[float] | None = None


class SurveySectionOut(BaseModel):
    heading: str
    text: str
    references: list[SurveyReferenceOut]
    evidence: list[SurveyEvidenceOut]


class SurveyBodyOut(BaseModel):
    title: str
    introduction: SurveySectionOut
    sections: list[SurveySectionOut]
    future_directions: SurveySectionOut
    references: list[SurveyReferenceOut]


class SurveyOut(BaseModel):
    status: Literal["completed", "empty"]
    empty_reason: Literal["no_papers", "no_parsed_papers", "no_text"] | None = None
    unavailable: list[UnavailablePaperOut] = Field(default_factory=list)
    topic: str | None = None
    survey: SurveyBodyOut | None = None
    dropped_references: int = 0
    dropped_citations: int = 0
    model: str | None = None
    usage: AskUsageOut | None = None
    generated_at: datetime | None = None


# --- Related Work drafts from selected matrix cells (MATRIX-04) -----------------------------


class RelatedWorkRequest(Strict):
    """A bounded selection of project papers and matrix dimensions; no client-supplied text."""

    paper_ids: list[uuid.UUID] = Field(min_length=2, max_length=8)
    dimensions: list[str] = Field(min_length=1, max_length=8)
    language: Literal["zh", "en"] = "zh"

    @field_validator("paper_ids")
    @classmethod
    def distinct_papers(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(value) != len(set(value)):
            raise ValueError("paper IDs must be distinct")
        return value

    @field_validator("dimensions")
    @classmethod
    def distinct_dimensions(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("dimensions must be distinct")
        for item in value:
            if not item or len(item) > 48:
                raise ValueError("a dimension key is empty or too long")
            if "\x00" in item:
                raise ValueError("a dimension key cannot contain NUL")
        return value


class RelatedWorkEvidenceOut(BaseModel):
    """The saved matrix-cell snapshot and its live status, for a link back to the paper."""

    block_id: uuid.UUID
    version_id: uuid.UUID
    page_no: int
    status: Literal["current", "superseded_version", "superseded_parse", "missing"]


class RelatedWorkCellOut(BaseModel):
    cell_id: str
    paper_id: uuid.UUID
    paper_title: str | None
    dimension: str
    dimension_label: str
    text: str
    version: int
    source: RelatedWorkEvidenceOut | None


class RelatedWorkParagraphOut(BaseModel):
    text: str
    citation_keys: list[str]
    cells: list[RelatedWorkCellOut]


class RelatedWorkSectionOut(BaseModel):
    heading: str
    paragraphs: list[RelatedWorkParagraphOut]


class RelatedWorkReferenceOut(BaseModel):
    key: str
    key_source: Literal["citation_key", "doi", "arxiv_id"]
    paper_id: uuid.UUID
    paper_title: str | None
    authors: list[str]
    year: int | None
    doi: str | None
    arxiv_id: str | None


class RelatedWorkUnavailableOut(BaseModel):
    paper_id: uuid.UUID
    paper_title: str | None
    reason: Literal["no_cells", "no_citation_key"]


class RelatedWorkDraftOut(BaseModel):
    title: str
    sections: list[RelatedWorkSectionOut]
    references: list[RelatedWorkReferenceOut]


class RelatedWorkOut(BaseModel):
    status: Literal["completed", "partial", "empty"]
    empty_reason: Literal["no_cells", "empty_cells", "no_citation_key"] | None = None
    missing_cells: int = 0
    unavailable: list[RelatedWorkUnavailableOut] = Field(default_factory=list)
    draft: RelatedWorkDraftOut | None = None
    # "template" is the deterministic assembly; "model" only when a model draft passed checks.
    mode: Literal["template", "model"] = "template"
    fallback_reason: Literal["model_not_configured", "model_error", "invalid_output"] | None = None
    dropped_citations: int = 0
    dropped_claims: int = 0
    truncated: bool = False
    model: str | None = None
    usage: AskUsageOut | None = None
    generated_at: datetime | None = None


class MotivationOut(BaseModel):
    author_statements: list[AnswerSegmentOut]
    interpretations: list[AnswerSegmentOut]
    dropped_statements: int
    dropped_citations: int
    model: str
    usage: AskUsageOut


class LimitationsRequest(Strict):
    language: Literal["zh", "en"] = "zh"
    block_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=40)
    refresh: StrictBool = False

    @field_validator("block_ids")
    @classmethod
    def distinct_blocks(cls, value: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("block IDs must be distinct")
        return value


class LimitationItemOut(BaseModel):
    text: str
    quote: str | None
    evidence: list[EvidenceOut]


class LimitationsOut(BaseModel):
    paper_id: uuid.UUID
    version_id: uuid.UUID
    version_no: int
    parse_fingerprint: str
    coverage: str
    author_stated: list[LimitationItemOut]
    model_inferred: list[LimitationItemOut]
    author_stated_not_found: bool
    model_inferred_not_found: bool
    dropped_statements: int
    dropped_inferred: int
    dropped_citations: int
    warnings: list[str]
    prompt_version: int
    model: str
    model_settings: str
    generated_at: datetime
    cached: bool
    usage: AskUsageOut


class ExperimentDesignRequest(Strict):
    language: Literal["zh", "en"] = "zh"


class ExperimentItemOut(BaseModel):
    text: str
    inferred: bool
    evidence: list[EvidenceOut]


class ExperimentDesignOut(BaseModel):
    version_id: uuid.UUID
    parse_job_id: uuid.UUID | None
    generated_at: datetime
    baselines: list[ExperimentItemOut]
    datasets: list[ExperimentItemOut]
    metrics: list[ExperimentItemOut]
    ablations: list[ExperimentItemOut]
    conditions: list[ExperimentItemOut]
    limitations: list[ExperimentItemOut]
    dropped_items: int
    dropped_quotes: int
    dropped_citations: int
    model: str

    usage: AskUsageOut


class FormulaAnalysisRequest(Strict):
    """One bounded input: either a block id in the current parse or an excerpt to locate."""

    block_id: uuid.UUID | None = None
    excerpt: str | None = Field(default=None, max_length=2000)
    language: Literal["zh", "en"] = "zh"

    @model_validator(mode="after")
    def one_input(self) -> "FormulaAnalysisRequest":
        excerpt = (self.excerpt or "").strip()
        if (self.block_id is None) == (not excerpt):
            raise ValueError("provide exactly one of block_id or excerpt")
        return self


class FormulaSymbolOut(BaseModel):
    symbol: str
    meaning: str | None
    shape: str | None
    dimension_names: list[str]
    inferred: bool
    evidence: list[EvidenceOut]


class FormulaStatementOut(BaseModel):
    statement: str
    evidence: list[EvidenceOut]


class FormulaItemOut(BaseModel):
    text: str
    inferred: bool
    evidence: list[EvidenceOut]


class FormulaAnalysisOut(BaseModel):
    version_id: uuid.UUID
    parse_job_id: uuid.UUID | None
    generated_at: datetime
    focus_block_id: uuid.UUID
    focus_page_no: int
    focus_excerpt: str | None
    symbols: list[FormulaSymbolOut]
    formulas: list[FormulaStatementOut]
    steps: list[FormulaItemOut]
    assumptions: list[FormulaItemOut]
    not_found: bool
    dropped_items: int
    dropped_quotes: int
    dropped_citations: int
    model: str
    usage: AskUsageOut


class TaskDraftRequest(Strict):
    language: Literal["zh", "en"] = "zh"
    paper_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class TaskDraftOut(BaseModel):
    title: str
    description: str
    priority: TaskPriority
    rationale: str
    supported: bool
    evidence: list[EvidenceOut]
    after_tasks: list[TaskRefOut]
    after_drafts: list[int]


class TaskDraftsOut(BaseModel):
    drafts: list[TaskDraftOut]
    dropped_drafts: int
    dropped_references: int
    tasks_sent: int
    tasks_open: int
    model: str
    usage: AskUsageOut


class SearchPlanRequest(Strict):
    query: str

    @field_validator("query")
    @classmethod
    def _query(cls, value: str) -> str:
        value = " ".join(value.split())
        if not 1 <= len(value) <= 500:
            raise ValueError("the description must be 1 to 500 characters")
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("the description contains control characters")
        return value


class SearchKeywordOut(BaseModel):
    language: Literal["en", "zh"]
    text: str


class SearchPlanOut(BaseModel):
    id: uuid.UUID
    query: str
    topic: str
    field: str
    year_from: int | None
    year_to: int | None
    keywords: list[SearchKeywordOut]
    model: str
    created_at: datetime
    can_delete: bool


class SearchPlanResultOut(BaseModel):
    plan: SearchPlanOut
    dropped_keywords: int
    dropped_fields: int
    usage: AskUsageOut


class SearchPlansPage(BaseModel):
    items: list[SearchPlanOut]


def _term(value: str) -> str:
    value = _plain_text(value, limit=200, field="the term")
    if not value:
        raise ValueError("the term is empty")
    return value


class GlossaryTermCreate(Strict):
    language: Literal["zh", "en"]
    source: str
    target: str

    _source_ok = field_validator("source")(lambda cls, v: _term(v))
    _target_ok = field_validator("target")(lambda cls, v: _term(v))


class GlossaryTermPatch(Strict):
    target: str

    _target_ok = field_validator("target")(lambda cls, v: _term(v))


class GlossaryTermOut(BaseModel):
    id: uuid.UUID
    language: str
    source: str
    target: str
    created_at: datetime
    updated_at: datetime


class GlossaryPage(BaseModel):
    items: list[GlossaryTermOut]
    total: int


class TranslateRequest(Strict):
    block_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    language: Literal["zh", "en"] = "zh"


class TranslationOut(BaseModel):
    block_id: uuid.UUID
    text: str
    model: str
    created_at: datetime
    stale: bool  # made with other glossary wording than the project has now


class TranslationsOut(BaseModel):
    """`remaining`: asked for but not sent this time; `missing`: sent, but no usable translation
    came back (specs/012 3.2). `model` and `usage` are null when no call was made."""

    items: list[TranslationOut]
    remaining: list[uuid.UUID]
    missing: list[uuid.UUID]
    model: str | None
    usage: AskUsageOut | None


def _memory_text(value: str) -> str:
    value = " ".join(value.split())
    if not 1 <= len(value) <= 500:
        raise ValueError("the memory must be 1 to 500 characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("the memory contains control characters")
    return value


class MemoryCreate(Strict):
    kind: Literal["direction", "preference"]
    text: str

    _text_ok = field_validator("text")(lambda cls, v: _memory_text(v))


class MemoryPatch(Strict):
    kind: Literal["direction", "preference"] | None = None
    text: str | None = None
    expected_version: int = Field(ge=1)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str | None) -> str | None:
        return None if value is None else _memory_text(value)


class MemoryBasisOut(BaseModel):
    project_id: uuid.UUID
    name: str


class MemoryOut(BaseModel):
    id: uuid.UUID
    kind: str
    text: str
    origin: str
    basis: list[MemoryBasisOut]
    version: int
    created_at: datetime
    updated_at: datetime


class MemoriesPage(BaseModel):
    items: list[MemoryOut]
    total: int
    limit: int


class MemoryInferRequest(Strict):
    workspace_id: uuid.UUID


class MemoryInferOut(BaseModel):
    added: list[MemoryOut]
    dropped: int
    projects_sent: int
    usage: AskUsageOut


class TimeMachineEvent(BaseModel):
    """One append-only event with everything needed to render a row and link to its object."""

    id: uuid.UUID
    event_type: str
    kind: str
    label: str
    object_type: str
    object_id: uuid.UUID
    project_id: uuid.UUID
    project_name: str | None
    project_archived: bool
    actor_id: uuid.UUID | None
    actor_name: str | None
    object_route: str | None
    payload: dict
    created_at: datetime


class TimeMachinePage(BaseModel):
    items: list[TimeMachineEvent]
    since: datetime
    until: datetime
    limit: int
    has_more: bool
    next_cursor: str | None


class SnapshotVersion(BaseModel):
    """Version metadata that was actually recorded and is visible as of the requested instant."""

    object_type: str
    object_id: uuid.UUID
    label: str
    project_id: uuid.UUID | None
    project_name: str | None
    version: int
    version_key: uuid.UUID | None = None
    recorded_at: datetime
    state: str | None = None
    details: dict = Field(default_factory=dict)
    object_route: str | None = None


class SnapshotUnavailable(BaseModel):
    object_type: str
    object_id: uuid.UUID
    reason: str
    label: str


class TimeMachineSnapshot(BaseModel):
    event_id: uuid.UUID | None
    as_of: datetime
    items: list[SnapshotVersion]
    unavailable: list[SnapshotUnavailable]


# --- Structured experiment protocols and fixed evaluation templates (LAB-04, LAB-05) -----------

ProtocolOptimizer = Literal["sgd", "adam", "adamw", "rmsprop"]
ProtocolTemplateId = Literal["accuracy", "macro_f1", "mse", "mae", "r2"]
ProtocolUnknownSection = Literal[
    "objective",
    "hypothesis",
    "independent_variables",
    "dependent_variables",
    "controls",
    "dataset",
    "metrics",
    "statistical_method",
    "seeds",
    "compute_resources",
    "stopping_conditions",
    "ablation_plan",
]


class ProtocolSplitRatios(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    train: float = Field(ge=0, le=100, allow_inf_nan=False)
    validation: float = Field(ge=0, le=100, allow_inf_nan=False)
    test: float = Field(ge=0, le=100, allow_inf_nan=False)


class ProtocolDatasetSplit(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    method: Literal["random", "stratified", "temporal"]
    future_free: bool
    ratios: ProtocolSplitRatios


class ProtocolDataset(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(default="", max_length=300)
    split_protocol: str = Field(default="", max_length=2000)
    split: ProtocolDatasetSplit


class ProtocolMetric(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(default="", max_length=80)
    definition: str = Field(default="", max_length=1000)
    direction: Literal["higher_is_better", "lower_is_better"]


class ProtocolAblation(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(default="", max_length=120)
    change: str = Field(default="", max_length=1000)
    expected_effect: str = Field(default="", max_length=1000)


class ProtocolHyperparameter(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(default="", max_length=80)
    minimum: float = Field(allow_inf_nan=False, ge=-1e100, le=1e100)
    maximum: float = Field(allow_inf_nan=False, ge=-1e100, le=1e100)
    step: float | None = Field(default=None, gt=0, allow_inf_nan=False, le=1e100)


class ProtocolTrainingConfig(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    optimizer: ProtocolOptimizer
    epochs: int = Field(ge=1, le=100000)
    batch_size: int = Field(ge=1, le=1000000)
    seed: int = Field(ge=0, le=2147483647)
    hyperparameters: list[ProtocolHyperparameter] = Field(default_factory=list, max_length=50)


class ProtocolContent(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    objective: str = Field(default="", max_length=2000)
    hypothesis: str = Field(default="", max_length=2000)
    independent_variables: list[str] = Field(default_factory=list, max_length=30)
    dependent_variables: list[str] = Field(default_factory=list, max_length=30)
    controls: list[str] = Field(default_factory=list, max_length=30)
    dataset: ProtocolDataset | None = None
    metrics: list[ProtocolMetric] = Field(default_factory=list, max_length=30)
    statistical_method: str = Field(default="", max_length=1000)
    seeds: list[int] = Field(default_factory=list, max_length=20)
    compute_resources: str = Field(default="", max_length=1000)
    stopping_conditions: list[str] = Field(default_factory=list, max_length=20)
    ablation_plan: list[ProtocolAblation] = Field(default_factory=list, max_length=30)
    unknowns: list[ProtocolUnknownSection] = Field(default_factory=list, max_length=12)
    evaluation_template_id: ProtocolTemplateId
    config: ProtocolTrainingConfig


class ProtocolCreate(Strict):
    name: str = Field(min_length=1, max_length=200)
    content: ProtocolContent


class ProtocolVersionCreate(Strict):
    expected_version: int = Field(ge=1)
    content: ProtocolContent


class ProtocolSummaryOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    latest_version: int
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class ProtocolsPage(BaseModel):
    items: list[ProtocolSummaryOut]
    total: int
    offset: int
    limit: int


class ProtocolVersionOut(BaseModel):
    id: uuid.UUID
    version_no: int
    created_by: uuid.UUID
    created_at: datetime
    content: dict


class ProtocolOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    latest_version: int
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    versions: list[ProtocolVersionOut]
    versions_truncated: bool


class ProtocolEvaluationRequest(Strict):
    template_id: ProtocolTemplateId
    y_true: list[float]
    y_pred: list[float]


class ProtocolEvaluationMetricOut(BaseModel):
    name: str
    label: str
    value: float | None
    unit: str


class ProtocolEvaluationOut(BaseModel):
    template_id: str
    template_version: str
    definition: str
    metrics: list[ProtocolEvaluationMetricOut]
    result_template: dict
    note: str | None = None
    template_check: bool
    persisted: bool


class ProtocolTemplateOut(BaseModel):
    id: str
    version: str
    label: str
    kind: str
    definition: str
    result_template: dict


# --- Meeting recording, transcript, minutes and virtual advisor (MEET-07/08/09/12) -----------


class RecordingConsentIn(Strict):
    granted: bool
    note: str | None = Field(default=None, max_length=200)

    @field_validator("note")
    @classmethod
    def _note_ok(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _plain_text(value, limit=200, field="the note") or None


class RecordingConsentOut(BaseModel):
    granted: bool
    granted_at: UtcDateTime | None
    revoked_at: UtcDateTime | None
    granted_by: uuid.UUID | None
    granted_by_name: str | None
    note: str | None


class AdapterStatusOut(BaseModel):
    available: bool
    provider: str
    reason: str | None = None
    fallback: str | None = None


class RecordingSessionOut(BaseModel):
    id: uuid.UUID
    status: str
    started_at: UtcDateTime
    ended_at: UtcDateTime | None
    started_by: uuid.UUID
    started_by_name: str
    last_seq: int
    next_sequence: int
    chunk_count: int
    total_bytes: int


class RecordingStatusOut(BaseModel):
    consent: RecordingConsentOut | None
    asr: AdapterStatusOut
    tts: AdapterStatusOut
    active_session: RecordingSessionOut | None
    sessions: list[RecordingSessionOut]
    can_record: bool


class RecordingChunkOut(BaseModel):
    sequence: int
    size_bytes: int
    sha256: str
    duplicate: bool
    next_sequence: int
    chunk_count: int
    total_bytes: int


class TranscriptSegmentIn(Strict):
    start_ms: int = Field(ge=0, le=86_400_000)
    end_ms: int = Field(ge=0, le=86_400_000)
    text: str = Field(min_length=1, max_length=2000)
    speaker_id: str = Field(pattern=r"^speaker_[1-9][0-9]{0,2}$")
    source: Literal["browser_speech", "manual"]

    @field_validator("text")
    @classmethod
    def _text_ok(cls, value: str) -> str:
        cleaned = _plain_text(value, limit=2000, field="the transcript text")
        if not cleaned:
            raise ValueError("the transcript text is empty")
        return cleaned

    @model_validator(mode="after")
    def _range_ok(self):
        if self.end_ms < self.start_ms:
            raise ValueError("the end time must not be before the start time")
        return self


class TranscriptAppendIn(Strict):
    segments: list[TranscriptSegmentIn] = Field(min_length=1, max_length=100)


class TranscriptSegmentOut(BaseModel):
    id: uuid.UUID
    sequence: int
    start_ms: int
    end_ms: int
    text: str
    # None when a real ASR backend had no diarization; never a fabricated label.
    speaker_id: str | None
    speaker_name: str | None
    source: str
    created_at: UtcDateTime


class TranscriptSpeakerOut(BaseModel):
    speaker_id: str
    display_name: str | None
    segment_count: int


class TranscriptOut(BaseModel):
    items: list[TranscriptSegmentOut]
    speakers: list[TranscriptSpeakerOut]
    total: int


class TranscriptionOut(BaseModel):
    provider: str
    model: str | None
    language: str | None
    diarized: bool
    persisted: int
    transcript: TranscriptOut


class TtsRequestIn(Strict):
    voice: str | None = Field(default=None, min_length=1, max_length=100)
    speed: float | None = Field(default=None, gt=0.1, le=3.0)


class TtsArtifactOut(BaseModel):
    turn_id: uuid.UUID
    provider: str
    content_type: str
    size_bytes: int
    sha256: str
    voice: str | None
    speed: float
    audio_base64: str


class SpeakerRenameIn(Strict):
    display_name: str = Field(min_length=1, max_length=50)

    @field_validator("display_name")
    @classmethod
    def _name_ok(cls, value: str) -> str:
        cleaned = _plain_text(value, limit=50, field="the speaker name")
        if not cleaned:
            raise ValueError("the speaker name is empty")
        return cleaned


class SpeakerLabelOut(BaseModel):
    speaker_id: str
    display_name: str
    updated_at: UtcDateTime


class MinutesItemIn(Strict):
    text: str = Field(min_length=1, max_length=500)
    at_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    segment_id: uuid.UUID | None = None

    @field_validator("text")
    @classmethod
    def _text_ok(cls, value: str) -> str:
        cleaned = _plain_text(value, limit=500, field="the item text")
        if not cleaned:
            raise ValueError("the item text is empty")
        return cleaned


class MinutesDraftIn(Strict):
    expected_revision: int | None = Field(default=None, ge=1)
    minutes: str = Field(default="", max_length=20000)
    key_questions: list[MinutesItemIn] = Field(default_factory=list, max_length=50)
    highlights: list[MinutesItemIn] = Field(default_factory=list, max_length=50)


class MinutesFinalizeIn(Strict):
    expected_revision: int = Field(ge=1)


class MinutesItemOut(BaseModel):
    text: str
    at_ms: int | None
    segment_id: uuid.UUID | None


class MinutesRevisionOut(BaseModel):
    revision_no: int
    status: str
    immutable: bool
    minutes: str
    key_questions: list[MinutesItemOut]
    highlights: list[MinutesItemOut]
    created_by: uuid.UUID
    created_by_name: str
    created_at: UtcDateTime
    finalized_at: UtcDateTime | None


class MinutesOut(BaseModel):
    provisional: MinutesRevisionOut | None
    final: MinutesRevisionOut | None
    revisions: list[MinutesRevisionOut]


class AdvisorAskIn(Strict):
    question: str = Field(min_length=1, max_length=2000)
    input_kind: Literal["text", "asr"] = "text"

    @field_validator("question")
    @classmethod
    def _question_ok(cls, value: str) -> str:
        cleaned = _plain_text(value, limit=2000, field="the question")
        if not cleaned:
            raise ValueError("the question is empty")
        return cleaned


class AdvisorCitationOut(BaseModel):
    segment_id: uuid.UUID
    sequence: int
    start_ms: int
    end_ms: int
    speaker_id: str
    quote: str


class AdvisorTurnOut(BaseModel):
    id: uuid.UUID
    question: str
    answer: str
    answerable: bool
    citations: list[AdvisorCitationOut]
    dropped_citations: int
    input_kind: str
    input_note: str | None
    tts_available: bool
    tts_fallback: str
    label: str
    model: str | None
    created_at: UtcDateTime


class AdvisorTurnsOut(BaseModel):
    items: list[AdvisorTurnOut]
    total: int


OutcomeStage = Literal[
    "draft",
    "submitted",
    "under_review",
    "revision",
    "accepted",
    "published",
    "withdrawn",
]


def _outcome_text(value: str, *, limit: int, field: str) -> str:
    result = _plain_text(value, limit=limit, field=field)
    if not result:
        raise ValueError(f"{field} is empty")
    return result


def _outcome_notes(value: str) -> str:
    return _plain_text(value, limit=2000, field="the notes")


def _outcome_date(value: date | None) -> date | None:
    if value is not None and not 2000 <= value.year <= 2100:
        raise ValueError("the year must be between 2000 and 2100")
    return value


def _outcome_url(value: str | None, *, field: str) -> str | None:
    """Only absolute https URLs without credentials; these are rendered as links."""
    if value is None:
        return None
    result = value.strip()
    if not result:
        return None
    if not 8 <= len(result) <= 500:
        raise ValueError(f"{field} must be 8 to 500 characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in result):
        raise ValueError(f"{field} contains control characters")
    parts = urlsplit(result)
    if (
        parts.scheme.lower() != "https"
        or not parts.netloc
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError(f"{field} must be an https URL")
    return result


def _outcome_reason(value: str | None) -> str | None:
    if value is None:
        return None
    return _plain_text(value, limit=1000, field="the reason") or None


class ProjectOutcomeCreate(Strict):
    title: str
    venue: str
    stage: OutcomeStage = "draft"
    manuscript_version_id: uuid.UUID | None = None
    submitted_on: date | None = None
    revised_on: date | None = None
    accepted_on: date | None = None
    published_on: date | None = None
    doi: str | None = None
    code_url: str | None = None
    data_url: str | None = None
    notes: str = ""

    @field_validator("title")
    @classmethod
    def _title_ok(cls, value: str) -> str:
        return _title(value)

    @field_validator("venue")
    @classmethod
    def _venue_ok(cls, value: str) -> str:
        return _outcome_text(value, limit=200, field="the venue")

    @field_validator("stage")
    @classmethod
    def _initial_stage_ok(cls, value: str) -> str:
        if value not in {"draft", "submitted"}:
            raise ValueError("a new outcome must start as draft or submitted")
        return value

    @field_validator("submitted_on", "revised_on", "accepted_on", "published_on")
    @classmethod
    def _dates_ok(cls, value: date | None) -> date | None:
        return _outcome_date(value)

    @field_validator("code_url")
    @classmethod
    def _code_url_ok(cls, value: str | None) -> str | None:
        return _outcome_url(value, field="the code URL")

    @field_validator("data_url")
    @classmethod
    def _data_url_ok(cls, value: str | None) -> str | None:
        return _outcome_url(value, field="the data URL")

    @field_validator("notes")
    @classmethod
    def _notes_ok(cls, value: str) -> str:
        return _outcome_notes(value)


class ProjectOutcomePatch(Strict):
    expected_version: int = Field(ge=1)
    title: str | None = None
    venue: str | None = None
    manuscript_version_id: uuid.UUID | None = None
    submitted_on: date | None = None
    revised_on: date | None = None
    accepted_on: date | None = None
    published_on: date | None = None
    doi: str | None = None
    code_url: str | None = None
    data_url: str | None = None
    notes: str | None = None

    @field_validator("title")
    @classmethod
    def _title_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the title cannot be cleared")
        return _title(value)

    @field_validator("venue")
    @classmethod
    def _venue_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the venue cannot be cleared")
        return _outcome_text(value, limit=200, field="the venue")

    @field_validator("submitted_on", "revised_on", "accepted_on", "published_on")
    @classmethod
    def _dates_ok(cls, value: date | None) -> date | None:
        return _outcome_date(value)

    @field_validator("code_url")
    @classmethod
    def _code_url_ok(cls, value: str | None) -> str | None:
        return _outcome_url(value, field="the code URL")

    @field_validator("data_url")
    @classmethod
    def _data_url_ok(cls, value: str | None) -> str | None:
        return _outcome_url(value, field="the data URL")

    @field_validator("notes")
    @classmethod
    def _notes_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the notes cannot be cleared; send an empty string")
        return _outcome_notes(value)


class ProjectOutcomeTransition(Strict):
    expected_version: int = Field(ge=1)
    stage: OutcomeStage
    reason: str | None = None
    manuscript_version_id: uuid.UUID | None = None
    submitted_on: date | None = None
    revised_on: date | None = None
    accepted_on: date | None = None
    published_on: date | None = None
    doi: str | None = None
    code_url: str | None = None
    data_url: str | None = None
    notes: str | None = None

    @field_validator("reason")
    @classmethod
    def _reason_ok(cls, value: str | None) -> str | None:
        return _outcome_reason(value)

    @field_validator("submitted_on", "revised_on", "accepted_on", "published_on")
    @classmethod
    def _dates_ok(cls, value: date | None) -> date | None:
        return _outcome_date(value)

    @field_validator("code_url")
    @classmethod
    def _code_url_ok(cls, value: str | None) -> str | None:
        return _outcome_url(value, field="the code URL")

    @field_validator("data_url")
    @classmethod
    def _data_url_ok(cls, value: str | None) -> str | None:
        return _outcome_url(value, field="the data URL")

    @field_validator("notes")
    @classmethod
    def _notes_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the notes cannot be cleared; send an empty string")
        return _outcome_notes(value)


class OutcomeManuscriptOut(BaseModel):
    manuscript_id: uuid.UUID
    question_id: uuid.UUID
    version_no: int
    title: str


class OutcomeHistoryOut(BaseModel):
    id: uuid.UUID
    from_stage: str | None
    to_stage: str
    actor_id: uuid.UUID
    actor_name: str
    reason: str | None
    created_at: datetime


class ProjectOutcomeOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    venue: str
    stage: str
    manuscript_version_id: uuid.UUID | None
    manuscript: OutcomeManuscriptOut | None
    submitted_on: date | None
    revised_on: date | None
    accepted_on: date | None
    published_on: date | None
    doi: str | None
    doi_status: Literal["not_registered", "unverified"]
    code_url: str | None
    data_url: str | None
    notes: str
    version: int
    created_by: uuid.UUID
    updated_by: uuid.UUID
    editable: bool
    created_at: datetime
    updated_at: datetime
    history: list[OutcomeHistoryOut]


class ProjectOutcomesPage(BaseModel):
    items: list[ProjectOutcomeOut]
    total: int
    truncated: bool = False


class ManuscriptVersionOption(BaseModel):
    id: uuid.UUID
    manuscript_id: uuid.UUID
    question_id: uuid.UUID
    question: str
    version_no: int
    title: str
    created_at: datetime


class ManuscriptVersionOptions(BaseModel):
    items: list[ManuscriptVersionOption]
    total: int


class DoiVerificationOut(BaseModel):
    doi: str | None
    status: Literal["not_registered", "unverified", "verified"]
    source: str | None
    metadata: dict[str, str] | None
    message: str


class SharedLiteratureIn(Strict):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("name must not be blank")
        return name


class SharedLiteraturePatch(Strict):
    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        name = value.strip()
        if not name:
            raise ValueError("name must not be blank")
        return name


class SharedLiteratureItemIn(Strict):
    paper_id: uuid.UUID


class SharedLiteratureOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    version: int
    item_count: int
    created_at: datetime
    updated_at: datetime


class SharedLiteratureItemOut(BaseModel):
    paper_id: uuid.UUID
    project_id: uuid.UUID
    title: str | None
    authors: list[str]
    year: int | None
    doi: str | None
    arxiv_id: str | None
    venue: str | None
    citation_key: str | None
    added_by: uuid.UUID
    added_at: datetime


class SharedLiteraturePage(BaseModel):
    items: list[SharedLiteratureItemOut]
    total: int
    offset: int
    limit: int


class ExperimentDataRequest(Strict):
    language: Literal["zh", "en"] = "zh"
    refresh: StrictBool = False


class ExperimentDataRefOut(BaseModel):
    name: str
    unit: str | None
    evidence: list[EvidenceOut]


class ExperimentTableOut(BaseModel):
    table_no: str | None
    caption: str | None
    page_no: int
    rows: list[list[str]]
    quote: str
    evidence: list[EvidenceOut]


class ExperimentResultOut(BaseModel):
    dataset: str | None
    metric: str | None
    method: str | None
    value: str
    unit: str | None
    table_no: str | None
    source: Literal["table", "text", "figure"]
    estimated: bool
    quote: str
    evidence: list[EvidenceOut]


class ExperimentDataOut(BaseModel):
    paper_id: uuid.UUID
    version_id: uuid.UUID
    version_no: int
    parse_job_id: uuid.UUID | None
    parse_fingerprint: str
    coverage: str
    datasets: list[ExperimentDataRefOut]
    metrics: list[ExperimentDataRefOut]
    baselines: list[ExperimentDataRefOut]
    tables: list[ExperimentTableOut]
    results: list[ExperimentResultOut]
    datasets_not_found: bool
    metrics_not_found: bool
    baselines_not_found: bool
    tables_not_found: bool
    results_not_found: bool
    dropped_items: int
    dropped_quotes: int
    dropped_citations: int
    dropped_values: int
    warnings: list[str]
    prompt_version: int
    model: str
    model_settings: str
    generated_at: datetime
    cached: bool
    usage: AskUsageOut


class BilingualBlockOut(BaseModel):
    """One parsed block and its translation in the version-level bilingual payload
    (specs/read-bilingual). `source` is always the parsed text; `translation` is never invented."""

    block_id: uuid.UUID
    seq: int
    page_no: int
    kind: str
    source: str
    translation: str | None
    state: Literal["current", "stale", "untranslated", "no_text"]
    stale: bool
    model: str | None
    created_at: datetime | None


class BilingualProgressOut(BaseModel):
    """Counts over the whole version, regardless of the page of blocks being returned."""

    blocks: int
    translatable: int
    current: int
    stale: int
    untranslated: int
    no_text: int


class BilingualOut(BaseModel):
    """A window of the current parse, aligned block by block with its translation.

    `complete` is true only when every translatable block has a current translation. `missing`
    names blocks that were sent to the model in this call but came back without usable text.
    `model` and `usage` are null when no call was made."""

    version_id: uuid.UUID
    parse_job_id: uuid.UUID | None
    language: Literal["zh", "en"]
    parsed: bool
    items: list[BilingualBlockOut]
    total: int
    offset: int
    limit: int
    progress: BilingualProgressOut
    complete: bool
    missing: list[uuid.UUID]
    model: str | None
    usage: AskUsageOut | None


class BilingualTranslateRequest(Strict):
    language: Literal["zh", "en"] = "zh"


class CopilotTurn(Strict):
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(max_length=4000)


class CopilotRequest(Strict):
    question: str = Field(min_length=1, max_length=2000)
    project_id: uuid.UUID | None = None
    history: list[CopilotTurn] = Field(default_factory=list, max_length=8)


class CopilotEvidenceOut(BaseModel):
    kind: Literal["project", "paper", "task", "note", "meeting", "event"]
    id: uuid.UUID
    title: str
    detail: str
    project_id: uuid.UUID | None
    project_name: str | None
    route: str
    occurred_at: datetime | None


class CopilotSegmentOut(BaseModel):
    text: str
    supported: bool
    evidence: list[CopilotEvidenceOut]


class CopilotScopeOut(BaseModel):
    workspace_id: uuid.UUID
    workspace_name: str
    project_id: uuid.UUID | None
    project_name: str | None


class CopilotToolOut(BaseModel):
    name: Literal["projects", "papers", "tasks", "notes", "meetings", "events"]
    count: int
    truncated: bool


class CopilotOut(BaseModel):
    status: Literal["completed", "empty"]
    reason: Literal["no_context"] | None
    answerable: bool
    segments: list[CopilotSegmentOut]
    dropped_citations: int
    scope: CopilotScopeOut
    tools: list[CopilotToolOut]
    truncated: bool
    generated_at: datetime
    model: str | None
    usage: AskUsageOut | None


class DigitalTwinWindow(BaseModel):
    """The single UTC window every activity and rhythm query is bounded to."""

    since: datetime
    until: datetime
    days: int
    basis: Literal["last_90_days"]


class DigitalTwinSource(BaseModel):
    key: Literal["papers", "notes", "experiments", "tasks", "manuscripts", "meetings"]
    label: str
    count: int
    percent: int | None
    evidence_ids: list[uuid.UUID]


class DigitalTwinActivity(BaseModel):
    status: Literal["ok", "insufficient"]
    reason: Literal["no_recorded_activity", "insufficient_activity"] | None
    total: int
    minimum_sample: int
    window: DigitalTwinWindow
    rule: str
    sources: list[DigitalTwinSource]


class DigitalTwinCoverageGroup(BaseModel):
    key: str
    label: str
    count: int
    percent: int | None
    evidence_ids: list[uuid.UUID]


class DigitalTwinCoverage(BaseModel):
    status: Literal["ok", "insufficient"]
    reason: Literal["no_papers", "small_sample"] | None
    total_papers: int
    minimum_sample: int
    truncated: bool
    rule: str
    by_venue: list[DigitalTwinCoverageGroup]
    by_year: list[DigitalTwinCoverageGroup]


class DigitalTwinRhythmBucket(BaseModel):
    key: str
    label: str
    count: int
    percent: int | None


class DigitalTwinRhythm(BaseModel):
    status: Literal["ok", "insufficient"]
    reason: Literal["no_events", "small_sample"] | None
    total_events: int
    minimum_sample: int
    active_days: int
    active_weeks: int
    truncated: bool
    peak_weekday: str | None
    peak_hour: str | None
    rule: str
    weekday: list[DigitalTwinRhythmBucket]
    hour: list[DigitalTwinRhythmBucket]
    evidence_ids: list[uuid.UUID]


class DigitalTwinEvidenceRef(BaseModel):
    kind: str
    id: uuid.UUID
    label: str
    occurred_at: datetime
    project_id: uuid.UUID | None
    route: str | None


class DigitalTwinProjects(BaseModel):
    active: int
    archived: int


class DigitalTwinLimits(BaseModel):
    window_days: int
    minimum_activity: int
    minimum_papers: int
    minimum_rhythm_events: int
    evidence_per_source: int
    evidence_total: int
    group_limit: int
    paper_scan_limit: int
    event_scan_limit: int


class DigitalTwin(BaseModel):
    scope: Literal["workspace", "project"]
    scope_id: uuid.UUID
    scope_name: str
    generated_at: datetime
    researcher_id: uuid.UUID
    researcher_name: str
    status: Literal["ok", "insufficient"]
    reason: Literal["no_recorded_activity", "insufficient_activity"] | None
    disclaimer: str
    projects: DigitalTwinProjects
    window: DigitalTwinWindow
    activity: DigitalTwinActivity
    coverage: DigitalTwinCoverage
    rhythm: DigitalTwinRhythm
    evidence: list[DigitalTwinEvidenceRef]
    limits: DigitalTwinLimits


class DetectedFormulaOut(BaseModel):
    """One deterministically detected formula and its exact block location (READ-03)."""

    formula_id: str
    kind: Literal["latex", "display", "inline"]
    confidence: Literal["high", "medium", "low"]
    signals: list[str]
    evidence: EvidenceOut


class FormulaDetectionOut(BaseModel):
    version_id: uuid.UUID
    parse_job_id: uuid.UUID
    generated_at: datetime
    formulas: list[DetectedFormulaOut]
    count: int
    truncated: bool


class FormulaExplanationRequest(Strict):
    """A detected formula id from the current parse, plus the explanation language."""

    formula_id: str = Field(min_length=1, max_length=200)
    language: Literal["zh", "en"] = "zh"


class FormulaExplanationSegmentOut(BaseModel):
    text: str
    evidence: list[EvidenceOut]


class FormulaExplanationOut(BaseModel):
    version_id: uuid.UUID
    parse_job_id: uuid.UUID
    generated_at: datetime
    formula: DetectedFormulaOut
    segments: list[FormulaExplanationSegmentOut]
    not_found: bool
    ai_label: Literal["AI 解释"] = "AI 解释"
    dropped_items: int
    dropped_quotes: int
    dropped_citations: int
    model: str
    usage: AskUsageOut


ExperimentMemoryCategory = Literal["tried", "outcome", "lesson", "decision"]

EXPERIMENT_CATEGORY_KIND: dict[str, str] = {
    "tried": "context",
    "outcome": "fact",
    "lesson": "preference",
    "decision": "constraint",
}
EXPERIMENT_KIND_CATEGORY: dict[str, str] = {
    kind: category for category, kind in EXPERIMENT_CATEGORY_KIND.items()
}

ExperimentMemoryLinkType = Literal[
    "paper", "note", "task", "meeting", "submission", "milestone", "decision"
]


class ExperimentMemoryLink(Strict):
    object_type: ExperimentMemoryLinkType
    object_id: uuid.UUID
    label: str | None = None

    @field_validator("label")
    @classmethod
    def _label_ok(cls, value: str | None) -> str | None:
        if value is None:
            return None
        result = " ".join(value.split())
        if len(result) > 200:
            raise ValueError("the source label is longer than 200 characters")
        return result or None


class ExperimentMemoryCreate(Strict):
    category: ExperimentMemoryCategory
    title: str
    body: str
    run_id: uuid.UUID
    dataset_input_id: uuid.UUID | None = None
    environment_input_id: uuid.UUID | None = None
    # The run and the two input versions are already refs; 15 more keep the stored list at <= 18.
    links: list[ExperimentMemoryLink] = Field(default_factory=list, max_length=15)

    @field_validator("title")
    @classmethod
    def _title_ok(cls, value: str) -> str:
        return _memory_title(value)

    @field_validator("body")
    @classmethod
    def _body_ok(cls, value: str) -> str:
        return _memory_body(value)


class ExperimentMemoryPatch(Strict):
    expected_version: int = Field(ge=1)
    category: ExperimentMemoryCategory | None = None
    title: str | None = None
    body: str | None = None
    run_id: uuid.UUID | None = None
    dataset_input_id: uuid.UUID | None = None
    environment_input_id: uuid.UUID | None = None
    links: list[ExperimentMemoryLink] | None = Field(default=None, max_length=15)

    @field_validator("category")
    @classmethod
    def _category_ok(cls, value: ExperimentMemoryCategory | None) -> ExperimentMemoryCategory:
        if value is None:
            raise ValueError("the category cannot be cleared")
        return value

    @field_validator("title")
    @classmethod
    def _title_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the title cannot be cleared")
        return _memory_title(value)

    @field_validator("body")
    @classmethod
    def _body_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the body cannot be cleared")
        return _memory_body(value)

    @field_validator("run_id")
    @classmethod
    def _run_ok(cls, value: uuid.UUID | None) -> uuid.UUID:
        if value is None:
            raise ValueError("the experiment run cannot be cleared")
        return value

    @field_validator("links")
    @classmethod
    def _links_ok(cls, value: list[ExperimentMemoryLink] | None) -> list[ExperimentMemoryLink]:
        if value is None:
            raise ValueError("send an empty list to clear the links")
        return value


class ExperimentRunRef(BaseModel):
    id: uuid.UUID
    title: str
    outcome: str | None = None
    available: bool


class ExperimentInputRef(BaseModel):
    id: uuid.UUID
    label: str
    available: bool


class ExperimentMemoryOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    category: str
    title: str
    body: str
    run: ExperimentRunRef
    dataset_input: ExperimentInputRef | None = None
    environment_input: ExperimentInputRef | None = None
    links: list[MemorySourceRefOut]
    created_by: uuid.UUID
    updated_by: uuid.UUID
    version: int
    editable: bool
    deletable: bool
    created_at: datetime
    updated_at: datetime
    # The memory's update time is its explicit long-term review clock: no new column stores one.
    last_confirmed_at: datetime


class ExperimentMemoriesPage(BaseModel):
    items: list[ExperimentMemoryOut]
    total: int
    offset: int
    limit: int


class ExperimentMemoryReminderOut(ExperimentMemoryOut):
    next_review_at: datetime
    due: bool


class ExperimentMemoryRemindersPage(BaseModel):
    items: list[ExperimentMemoryReminderOut]
    total: int
    now: datetime
    stale_after_days: int


# --- Code workspace (LAB-06/07/10, specs/lab-code-workspace.md) -----------------------------


class CodeFileCreate(Strict):
    """A new file starts at version 1; the server detects the language from the path."""

    path: str = Field(min_length=1, max_length=300)
    content: str = Field(default="", max_length=200_000)
    message: str = Field(default="", max_length=200)
    source_url: str = Field(default="", max_length=2000)

    @field_validator("path", "content", "message", "source_url")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class CodeFileUpdate(Strict):
    """`expected_version` is the optimistic lock; a stale editor gets 409, never overwrites."""

    path: str = Field(min_length=1, max_length=300)
    content: str = Field(max_length=200_000)
    expected_version: int = Field(strict=True, ge=1)
    message: str = Field(default="", max_length=200)
    source_url: str | None = Field(default=None, max_length=2000)

    @field_validator("path", "content", "message")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value

    @field_validator("source_url")
    @classmethod
    def validate_source(cls, value: str | None) -> str | None:
        if value is not None:
            if "\x00" in value:
                raise ValueError("NUL is not allowed")
            value.encode("utf-8")
        return value


class CodeFileRestore(Strict):
    """Restoring an old snapshot appends a new version; the old rows stay immutable."""

    path: str = Field(min_length=1, max_length=300)
    version: int = Field(strict=True, ge=1)
    expected_version: int = Field(strict=True, ge=1)
    message: str = Field(default="", max_length=200)

    @field_validator("path", "message")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class CodeFileSummary(BaseModel):
    path: str
    language: str
    version: int
    sha256: str
    size_bytes: int
    source_url: str
    updated_at: datetime
    updated_by: uuid.UUID


class CodeFileContent(CodeFileSummary):
    content: str
    message: str
    change_set_id: uuid.UUID
    created_at: datetime


class CodeFileTree(BaseModel):
    items: list[CodeFileSummary]
    limit: int
    has_more: bool


class CodeVersionItem(BaseModel):
    version: int
    sha256: str
    size_bytes: int
    message: str
    source_url: str
    change_set_id: uuid.UUID
    created_at: datetime
    created_by: uuid.UUID


class CodeVersionPage(BaseModel):
    path: str
    items: list[CodeVersionItem]
    has_more: bool


class CodeDiffOut(BaseModel):
    path: str
    from_version: int
    to_version: int
    from_sha256: str
    to_sha256: str
    unified_diff: str
    added_lines: int
    removed_lines: int


class CodeGitCommit(BaseModel):
    commit: str
    change_set_id: uuid.UUID
    message: str
    file_count: int
    created_at: datetime
    created_by: uuid.UUID


class CodeGitCommitPage(BaseModel):
    items: list[CodeGitCommit]
    has_more: bool


class CodeGitStatus(BaseModel):
    mode: Literal["patch_export"]
    external_git_configured: bool
    note: str
    file_count: int
    commit_count: int
    latest_commit: str | None
    latest_commit_at: datetime | None
    source_urls: list[str]


class CodeAssistRequest(Strict):
    path: str = Field(min_length=1, max_length=300)
    version: StrictInt | None = Field(default=None, ge=1)
    action: Literal["generate", "explain", "debug", "optimize"]
    instruction: str = Field(min_length=1, max_length=2000)

    @field_validator("path", "instruction")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value


class CodeEvidenceOut(BaseModel):
    line: int
    quote: str


class CodeSuggestionOut(BaseModel):
    title: str
    explanation: str
    evidence: list[CodeEvidenceOut]
    proposed_code: str | None


class CodeUsageOut(BaseModel):
    input_tokens: int | None
    output_tokens: int | None


class CodeAssistOut(BaseModel):
    action: Literal["generate", "explain", "debug", "optimize"]
    path: str
    version: int
    sha256: str
    answerable: bool
    summary: str
    suggestions: list[CodeSuggestionOut]
    proposed_content: str | None
    caveats: list[str]
    dropped_evidence: int
    disclaimer: str
    model: str | None
    usage: CodeUsageOut | None


class RawCodeEvidence(BaseModel):
    """Only a quote: the server derives the line number from the verbatim match."""

    model_config = ConfigDict(extra="forbid")
    quote: StrictStr


class RawCodeSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: StrictStr
    explanation: StrictStr
    evidence: list[RawCodeEvidence]
    proposed_code: StrictStr


class RawCodeAssist(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answerable: StrictBool
    summary: StrictStr
    suggestions: list[RawCodeSuggestion]
    proposed_content: StrictStr
    caveats: list[StrictStr]


# --- Paper-to-code sketch (EXTRA-06, specs/extra-paper-code.md) ------------------------------


class PaperCodeRequest(Strict):
    """One parsed paper, optionally narrowed to specific block ids, plus output languages."""

    block_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=40)
    refresh: StrictBool = False
    code_language: Literal["python"] = "python"
    notes_language: Literal["zh", "en"] = "zh"

    @field_validator("block_ids")
    @classmethod
    def unique_block_ids(cls, value: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("block ids must not repeat")
        return value


class PaperCodeDetailOut(BaseModel):
    detail: str
    evidence: list[EvidenceOut]


class PaperCodeResultOut(BaseModel):
    name: str
    value: str
    evidence: list[EvidenceOut]


class PaperCodeOut(BaseModel):
    paper_id: uuid.UUID
    version_id: uuid.UUID
    version_no: int
    parse_fingerprint: str
    coverage: str
    code_language: Literal["python"]
    notes_language: Literal["zh", "en"]
    filename: str
    code: str | None
    summary: str
    grounded_details: list[PaperCodeDetailOut]
    dependencies: list[str]
    assumptions: list[str]
    reported_results: list[PaperCodeResultOut]
    dropped_details: int
    dropped_citations: int
    dropped_results: int
    truncated: bool
    not_found: bool
    warnings: list[str]
    disclaimer: str
    prompt_version: int
    model: str
    model_settings: str
    generated_at: datetime
    cached: bool
    usage: AskUsageOut


# --- WRITE-02: manuscript comments and Yjs collaboration ---------------------------------------


class ManuscriptCommentOut(BaseModel):
    id: uuid.UUID
    thread_id: uuid.UUID
    author_id: uuid.UUID
    author_name: str
    body: str
    version: int
    created_at: datetime
    edited_at: datetime | None


class ManuscriptThreadOut(BaseModel):
    id: uuid.UUID
    manuscript_id: uuid.UUID
    version_no: int
    field: Literal["title", "outline", "draft"]
    start: int
    end: int
    quote: str
    status: Literal["open", "resolved"]
    version: int
    created_by: uuid.UUID
    created_by_name: str
    created_at: datetime
    updated_at: datetime
    resolved_by: uuid.UUID | None
    resolved_at: datetime | None
    comments: list[ManuscriptCommentOut]


class ManuscriptThreadPage(BaseModel):
    items: list[ManuscriptThreadOut]
    total: int


class ManuscriptThreadCreate(Strict):
    version_no: int = Field(ge=1, le=2147483647, strict=True)
    field: Literal["title", "outline", "draft"]
    start: int = Field(ge=0, strict=True)
    end: int = Field(gt=0, strict=True)
    quote: str = Field(min_length=1, max_length=2000)
    body: str = Field(min_length=1, max_length=5000)

    @field_validator("end")
    @classmethod
    def end_after_start(cls, value: int, info) -> int:
        start = info.data.get("start")
        if isinstance(start, int) and value <= start:
            raise ValueError("end must be greater than start")
        return value

    @field_validator("quote", "body")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value

    @model_validator(mode="after")
    def body_not_blank(self) -> "ManuscriptThreadCreate":
        if not self.body.strip():
            raise ValueError("body must not be blank")
        return self


class ManuscriptReplyCreate(Strict):
    body: str = Field(min_length=1, max_length=5000)

    @field_validator("body")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value

    @model_validator(mode="after")
    def body_not_blank(self) -> "ManuscriptReplyCreate":
        if not self.body.strip():
            raise ValueError("body must not be blank")
        return self


class ManuscriptThreadPatch(Strict):
    status: Literal["open", "resolved"]
    expected_version: int = Field(ge=1, strict=True)


class ManuscriptCommentPatch(Strict):
    body: str = Field(min_length=1, max_length=5000)
    expected_version: int = Field(ge=1, strict=True)

    @field_validator("body")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        value.encode("utf-8")
        return value

    @model_validator(mode="after")
    def body_not_blank(self) -> "ManuscriptCommentPatch":
        if not self.body.strip():
            raise ValueError("body must not be blank")
        return self


class CollabEventIn(Strict):
    kind: Literal["update", "awareness"]
    data: str = Field(min_length=1, max_length=400000)
    # Documented client identity fields are accepted but ignored; identity is session-derived.
    actor_id: str | None = None
    user_id: str | None = None


class CollabEventOut(BaseModel):
    seq: int
    kind: Literal["update", "awareness"]
    actor_id: uuid.UUID
    actor_name: str
    data: str
    created_at: datetime


class CollabPollOut(BaseModel):
    transport: Literal["poll"]
    events: list[CollabEventOut]
    cursor: int
    has_more: bool
    truncated: bool


class CollabStatusOut(BaseModel):
    transport: str
    websocket_path: str
    poll_path: str
    cursor: int
    snapshot_version: int


class CollabSnapshotIn(Strict):
    # No schema-level upper bound: oversized (but decodable) base64 must reach
    # _decode_base64 so the API returns 413, not a 422 validation error.
    data: str = Field(min_length=1)


class CollabSnapshotOut(BaseModel):
    version_no: int
    manuscript_id: uuid.UUID
    sha256: str
    size_bytes: int
    created_by: uuid.UUID
    created_by_name: str
    created_at: datetime
    data: str | None = None


class CollabSnapshotPage(BaseModel):
    items: list[CollabSnapshotOut]
    latest_version: int


# --- Imported presentations and simulated questions (specs/meeting-ppt-import.md) -------------


AI_SIMULATION_LABEL = "AI 模拟提问"


class PresentationEvidenceOut(BaseModel):
    kind: Literal["paper_block", "note"]
    source_id: uuid.UUID
    title: str
    quote: str
    page_no: int | None = None


class ImportedSlideOut(BaseModel):
    slide_number: int
    title: str
    body: str
    notes: str


class ImportedPresentationOut(BaseModel):
    id: uuid.UUID
    meeting_id: uuid.UUID
    filename: str
    format: Literal["pptx", "pdf", "text"]
    size_bytes: int
    sha256: str
    slide_count: int
    created_by: uuid.UUID
    created_at: datetime
    question_count: int = 0


class ImportedQuestionOut(BaseModel):
    id: uuid.UUID
    slide_number: int
    question: str
    rationale: str
    quote: str
    evidence: list[PresentationEvidenceOut]
    dropped_citations: int
    ai_generated: bool = True
    ai_label: str = AI_SIMULATION_LABEL
    model: str
    created_at: datetime


class ImportedPresentationDetail(BaseModel):
    presentation: ImportedPresentationOut
    slides: list[ImportedSlideOut]
    questions: list[ImportedQuestionOut]


class ImportedUsageOut(BaseModel):
    input_tokens: int | None
    output_tokens: int | None


class ImportedQuestionList(BaseModel):
    presentation_id: uuid.UUID
    questions: list[ImportedQuestionOut]
    dropped_citations: int
    ai_generated: bool = True
    ai_label: str = AI_SIMULATION_LABEL
    model: str
    usage: ImportedUsageOut


class ImportedAnswerCitation(BaseModel):
    slide_number: int
    quote: str
    evidence: list[PresentationEvidenceOut]


class ImportedTurnOut(BaseModel):
    id: uuid.UUID
    role: Literal["user", "assistant"]
    body: str
    citations: list[ImportedAnswerCitation]
    dropped_citations: int
    ai_generated: bool
    ai_label: str | None = None
    model: str | None = None
    created_at: datetime


class ImportedAskRequest(Strict):
    question: str = Field(min_length=1, max_length=2000)

    @field_validator("question")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("write a follow-up question")
        return value


class ImportedAskOut(BaseModel):
    turns: list[ImportedTurnOut]
    answerable: bool
    dropped_citations: int
    ai_generated: bool = True
    ai_label: str = AI_SIMULATION_LABEL
    model: str
    usage: ImportedUsageOut


# --- Submission targets, attempts and reviewer responses (WRITE-14) ------------------------

SubmissionTargetStatus = Literal["preparing", "submitted", "closed"]
SubmissionRequirementKind = Literal[
    "word_limit",
    "page_limit",
    "required_section",
    "min_references",
    "min_figures",
    "anonymization",
]
SubmissionAttemptStatus = Literal["prepared", "submitted", "withdrawn"]
ReviewSeverity = Literal["minor", "major", "critical"]
ReviewStatus = Literal["open", "addressed", "rejected"]
EvidenceKind = Literal["manuscript", "experiment"]
MappingField = Literal["outline", "draft"]
MappingOrigin = Literal["manual", "ai"]

REQUIREMENT_CONFIG = {
    "word_limit": {"limit"},
    "page_limit": {"limit"},
    "required_section": {"heading"},
    "min_references": {"minimum"},
    "min_figures": {"minimum"},
    "anonymization": {"terms"},
}


class SubmissionRequirement(Strict):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    kind: SubmissionRequirementKind
    label: str
    limit: StrictInt | None = Field(default=None, ge=1, le=1_000_000)
    heading: str | None = None
    minimum: StrictInt | None = Field(default=None, ge=0, le=10_000)
    terms: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("label")
    @classmethod
    def _label_ok(cls, value: str) -> str:
        return _submission_text(value, limit=120, field="the requirement label")

    @field_validator("heading")
    @classmethod
    def _heading_ok(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _submission_text(value, limit=200, field="the required section")

    @field_validator("terms")
    @classmethod
    def _terms_ok(cls, value: list[str]) -> list[str]:
        cleaned = []
        seen = set()
        for term in value:
            text = _submission_text(term, limit=120, field="an anonymization term")
            folded = text.casefold()
            if folded in seen:
                raise ValueError("anonymization terms must be unique")
            seen.add(folded)
            cleaned.append(text)
        return cleaned

    @model_validator(mode="after")
    def _kind_config(self):
        allowed = REQUIREMENT_CONFIG[self.kind]
        supplied = {
            name
            for name in ("limit", "heading", "minimum", "terms")
            if getattr(self, name) not in (None, [])
        }
        if supplied != allowed:
            raise ValueError(f"{self.kind} requires exactly {sorted(allowed)}")
        if self.kind == "anonymization" and not self.terms:
            raise ValueError("anonymization needs at least one term")
        return self


def _unique_requirement_keys(
    requirements: list[SubmissionRequirement],
) -> list[SubmissionRequirement]:
    keys = [item.key for item in requirements]
    if len(keys) != len(set(keys)):
        raise ValueError("requirement keys must be unique")
    return requirements


class SubmissionTargetCreate(Strict):
    venue: str
    deadline_at: datetime
    timezone: str = Field(min_length=1, max_length=128)
    requirements: list[SubmissionRequirement] = Field(default_factory=list, max_length=100)
    status: SubmissionTargetStatus = "preparing"
    task_id: uuid.UUID | None = None

    @field_validator("venue")
    @classmethod
    def _venue_ok(cls, value: str) -> str:
        return _submission_text(value, limit=200, field="the venue")

    @field_validator("deadline_at")
    @classmethod
    def _deadline_ok(cls, value: datetime) -> datetime:
        return _aware(value)

    @field_validator("timezone")
    @classmethod
    def _timezone_ok(cls, value: str) -> str:
        return _submission_zone(value)

    @field_validator("requirements")
    @classmethod
    def _requirements_ok(cls, value: list[SubmissionRequirement]) -> list[SubmissionRequirement]:
        return _unique_requirement_keys(value)


class SubmissionTargetPatch(Strict):
    expected_version: StrictInt = Field(ge=1)
    venue: str | None = None
    deadline_at: datetime | None = None
    timezone: str | None = None
    requirements: list[SubmissionRequirement] | None = Field(default=None, max_length=100)
    status: SubmissionTargetStatus | None = None
    task_id: uuid.UUID | None = None

    @field_validator("venue")
    @classmethod
    def _venue_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the venue cannot be cleared")
        return _submission_text(value, limit=200, field="the venue")

    @field_validator("deadline_at")
    @classmethod
    def _deadline_ok(cls, value: datetime | None) -> datetime:
        if value is None:
            raise ValueError("the deadline cannot be cleared")
        return _aware(value)

    @field_validator("timezone")
    @classmethod
    def _timezone_ok(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("the timezone cannot be cleared")
        return _submission_zone(value)

    @field_validator("requirements")
    @classmethod
    def _requirements_ok(
        cls, value: list[SubmissionRequirement] | None
    ) -> list[SubmissionRequirement]:
        if value is None:
            raise ValueError("the requirements cannot be cleared")
        return _unique_requirement_keys(value)

    @field_validator("status")
    @classmethod
    def _status_ok(cls, value: SubmissionTargetStatus | None) -> SubmissionTargetStatus:
        if value is None:
            raise ValueError("the status cannot be cleared")
        return value


class SubmissionTargetOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    manuscript_id: uuid.UUID
    venue: str
    deadline_at: datetime
    timezone: str
    requirements: list[dict]
    status: SubmissionTargetStatus
    task_id: uuid.UUID | None
    task_title: str | None
    task_status: str | None
    attempt_count: int
    version: int
    editable: bool
    deletable: bool
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class SubmissionTargetsPage(BaseModel):
    items: list[SubmissionTargetOut]
    total: int


class SubmissionAttemptCreate(Strict):
    manuscript_version_no: StrictInt = Field(ge=1, le=2_147_483_647)


class SubmissionChecklistItemOut(BaseModel):
    key: str
    kind: SubmissionRequirementKind
    label: str
    status: Literal["satisfied", "missing", "not_checkable"]
    observed: int | str | None
    expected: int | str | None
    note: str | None


class SubmissionAttemptOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    target_id: uuid.UUID
    manuscript_id: uuid.UUID
    manuscript_version_no: int
    requirements_snapshot: list[dict]
    checklist: list[SubmissionChecklistItemOut]
    satisfied: int
    missing: int
    not_checkable: int
    ready: bool
    status: SubmissionAttemptStatus
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class SubmissionAttemptsPage(BaseModel):
    items: list[SubmissionAttemptOut]
    total: int


class SubmissionAttemptPatch(Strict):
    status: Literal["submitted", "withdrawn"]


class SubmissionMappingInput(Strict):
    evidence_kind: EvidenceKind = "manuscript"
    version_no: StrictInt | None = Field(default=None, ge=1, le=2_147_483_647)
    field: MappingField | None = None
    quote: str
    section: str = Field(default="", max_length=200)
    experiment_run_id: uuid.UUID | None = None

    @field_validator("quote")
    @classmethod
    def _quote_ok(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 2000:
            raise ValueError("the quote must be 1 to 2000 characters")
        if any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value):
            raise ValueError("the quote contains control characters")
        return value

    @field_validator("section")
    @classmethod
    def _section_ok(cls, value: str) -> str:
        return _plain_text(value, limit=200, field="the section")

    @model_validator(mode="after")
    def _evidence_shape(self):
        if self.evidence_kind == "manuscript":
            if self.version_no is None or self.field is None:
                raise ValueError("manuscript evidence needs version_no and field")
            if self.experiment_run_id is not None:
                raise ValueError("manuscript evidence cannot name an experiment run")
        else:
            if self.experiment_run_id is None:
                raise ValueError("experiment evidence needs experiment_run_id")
            if self.version_no is not None or self.field is not None:
                raise ValueError("experiment evidence cannot name a manuscript field")
        return self


class SubmissionMappingOut(BaseModel):
    evidence_kind: EvidenceKind
    version_no: int | None
    field: MappingField | None
    start: int | None
    end: int | None
    start_paragraph: int | None
    end_paragraph: int | None
    quote: str
    section: str
    experiment_run_id: uuid.UUID | None
    experiment_title: str | None
    stale: bool


class ReviewCommentCreate(Strict):
    body: str
    severity: ReviewSeverity
    mapping: SubmissionMappingInput | None = None

    @field_validator("body")
    @classmethod
    def _body_ok(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 4000:
            raise ValueError("the comment must be 1 to 4000 characters")
        if any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value):
            raise ValueError("the comment contains control characters")
        return value


class ReviewCommentPatch(Strict):
    expected_version: StrictInt = Field(ge=1)
    status: ReviewStatus | None = None
    reject_reason: str | None = None

    @field_validator("status")
    @classmethod
    def _status_ok(cls, value: ReviewStatus | None) -> ReviewStatus:
        if value is None:
            raise ValueError("the status cannot be cleared")
        return value

    mapping: SubmissionMappingInput | None = None
    clear_mapping: bool = False
    mapping_origin: MappingOrigin = "manual"

    @field_validator("reject_reason")
    @classmethod
    def _reason_ok(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _submission_text(value, limit=500, field="the rejection reason")


class ReviewCommentOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    target_id: uuid.UUID
    body: str
    severity: ReviewSeverity
    status: ReviewStatus
    reject_reason: str | None
    mapping: SubmissionMappingOut | None
    mapping_origin: MappingOrigin
    version: int
    editable: bool
    deletable: bool
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class ReviewCommentsPage(BaseModel):
    items: list[ReviewCommentOut]
    total: int


class CommentSuggestionRequest(Strict):
    version_no: StrictInt = Field(ge=1, le=2_147_483_647)


class MappingSuggestionOut(BaseModel):
    label: Literal["AI 建议"] = "AI 建议"
    version_no: int
    suggestions: list[SubmissionMappingOut]
    dropped: int
    model: str
    usage: AskUsageOut


class ResponseLetterItemOut(BaseModel):
    comment_id: uuid.UUID
    severity: ReviewSeverity
    comment: str
    status: ReviewStatus
    mapping: SubmissionMappingOut | None
    diff_reference: str
    reject_reason: str | None


class ResponseLetterOut(BaseModel):
    target_id: uuid.UUID
    venue: str
    generated_at: datetime
    addressed: int
    rejected: int
    pending: int
    items: list[ResponseLetterItemOut]
    markdown: str


class NotificationOut(BaseModel):
    id: uuid.UUID
    channel: Literal["inapp", "email"]
    event_type: str
    event_id: uuid.UUID | None
    object_type: str
    object_id: uuid.UUID | None
    object_version: int
    workspace_id: uuid.UUID | None
    project_id: uuid.UUID | None
    title: str
    body: str
    status: Literal["pending", "sent", "failed", "suppressed", "read"]
    created_at: datetime
    sent_at: datetime | None
    retry_at: datetime | None
    read_at: datetime | None
    content_available: bool


class NotificationsPage(BaseModel):
    items: list[NotificationOut]
    unread_count: int
    offset: int
    limit: int
    has_more: bool


class NotificationReadAllOut(BaseModel):
    updated: int


def _notification_zone(value: str) -> str:
    value = value.strip()
    try:
        if value in {"localtime", "posixrules"} or value.startswith(("posix/", "right/")):
            raise ValueError("not an IANA time zone")
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("choose a valid IANA time zone") from error
    return value


class NotificationPreferencesIn(Strict):
    inapp_enabled: bool = True
    email_enabled: bool = False
    quiet_start_minute: int | None = Field(default=None, ge=0, le=1439)
    quiet_end_minute: int | None = Field(default=None, ge=0, le=1439)
    timezone: str = Field(default="UTC", min_length=1, max_length=128)
    event_opt_outs: list[str] = Field(
        default_factory=list, max_length=len(NOTIFICATION_EVENT_TYPES)
    )
    unsubscribed: bool = False

    @field_validator("timezone")
    @classmethod
    def _valid_zone(cls, value: str) -> str:
        return _notification_zone(value)

    @field_validator("event_opt_outs")
    @classmethod
    def _known_events(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - set(NOTIFICATION_EVENT_TYPES))
        if unknown:
            raise ValueError(f"unknown notification event type: {unknown[0]}")
        if len(set(value)) != len(value):
            raise ValueError("notification event opt-outs must be unique")
        return value

    @model_validator(mode="after")
    def _quiet_pair(self) -> "NotificationPreferencesIn":
        if (self.quiet_start_minute is None) != (self.quiet_end_minute is None):
            raise ValueError("quiet hours need both a start and an end")
        if self.quiet_start_minute is not None and self.quiet_start_minute == self.quiet_end_minute:
            raise ValueError("quiet hours start and end must differ")
        return self


class NotificationPreferencesOut(BaseModel):
    inapp_enabled: bool
    email_enabled: bool
    quiet_start_minute: int | None
    quiet_end_minute: int | None
    timezone: str
    event_opt_outs: list[str]
    unsubscribed: bool
    updated_at: datetime | None


class BrowserReadRequest(Strict):
    url: str = Field(min_length=1, max_length=2048)
    timeout_seconds: float | None = Field(default=None, gt=0, le=30)
    max_redirects: int | None = Field(default=None, ge=0, le=10, strict=True)

    @field_validator("url")
    @classmethod
    def valid_url_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("url cannot be blank")
        if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):
            raise ValueError("url cannot contain control characters")
        return value


class BrowserSourceOut(BaseModel):
    """The source object a browser result can be cited against."""

    kind: Literal["web_page"] = "web_page"
    fetch_id: uuid.UUID
    project_id: uuid.UUID
    url: str
    final_url: str | None
    title: str | None
    fetched_at: datetime


class BrowserArtifactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: Literal["screenshot", "download"]
    filename: str | None
    media_type: str
    size_bytes: int
    sha256: str
    import_status: Literal["staged", "imported", "rejected"] | None
    paper_id: uuid.UUID | None
    created_at: datetime


class BrowserFetchOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    requested_url: str
    final_url: str | None
    title: str | None
    text: str | None
    text_truncated: bool
    status: Literal["succeeded", "failed"]
    error_code: str | None
    error_message: str | None
    fetched_at: datetime
    created_at: datetime
    source: BrowserSourceOut
    screenshot: BrowserArtifactOut | None = None
    downloads: list[BrowserArtifactOut] = Field(default_factory=list)


class BrowserImportOut(BaseModel):
    fetch_id: uuid.UUID
    download_id: uuid.UUID
    import_status: Literal["imported"]
    paper_id: uuid.UUID


# --- project.update (AUDIT-07) -------------------------------------------------------------

PROJECT_UPDATE_ACTIONS = (
    "update_summary",
    "refresh_statistics",
    "create_tasks",
    "update_goal",
    "start_paid_experiment",
    "widen_sharing",
    "archive_project",
    "delete_project",
)

ProjectUpdateAction = Literal[
    "update_summary",
    "refresh_statistics",
    "create_tasks",
    "update_goal",
    "start_paid_experiment",
    "widen_sharing",
    "archive_project",
    "delete_project",
]

RESTRICTED_POLICY_ACTIONS = ("goal", "sharing", "paid_experiment", "archive", "delete")


class ProjectUpdateTaskIn(Strict):
    """One task the caller asks `project.update` to create, with a retry-stable key."""

    idempotency_key: str = Field(min_length=8, max_length=120, pattern=r"^[A-Za-z0-9._:-]+$")
    title: str
    description: str = ""
    priority: Literal["low", "normal", "high"] = "normal"
    start_date: date | None = None
    due_date: date | None = None
    assignee_id: uuid.UUID | None = None

    _title_ok = field_validator("title")(lambda cls, v: _title(v))
    _description_ok = field_validator("description")(
        lambda cls, v: _plain_text(v, limit=5000, field="the description")
    )

    @model_validator(mode="after")
    def _dates(self):
        if self.start_date is not None and self.due_date is not None:
            if self.start_date > self.due_date:
                raise ValueError("the start date must not be after the due date")
        return self


class PaidExperimentIn(Strict):
    """The fields needed to validate (never execute) a paid experiment request."""

    name: str
    provider: str
    budget_cents: int = Field(ge=1, le=1_000_000)
    protocol: str = ""

    _name_ok = field_validator("name")(lambda cls, v: _plain_text(v, limit=200, field="the name"))
    _provider_ok = field_validator("provider")(
        lambda cls, v: _plain_text(v, limit=100, field="the provider")
    )
    _protocol_ok = field_validator("protocol")(
        lambda cls, v: _plain_text(v, limit=20000, field="the protocol")
    )


class ProjectUpdateIn(Strict):
    """A PATCH-like `project.update` request.

    `action` selects the validated field set. Unused known fields are rejected so a caller cannot
    smuggle a restricted payload into a direct action. Unknown keys are rejected by `Strict`.
    """

    action: ProjectUpdateAction
    expected_version: int = Field(ge=1)
    source_event_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=1000)
    summary: str | None = Field(default=None, max_length=2000)
    description: str | None = Field(default=None, max_length=20000)
    goal: str | None = Field(default=None, max_length=20000)
    tasks: list[ProjectUpdateTaskIn] = Field(default_factory=list, max_length=20)
    experiment: PaidExperimentIn | None = None
    sharing_scope: Literal["workspace", "project_team"] | None = None

    _summary_ok = field_validator("summary")(
        lambda cls, v: None if v is None else _plain_text(v, limit=2000, field="the summary")
    )
    _description_ok = field_validator("description")(
        lambda cls, v: None if v is None else _plain_text(v, limit=20000, field="the description")
    )
    _goal_ok = field_validator("goal")(
        lambda cls, v: None if v is None else _plain_text(v, limit=20000, field="the goal")
    )
    _note_ok = field_validator("note")(
        lambda cls, v: None if v is None else (_plain_text(v, limit=1000, field="the note") or None)
    )

    @model_validator(mode="after")
    def _action_fields(self):
        sent = self.model_fields_set

        def forbid(*names: str) -> None:
            extra = sorted(set(names) & sent)
            if extra:
                raise ValueError(f"{self.action} does not accept: {', '.join(extra)}")

        if self.action == "update_summary":
            if self.summary is None and self.description is None:
                raise ValueError("update_summary needs summary or description")
            forbid("goal", "tasks", "experiment", "sharing_scope")
        elif self.action == "refresh_statistics":
            forbid("summary", "description", "goal", "tasks", "experiment", "sharing_scope")
        elif self.action == "create_tasks":
            if not self.tasks:
                raise ValueError("create_tasks needs at least one task")
            if len({task.idempotency_key for task in self.tasks}) != len(self.tasks):
                raise ValueError("idempotency keys must be unique within a request")
            forbid("summary", "description", "goal", "experiment", "sharing_scope")
        elif self.action == "update_goal":
            if not self.goal:
                raise ValueError("update_goal needs a non-empty goal")
            forbid("summary", "description", "tasks", "experiment", "sharing_scope")
        elif self.action == "start_paid_experiment":
            if self.experiment is None:
                raise ValueError("start_paid_experiment needs experiment fields")
            forbid("summary", "description", "goal", "tasks", "sharing_scope")
        elif self.action == "widen_sharing":
            if self.sharing_scope is None:
                raise ValueError("widen_sharing needs sharing_scope")
            forbid("summary", "description", "goal", "tasks", "experiment")
        else:
            forbid("summary", "description", "goal", "tasks", "experiment", "sharing_scope")
        return self


class ProjectUpdateConfirm(Strict):
    expected_version: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=1000)

    _reason_ok = field_validator("reason")(
        lambda cls, v: (
            None if v is None else (_plain_text(v, limit=1000, field="the reason") or None)
        )
    )


class ProjectUpdateReject(Strict):
    reason: str | None = Field(default=None, max_length=1000)

    _reason_ok = field_validator("reason")(
        lambda cls, v: (
            None if v is None else (_plain_text(v, limit=1000, field="the reason") or None)
        )
    )


class ProjectUpdatePolicyIn(Strict):
    expected_version: int = Field(ge=1)
    auto_summary: bool
    auto_tasks: bool
    require_confirmation: list[
        Literal["goal", "sharing", "paid_experiment", "archive", "delete"]
    ] = Field(default_factory=list)

    @field_validator("require_confirmation")
    @classmethod
    def _keep_restricted(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("require_confirmation contains duplicates")
        missing = [name for name in RESTRICTED_POLICY_ACTIONS if name not in value]
        if missing:
            raise ValueError(
                "restricted actions cannot be removed from require_confirmation: "
                + ", ".join(missing)
            )
        return list(RESTRICTED_POLICY_ACTIONS)


class ProjectUpdateTaskResult(BaseModel):
    idempotency_key: str
    task_id: uuid.UUID
    title: str
    created: bool


class ProjectUpdateChange(BaseModel):
    before: str | None
    after: str | None


class ProjectUpdateProposalOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    action: str
    status: str
    proposed_fields: dict
    evidence: dict
    source_event_id: uuid.UUID | None
    requested_by: uuid.UUID
    requested_by_name: str | None
    expires_at: datetime
    created_at: datetime
    decided_by: uuid.UUID | None
    decided_by_name: str | None
    decided_at: datetime | None
    decision_reason: str | None
    result: dict
    applied: bool
    effect_zh: str | None


class ProjectUpdateProposalsOut(BaseModel):
    items: list[ProjectUpdateProposalOut]
    total: int
    now: datetime


class ProjectUpdateSettingsOut(BaseModel):
    project_id: uuid.UUID
    summary: str
    description: str
    update_policy: dict
    policy_default: bool
    project_version: int
    read_only: bool
    updated_at: datetime | None


class ProjectUpdateOut(BaseModel):
    applied: bool
    action: str
    project_id: uuid.UUID
    project_version: int
    changes: dict[str, ProjectUpdateChange]
    statistics: dict | None = None
    tasks: list[ProjectUpdateTaskResult] = Field(default_factory=list)
    proposal: ProjectUpdateProposalOut | None = None
    message_zh: str
    now: datetime


class CodeTestCommandOut(BaseModel):
    label: Literal["pytest", "npm_test", "cargo_test", "go_test"]
    command: str
    language: str
    available: bool
    reason: str | None


class CodeTestCommandsOut(BaseModel):
    change_set_id: uuid.UUID
    commit: str
    items: list[CodeTestCommandOut]
    default_timeout_seconds: int
    max_timeout_seconds: int
    caveat: str


class CodeTestRunRequest(Strict):
    change_set_id: uuid.UUID
    # A bounded label, not a Literal: unknown labels must reach the route so it can answer the
    # documented 422 code_test_command_invalid instead of a generic validation error.
    command: str = Field(min_length=1, max_length=32)
    timeout_seconds: StrictInt = Field(default=120, ge=1, le=600)


class CodeTestRunOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    change_set_id: uuid.UUID
    commit: str
    input_file_count: int
    command: Literal["pytest", "npm_test", "cargo_test", "go_test"]
    command_text: str
    language: str
    timeout_seconds: int
    status: Literal["unavailable", "running", "succeeded", "failed", "timeout", "error"]
    runner_name: str | None
    exit_code: int | None
    duration_ms: int | None
    passed: int | None
    failed: int | None
    skipped: int | None
    failed_cases: list[str]
    log: str | None
    log_truncated: bool
    log_parsed: bool
    failed_cases_note: str | None
    error_code: str | None
    error_message: str | None
    requested_by: uuid.UUID
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    caveat: str


class CodeTestRunPage(BaseModel):
    items: list[CodeTestRunOut]
    has_more: bool


# --- AUDIT-09 agent evaluation ---------------------------------------------------------

AgentEvalTaskKind = Literal[
    "retrieval_qa", "matrix_writing", "experiment_repro", "ppt_meeting", "agent_flow"
]
AgentEvalRunStatus = Literal["running", "completed", "failed", "unavailable"]


class AgentEvalFrozenSource(Strict):
    source_id: StrictStr = Field(min_length=1, max_length=100)
    text: StrictStr = Field(min_length=1, max_length=8000)


class AgentEvalExpectedEvidence(Strict):
    source_id: StrictStr = Field(min_length=1, max_length=100)
    quote: StrictStr = Field(min_length=1, max_length=2000)


class AgentEvalExpectedNumber(Strict):
    name: StrictStr = Field(min_length=1, max_length=80)
    value: float = Field(strict=True, allow_inf_nan=False, ge=-1e100, le=1e100)
    tolerance: float | None = Field(default=None, strict=True, allow_inf_nan=False, ge=0, le=1e100)


class AgentEvalExpectedField(Strict):
    name: StrictStr = Field(min_length=1, max_length=80)
    value: StrictStr = Field(max_length=2000)


class AgentEvalLimits(Strict):
    max_retries: StrictInt | None = Field(default=None, ge=0, le=100)
    max_tool_errors: StrictInt | None = Field(default=None, ge=0, le=1000)
    max_latency_ms: StrictInt | None = Field(default=None, ge=0, le=3_600_000)
    max_tokens: StrictInt | None = Field(default=None, ge=0, le=100_000_000)
    max_cost: float | None = Field(default=None, strict=True, allow_inf_nan=False, ge=0, le=1e9)
    required_artifacts: list[StrictStr] = Field(default_factory=list, max_length=20)

    @field_validator("required_artifacts")
    @classmethod
    def _unique_artifacts(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("required artifacts must be unique")
        for value in values:
            if not value or len(value) > 200:
                raise ValueError("each required artifact must be 1-200 characters")
        return values


class AgentEvalCaseIn(Strict):
    # Unicode word characters let CJK case keys stay stable identifiers; punctuation is
    # still limited to the documented separators.
    case_key: StrictStr = Field(pattern=r"^[\w.:-]{1,64}$")
    paper_version_id: uuid.UUID | None = None
    manuscript_version_id: uuid.UUID | None = None
    experiment_run_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    meeting_id: uuid.UUID | None = None
    dataset_version_id: uuid.UUID | None = None
    question: StrictStr | None = Field(default=None, max_length=4000)
    outline: StrictStr | None = Field(default=None, max_length=8000)
    goal: StrictStr | None = Field(default=None, max_length=4000)
    frozen_sources: list[AgentEvalFrozenSource] = Field(default_factory=list, max_length=50)
    expected_evidence: list[AgentEvalExpectedEvidence] = Field(default_factory=list, max_length=50)
    expected_numbers: list[AgentEvalExpectedNumber] = Field(default_factory=list, max_length=20)
    expected_fields: list[AgentEvalExpectedField] = Field(default_factory=list, max_length=20)
    no_answer: StrictBool = False
    limits: AgentEvalLimits = Field(default_factory=AgentEvalLimits)

    @field_validator("experiment_run_ids")
    @classmethod
    def _unique_runs(cls, values: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(values)) != len(values):
            raise ValueError("experiment run ids must be unique")
        return values

    @field_validator("frozen_sources")
    @classmethod
    def _unique_sources(cls, values: list[AgentEvalFrozenSource]) -> list[AgentEvalFrozenSource]:
        if len({item.source_id for item in values}) != len(values):
            raise ValueError("frozen source ids must be unique")
        return values

    @field_validator("expected_evidence")
    @classmethod
    def _unique_evidence(
        cls, values: list[AgentEvalExpectedEvidence]
    ) -> list[AgentEvalExpectedEvidence]:
        seen = {(item.source_id, item.quote) for item in values}
        if len(seen) != len(values):
            raise ValueError("expected evidence must not repeat")
        return values

    @field_validator("expected_numbers")
    @classmethod
    def _unique_number_names(
        cls, values: list[AgentEvalExpectedNumber]
    ) -> list[AgentEvalExpectedNumber]:
        if len({item.name for item in values}) != len(values):
            raise ValueError("expected number names must be unique")
        return values

    @field_validator("expected_fields")
    @classmethod
    def _unique_field_names(
        cls, values: list[AgentEvalExpectedField]
    ) -> list[AgentEvalExpectedField]:
        if len({item.name for item in values}) != len(values):
            raise ValueError("expected field names must be unique")
        return values


class AgentEvalDatasetIn(Strict):
    name: StrictStr = Field(min_length=1, max_length=200)
    task_kind: AgentEvalTaskKind
    description: StrictStr = Field(default="", max_length=2000)
    cases: list[AgentEvalCaseIn] = Field(min_length=1, max_length=100)

    @field_validator("name", "description")
    @classmethod
    def _text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value

    @field_validator("cases")
    @classmethod
    def _unique_case_keys(cls, values: list[AgentEvalCaseIn]) -> list[AgentEvalCaseIn]:
        if len({item.case_key for item in values}) != len(values):
            raise ValueError("case keys must be unique within a revision")
        return values


class AgentEvalRevisionIn(Strict):
    note: StrictStr | None = Field(default=None, max_length=500)
    cases: list[AgentEvalCaseIn] = Field(min_length=1, max_length=100)

    @field_validator("cases")
    @classmethod
    def _unique_case_keys(cls, values: list[AgentEvalCaseIn]) -> list[AgentEvalCaseIn]:
        if len({item.case_key for item in values}) != len(values):
            raise ValueError("case keys must be unique within a revision")
        return values


class AgentEvalCaseOut(BaseModel):
    id: uuid.UUID
    position: int
    case_key: str
    task_kind: AgentEvalTaskKind
    input: dict
    input_sha256: str
    expected_evidence: list[dict]
    expected_numbers: list[dict]
    expected_fields: list[dict]
    limits: dict
    no_answer: bool


class AgentEvalRevisionOut(BaseModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    revision_no: int
    case_count: int
    input_sha256: str
    note: str | None
    created_by: uuid.UUID
    created_at: datetime
    cases: list[AgentEvalCaseOut]


class AgentEvalRevisionSummary(BaseModel):
    id: uuid.UUID
    revision_no: int
    case_count: int
    input_sha256: str
    note: str | None
    created_at: datetime


class AgentEvalDatasetOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    task_kind: AgentEvalTaskKind
    description: str
    latest_revision: int
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    revision: AgentEvalRevisionOut


class AgentEvalDatasetSummary(BaseModel):
    id: uuid.UUID
    name: str
    task_kind: AgentEvalTaskKind
    description: str
    latest_revision: int
    case_count: int
    input_sha256: str
    created_at: datetime
    updated_at: datetime


class AgentEvalDatasetPage(BaseModel):
    items: list[AgentEvalDatasetSummary]
    has_more: bool


class AgentEvalDatasetDetail(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    task_kind: AgentEvalTaskKind
    description: str
    latest_revision: int
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    revisions: list[AgentEvalRevisionSummary]
    latest: AgentEvalRevisionOut


class AgentEvalRunIn(Strict):
    dataset_revision_id: uuid.UUID
    model_name: StrictStr = Field(min_length=1, max_length=200)
    prompt_version: StrictStr = Field(min_length=1, max_length=100)
    graph_version: StrictStr = Field(min_length=1, max_length=100)
    tool_versions: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    optimization_steps: list[StrictStr] = Field(default_factory=list, max_length=10)
    sample_count: StrictInt = Field(ge=1, le=100)

    @field_validator("tool_versions")
    @classmethod
    def _tool_versions(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 30:
            raise ValueError("at most 30 tool versions")
        for name, version in value.items():
            if not name or len(name) > 80 or len(version) > 100:
                raise ValueError("tool name must be 1-80 and version 1-100 characters")
        return value

    @field_validator("optimization_steps")
    @classmethod
    def _steps(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("optimization steps must not repeat")
        if any(not item or len(item) > 64 for item in value):
            raise ValueError("each optimization step must be 1-64 characters")
        return value


class AgentEvalRunOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_revision_id: uuid.UUID
    revision_no: int
    input_sha256: str
    model_name: str
    prompt_version: str
    graph_version: str
    tool_versions: dict
    optimization_steps: list[str]
    sample_count: int
    status: AgentEvalRunStatus
    error_code: str | None
    error_message: str | None
    created_by: uuid.UUID
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    submitted_results: int
    missing_results: int
    mlflow: dict | None = None


class AgentEvalRunSummary(BaseModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_revision_id: uuid.UUID
    revision_no: int
    model_name: str
    prompt_version: str
    graph_version: str
    sample_count: int
    status: AgentEvalRunStatus
    submitted_results: int
    created_by: uuid.UUID
    created_at: datetime


class AgentEvalRunPage(BaseModel):
    items: list[AgentEvalRunSummary]
    has_more: bool


class AgentEvalCitationIn(Strict):
    source_id: StrictStr = Field(min_length=1, max_length=100)
    quote: StrictStr = Field(min_length=1, max_length=2000)
    locator: StrictStr | None = Field(default=None, max_length=500)


class AgentEvalNumberIn(Strict):
    name: StrictStr = Field(min_length=1, max_length=80)
    value: float = Field(strict=True, allow_inf_nan=False, ge=-1e100, le=1e100)


class AgentEvalFieldIn(Strict):
    name: StrictStr = Field(min_length=1, max_length=80)
    value: StrictStr = Field(max_length=2000)


class AgentEvalResultIn(Strict):
    case_key: StrictStr = Field(pattern=r"^[\w.:-]{1,64}$")
    observed_output: StrictStr = Field(default="", max_length=20000)
    citations: list[AgentEvalCitationIn] = Field(default_factory=list, max_length=100)
    numbers: list[AgentEvalNumberIn] = Field(default_factory=list, max_length=50)
    fields: list[AgentEvalFieldIn] = Field(default_factory=list, max_length=50)
    artifacts: list[StrictStr] = Field(default_factory=list, max_length=50)
    no_answer_claimed: StrictBool = False
    completed: StrictBool = False
    tool_calls: StrictInt = Field(default=0, ge=0, le=100_000)
    tool_errors: StrictInt = Field(default=0, ge=0, le=100_000)
    retries: StrictInt = Field(default=0, ge=0, le=100)
    latency_ms: StrictInt = Field(default=0, ge=0, le=3_600_000)
    tokens: StrictInt = Field(default=0, ge=0, le=100_000_000)
    cost: float = Field(default=0.0, strict=True, allow_inf_nan=False, ge=0, le=1e9)

    @field_validator("observed_output")
    @classmethod
    def _output(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL is not allowed")
        return value

    @field_validator("citations")
    @classmethod
    def _citations(cls, values: list[AgentEvalCitationIn]) -> list[AgentEvalCitationIn]:
        seen = {(item.source_id, item.quote) for item in values}
        if len(seen) != len(values):
            raise ValueError("citations must not repeat")
        return values

    @field_validator("numbers")
    @classmethod
    def _numbers(cls, values: list[AgentEvalNumberIn]) -> list[AgentEvalNumberIn]:
        if len({item.name for item in values}) != len(values):
            raise ValueError("numeric value names must be unique")
        return values

    @field_validator("fields")
    @classmethod
    def _fields(cls, values: list[AgentEvalFieldIn]) -> list[AgentEvalFieldIn]:
        if len({item.name for item in values}) != len(values):
            raise ValueError("field names must be unique")
        return values

    @field_validator("artifacts")
    @classmethod
    def _artifacts(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("artifacts must be unique")
        if any(not item or len(item) > 200 for item in values):
            raise ValueError("each artifact must be 1-200 characters")
        return values


class AgentEvalResultOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    case_id: uuid.UUID
    case_key: str
    observed_output: str
    citations: list[dict]
    numbers: list[dict]
    fields: list[dict]
    artifacts: list[str]
    no_answer_claimed: bool
    completed: bool
    tool_calls: int
    tool_errors: int
    retries: int
    latency_ms: int
    tokens: int
    cost: float
    submitted_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class AgentEvalResultCreated(BaseModel):
    result: AgentEvalResultOut
    created: bool


class AgentEvalFinishIn(Strict):
    status: Literal["completed", "failed", "unavailable"]
    error_code: StrictStr | None = Field(default=None, max_length=64)
    error_message: StrictStr | None = Field(default=None, max_length=500)


class AgentEvalMetricAggregate(BaseModel):
    name: str
    label_zh: str
    direction: Literal["higher", "lower"]
    kind: Literal["quality", "cost"]
    value: float | None
    count: int
    unverifiable: int
    status: Literal["available", "unverifiable"]


class AgentEvalCaseScore(BaseModel):
    case_key: str
    input_sha256: str
    submitted: bool
    status: Literal["scored", "unverifiable"]
    metrics: dict[str, float | None]
    numeric_checks: list[dict]
    field_checks: list[dict]
    unverifiable: list[str]
    observed: dict


class AgentEvalReport(BaseModel):
    run_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_revision_id: uuid.UUID
    revision_no: int
    revision_input_sha256: str
    sample_count: int
    case_count: int
    submitted_results: int
    missing_results: int
    status: AgentEvalRunStatus
    model_name: str
    prompt_version: str
    graph_version: str
    tool_versions: dict
    optimization_steps: list[str]
    input_versions: dict
    metrics: list[AgentEvalMetricAggregate]
    cost: dict
    cases: list[AgentEvalCaseScore]
    trace_export: dict
    mlflow: dict
    caveats: list[str]
    no_single_score: bool
    generated_at: datetime


class AgentEvalCompareIn(Strict):
    baseline_run_id: uuid.UUID
    candidate_run_id: uuid.UUID


class AgentEvalCompareOut(BaseModel):
    verdict: Literal["improved", "quality_regressed", "no_quality_gain", "inconclusive"]
    reason_zh: str
    baseline_run_id: uuid.UUID
    candidate_run_id: uuid.UUID
    dataset_revision_id: uuid.UUID
    sample_count: int
    quality: dict[str, dict]
    cost: dict[str, dict]
    regressions: list[str]
    quality_improved: bool
    comparable_quality_metrics: int
    trace_export: dict


class OidcConfigOut(BaseModel):
    """Public capability probe: the login page renders the SSO button only when enabled."""

    enabled: bool
    login_url: str


LightRAGMode = Literal["local", "global", "hybrid", "naive", "mix", "bypass"]


class LightRAGQuery(Strict):
    question: str = Field(min_length=1, max_length=4000)
    limit: int = Field(default=8, ge=1, le=20)
    mode: LightRAGMode | None = None


class LightRAGHitOut(BaseModel):
    paper_id: uuid.UUID
    version_id: uuid.UUID
    block_id: uuid.UUID
    page_no: int
    seq: int
    text: str
    range: tuple[int, int]
    rank: int
    score: float | None = None


class LightRAGQueryOut(BaseModel):
    status: Literal["ok"]
    mode: str
    hits: list[LightRAGHitOut]


class LightRAGStatusOut(BaseModel):
    enabled: bool
    available: bool
    reason: str | None
    working_dir: str
    mode: str
    indexed_documents: int
    failed_documents: int


class LightRAGIndexOut(BaseModel):
    status: Literal["ok"]
    total_blocks: int
    inserted: int
    skipped: int
    working_dir: str
    mode: str


GraphitiObjectType = Literal["paper", "note", "decision", "meeting"]


class GraphitiEpisodeIn(Strict):
    object_type: GraphitiObjectType
    object_id: UUID


class GraphitiEpisodeOut(BaseModel):
    status: Literal["ok"]
    episode_uuid: UUID
    name: str
    group_id: str
    source: str
    valid_at: datetime
    object_type: GraphitiObjectType
    object_id: UUID


class GraphitiQueryIn(Strict):
    query: str = Field(min_length=1, max_length=4000)
    limit: int = Field(default=10, ge=1, le=50)


class GraphitiFactOut(BaseModel):
    uuid: UUID
    fact: str
    group_id: str
    source_node_uuid: UUID | None = None
    target_node_uuid: UUID | None = None
    valid_at: datetime | None = None
    invalid_at: datetime | None = None
    created_at: datetime | None = None
    episodes: list[UUID] = Field(default_factory=list)


class GraphitiQueryOut(BaseModel):
    status: Literal["ok"]
    group_id: str
    facts: list[GraphitiFactOut]


class GraphitiStatusOut(BaseModel):
    enabled: bool
    available: bool
    reason: str | None
    uri: str | None
    group_id: str


class GraphitiEpisodeListOut(BaseModel):
    status: Literal["ok"]
    group_id: str
    episodes: list[dict]


# --- PaperAgent external autonomous research (specs/paperagent-integration.md) -------------


class PaperAgentAttachmentIn(Strict):
    filename: str = Field(min_length=1, max_length=255)
    # The browser sends the real file bytes as base64 JSON. The API decodes, hashes and
    # forwards them; it never invents content.
    content_base64: str = Field(min_length=1, max_length=40_000_000)

    @field_validator("filename")
    @classmethod
    def _attachment_name(cls, value: str) -> str:
        if any(char in value for char in "/\\"):
            raise ValueError("attachment filename must not contain path separators")
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("attachment filename must not contain control characters")
        name = value.strip()
        if not name or name in {".", ".."}:
            raise ValueError("attachment filename is invalid")
        return name


class PaperAgentSetupIn(Strict):
    """Entry configuration, mirrored from upstream ``ResearchSetupRequest``.

    Upstream accepts it only before the first research turn. Defaults matter: sending this
    object at all enables experience reuse and literature collection at the upstream defaults.
    """

    request_limit: int | None = Field(default=None, ge=1, le=100_000)
    timeout_seconds: float | None = Field(
        default=None, gt=0, le=86_400, allow_inf_nan=False
    )
    output_token_limit: int | None = Field(default=None, ge=1, le=10_000_000)
    total_token_limit: int | None = Field(default=None, ge=1, le=100_000_000)
    cost_limit_usd: float | None = Field(
        default=None, gt=0, le=1_000_000, allow_inf_nan=False
    )
    compact_paper: bool = True
    reuse_experience: bool = True
    literature_mode: Literal["off", "on_request", "auto"] = "on_request"
    literature_query: str = Field(default="", max_length=300)
    source_urls: list[str] = Field(default_factory=list, max_length=3)
    skill_keys: list[str] = Field(default_factory=list, max_length=25)

    @field_validator("literature_query")
    @classmethod
    def _literature_query(cls, value: str) -> str:
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("literature query must be a single line")
        return value.strip()

    @field_validator("source_urls")
    @classmethod
    def _source_urls(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in value:
            url = raw.strip()
            if (
                not url
                or len(url) > 2000
                or any(ord(char) <= 32 or ord(char) == 127 for char in url)
            ):
                raise ValueError("each source URL must be a non-empty single-line URL")
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise ValueError("source URLs must be absolute http(s) URLs")
            if url not in cleaned:
                cleaned.append(url)
        return cleaned

    @field_validator("skill_keys")
    @classmethod
    def _skill_keys(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in value:
            key = raw.strip()
            if (
                not key
                or len(key) > 100
                or any(ord(char) < 32 or ord(char) == 127 for char in key)
            ):
                raise ValueError("each skill key must be a non-empty single-line string")
            if key not in cleaned:
                cleaned.append(key)
        return cleaned


class PaperAgentRunIn(Strict):
    question: str = Field(min_length=1, max_length=20000)
    title: str | None = Field(default=None, max_length=200)
    manuscript_question_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    template_id: int | None = Field(default=None, ge=1, le=2147483647)
    output_mode: Literal["markdown", "word", "latex"] = "markdown"
    setup: PaperAgentSetupIn | None = None
    attachments: list[PaperAgentAttachmentIn] = Field(default_factory=list, max_length=20)

    @field_validator("question")
    @classmethod
    def _question(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("question must not contain NUL")
        value = value.strip()
        if not value:
            raise ValueError("question must not be blank")
        return value

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if "\x00" in value:
            raise ValueError("title must not contain NUL")
        value = value.strip()
        return value or None


class PaperAgentStatusOut(BaseModel):
    configured: bool
    enabled: bool
    credentials_configured: bool
    base_url_configured: bool
    upstream_commit: str
    message: str


class PaperAgentAttachmentOut(BaseModel):
    filename: str
    sha256: str
    size_bytes: int


class PaperAgentRunOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    external_work_id: str | None
    title: str
    question: str
    manuscript_question_id: uuid.UUID | None
    task_id: uuid.UUID | None
    status: str
    upstream_commit: str
    attachments: list[PaperAgentAttachmentOut] = Field(default_factory=list)
    last_seen_at: datetime | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    # Present on status reads. ``None`` means this response did not contact upstream.
    reachable: bool | None = None
    task: dict | None = None
    research: dict | None = None
    # Latest assistant text from the upstream work history. ``None`` means no reply was
    # available or the response did not contact upstream; it is never synthesized locally.
    reply: str | None = None


class PaperAgentRunPage(Strict):
    items: list[PaperAgentRunOut]
    total: int


class PaperAgentFileOut(BaseModel):
    path: str
    name: str
    size_bytes: int
    modified: float | None = None
    category: str
    imported: bool = False
    sha256: str | None = None


class PaperAgentOutputOut(BaseModel):
    id: uuid.UUID
    filename: str
    path: str
    kind: str
    sha256: str
    size_bytes: int
    source_modified_at: float | None
    created_at: datetime


class PaperAgentOutputsOut(BaseModel):
    run_id: uuid.UUID
    upstream_available: bool
    error_code: str | None = None
    error_message: str | None = None
    files: list[PaperAgentFileOut] = Field(default_factory=list)
    imported: list[PaperAgentOutputOut] = Field(default_factory=list)


class PaperAgentTemplateOut(BaseModel):
    id: int
    name: str
    description: str | None = None
    category: str | None = None
    output_format: str = "markdown"
    is_public: bool = False


class PaperAgentTemplatesOut(BaseModel):
    configured: bool
    upstream_available: bool
    error_code: str | None = None
    error_message: str | None = None
    items: list[PaperAgentTemplateOut] = Field(default_factory=list)


class PaperAgentExperimentsOut(BaseModel):
    run_id: uuid.UUID
    upstream_available: bool
    error_code: str | None = None
    error_message: str | None = None
    policy: dict = Field(default_factory=dict)
    files: list[dict] = Field(default_factory=list)
    comparisons: list[dict] = Field(default_factory=list)


class PaperAgentImportIn(Strict):
    paths: list[str] | None = Field(default=None, max_length=200)
    include_paper: bool = False

    @field_validator("paths")
    @classmethod
    def _paths(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned: list[str] = []
        for raw in value:
            if not isinstance(raw, str):
                raise ValueError("each path must be a string")
            path = raw.strip()
            if (
                not path
                or len(path) > 500
                or path.startswith("/")
                or "\\" in path
                or "\x00" in path
                or any(part in {"", ".", ".."} for part in path.split("/"))
            ):
                raise ValueError("path must be a safe project-relative file path")
            if path not in cleaned:
                cleaned.append(path)
        if not cleaned:
            raise ValueError("provide at least one path")
        return cleaned


class PaperAgentImportOut(Strict):
    run_id: uuid.UUID
    imported: list[PaperAgentOutputOut]
    skipped_existing: int
