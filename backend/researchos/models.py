"""SQLAlchemy models for ResearchOS. See specs/ for lifecycle and permissions."""

import uuid
from datetime import UTC, date, datetime
from typing import Literal

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def timestamp(**kwargs) -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow, **kwargs)


ROLES = ("owner", "admin", "member", "viewer")
JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
ACTIVE_JOB_STATUSES = ("queued", "running")


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = timestamp()


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = timestamp()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = (
        CheckConstraint("role in ('owner','admin','member','viewer')", name="ck_member_role"),
        CheckConstraint(
            "research_role in ('student','advisor','admin','owner','external')",
            name="ck_member_research_role",
        ),
        CheckConstraint(
            "capabilities <@ '[\"view\", \"edit\", \"run\", \"share\", \"manage\"]'::jsonb",
            name="ck_member_capabilities",
        ),
        CheckConstraint(
            "research_role <> 'external' OR expires_at IS NOT NULL",
            name="ck_member_external_expiry",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True, index=True)
    # Legacy rank used by the owner guards. Kept in sync with research_role/capabilities.
    role: Mapped[str] = mapped_column(String(16))
    research_role: Mapped[str] = mapped_column(String(16), default="student")
    capabilities: Mapped[list[str]] = mapped_column(JSONB, default=lambda: ["view"])
    # Optional for internal roles, required for external collaborators. UTC, exclusive.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = timestamp()


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (CheckConstraint("status in ('active','archived')", name="ck_project_status"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    goal: Mapped[str] = mapped_column(Text, default="")
    background: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class Paper(Base):
    __tablename__ = "papers"
    __table_args__ = (
        Index(
            "uq_papers_project_doi",
            "project_id",
            "doi",
            unique=True,
            postgresql_where=text("doi IS NOT NULL"),
        ),
        Index("uq_papers_project_citation_key", "project_id", "citation_key", unique=True),
        Index(
            "uq_papers_project_arxiv",
            "project_id",
            "arxiv_id",
            unique=True,
            postgresql_where=text("arxiv_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str | None] = mapped_column(Text)
    authors: Mapped[list[str]] = mapped_column(JSONB, default=list)
    year: Mapped[int | None] = mapped_column(Integer)
    doi: Mapped[str | None] = mapped_column(String(255))
    arxiv_id: Mapped[str | None] = mapped_column(String(64))
    abstract: Mapped[str | None] = mapped_column(Text)
    venue: Mapped[str | None] = mapped_column(Text)
    citation_key: Mapped[str | None] = mapped_column(String(96))
    # {"open_access_url", "landing_url"} from the source that supplied the record.
    source_links: Mapped[dict | None] = mapped_column(JSONB)
    # Per-field origin: user, pdf_metadata, arxiv, openalex or crossref. A missing key means
    # the value is unknown.
    metadata_provenance: Mapped[dict] = mapped_column(JSONB, default=dict)
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("paper_versions.id", use_alter=True, name="fk_papers_current_version")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class PaperVersion(Base):
    """An immutable uploaded source file. New files always create a new row."""

    __tablename__ = "paper_versions"
    __table_args__ = (
        UniqueConstraint("paper_id", "version_no", name="uq_paper_version_no"),
        UniqueConstraint("project_id", "sha256", name="uq_paper_version_project_sha256"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("papers.id"), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    original_filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(255))
    page_count: Mapped[int | None] = mapped_column(Integer)
    pdf_metadata: Mapped[dict] = mapped_column(JSONB, default=dict)
    figures: Mapped[list[dict] | None] = mapped_column(JSONB(none_as_null=True))
    # The last successful parse. A failed re-parse leaves it, and its blocks, in place.
    current_parse_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", use_alter=True, name="fk_versions_current_parse_job")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()


class StorageCleanup(Base):
    __tablename__ = "storage_cleanup"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    next_attempt_at: Mapped[datetime] = timestamp(index=True)


class Job(Base):
    """Durable background work with lease-based ownership."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "status in ('queued','running','succeeded','failed','cancelled')",
            name="ck_job_status",
        ),
        # One active parse per subject: double clicks and API retries cannot fan out.
        Index(
            "uq_jobs_active_subject",
            "kind",
            "subject_id",
            unique=True,
            postgresql_where=text("status IN ('queued','running')"),
        ),
        Index("ix_jobs_claim", "status", "next_run_at"),
        Index("ix_jobs_subject", "subject_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(64))
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    parser: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    stage: Mapped[str | None] = mapped_column(String(64))
    progress_done: Mapped[int | None] = mapped_column(Integer)
    progress_total: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    next_run_at: Mapped[datetime] = timestamp()
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaperBlock(Base):
    """A located unit of source text. Blocks are written once by the job that produced them."""

    __tablename__ = "paper_blocks"
    __table_args__ = (
        UniqueConstraint("parse_job_id", "seq", name="uq_block_job_seq"),
        CheckConstraint("granularity in ('block','page')", name="ck_block_granularity"),
        Index("ix_blocks_job_page", "parse_job_id", "page_no"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("paper_versions.id"), index=True)
    parse_job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"))
    seq: Mapped[int] = mapped_column(Integer)
    page_no: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    # [x0, y0, x1, y1] normalized to the displayed page, origin top-left; SQL NULL for
    # page-level blocks.
    bbox: Mapped[list[float] | None] = mapped_column(JSONB(none_as_null=True))
    granularity: Mapped[str] = mapped_column(String(8))
    content_hash: Mapped[str] = mapped_column(String(71))
    # Optional per-code-point ink geometry. Ordinary block reads do not materialize it.
    char_boxes: Mapped[list[list[float] | None] | None] = mapped_column(
        JSONB(none_as_null=True), deferred=True
    )


class PaperIndex(Base):
    """One atomically published full-text index per successful parse."""

    __tablename__ = "paper_indexes"
    __table_args__ = (
        CheckConstraint("status in ('ready','retry','too_large')", name="ck_paper_index_status"),
    )

    parse_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaperChunk(Base):
    """Exact code-point slice within an original block. Text stays in paper_blocks."""

    __tablename__ = "paper_chunks"
    __table_args__ = (
        CheckConstraint("start_char >= 0 AND end_char > start_char", name="ck_paper_chunk_range"),
        Index("ix_paper_chunks_block_id", "block_id"),
    )

    parse_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper_indexes.parse_job_id", ondelete="CASCADE"), primary_key=True
    )
    block_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper_blocks.id", ondelete="CASCADE"), primary_key=True
    )
    start_char: Mapped[int] = mapped_column(Integer, primary_key=True)
    end_char: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list[float]] = mapped_column(VECTOR(384), deferred=True)


NoteBodyFormat = Literal["plain", "markdown"]


class Note(Base):
    """A project note, a paper note, or an annotation anchored to a block (specs/003).

    `anchor` is a snapshot the server took from the block when the note was created. It is never
    edited; where the text sits now is worked out on read.
    """

    __tablename__ = "notes"
    __table_args__ = (
        CheckConstraint("char_length(body) <= 20000", name="ck_note_body_length"),
        CheckConstraint("body_format in ('plain','markdown')", name="ck_note_body_format"),
        CheckConstraint("anchor IS NULL OR version_id IS NOT NULL", name="ck_note_anchor_version"),
        CheckConstraint("version_id IS NULL OR paper_id IS NOT NULL", name="ck_note_version_paper"),
        CheckConstraint(
            "anchor IS NOT NULL OR char_length(body) >= 1", name="ck_note_body_present"
        ),
        Index("ix_notes_project_paper_time", "project_id", "paper_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("papers.id"))
    version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("paper_versions.id"))
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text)
    body_format: Mapped[NoteBodyFormat] = mapped_column(String(8), server_default="plain")
    # {page_no, text, content_hash, bbox, granularity, block_seq}; SQL NULL when not anchored.
    anchor: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


TASK_STATUSES = ("todo", "doing", "blocked", "done", "cancelled")
TASK_PRIORITIES = ("low", "normal", "high")
OPEN_TASK_STATUSES = ("todo", "doing", "blocked")


class Task(Base):
    """A project task (specs/004). The rules about blocked and done live in CHECKs as well as in
    the API, so a bug in either cannot store a blocked task nobody can explain."""

    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint(
            "status in ('todo','doing','blocked','done','cancelled')", name="ck_task_status"
        ),
        CheckConstraint("priority in ('low','normal','high')", name="ck_task_priority"),
        CheckConstraint("char_length(title) between 1 and 200", name="ck_task_title_length"),
        CheckConstraint("char_length(description) <= 5000", name="ck_task_description_length"),
        CheckConstraint(
            "(status = 'blocked') = (blocked_reason IS NOT NULL AND char_length(blocked_reason) "
            "between 1 and 500)",
            name="ck_task_blocked_reason",
        ),
        CheckConstraint("(status = 'done') = (completed_at IS NOT NULL)", name="ck_task_completed"),
        CheckConstraint("origin in ('user','ai_draft')", name="ck_task_origin"),
        CheckConstraint(
            "start_date IS NULL OR due_date IS NULL OR start_date <= due_date",
            name="ck_task_date_order",
        ),
        UniqueConstraint("project_id", "id", name="uq_tasks_project_id_id"),
        Index("ix_tasks_project_status", "project_id", "status"),
        Index("ix_tasks_project_assignee", "project_id", "assignee_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="todo")
    priority: Mapped[str] = mapped_column(String(8), default="normal")
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    start_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    paper_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("papers.id"))
    # Declared by the client when a task is accepted from an AI draft (specs/015, D-028); a hint,
    # not an audit record.
    origin: Mapped[str] = mapped_column(String(16), default="user", server_default="user")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    __table_args__ = (
        CheckConstraint("task_id <> prerequisite_id", name="ck_task_dependency_not_self"),
        ForeignKeyConstraint(
            ["project_id", "task_id"], ["tasks.project_id", "tasks.id"],
            name="fk_task_dependency_task", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["project_id", "prerequisite_id"], ["tasks.project_id", "tasks.id"],
            name="fk_task_dependency_prerequisite", ondelete="CASCADE",
        ),
        Index("ix_task_dependencies_prerequisite", "project_id", "prerequisite_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    prerequisite_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)


class Milestone(Base):
    """Stable project object pointing at its current immutable revision."""

    __tablename__ = "milestones"
    __table_args__ = (
        CheckConstraint("current_version > 0", name="ck_milestone_current_version"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    current_version: Mapped[int] = mapped_column(Integer)


class MilestoneVersion(Base):
    __tablename__ = "milestone_versions"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_milestone_version"),
        CheckConstraint("state IN ('planned','accepted','archived')", name="ck_milestone_state"),
        CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_milestone_title"),
        CheckConstraint("char_length(criteria) BETWEEN 1 AND 2000", name="ck_milestone_criteria"),
        CheckConstraint(
            "(state = 'accepted' AND verification IS NOT NULL "
            "AND char_length(verification) BETWEEN 1 AND 2000) "
            "OR (state <> 'accepted' AND verification IS NULL)",
            name="ck_milestone_verification",
        ),
    )

    milestone_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("milestones.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    criteria: Mapped[str] = mapped_column(Text)
    due_date: Mapped[date | None] = mapped_column(Date)
    state: Mapped[str] = mapped_column(String(12))
    verification: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = timestamp()


class Meeting(Base):
    """A standalone meeting or the anchor and rule of a recurring series."""

    __tablename__ = "meetings"
    __table_args__ = (
        CheckConstraint("char_length(title) between 1 and 200", name="ck_meeting_title_length"),
        CheckConstraint(
            "location IS NULL OR char_length(location) between 1 and 200",
            name="ck_meeting_location_length",
        ),
        CheckConstraint(
            "(repeat_weeks IS NULL AND repeat_until IS NULL) OR "
            "(repeat_weeks IS NOT NULL AND repeat_weeks IN (1, 2) AND "
            "repeat_until IS NOT NULL AND timezone IS NOT NULL)",
            name="ck_meeting_recurrence",
        ),
        CheckConstraint("duration_minutes BETWEEN 1 AND 1440", name="ck_meeting_duration"),
        Index("ix_meetings_project_start", "project_id", "starts_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    location: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str | None] = mapped_column(String(128))
    repeat_weeks: Mapped[int | None] = mapped_column(Integer)
    repeat_until: Mapped[date | None] = mapped_column(Date)
    duration_minutes: Mapped[int | None] = mapped_column(Integer)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class MeetingOccurrence(Base):
    __tablename__ = "meeting_occurrences"
    __table_args__ = (
        CheckConstraint(
            "state IN ('scheduled', 'cancelled', 'replaced')", name="ck_occurrence_state"
        ),
        Index(
            "ix_meeting_occurrences_active_start", "meeting_id", "starts_at",
            unique=True, postgresql_where=text("state = 'scheduled'"),
        ),
        Index(
            "ix_meeting_occurrences_original", "meeting_id", "original_starts_at",
            unique=True, postgresql_where=text("state != 'replaced'"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    original_starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(10))


class SubmissionDeadline(Base):
    """A manually maintained paper submission target (specs/submission-deadline.md, HOME-11)."""

    __tablename__ = "submission_deadlines"
    __table_args__ = (
        CheckConstraint(
            "char_length(venue) between 1 and 200", name="ck_submission_venue_length"
        ),
        CheckConstraint(
            "char_length(date_source) between 1 and 2000",
            name="ck_submission_date_source_length",
        ),
        CheckConstraint(
            "char_length(timezone) between 1 and 128", name="ck_submission_timezone_length"
        ),
        CheckConstraint("version >= 1", name="ck_submission_version"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    venue: Mapped[str] = mapped_column(Text)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str] = mapped_column(String(128))
    date_source: Mapped[str] = mapped_column(Text)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


MEMORY_KINDS = ("fact", "context", "preference", "constraint")
DECISION_STATUSES = ("open", "superseded", "revisit")
REMINDER_STATUSES = ("open", "revisit")


class ProjectMemory(Base):
    """An explicit, project-scoped fact, context, preference or constraint (specs/BRAIN-07).

    Written only by a person; `source_refs` are provenance hints (type + object id), not foreign
    keys, so a deleted source can still be named. Editing and deletion are versioned."""

    __tablename__ = "project_memories"
    __table_args__ = (
        CheckConstraint(
            "kind in ('fact','context','preference','constraint')",
            name="ck_project_memory_kind",
        ),
        CheckConstraint(
            "char_length(title) between 1 and 200", name="ck_project_memory_title_length"
        ),
        CheckConstraint(
            "char_length(body) between 1 and 5000", name="ck_project_memory_body_length"
        ),
        CheckConstraint("version >= 1", name="ck_project_memory_version"),
        Index("ix_project_memories_project_created", "project_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    source_refs: Mapped[list] = mapped_column(JSONB, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class Decision(Base):
    """A project decision, its rationale and an optional review date (specs/BRAIN-10).

    Reminders are computed when queried; there is no background job and no notification."""

    __tablename__ = "decisions"
    __table_args__ = (
        CheckConstraint(
            "status in ('open','superseded','revisit')", name="ck_decision_status"
        ),
        CheckConstraint("char_length(title) between 1 and 200", name="ck_decision_title_length"),
        CheckConstraint(
            "char_length(decision) between 1 and 5000", name="ck_decision_text_length"
        ),
        CheckConstraint("char_length(rationale) <= 5000", name="ck_decision_rationale_length"),
        CheckConstraint(
            "char_length(alternatives) <= 5000", name="ck_decision_alternatives_length"
        ),
        CheckConstraint("version >= 1", name="ck_decision_version"),
        Index("ix_decisions_project_review", "project_id", "review_at"),
        Index("ix_decisions_workspace_review", "workspace_id", "review_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    decision: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text, default="")
    alternatives: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    review_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class GlossaryTerm(Base):
    """A project's fixed wording for a term in one target language (specs/014)."""

    __tablename__ = "glossary_terms"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "language", "source_key", name="uq_glossary_project_language_source"
        ),
        CheckConstraint("language in ('zh','en')", name="ck_glossary_language"),
        CheckConstraint("char_length(source) between 1 and 200", name="ck_glossary_source_length"),
        CheckConstraint("char_length(target) between 1 and 200", name="ck_glossary_target_length"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    language: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(String(200))
    source_key: Mapped[str] = mapped_column(Text)  # casefold can lengthen the text
    target: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp()


class UserMemory(Base):
    """A researcher's own direction or preference (specs/017). Private to the user. `origin` says
    who wrote it: the user, or the model with `basis` naming the projects it was inferred from."""

    __tablename__ = "user_memories"
    __table_args__ = (
        UniqueConstraint("user_id", "kind", "text_key", name="uq_user_memory_text"),
        CheckConstraint("kind in ('direction','preference')", name="ck_user_memory_kind"),
        CheckConstraint("origin in ('stated','inferred')", name="ck_user_memory_origin"),
        CheckConstraint("char_length(text) between 1 and 500", name="ck_user_memory_text_length"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(String(500))
    text_key: Mapped[str] = mapped_column(Text)  # casefold can lengthen the text
    origin: Mapped[str] = mapped_column(String(16))
    basis: Mapped[list] = mapped_column(JSONB, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp()


class SearchPlan(Base):
    """A plain-language search request and what the model made of it (specs/016). Kept so the
    request can be looked at again; the searches themselves are run one keyword at a time."""

    __tablename__ = "search_plans"
    __table_args__ = (
        CheckConstraint("char_length(query) between 1 and 500", name="ck_search_plan_query_length"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    query: Mapped[str] = mapped_column(Text)
    topic: Mapped[str] = mapped_column(String(200))
    field: Mapped[str] = mapped_column(String(200))
    year_from: Mapped[int | None] = mapped_column(Integer)
    year_to: Mapped[int | None] = mapped_column(Integer)
    keywords: Mapped[list] = mapped_column(JSONB, default=list)
    model: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = timestamp()


class BlockTranslation(Base):
    """A machine translation of one block's text (specs/012). Keyed by the text's hash, not the
    block, so a re-parse or a new version with the same words reuses it instead of paying again.
    `glossary_key` fingerprints the terms it was made with (specs/014)."""

    __tablename__ = "block_translations"
    __table_args__ = (
        UniqueConstraint(
            "paper_id", "content_hash", "language", name="uq_translation_paper_hash_language"
        ),
        CheckConstraint("language in ('zh','en')", name="ck_translation_language"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    paper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("papers.id"))
    content_hash: Mapped[str] = mapped_column(String(71))
    language: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text)
    glossary_key: Mapped[str] = mapped_column(String(64), default="", server_default="")
    model: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()


class PaperSummaryCache(Base):
    """One evidence-checked successful summary per versioned generation identity."""

    __tablename__ = "paper_summary_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    paper_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper_versions.id", ondelete="CASCADE"), index=True
    )
    answer: Mapped[dict] = mapped_column(JSONB)
    model: Mapped[str] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    generated_at: Mapped[datetime] = timestamp()


class PaperSummaryLease(Base):
    """Short-lived ownership of generation; only the holder may publish a result."""

    __tablename__ = "paper_summary_leases"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    paper_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper_versions.id", ondelete="CASCADE"), index=True
    )
    token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ResearchEvent(Base):
    """Append-only activity log; written in the same transaction as the change it records."""

    __tablename__ = "research_events"
    __table_args__ = (Index("ix_events_project_time", "project_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    event_type: Mapped[str] = mapped_column(String(64))
    object_type: Mapped[str] = mapped_column(String(32))
    object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Full object state at write time for objects without immutable version rows. Kept out of
    # the public activity payload; only the time-machine snapshot endpoint reads it.
    snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = timestamp()


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    parsers: Mapped[list[str]] = mapped_column(JSONB, default=list)
    started_at: Mapped[datetime] = timestamp()
    last_seen_at: Mapped[datetime] = timestamp()


class SourceState(Base):
    """Shared by every API process: pacing, cooldowns and quota of one literature source."""

    __tablename__ = "source_state"

    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    next_allowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cooldown_reason: Mapped[str | None] = mapped_column(String(32))
    quota_remaining_usd: Mapped[float | None] = mapped_column(Float)
    quota_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cost_usd: Mapped[float | None] = mapped_column(Float)
    interval_seconds: Mapped[float | None] = mapped_column(Float)
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class ModelCall(Base):
    """One call to the language model, for limits and audit. Stores no question, answer or paper
    text (specs/007 3.1)."""

    __tablename__ = "model_calls"
    __table_args__ = (
        CheckConstraint(
            "kind in ('ask','summary','translate','motivation','task_draft','search_plan',"
            "'memory','meeting','meeting_advisor')",
            name="ck_model_call_kind",
        ),
        CheckConstraint("status in ('started','succeeded','failed')", name="ck_model_call_status"),
        Index("ix_model_calls_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    # Empty for calls that belong to no project, such as inferring a memory (specs/017).
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="started")
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    error_class: Mapped[str | None] = mapped_column(String(32))
    upstream_request_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = timestamp()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SearchCache(Base):
    """Normalized public metadata from the sources. Holds nothing about users or projects."""

    __tablename__ = "search_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JSONB)
    total: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = timestamp()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class SearchCall(Base):
    """Per-user rate limit ledger. Deliberately stores no query text."""

    __tablename__ = "search_calls"
    __table_args__ = (Index("ix_search_calls_user_created", "user_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    sources: Mapped[list] = mapped_column(JSONB, default=list)


class AgentExecution(Base):
    __tablename__ = "agent_executions"
    __table_args__ = (
        CheckConstraint(
            "status in ('queued','running','succeeded','failed','cancelled')",
            name="ck_agent_execution_status",
        ),
        CheckConstraint("step_budget between 1 and 100", name="ck_agent_execution_step_budget"),
        Index("ix_agent_executions_project_created", "project_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    workflow: Mapped[str] = mapped_column(String(100))
    workflow_version: Mapped[str] = mapped_column(String(64))
    agent_role: Mapped[str] = mapped_column(String(64))
    input_sha256: Mapped[str] = mapped_column(String(64))
    step_budget: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    created_at: Mapped[datetime] = timestamp()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResearchEvidence(Base):
    """Provenance snapshot; source IDs remain meaningful when the live rows are deleted."""

    __tablename__ = "research_evidence"
    __table_args__ = (
        UniqueConstraint("execution_id", "block_id", name="uq_research_evidence_execution_block"),
        CheckConstraint("page_no >= 1", name="ck_research_evidence_page"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_executions.id"))
    paper_id: Mapped[uuid.UUID] = mapped_column(UUID)
    paper_version_id: Mapped[uuid.UUID] = mapped_column(UUID)
    parse_job_id: Mapped[uuid.UUID] = mapped_column(UUID)
    block_id: Mapped[uuid.UUID] = mapped_column(UUID)
    page_no: Mapped[int] = mapped_column(Integer)
    bbox: Mapped[list[float] | None] = mapped_column(JSONB(none_as_null=True))
    content_hash: Mapped[str] = mapped_column(String(71))
    created_at: Mapped[datetime] = timestamp()


class ArtifactVersion(Base):
    __tablename__ = "artifact_versions"
    __table_args__ = (
        UniqueConstraint(
            "execution_id", "artifact_id", "version_no", name="uq_artifact_execution_version"
        ),
        CheckConstraint("version_no >= 1", name="ck_artifact_version_no"),
        CheckConstraint(
            "media_type in ('text/plain','text/markdown')", name="ck_artifact_media_type"
        ),
        CheckConstraint(
            "octet_length(content) between 1 and 131072", name="ck_artifact_content_size"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_executions.id"))
    artifact_id: Mapped[uuid.UUID] = mapped_column(UUID)
    version_no: Mapped[int] = mapped_column(Integer)
    media_type: Mapped[str] = mapped_column(String(32))
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = timestamp()


class AnalysisCheckpoint(Base):
    """A bounded literature analysis can be resumed between committed model turns."""

    __tablename__ = "analysis_checkpoints"
    __table_args__ = (
        CheckConstraint("step between 0 and 3", name="ck_analysis_checkpoint_step"),
        CheckConstraint(
            "(call_id IS NULL) = (deadline IS NULL)", name="ck_analysis_checkpoint_reservation"
        ),
        CheckConstraint(
            "(external_status IS NOT DISTINCT FROM 'pending') = (external_deadline IS NOT NULL) "
            "AND (external_deadline IS NULL OR call_id IS NULL)",
            name="ck_analysis_checkpoint_external_reservation",
        ),
    )

    execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_executions.id"), primary_key=True
    )
    automatic: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    question: Mapped[str | None] = mapped_column(String(1000))
    query: Mapped[str | None] = mapped_column(String(1000))
    step: Mapped[int] = mapped_column(Integer, default=0)
    block_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    events: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    call_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("model_calls.id"))
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    public_keywords: Mapped[str | None] = mapped_column(String(120))
    external_status: Mapped[str | None] = mapped_column(String(32))
    external_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    external_leads: Mapped[list[dict]] = mapped_column(JSONB, default=list, server_default="[]")
    reason: Mapped[str | None] = mapped_column(String(64))


class MatrixDimension(Base):
    """A project-defined comparison column rendered after the five fixed dimensions."""

    __tablename__ = "matrix_dimensions"
    __table_args__ = (
        UniqueConstraint("project_id", "normalized_name", name="uq_matrix_dimensions_project_name"),
        CheckConstraint(
            "char_length(name) between 1 and 40", name="ck_matrix_dimension_name_length"
        ),
        CheckConstraint("position >= 0", name="ck_matrix_dimension_position"),
        CheckConstraint("version >= 1", name="ck_matrix_dimension_version"),
        Index("ix_matrix_dimensions_project_position", "project_id", "position"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    # lower() can expand some Unicode characters, so the key column is wider than the name.
    normalized_name: Mapped[str] = mapped_column(String(120))
    position: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class LiteratureMatrixCell(Base):
    __tablename__ = "literature_matrix_cells"
    __table_args__ = (
        CheckConstraint(
            "(dimension_id IS NULL AND "
            "dimension in ('question','method','dataset','innovation','limitations')) OR "
            "(dimension_id IS NOT NULL AND dimension LIKE 'custom:%')",
            name="ck_matrix_cell_dimension",
        ),
        CheckConstraint("version >= 1", name="ck_matrix_cell_version"),
        Index("ix_literature_matrix_cells_dimension_id", "dimension_id"),
    )

    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
    )
    dimension: Mapped[str] = mapped_column(String(48), primary_key=True)
    dimension_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("matrix_dimensions.id", ondelete="CASCADE")
    )
    text: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    source: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))


class ResearchQuestion(Base):
    __tablename__ = "research_questions"
    __table_args__ = (
        CheckConstraint("status in ('open','closed')", name="ck_research_question_status"),
        Index("ix_research_questions_project_created", "project_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    question: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    paper_ids: Mapped[list[str]] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class ResearchHypothesis(Base):
    __tablename__ = "research_hypotheses"
    __table_args__ = (
        CheckConstraint(
            "status in ('draft','pending','dropped')", name="ck_research_hypothesis_status"
        ),
        Index("ix_research_hypotheses_question_created", "question_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_questions.id", ondelete="CASCADE")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    statement: Mapped[str] = mapped_column(Text)
    falsification: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class ResearchPlan(Base):
    __tablename__ = "research_plans"

    id: Mapped[uuid.UUID] = uuid_pk()
    question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_questions.id", ondelete="CASCADE"), unique=True
    )
    latest_version: Mapped[int] = mapped_column(Integer)


class ResearchPlanVersion(Base):
    __tablename__ = "research_plan_versions"
    __table_args__ = (
        UniqueConstraint("plan_id", "version_no", name="uq_research_plan_version"),
        CheckConstraint("version_no >= 1", name="ck_research_plan_version_no"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_plans.id", ondelete="CASCADE"))
    version_no: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    content: Mapped[dict] = mapped_column(JSONB, deferred=True)


class Manuscript(Base):
    __tablename__ = "manuscripts"

    id: Mapped[uuid.UUID] = uuid_pk()
    question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("research_questions.id", ondelete="CASCADE"), unique=True
    )
    latest_version: Mapped[int] = mapped_column(Integer)


class ManuscriptVersion(Base):
    __tablename__ = "manuscript_versions"
    __table_args__ = (
        UniqueConstraint("manuscript_id", "version_no", name="uq_manuscript_version"),
        CheckConstraint("version_no >= 1", name="ck_manuscript_version_no"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    manuscript_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscripts.id", ondelete="CASCADE")
    )
    version_no: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    content: Mapped[dict] = mapped_column(JSONB, deferred=True)


class WeeklyReportVersion(Base):
    __tablename__ = "weekly_report_versions"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "start_date",
            "end_date",
            "timezone",
            "version",
            name="uq_weekly_report_period_version",
        ),
        CheckConstraint("version >= 1", name="ck_weekly_report_version"),
        CheckConstraint("end_date - start_date between 0 and 6", name="ck_weekly_report_period"),
        CheckConstraint("timezone in ('UTC','Asia/Shanghai')", name="ck_weekly_report_timezone"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    timezone: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    content: Mapped[dict] = mapped_column(JSONB)


class RadarSnapshot(Base):
    __tablename__ = "radar_snapshots"
    __table_args__ = (Index("ix_radar_snapshots_project_order", "project_id", "created_at", "id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    scope_key: Mapped[str] = mapped_column(String(64))
    complete: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = timestamp()
    payload: Mapped[dict] = mapped_column(JSONB)


class DeliveryArchive(Base):
    __tablename__ = "delivery_archives"

    report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("weekly_report_versions.id"), primary_key=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class RadarWatch(Base):
    __tablename__ = "radar_watches"
    __table_args__ = (UniqueConstraint("project_id", "scope_key", name="uq_radar_watch_scope"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    scope_key: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = timestamp()
    scope: Mapped[dict] = mapped_column(JSONB)


class RadarSubscription(Base):
    __tablename__ = "radar_subscriptions"
    __table_args__ = (
        CheckConstraint("minute_of_day between 0 and 1439", name="ck_radar_subscription_minute"),
        CheckConstraint("timezone in ('UTC','Asia/Shanghai')", name="ck_radar_subscription_zone"),
        Index("ix_radar_subscription_due", "next_run_at"),
        Index("ix_radar_subscription_lease", "lease_until"),
    )

    watch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("radar_watches.id", ondelete="CASCADE"), primary_key=True
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    timezone: Mapped[str] = mapped_column(String(16))
    minute_of_day: Mapped[int] = mapped_column(Integer)
    generation: Mapped[int] = mapped_column(Integer, default=1)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_state: Mapped[str | None] = mapped_column(String(16))


class ExperimentRun(Base):
    __tablename__ = "experiment_runs"
    __table_args__ = (
        Index("ix_experiment_runs_project_created", "project_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    dataset_input_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("experiment_input_versions.id")
    )
    environment_input_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("experiment_input_versions.id")
    )
    record: Mapped[dict] = mapped_column(JSONB)


class ExperimentInputVersion(Base):
    __tablename__ = "experiment_input_versions"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "kind", "name", "version", name="uq_experiment_input_version"
        ),
        CheckConstraint("kind in ('dataset','environment')", name="ck_experiment_input_kind"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(200))
    version: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(String(64))
    # DVC pointer/hash for an exported dataset version (specs/dvc-versioning.md). Null when
    # the row was registered without DVC.
    dvc_metadata: Mapped[dict | None] = mapped_column(JSONB)


class ExperimentArtifact(Base):
    __tablename__ = "experiment_artifacts"
    __table_args__ = (
        CheckConstraint("size_bytes between 1 and 1048576", name="ck_experiment_artifact_size"),
        Index("ix_experiment_artifacts_run_created", "run_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("experiment_runs.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    # DVC pointer/hash after the attachment is exported to the local DVC repo.
    dvc_metadata: Mapped[dict | None] = mapped_column(JSONB)


class ExperimentProtocol(Base):
    __tablename__ = "experiment_protocols"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_experiment_protocol_name"),
        CheckConstraint("latest_version >= 1", name="ck_experiment_protocol_version"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(String(200))
    latest_version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class ExperimentProtocolVersion(Base):
    __tablename__ = "experiment_protocol_versions"
    __table_args__ = (
        UniqueConstraint(
            "protocol_id", "version_no", name="uq_experiment_protocol_version_no"
        ),
        CheckConstraint("version_no >= 1", name="ck_experiment_protocol_version_no"),
        Index(
            "ix_experiment_protocol_versions_protocol",
            "protocol_id",
            "version_no",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    protocol_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiment_protocols.id", ondelete="CASCADE")
    )
    version_no: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    content: Mapped[dict] = mapped_column(JSONB)

# --- Meeting recording, transcript, minutes and virtual advisor (MEET-07/08/09/12) -----------
#
# Audio is consent-gated and never leaves the deployment. Chunks are bounded and stored as
# bytes in the database; no ASR/TTS provider is configured in this build (see meeting_recording).

MAX_RECORDING_CHUNK_BYTES = 2 * 1024 * 1024
MAX_RECORDING_CHUNKS = 200
MAX_RECORDING_SESSION_BYTES = 64 * 1024 * 1024
MAX_TRANSCRIPT_SEGMENTS = 5000
MAX_MINUTES_ITEMS = 50
MAX_MINUTES_REVISIONS = 100
MAX_ADVISOR_TURNS = 200


class MeetingConsent(Base):
    """Who agreed to record which meeting, and when; revoking keeps the evidence row."""

    __tablename__ = "meeting_consents"
    __table_args__ = (
        CheckConstraint(
            "note IS NULL OR char_length(note) <= 200", name="ck_meeting_consent_note"
        ),
        Index(
            "ix_meeting_consents_active", "meeting_id", "user_id",
            unique=True, postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("ix_meeting_consents_meeting_granted", "meeting_id", "granted_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    note: Mapped[str | None] = mapped_column(Text)
    granted_at: Mapped[datetime] = timestamp()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MeetingRecordingSession(Base):
    __tablename__ = "meeting_recording_sessions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('recording', 'stopped')", name="ck_meeting_recording_session_status"
        ),
        CheckConstraint("last_seq >= 0", name="ck_meeting_recording_session_last_seq"),
        CheckConstraint("chunk_count >= 0", name="ck_meeting_recording_session_chunks"),
        CheckConstraint("total_bytes >= 0", name="ck_meeting_recording_session_bytes"),
        Index(
            "ix_meeting_recording_sessions_active", "meeting_id",
            unique=True, postgresql_where=text("status = 'recording'"),
        ),
        Index("ix_meeting_recording_sessions_meeting_started", "meeting_id", "started_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    consent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meeting_consents.id", ondelete="CASCADE")
    )
    started_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(10))
    last_seq: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    total_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    started_at: Mapped[datetime] = timestamp()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MeetingRecordingChunk(Base):
    __tablename__ = "meeting_recording_chunks"
    __table_args__ = (
        UniqueConstraint("session_id", "sequence", name="uq_meeting_chunk_sequence"),
        UniqueConstraint("session_id", "idempotency_key", name="uq_meeting_chunk_idempotency"),
        CheckConstraint(
            f"size_bytes BETWEEN 1 AND {MAX_RECORDING_CHUNK_BYTES}",
            name="ck_meeting_chunk_size",
        ),
        CheckConstraint("sequence >= 1", name="ck_meeting_chunk_sequence"),
        Index("ix_meeting_recording_chunks_session_created", "session_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meeting_recording_sessions.id", ondelete="CASCADE"), index=True
    )
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE")
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    sequence: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = timestamp()


class MeetingTranscriptSegment(Base):
    __tablename__ = "meeting_transcript_segments"
    __table_args__ = (
        UniqueConstraint("meeting_id", "sequence", name="uq_meeting_transcript_sequence"),
        CheckConstraint("sequence >= 1", name="ck_meeting_transcript_sequence"),
        CheckConstraint("start_ms >= 0", name="ck_meeting_transcript_start"),
        CheckConstraint("end_ms >= start_ms", name="ck_meeting_transcript_range"),
        CheckConstraint(
            "char_length(text) between 1 and 2000", name="ck_meeting_transcript_text"
        ),
        CheckConstraint(
            "source IN ('browser_speech', 'manual', 'asr')",
            name="ck_meeting_transcript_source",
        ),
        Index("ix_meeting_transcript_meeting_start", "meeting_id", "start_ms", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("meeting_recording_sessions.id", ondelete="SET NULL")
    )
    sequence: Mapped[int] = mapped_column(Integer)
    start_ms: Mapped[int] = mapped_column(Integer)
    end_ms: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    # Null when a real ASR backend returned no diarization. Manual/browser sources still
    # always carry an anonymous speaker id.
    speaker_id: Mapped[str | None] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(20))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()


class MeetingSpeakerLabel(Base):
    """A manual, reversible mapping from an anonymous speaker id to a display name."""

    __tablename__ = "meeting_speaker_labels"
    __table_args__ = (
        UniqueConstraint("meeting_id", "speaker_id", name="uq_meeting_speaker_label"),
        CheckConstraint(
            "char_length(display_name) between 1 and 50", name="ck_meeting_speaker_name"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    speaker_id: Mapped[str] = mapped_column(String(20))
    display_name: Mapped[str] = mapped_column(String(50))
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class MeetingMinutesRevision(Base):
    __tablename__ = "meeting_minutes_revisions"
    __table_args__ = (
        UniqueConstraint("meeting_id", "revision_no", name="uq_meeting_minutes_revision"),
        CheckConstraint("revision_no >= 1", name="ck_meeting_minutes_revision_no"),
        CheckConstraint(
            "status IN ('provisional', 'final')", name="ck_meeting_minutes_status"
        ),
        CheckConstraint(
            "char_length(minutes) <= 20000", name="ck_meeting_minutes_text"
        ),
        Index("ix_meeting_minutes_meeting_revision", "meeting_id", "revision_no"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    revision_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12))
    minutes: Mapped[str] = mapped_column(Text, default="")
    key_questions: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    highlights: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MeetingAdvisorTurn(Base):
    __tablename__ = "meeting_advisor_turns"
    __table_args__ = (
        CheckConstraint(
            "char_length(question) between 1 and 2000", name="ck_meeting_advisor_question"
        ),
        CheckConstraint(
            "char_length(answer) between 1 and 8000", name="ck_meeting_advisor_answer"
        ),
        CheckConstraint("input_kind IN ('text', 'asr')", name="ck_meeting_advisor_input_kind"),
        CheckConstraint("dropped_citations >= 0", name="ck_meeting_advisor_dropped"),
        Index("ix_meeting_advisor_meeting_created", "meeting_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("meeting_recording_sessions.id", ondelete="SET NULL")
    )
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    answerable: Mapped[bool] = mapped_column(Boolean)
    citations: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    input_kind: Mapped[str] = mapped_column(String(8))
    tts_available: Mapped[bool] = mapped_column(Boolean, default=False)
    tts_fallback: Mapped[str] = mapped_column(String(20), default="browser")
    dropped_citations: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()

OUTCOME_STAGES = (
    "draft",
    "submitted",
    "under_review",
    "revision",
    "accepted",
    "published",
    "withdrawn",
)
_OUTCOME_STAGE_SQL = (
    "stage in ('draft','submitted','under_review','revision',"
    "'accepted','published','withdrawn')"
)


class ProjectOutcome(Base):
    """A paper submission/publication record with an append-only status history (WRITE-16)."""

    __tablename__ = "project_outcomes"
    __table_args__ = (
        CheckConstraint(_OUTCOME_STAGE_SQL, name="ck_project_outcome_stage"),
        CheckConstraint(
            "char_length(title) between 1 and 200", name="ck_project_outcome_title_length"
        ),
        CheckConstraint(
            "char_length(venue) between 1 and 200", name="ck_project_outcome_venue_length"
        ),
        CheckConstraint(
            "char_length(notes) between 0 and 2000", name="ck_project_outcome_notes_length"
        ),
        CheckConstraint(
            "doi is null or (char_length(doi) between 5 and 255"
            " and doi ~ '^10\\.[0-9]{4,9}/\\S+$')",
            name="ck_project_outcome_doi",
        ),
        CheckConstraint(
            "code_url is null or (char_length(code_url) between 8 and 500"
            " and code_url ~ '^https://\\S+$')",
            name="ck_project_outcome_code_url",
        ),
        CheckConstraint(
            "data_url is null or (char_length(data_url) between 8 and 500"
            " and data_url ~ '^https://\\S+$')",
            name="ck_project_outcome_data_url",
        ),
        CheckConstraint("version >= 1", name="ck_project_outcome_version"),
        Index(
            "ix_project_outcomes_project_updated",
            "project_id",
            "updated_at",
            "id",
        ),
        Index("ix_project_outcomes_project_stage", "project_id", "stage"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(Text)
    venue: Mapped[str] = mapped_column(Text)
    stage: Mapped[str] = mapped_column(String(16), default="draft")
    manuscript_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("manuscript_versions.id")
    )
    submitted_on: Mapped[date | None] = mapped_column(Date)
    revised_on: Mapped[date | None] = mapped_column(Date)
    accepted_on: Mapped[date | None] = mapped_column(Date)
    published_on: Mapped[date | None] = mapped_column(Date)
    doi: Mapped[str | None] = mapped_column(Text)
    code_url: Mapped[str | None] = mapped_column(Text)
    data_url: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class ProjectOutcomeHistory(Base):
    """One immutable status change; rows are only ever inserted (WRITE-16)."""

    __tablename__ = "project_outcome_history"
    __table_args__ = (
        CheckConstraint(
            "from_stage is null or from_stage in ('draft','submitted','under_review',"
            "'revision','accepted','published','withdrawn')",
            name="ck_project_outcome_history_from_stage",
        ),
        CheckConstraint(
            "to_stage in ('draft','submitted','under_review','revision',"
            "'accepted','published','withdrawn')",
            name="ck_project_outcome_history_to_stage",
        ),
        CheckConstraint(
            "reason is null or char_length(reason) between 1 and 1000",
            name="ck_project_outcome_history_reason",
        ),
        Index(
            "ix_project_outcome_history_outcome_created",
            "outcome_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    outcome_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("project_outcomes.id", ondelete="CASCADE")
    )
    from_stage: Mapped[str | None] = mapped_column(String(16))
    to_stage: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = timestamp()


class ManuscriptLatex(Base):
    """One versioned LaTeX source family per manuscript (WRITE-03)."""

    __tablename__ = "manuscript_latex"

    id: Mapped[uuid.UUID] = uuid_pk()
    manuscript_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscripts.id", ondelete="CASCADE"), unique=True
    )
    latest_version: Mapped[int] = mapped_column(Integer)


class ManuscriptLatexVersion(Base):
    """Immutable saved source; a save always appends a new row and never overwrites one."""

    __tablename__ = "manuscript_latex_versions"
    __table_args__ = (
        UniqueConstraint(
            "manuscript_id", "version_no", name="uq_manuscript_latex_version"
        ),
        CheckConstraint("version_no >= 1", name="ck_manuscript_latex_version_no"),
        CheckConstraint(
            "char_length(source) between 1 and 200000",
            name="ck_manuscript_latex_source_length",
        ),
        CheckConstraint(
            "char_length(template_id) between 1 and 40",
            name="ck_manuscript_latex_template_length",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    manuscript_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscripts.id", ondelete="CASCADE")
    )
    version_no: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    template_id: Mapped[str] = mapped_column(String(40))
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict)
    source: Mapped[str] = mapped_column(Text, deferred=True)


class SharedLiteratureList(Base):
    """A workspace-level view over existing papers; items never copy paper content."""

    __tablename__ = "shared_literature_lists"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_shared_literature_name"),
        CheckConstraint(
            "char_length(name) between 1 and 200", name="ck_shared_literature_name"
        ),
        CheckConstraint(
            "char_length(description) <= 5000", name="ck_shared_literature_description"
        ),
        CheckConstraint("version >= 1", name="ck_shared_literature_version"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class SharedLiteratureItem(Base):
    """Authorized reference from a shared view to a paper in the same workspace."""

    __tablename__ = "shared_literature_items"
    __table_args__ = (
        Index(
            "ix_shared_literature_items_list_created",
            "list_id",
            "created_at",
            "paper_id",
        ),
    )

    list_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shared_literature_lists.id", ondelete="CASCADE"), primary_key=True
    )
    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
    )
    added_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()


class Notebook(Base):
    __tablename__ = "notebooks"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_notebook_name"),
        CheckConstraint("char_length(name) between 1 and 200", name="ck_notebook_name_length"),
        CheckConstraint(
            "char_length(description) <= 2000", name="ck_notebook_description_length"
        ),
        CheckConstraint("current_version >= 1", name="ck_notebook_version"),
        Index("ix_notebooks_project_created", "project_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp()


class NotebookVersion(Base):
    __tablename__ = "notebook_versions"
    __table_args__ = (
        UniqueConstraint("notebook_id", "version_no", name="uq_notebook_version_no"),
        CheckConstraint("version_no >= 1", name="ck_notebook_version_no"),
        CheckConstraint("jsonb_array_length(cells) <= 100", name="ck_notebook_cell_count"),
        Index("ix_notebook_versions_notebook", "notebook_id", "version_no"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    notebook_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("notebooks.id", ondelete="CASCADE")
    )
    version_no: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    cells: Mapped[list] = mapped_column(JSONB)


class NotebookExecution(Base):
    __tablename__ = "notebook_executions"
    __table_args__ = (
        CheckConstraint(
            "status in ('unavailable','running','succeeded','failed')",
            name="ck_notebook_execution_status",
        ),
        CheckConstraint("char_length(code) <= 20000", name="ck_notebook_execution_code"),
        CheckConstraint(
            "char_length(error_message) <= 500", name="ck_notebook_execution_message"
        ),
        CheckConstraint("version_no >= 1", name="ck_notebook_execution_version"),
        Index(
            "ix_notebook_executions_notebook_time",
            "notebook_id",
            "requested_at",
            "id",
        ),
        Index("ix_notebook_executions_project_time", "project_id", "requested_at", "id"),
        Index("ix_notebook_executions_version", "version_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    notebook_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("notebooks.id", ondelete="CASCADE")
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("notebook_versions.id", ondelete="CASCADE")
    )
    version_no: Mapped[int] = mapped_column(Integer)
    cell_id: Mapped[str] = mapped_column(String(64))
    code: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    runner_name: Mapped[str | None] = mapped_column(String(64))
    runner_job_id: Mapped[str | None] = mapped_column(String(200))
    output: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(500))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[datetime] = timestamp()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GpuResource(Base):
    __tablename__ = "gpu_resources"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_gpu_resource_name"),
        CheckConstraint("char_length(name) between 1 and 100", name="ck_gpu_resource_name"),
        CheckConstraint(
            "char_length(gpu_model) between 1 and 100", name="ck_gpu_resource_model"
        ),
        CheckConstraint("memory_gb between 1 and 1024", name="ck_gpu_resource_memory"),
        CheckConstraint("total_count between 1 and 64", name="ck_gpu_resource_total"),
        CheckConstraint("status in ('active','disabled')", name="ck_gpu_resource_status"),
        Index("ix_gpu_resources_project_created", "project_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(100))
    gpu_model: Mapped[str] = mapped_column(String(100))
    memory_gb: Mapped[int] = mapped_column(Integer)
    total_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp()


class GpuAllocation(Base):
    __tablename__ = "gpu_allocations"
    __table_args__ = (
        CheckConstraint(
            "status in ('queued','granted','denied','cancelled','expired')",
            name="ck_gpu_allocation_status",
        ),
        CheckConstraint("gpu_count between 1 and 64", name="ck_gpu_allocation_count"),
        CheckConstraint(
            "duration_minutes between 1 and 1440", name="ck_gpu_allocation_duration"
        ),
        CheckConstraint("char_length(purpose) <= 200", name="ck_gpu_allocation_purpose"),
        CheckConstraint("char_length(reason) <= 500", name="ck_gpu_allocation_reason"),
        Index("ix_gpu_allocations_project_time", "project_id", "created_at", "id"),
        Index("ix_gpu_allocations_resource_status", "resource_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    resource_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gpu_resources.id", ondelete="CASCADE")
    )
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    gpu_count: Mapped[int] = mapped_column(Integer)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    purpose: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = timestamp()
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CodeFileVersion(Base):
    """One immutable snapshot of a code file (LAB-06/07/10).

    A file is identified by its project-relative path; its current content is the row with the
    highest version for that path. Saving and restoring only append rows, so history and diffs
    never depend on a mutable working copy.
    """

    __tablename__ = "code_file_versions"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "path", "version", name="uq_code_file_version_path_version"
        ),
        CheckConstraint("version >= 1", name="ck_code_file_version_number"),
        CheckConstraint(
            "char_length(path) between 1 and 300", name="ck_code_file_version_path_length"
        ),
        CheckConstraint(
            "char_length(content) <= 200000", name="ck_code_file_version_content_length"
        ),
        CheckConstraint("size_bytes between 0 and 800000", name="ck_code_file_version_size"),
        CheckConstraint(
            "char_length(message) <= 200", name="ck_code_file_version_message_length"
        ),
        CheckConstraint(
            "char_length(source_url) <= 2000", name="ck_code_file_version_source_length"
        ),
        Index(
            "ix_code_file_versions_project_path",
            "project_id",
            "path",
            "version",
        ),
        Index(
            "ix_code_file_versions_project_change",
            "project_id",
            "change_set_id",
        ),
        Index(
            "ix_code_file_versions_project_created",
            "project_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    path: Mapped[str] = mapped_column(String(300))
    language: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    change_set_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    message: Mapped[str] = mapped_column(String(200))
    source_url: Mapped[str] = mapped_column(String(2000))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()


class LabSearchStudy(Base):
    """One bounded Optuna-style search definition; results live in the trial ledger."""

    __tablename__ = "lab_search_studies"
    __table_args__ = (
        CheckConstraint("engine in ('optuna','fallback')", name="ck_lab_study_engine"),
        CheckConstraint("status in ('ready','completed')", name="ck_lab_study_status"),
        CheckConstraint("char_length(name) between 1 and 200", name="ck_lab_study_name"),
        CheckConstraint("seed between 0 and 2147483647", name="ck_lab_study_seed"),
        Index("ix_lab_search_studies_project_created", "project_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    name: Mapped[str] = mapped_column(String(200))
    engine: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="ready")
    seed: Mapped[int] = mapped_column(Integer, default=0)


class LabSearchSpace(Base):
    """A numeric, enum or categorical parameter definition, bounded by the API."""

    __tablename__ = "lab_search_spaces"
    __table_args__ = (
        UniqueConstraint("study_id", "name", name="uq_lab_space_name"),
        UniqueConstraint("study_id", "position", name="uq_lab_space_position"),
        CheckConstraint(
            "kind in ('numeric','enum','categorical')", name="ck_lab_space_kind"
        ),
        CheckConstraint("position between 0 and 19", name="ck_lab_space_position"),
        CheckConstraint("char_length(name) between 1 and 80", name="ck_lab_space_name"),
        CheckConstraint("jsonb_typeof(config) = 'object'", name="ck_lab_space_config"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    study_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lab_search_studies.id"))
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(16))
    config: Mapped[dict] = mapped_column(JSONB)


class LabSearchObjective(Base):
    """One named objective and the experiment metric it reads from."""

    __tablename__ = "lab_search_objectives"
    __table_args__ = (
        UniqueConstraint("study_id", "name", name="uq_lab_objective_name"),
        UniqueConstraint("study_id", "position", name="uq_lab_objective_position"),
        CheckConstraint(
            "direction in ('minimize','maximize')", name="ck_lab_objective_direction"
        ),
        CheckConstraint("position between 0 and 3", name="ck_lab_objective_position"),
        CheckConstraint("char_length(name) between 1 and 80", name="ck_lab_objective_name"),
        CheckConstraint(
            "char_length(metric_name) between 1 and 80", name="ck_lab_objective_metric"
        ),
        CheckConstraint("char_length(unit) <= 40", name="ck_lab_objective_unit"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    study_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lab_search_studies.id"))
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(80))
    metric_name: Mapped[str] = mapped_column(String(80))
    unit: Mapped[str] = mapped_column(String(40))
    direction: Mapped[str] = mapped_column(String(9))


class LabSearchTrial(Base):
    """A recorded evaluation. Nothing here is generated by the search engine itself."""

    __tablename__ = "lab_search_trials"
    __table_args__ = (
        UniqueConstraint("study_id", "number", name="uq_lab_trial_number"),
        CheckConstraint("number >= 1", name="ck_lab_trial_number"),
        CheckConstraint(
            "status in ('completed','failed')", name="ck_lab_trial_status"
        ),
        CheckConstraint(
            "source in ('injected','experiment_run')", name="ck_lab_trial_source"
        ),
        CheckConstraint("duration_seconds >= 0", name="ck_lab_trial_duration"),
        CheckConstraint("tokens >= 0", name="ck_lab_trial_tokens"),
        CheckConstraint("gpu_seconds >= 0", name="ck_lab_trial_gpu"),
        CheckConstraint(
            "char_length(failure_reason) <= 500", name="ck_lab_trial_failure"
        ),
        CheckConstraint(
            "jsonb_typeof(params) = 'object'", name="ck_lab_trial_params"
        ),
        CheckConstraint(
            "jsonb_typeof(readings) = 'object'", name="ck_lab_trial_readings"
        ),
        Index("ix_lab_search_trials_study_number", "study_id", "number"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    study_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lab_search_studies.id"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    number: Mapped[int] = mapped_column(Integer)
    params: Mapped[dict] = mapped_column(JSONB)
    readings: Mapped[dict] = mapped_column(JSONB)
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("experiment_runs.id"))
    source: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    failure_reason: Mapped[str] = mapped_column(Text, default="")
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    gpu_seconds: Mapped[float] = mapped_column(Float, default=0.0)


class LabStudyBudget(Base):
    """Per-study caps; null means that resource is not capped."""

    __tablename__ = "lab_study_budgets"
    __table_args__ = (
        UniqueConstraint("study_id", name="uq_lab_budget_study"),
        CheckConstraint("max_trials between 1 and 1000", name="ck_lab_budget_trials"),
        CheckConstraint(
            "max_seconds is null or (max_seconds > 0 and max_seconds <= 31536000)",
            name="ck_lab_budget_seconds",
        ),
        CheckConstraint(
            "max_tokens is null or (max_tokens > 0 and max_tokens <= 1000000000000)",
            name="ck_lab_budget_tokens",
        ),
        CheckConstraint(
            "max_gpu_seconds is null or (max_gpu_seconds > 0 and max_gpu_seconds <= 1000000000)",
            name="ck_lab_budget_gpu",
        ),
        CheckConstraint(
            "warning_ratio > 0 and warning_ratio < 1", name="ck_lab_budget_warning"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    study_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lab_search_studies.id"))
    max_trials: Mapped[int] = mapped_column(Integer)
    max_seconds: Mapped[float | None] = mapped_column(Float)
    max_tokens: Mapped[int | None] = mapped_column(BigInteger)
    max_gpu_seconds: Mapped[float | None] = mapped_column(Float)
    warning_ratio: Mapped[float] = mapped_column(Float, default=0.8)
    created_at: Mapped[datetime] = timestamp()


class LabBudgetAlert(Base):
    """A threshold crossing retained once per resource and severity."""

    __tablename__ = "lab_budget_alerts"
    __table_args__ = (
        UniqueConstraint("study_id", "resource", "severity", name="uq_lab_alert_key"),
        CheckConstraint(
            "resource in ('trials','seconds','tokens','gpu_seconds')",
            name="ck_lab_alert_resource",
        ),
        CheckConstraint(
            "severity in ('warning','critical')", name="ck_lab_alert_severity"
        ),
        CheckConstraint("measured >= 0", name="ck_lab_alert_measured"),
        CheckConstraint("limit_value > 0", name="ck_lab_alert_limit"),
        CheckConstraint("ratio >= 0", name="ck_lab_alert_ratio"),
        Index("ix_lab_budget_alerts_study_created", "study_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    study_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lab_search_studies.id"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_at: Mapped[datetime] = timestamp()
    resource: Mapped[str] = mapped_column(String(16))
    severity: Mapped[str] = mapped_column(String(8))
    measured: Mapped[float] = mapped_column(Float)
    limit_value: Mapped[float] = mapped_column(Float)
    ratio: Mapped[float] = mapped_column(Float)
    threshold: Mapped[float] = mapped_column(Float)
    message: Mapped[str] = mapped_column(Text)


class ExperimentFlowVersion(Base):
    __tablename__ = "experiment_flow_versions"
    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_experiment_flow_version"),
        CheckConstraint("version >= 1", name="ck_experiment_flow_version_number"),
        CheckConstraint(
            "char_length(title) between 1 and 200",
            name="ck_experiment_flow_version_title",
        ),
        CheckConstraint(
            "node_count between 1 and 30", name="ck_experiment_flow_version_nodes"
        ),
        CheckConstraint(
            "edge_count between 0 and 60", name="ck_experiment_flow_version_edges"
        ),
        Index(
            "ix_experiment_flow_versions_project_version",
            "project_id",
            "version",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    checksum: Mapped[str] = mapped_column(String(64))
    node_count: Mapped[int] = mapped_column(Integer)
    edge_count: Mapped[int] = mapped_column(Integer)


class ExperimentFlowNode(Base):
    __tablename__ = "experiment_flow_nodes"
    __table_args__ = (
        UniqueConstraint("flow_version_id", "node_key", name="uq_experiment_flow_node_key"),
        CheckConstraint(
            "node_type in ('dataset','preprocess','train','evaluate','statistics','chart')",
            name="ck_experiment_flow_node_type",
        ),
        CheckConstraint(
            "char_length(node_key) between 1 and 64",
            name="ck_experiment_flow_node_key",
        ),
        CheckConstraint(
            "char_length(label) between 1 and 200", name="ck_experiment_flow_node_label"
        ),
        CheckConstraint(
            "octet_length(params::text) <= 16384", name="ck_experiment_flow_node_params"
        ),
        CheckConstraint(
            "octet_length(input_ports::text) <= 8192",
            name="ck_experiment_flow_node_inputs",
        ),
        CheckConstraint(
            "octet_length(output_ports::text) <= 8192",
            name="ck_experiment_flow_node_outputs",
        ),
        CheckConstraint(
            "octet_length(position::text) <= 256", name="ck_experiment_flow_node_position"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    flow_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiment_flow_versions.id", ondelete="CASCADE")
    )
    node_key: Mapped[str] = mapped_column(String(64))
    node_type: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(200))
    params: Mapped[dict] = mapped_column(JSONB)
    input_ports: Mapped[list] = mapped_column(JSONB)
    output_ports: Mapped[list] = mapped_column(JSONB)
    position: Mapped[dict] = mapped_column(JSONB)


class ExperimentFlowEdge(Base):
    __tablename__ = "experiment_flow_edges"
    __table_args__ = (
        UniqueConstraint(
            "flow_version_id",
            "source_node_key",
            "source_port",
            "target_node_key",
            "target_port",
            name="uq_experiment_flow_edge",
        ),
        CheckConstraint(
            "source_node_key <> target_node_key", name="ck_experiment_flow_edge_loop"
        ),
        CheckConstraint(
            "char_length(source_port) between 1 and 40",
            name="ck_experiment_flow_edge_source_port",
        ),
        CheckConstraint(
            "char_length(target_port) between 1 and 40",
            name="ck_experiment_flow_edge_target_port",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    flow_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiment_flow_versions.id", ondelete="CASCADE")
    )
    source_node_key: Mapped[str] = mapped_column(String(64))
    source_port: Mapped[str] = mapped_column(String(40))
    target_node_key: Mapped[str] = mapped_column(String(64))
    target_port: Mapped[str] = mapped_column(String(40))


class ExperimentFlowValidation(Base):
    __tablename__ = "experiment_flow_validations"
    __table_args__ = (
        CheckConstraint(
            "octet_length(errors::text) <= 32768",
            name="ck_experiment_flow_validation_errors",
        ),
        Index(
            "ix_experiment_flow_validations_version",
            "flow_version_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    flow_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiment_flow_versions.id", ondelete="CASCADE")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    valid: Mapped[bool] = mapped_column(Boolean)
    checksum: Mapped[str] = mapped_column(String(64))
    errors: Mapped[list] = mapped_column(JSONB)


class ExperimentFlowRun(Base):
    __tablename__ = "experiment_flow_runs"
    __table_args__ = (
        CheckConstraint("mode in ('manual','auto_loop')", name="ck_experiment_flow_run_mode"),
        CheckConstraint(
            "status in ('queued','running','succeeded','failed','cancelled','unavailable')",
            name="ck_experiment_flow_run_status",
        ),
        CheckConstraint(
            "runner_status in ('available','unavailable')",
            name="ck_experiment_flow_run_runner",
        ),
        CheckConstraint("attempt between 1 and 20", name="ck_experiment_flow_run_attempt"),
        CheckConstraint(
            "max_attempts between 1 and 20", name="ck_experiment_flow_run_max_attempts"
        ),
        CheckConstraint(
            "budget_seconds between 60 and 86400",
            name="ck_experiment_flow_run_budget",
        ),
        CheckConstraint(
            "failure_reason is null or char_length(failure_reason) <= 1000",
            name="ck_experiment_flow_run_failure",
        ),
        CheckConstraint(
            "octet_length(compiled_job::text) <= 1048576",
            name="ck_experiment_flow_run_job",
        ),
        CheckConstraint(
            "octet_length(loop::text) <= 32768", name="ck_experiment_flow_run_loop"
        ),
        Index(
            "ix_experiment_flow_runs_project_created",
            "project_id",
            "created_at",
            "id",
        ),
        Index(
            "ix_experiment_flow_runs_version_created",
            "flow_version_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    flow_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiment_flow_versions.id")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    attempt: Mapped[int] = mapped_column(Integer)
    max_attempts: Mapped[int] = mapped_column(Integer)
    budget_seconds: Mapped[int] = mapped_column(Integer)
    runner_status: Mapped[str] = mapped_column(String(16))
    runner_code: Mapped[str] = mapped_column(String(64))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    compiled_job: Mapped[dict] = mapped_column(JSONB)
    loop: Mapped[dict] = mapped_column(JSONB)


class ExperimentFlowRunNode(Base):
    __tablename__ = "experiment_flow_run_nodes"
    __table_args__ = (
        UniqueConstraint("run_id", "node_key", name="uq_experiment_flow_run_node"),
        CheckConstraint(
            "status in ('pending','running','succeeded','failed','blocked','skipped',"
            "'cancelled','not_executed')",
            name="ck_experiment_flow_run_node_status",
        ),
        CheckConstraint(
            "node_type in ('dataset','preprocess','train','evaluate','statistics','chart')",
            name="ck_experiment_flow_run_node_type",
        ),
        CheckConstraint(
            "attempt between 0 and 20", name="ck_experiment_flow_run_node_attempt"
        ),
        CheckConstraint(
            "octet_length(inputs::text) <= 32768",
            name="ck_experiment_flow_run_node_inputs",
        ),
        CheckConstraint(
            "octet_length(outputs::text) <= 32768",
            name="ck_experiment_flow_run_node_outputs",
        ),
        CheckConstraint(
            "octet_length(resources::text) <= 8192",
            name="ck_experiment_flow_run_node_resources",
        ),
        CheckConstraint(
            "duration_ms is null or duration_ms between 0 and 604800000",
            name="ck_experiment_flow_run_node_duration",
        ),
        CheckConstraint(
            "failure_reason is null or char_length(failure_reason) <= 1000",
            name="ck_experiment_flow_run_node_failure",
        ),
        Index("ix_experiment_flow_run_nodes_run", "run_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("experiment_flow_runs.id", ondelete="CASCADE")
    )
    node_key: Mapped[str] = mapped_column(String(64))
    node_type: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    attempt: Mapped[int] = mapped_column(Integer)
    inputs: Mapped[dict] = mapped_column(JSONB)
    outputs: Mapped[dict] = mapped_column(JSONB)
    resources: Mapped[dict] = mapped_column(JSONB)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = timestamp()


class ManuscriptCommentThread(Base):
    """A version-scoped comment thread anchored to an exact manuscript range (WRITE-02)."""

    __tablename__ = "manuscript_comment_threads"
    __table_args__ = (
        CheckConstraint("version_no >= 1", name="ck_manuscript_comment_thread_version_no"),
        CheckConstraint(
            "field in ('title','outline','draft')", name="ck_manuscript_comment_thread_field"
        ),
        CheckConstraint(
            "start_offset >= 0 and end_offset > start_offset",
            name="ck_manuscript_comment_thread_range",
        ),
        CheckConstraint(
            "char_length(quote) between 1 and 2000",
            name="ck_manuscript_comment_thread_quote",
        ),
        CheckConstraint(
            "status in ('open','resolved')", name="ck_manuscript_comment_thread_status"
        ),
        CheckConstraint("version >= 1", name="ck_manuscript_comment_thread_version"),
        Index(
            "ix_manuscript_comment_threads_scope",
            "project_id",
            "manuscript_id",
            "version_no",
            "created_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    manuscript_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscripts.id", ondelete="CASCADE")
    )
    version_no: Mapped[int] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(16))
    start_offset: Mapped[int] = mapped_column(Integer)
    end_offset: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp()
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ManuscriptComment(Base):
    """One comment or reply inside a manuscript thread."""

    __tablename__ = "manuscript_comments"
    __table_args__ = (
        CheckConstraint(
            "char_length(body) between 1 and 5000", name="ck_manuscript_comment_body"
        ),
        CheckConstraint("version >= 1", name="ck_manuscript_comment_version"),
        Index(
            "ix_manuscript_comments_thread_created",
            "thread_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscript_comment_threads.id", ondelete="CASCADE")
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = timestamp()
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ManuscriptCollabEvent(Base):
    """An opaque Yjs update or awareness payload in a manuscript room's event log."""

    __tablename__ = "manuscript_collab_events"
    __table_args__ = (
        UniqueConstraint("manuscript_id", "seq", name="uq_manuscript_collab_event_seq"),
        CheckConstraint("seq >= 1", name="ck_manuscript_collab_event_seq"),
        CheckConstraint(
            "kind in ('update','awareness')", name="ck_manuscript_collab_event_kind"
        ),
        CheckConstraint(
            "size_bytes between 1 and 262144", name="ck_manuscript_collab_event_size"
        ),
        Index("ix_manuscript_collab_events_room_seq", "manuscript_id", "seq"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    manuscript_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscripts.id", ondelete="CASCADE")
    )
    seq: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    size_bytes: Mapped[int] = mapped_column(Integer)
    payload: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = timestamp()


class ManuscriptCollabSnapshot(Base):
    """A client-encoded Yjs state saved as a restorable, versioned manuscript document."""

    __tablename__ = "manuscript_collab_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "manuscript_id", "version_no", name="uq_manuscript_collab_snapshot_version"
        ),
        CheckConstraint("version_no >= 1", name="ck_manuscript_collab_snapshot_version"),
        CheckConstraint(
            "size_bytes between 1 and 1048576", name="ck_manuscript_collab_snapshot_size"
        ),
        Index(
            "ix_manuscript_collab_snapshots_room_version",
            "manuscript_id",
            "version_no",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    manuscript_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscripts.id", ondelete="CASCADE")
    )
    version_no: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class ImportedPresentation(Base):
    """One presentation imported for a meeting (specs/meeting-ppt-import.md, MEET-11).

    Only extracted text is stored; the uploaded file itself is not kept, so macros, images and
    embedded objects never leave the request.
    """

    __tablename__ = "imported_presentations"
    __table_args__ = (
        CheckConstraint("format in ('pptx','pdf','text')", name="ck_imported_presentation_format"),
        CheckConstraint("size_bytes between 1 and 8388608", name="ck_imported_presentation_size"),
        CheckConstraint("slide_count between 1 and 60", name="ck_imported_presentation_slides"),
        Index("ix_imported_presentations_meeting", "meeting_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    format: Mapped[str] = mapped_column(String(8))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    slide_count: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()


class ImportedSlide(Base):
    __tablename__ = "imported_slides"
    __table_args__ = (
        UniqueConstraint("presentation_id", "slide_number", name="uq_imported_slide_number"),
        CheckConstraint("slide_number between 1 and 60", name="ck_imported_slide_number"),
        CheckConstraint("char_length(title) <= 300", name="ck_imported_slide_title"),
        CheckConstraint("char_length(body) <= 8000", name="ck_imported_slide_body"),
        CheckConstraint("char_length(notes) <= 4000", name="ck_imported_slide_notes"),
        Index("ix_imported_slides_presentation", "presentation_id", "slide_number"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    presentation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("imported_presentations.id", ondelete="CASCADE"), index=True
    )
    slide_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = timestamp()


class ImportedSlideQuestion(Base):
    """A generated audience question, grounded in one slide quote and optional project evidence."""

    __tablename__ = "imported_slide_questions"
    __table_args__ = (
        CheckConstraint("slide_number between 1 and 60", name="ck_imported_question_slide"),
        CheckConstraint(
            "char_length(question) between 1 and 500", name="ck_imported_question_text"
        ),
        CheckConstraint("char_length(rationale) <= 2000", name="ck_imported_question_rationale"),
        CheckConstraint("char_length(quote) between 1 and 500", name="ck_imported_question_quote"),
        CheckConstraint("dropped_citations >= 0", name="ck_imported_question_dropped"),
        Index(
            "ix_imported_questions_presentation",
            "presentation_id",
            "slide_number",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    presentation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("imported_presentations.id", ondelete="CASCADE"), index=True
    )
    slide_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("imported_slides.id", ondelete="CASCADE"), index=True
    )
    slide_number: Mapped[int] = mapped_column(Integer)
    question: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text, default="")
    quote: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    dropped_citations: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()


class ImportedQuestionTurn(Base):
    """A follow-up conversation under one generated question. Both roles are append-only."""

    __tablename__ = "imported_question_turns"
    __table_args__ = (
        CheckConstraint("role in ('user','assistant')", name="ck_imported_turn_role"),
        CheckConstraint("char_length(body) between 1 and 8000", name="ck_imported_turn_body"),
        CheckConstraint("dropped_citations >= 0", name="ck_imported_turn_dropped"),
        Index("ix_imported_turns_question", "question_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    presentation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("imported_presentations.id", ondelete="CASCADE"), index=True
    )
    question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("imported_slide_questions.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(10))
    body: Mapped[str] = mapped_column(Text)
    citations: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    dropped_citations: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()


SUBMISSION_TARGET_STATUSES = ("preparing", "submitted", "closed")
SUBMISSION_ATTEMPT_STATUSES = ("prepared", "submitted", "withdrawn")
REVIEW_COMMENT_SEVERITIES = ("minor", "major", "critical")
REVIEW_COMMENT_STATUSES = ("open", "addressed", "rejected")
REVIEW_MAPPING_ORIGINS = ("manual", "ai")


class ManuscriptSubmissionTarget(Base):
    """A manually maintained venue target for one manuscript (specs/write-submission, WRITE-14)."""

    __tablename__ = "manuscript_submission_targets"
    __table_args__ = (
        CheckConstraint(
            "char_length(venue) between 1 and 200", name="ck_submission_target_venue_length"
        ),
        CheckConstraint(
            "char_length(timezone) between 1 and 128", name="ck_submission_target_timezone"
        ),
        CheckConstraint(
            "status in ('preparing','submitted','closed')", name="ck_submission_target_status"
        ),
        CheckConstraint("version >= 1", name="ck_submission_target_version"),
        CheckConstraint(
            "jsonb_typeof(requirements) = 'array'", name="ck_submission_target_requirements"
        ),
        CheckConstraint(
            "jsonb_array_length(requirements) <= 100",
            name="ck_submission_target_requirements_limit",
        ),
        Index(
            "ix_submission_targets_manuscript",
            "project_id",
            "manuscript_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    manuscript_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscripts.id", ondelete="CASCADE"), index=True
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"))
    venue: Mapped[str] = mapped_column(Text)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str] = mapped_column(String(128))
    # Human-entered checklist, bounded in the API and again by a JSONB array CHECK.
    requirements: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(16), default="preparing")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class SubmissionAttempt(Base):
    """A frozen checklist result for one manuscript version (specs/write-submission, WRITE-14)."""

    __tablename__ = "submission_attempts"
    __table_args__ = (
        CheckConstraint("manuscript_version_no >= 1", name="ck_submission_attempt_version"),
        CheckConstraint(
            "status in ('prepared','submitted','withdrawn')", name="ck_submission_attempt_status"
        ),
        CheckConstraint(
            "jsonb_typeof(requirements_snapshot) = 'array'",
            name="ck_submission_attempt_snapshot",
        ),
        CheckConstraint(
            "jsonb_typeof(checklist) = 'array'", name="ck_submission_attempt_checklist"
        ),
        CheckConstraint(
            "satisfied >= 0 and missing >= 0 and not_checkable >= 0",
            name="ck_submission_attempt_counts",
        ),
        Index(
            "ix_submission_attempts_target", "target_id", "created_at", "id"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    target_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscript_submission_targets.id", ondelete="CASCADE"), index=True
    )
    manuscript_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("manuscripts.id"))
    manuscript_version_no: Mapped[int] = mapped_column(Integer)
    requirements_snapshot: Mapped[list] = mapped_column(JSONB)
    checklist: Mapped[list] = mapped_column(JSONB)
    satisfied: Mapped[int] = mapped_column(Integer, default=0)
    missing: Mapped[int] = mapped_column(Integer, default=0)
    not_checkable: Mapped[int] = mapped_column(Integer, default=0)
    ready: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="prepared")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class ReviewComment(Base):
    """A verbatim reviewer comment and its optional manuscript/experiment evidence mapping."""

    __tablename__ = "review_comments"
    __table_args__ = (
        CheckConstraint(
            "char_length(body) between 1 and 4000", name="ck_review_comment_body_length"
        ),
        CheckConstraint(
            "severity in ('minor','major','critical')", name="ck_review_comment_severity"
        ),
        CheckConstraint(
            "status in ('open','addressed','rejected')", name="ck_review_comment_status"
        ),
        CheckConstraint(
            "(status = 'rejected') = (reject_reason IS NOT NULL AND "
            "char_length(reject_reason) between 1 and 500)",
            name="ck_review_comment_reject_reason",
        ),
        CheckConstraint(
            "status <> 'addressed' OR mapping IS NOT NULL",
            name="ck_review_comment_addressed_mapping",
        ),
        CheckConstraint(
            "mapping_origin in ('manual','ai')", name="ck_review_comment_mapping_origin"
        ),
        CheckConstraint("version >= 1", name="ck_review_comment_version"),
        Index("ix_review_comments_target", "target_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    target_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("manuscript_submission_targets.id", ondelete="CASCADE"), index=True
    )
    body: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(10), default="open")
    reject_reason: Mapped[str | None] = mapped_column(Text)
    mapping: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    mapping_origin: Mapped[str] = mapped_column(String(8), default="manual")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)

class NotificationPreference(Base):
    """Per-user delivery switches (AUDIT-08, specs/notifications.md).

    Quiet hours are wall-clock minutes in the user's IANA zone; both bounds are null or both
    are set. Opt-outs are event types, not arbitrary strings, so a typo cannot silently
    disable something else.
    """

    __tablename__ = "notification_preferences"
    __table_args__ = (
        CheckConstraint(
            "(quiet_start_minute IS NULL AND quiet_end_minute IS NULL) OR "
            "(quiet_start_minute IS NOT NULL AND quiet_end_minute IS NOT NULL)",
            name="ck_notification_quiet_both",
        ),
        CheckConstraint(
            "quiet_start_minute IS NULL OR quiet_start_minute between 0 and 1439",
            name="ck_notification_quiet_start",
        ),
        CheckConstraint(
            "quiet_end_minute IS NULL OR quiet_end_minute between 0 and 1439",
            name="ck_notification_quiet_end",
        ),
        CheckConstraint(
            "quiet_start_minute IS NULL OR quiet_start_minute <> quiet_end_minute",
            name="ck_notification_quiet_order",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    inapp_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    email_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    quiet_start_minute: Mapped[int | None] = mapped_column(Integer)
    quiet_end_minute: Mapped[int | None] = mapped_column(Integer)
    timezone: Mapped[str] = mapped_column(String(128), default="UTC", server_default="UTC")
    event_opt_outs: Mapped[list] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    unsubscribed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class NotificationOutbox(Base):
    """One row is one (recipient, channel, dedupe key) delivery attempt.

    The worker owns status transitions. ``suppressed`` rows keep their dedupe key but carry
    no title or body, so a permission loss never leaves restricted content in the notification
    table. A unique constraint makes repeated events and worker retries idempotent.
    """

    __tablename__ = "notification_outbox"
    __table_args__ = (
        UniqueConstraint("recipient_id", "dedupe_key", name="uq_notification_dedupe"),
        CheckConstraint("channel in ('inapp','email')", name="ck_notification_channel"),
        CheckConstraint(
            "status in ('pending','sent','failed','suppressed','read')",
            name="ck_notification_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_notification_attempts"),
        CheckConstraint("object_version >= 0", name="ck_notification_object_version"),
        CheckConstraint("char_length(title) <= 200", name="ck_notification_title_length"),
        CheckConstraint("char_length(body) <= 1000", name="ck_notification_body_length"),
        CheckConstraint("char_length(dedupe_key) between 1 and 240", name="ck_notification_key"),
        Index("ix_notification_outbox_recipient", "recipient_id", "created_at", "id"),
        Index("ix_notification_outbox_due", "status", "retry_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    recipient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    channel: Mapped[str] = mapped_column(String(16))
    event_type: Mapped[str] = mapped_column(String(32))
    event_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    object_type: Mapped[str] = mapped_column(String(40))
    object_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    object_version: Mapped[int] = mapped_column(Integer, default=1)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workspaces.id"))
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"))
    dedupe_key: Mapped[str] = mapped_column(String(240))
    title: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(String(1000), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = timestamp()


NOTIFICATION_EVENT_TYPES = (
    "meeting_reminder",
    "task_assignment",
    "task_deadline",
    "task_overdue",
    "experiment_completed",
    "experiment_failed",
    "advisor_feedback",
    "daily_report",
)
NOTIFICATION_CHANNELS = ("inapp", "email")
NOTIFICATION_STATUSES = ("pending", "sent", "failed", "suppressed", "read")



class BrowserFetch(Base):
    """One bounded browser read. A failed row is explicit "no content", not "no research"."""

    __tablename__ = "browser_fetches"
    __table_args__ = (
        CheckConstraint("status in ('succeeded','failed')", name="ck_browser_fetch_status"),
        CheckConstraint(
            "char_length(requested_url) between 1 and 2048", name="ck_browser_fetch_requested_url"
        ),
        CheckConstraint(
            "char_length(final_url) <= 2048", name="ck_browser_fetch_final_url"
        ),
        CheckConstraint("char_length(title) <= 500", name="ck_browser_fetch_title"),
        CheckConstraint("char_length(text) <= 100000", name="ck_browser_fetch_text"),
        Index("ix_browser_fetches_project_created", "project_id", "created_at", "id"),
        Index("ix_browser_fetches_user_created", "created_by", "created_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    requested_url: Mapped[str] = mapped_column(String(2048))
    final_url: Mapped[str | None] = mapped_column(String(2048))
    title: Mapped[str | None] = mapped_column(String(500))
    text: Mapped[str | None] = mapped_column(Text)
    text_truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(48))
    error_message: Mapped[str | None] = mapped_column(String(500))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = timestamp()


class BrowserArtifact(Base):
    """A screenshot or a staged download bound to its project and fetch."""

    __tablename__ = "browser_artifacts"
    __table_args__ = (
        CheckConstraint("kind in ('screenshot','download')", name="ck_browser_artifact_kind"),
        CheckConstraint("size_bytes between 1 and 10485760", name="ck_browser_artifact_size"),
        CheckConstraint(
            "char_length(storage_key) between 1 and 512", name="ck_browser_artifact_key"
        ),
        CheckConstraint(
            "(kind = 'screenshot' AND import_status IS NULL) OR "
            "(kind = 'download' AND import_status IN ('staged','imported','rejected'))",
            name="ck_browser_artifact_import_status",
        ),
        Index("ix_browser_artifacts_fetch", "fetch_id", "created_at", "id"),
        Index("ix_browser_artifacts_project", "project_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    fetch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("browser_fetches.id", ondelete="CASCADE")
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    kind: Mapped[str] = mapped_column(String(16))
    filename: Mapped[str | None] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(512))
    import_status: Mapped[str | None] = mapped_column(String(16))
    paper_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("papers.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = timestamp()



class ProjectUpdateSettings(Base):
    """Project-scoped summary/description and the `project.update` authorization policy.

    Kept in its own table so the shared `projects` row keeps its existing columns. Every applied
    update bumps `projects.version`; this row's `version` only tracks policy/summary changes and is
    informational. The policy is validated in `researchos.project_update` before it is stored.
    """

    __tablename__ = "project_update_settings"
    __table_args__ = (
        UniqueConstraint("project_id", name="uq_project_update_settings_project"),
        CheckConstraint(
            "char_length(summary) <= 2000", name="ck_project_update_settings_summary"
        ),
        CheckConstraint(
            "char_length(description) <= 20000",
            name="ck_project_update_settings_description",
        ),
        CheckConstraint("version >= 1", name="ck_project_update_settings_version"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    update_policy: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class ProjectUpdateProposal(Base):
    """A pending confirmation for a restricted or policy-gated project update.

    `proposed_fields` is validated against the same bounds as the direct path. `evidence` keeps the
    optional source event plus a short human note; it never stores request headers or credentials.
    """

    __tablename__ = "project_update_proposals"
    __table_args__ = (
        CheckConstraint(
            "action in ('update_summary','refresh_statistics','create_tasks','update_goal',"
            "'start_paid_experiment','widen_sharing','archive_project','delete_project')",
            name="ck_project_update_proposal_action",
        ),
        CheckConstraint(
            "status in ('pending_confirmation','confirmed','rejected','expired')",
            name="ck_project_update_proposal_status",
        ),
        CheckConstraint(
            "decision_reason is null or char_length(decision_reason) between 1 and 1000",
            name="ck_project_update_proposal_reason",
        ),
        CheckConstraint("expires_at > created_at", name="ck_project_update_proposal_expiry"),
        Index(
            "ix_project_update_proposals_project_status",
            "project_id",
            "status",
            "created_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    action: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="pending_confirmation")
    proposed_fields: Mapped[dict] = mapped_column(JSONB, default=dict)
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict)
    source_event_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class ProjectUpdateTaskRequest(Base):
    """Client idempotency key for tasks created through `project.update`.

    The unique key is project-scoped, so a retried request returns the original task instead of
    inserting a duplicate. The row is deleted with its task (CASCADE).
    """

    __tablename__ = "project_update_task_requests"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "idempotency_key", name="uq_project_update_task_request_key"
        ),
        CheckConstraint(
            "char_length(idempotency_key) between 8 and 120",
            name="ck_project_update_task_request_key_length",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120))
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()



class CodeTestRun(Base):
    """One test execution attempt bound to a code change set (AUDIT-06 / code.test).

    The row records what the external Runner bridge reported, not a claim that research
    metrics reproduce. Counts and failed cases stay nullable because an unparseable log
    must never be turned into invented numbers.
    """

    __tablename__ = "code_test_runs"
    __table_args__ = (
        CheckConstraint(
            "status in ('unavailable','running','succeeded','failed','timeout','error')",
            name="ck_code_test_run_status",
        ),
        CheckConstraint(
            "timeout_seconds between 1 and 600", name="ck_code_test_run_timeout"
        ),
        CheckConstraint(
            "input_file_count between 0 and 500", name="ck_code_test_run_file_count"
        ),
        CheckConstraint(
            "exit_code is null or exit_code between -255 and 255",
            name="ck_code_test_run_exit_code",
        ),
        CheckConstraint(
            "duration_ms is null or duration_ms >= 0", name="ck_code_test_run_duration"
        ),
        CheckConstraint(
            "passed_count is null or passed_count >= 0",
            name="ck_code_test_run_passed",
        ),
        CheckConstraint(
            "failed_count is null or failed_count >= 0",
            name="ck_code_test_run_failed",
        ),
        CheckConstraint(
            "skipped_count is null or skipped_count >= 0",
            name="ck_code_test_run_skipped",
        ),
        CheckConstraint(
            "char_length(commit) between 1 and 64", name="ck_code_test_run_commit"
        ),
        CheckConstraint(
            "char_length(command_label) between 1 and 32",
            name="ck_code_test_run_label",
        ),
        CheckConstraint(
            "char_length(command_text) between 1 and 200",
            name="ck_code_test_run_command",
        ),
        CheckConstraint(
            "char_length(language) between 1 and 32", name="ck_code_test_run_language"
        ),
        CheckConstraint(
            "error_message is null or char_length(error_message) <= 500",
            name="ck_code_test_run_message",
        ),
        Index(
            "ix_code_test_runs_project_created",
            "project_id",
            "created_at",
            "id",
        ),
        Index(
            "ix_code_test_runs_project_change",
            "project_id",
            "change_set_id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    change_set_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    commit: Mapped[str] = mapped_column(String(64))
    input_file_count: Mapped[int] = mapped_column(Integer)
    command_label: Mapped[str] = mapped_column(String(32))
    command_text: Mapped[str] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(32))
    timeout_seconds: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    runner_name: Mapped[str | None] = mapped_column(String(64))
    exit_code: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    passed_count: Mapped[int | None] = mapped_column(Integer)
    failed_count: Mapped[int | None] = mapped_column(Integer)
    skipped_count: Mapped[int | None] = mapped_column(Integer)
    failed_cases: Mapped[list[str]] = mapped_column(JSONB, default=list)
    log: Mapped[str | None] = mapped_column(Text)
    log_truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    log_parsed: Mapped[bool] = mapped_column(Boolean, default=False)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(500))
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = timestamp()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


AGENT_EVAL_TASK_KINDS = (
    "retrieval_qa",
    "matrix_writing",
    "experiment_repro",
    "ppt_meeting",
    "agent_flow",
)
AGENT_EVAL_RUN_STATUSES = ("running", "completed", "failed", "unavailable")


class AgentEvalDataset(Base):
    """A named, project-scoped evaluation dataset. Its content lives in immutable revisions."""

    __tablename__ = "agent_eval_datasets"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_agent_eval_dataset_name"),
        CheckConstraint(
            "task_kind in ('retrieval_qa','matrix_writing','experiment_repro',"
            "'ppt_meeting','agent_flow')",
            name="ck_agent_eval_dataset_kind",
        ),
        CheckConstraint(
            "char_length(name) between 1 and 200", name="ck_agent_eval_dataset_name"
        ),
        CheckConstraint("latest_revision >= 1", name="ck_agent_eval_dataset_revision"),
        Index("ix_agent_eval_datasets_project_created", "project_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(200))
    task_kind: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text, default="")
    latest_revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class AgentEvalDatasetRevision(Base):
    """An immutable frozen set of cases. Editing always creates a new revision."""

    __tablename__ = "agent_eval_dataset_revisions"
    __table_args__ = (
        UniqueConstraint("dataset_id", "revision_no", name="uq_agent_eval_revision_no"),
        CheckConstraint("revision_no >= 1", name="ck_agent_eval_revision_no"),
        CheckConstraint("case_count between 1 and 100", name="ck_agent_eval_revision_count"),
        CheckConstraint(
            "char_length(input_sha256) = 64", name="ck_agent_eval_revision_sha"
        ),
        CheckConstraint(
            "note is null or char_length(note) <= 500", name="ck_agent_eval_revision_note"
        ),
        Index(
            "ix_agent_eval_revisions_dataset_created",
            "dataset_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_eval_datasets.id", ondelete="CASCADE")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    revision_no: Mapped[int] = mapped_column(Integer)
    case_count: Mapped[int] = mapped_column(Integer)
    input_sha256: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(500))
    # DVC pointer/hash when this frozen revision was exported (specs/dvc-versioning.md).
    dvc_metadata: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = timestamp()


class AgentEvalCase(Base):
    """One frozen case: exact input references, expected evidence and deterministic checks."""

    __tablename__ = "agent_eval_cases"
    __table_args__ = (
        UniqueConstraint("revision_id", "case_key", name="uq_agent_eval_case_key"),
        UniqueConstraint("revision_id", "position", name="uq_agent_eval_case_position"),
        CheckConstraint("position between 0 and 99", name="ck_agent_eval_case_position"),
        CheckConstraint(
            "char_length(case_key) between 1 and 64", name="ck_agent_eval_case_key"
        ),
        CheckConstraint(
            "char_length(input_sha256) = 64", name="ck_agent_eval_case_sha"
        ),
        Index("ix_agent_eval_cases_revision_position", "revision_id", "position"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_eval_dataset_revisions.id", ondelete="CASCADE")
    )
    case_key: Mapped[str] = mapped_column(String(64))
    position: Mapped[int] = mapped_column(Integer)
    task_kind: Mapped[str] = mapped_column(String(32))
    input: Mapped[dict] = mapped_column(JSONB)
    input_sha256: Mapped[str] = mapped_column(String(64))
    expected_evidence: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    expected_numbers: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    expected_fields: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    limits: Mapped[dict] = mapped_column(JSONB, default=dict)
    no_answer: Mapped[bool] = mapped_column(Boolean, default=False)


class AgentEvalRun(Base):
    """One candidate configuration evaluated against exactly one dataset revision."""

    __tablename__ = "agent_eval_runs"
    __table_args__ = (
        CheckConstraint(
            "status in ('running','completed','failed','unavailable')",
            name="ck_agent_eval_run_status",
        ),
        CheckConstraint("sample_count between 1 and 100", name="ck_agent_eval_run_sample"),
        CheckConstraint(
            "char_length(model_name) between 1 and 200", name="ck_agent_eval_run_model"
        ),
        CheckConstraint(
            "char_length(prompt_version) between 1 and 100",
            name="ck_agent_eval_run_prompt",
        ),
        CheckConstraint(
            "char_length(graph_version) between 1 and 100",
            name="ck_agent_eval_run_graph",
        ),
        CheckConstraint(
            "char_length(input_sha256) = 64", name="ck_agent_eval_run_sha"
        ),
        CheckConstraint(
            "error_message is null or char_length(error_message) <= 500",
            name="ck_agent_eval_run_message",
        ),
        Index("ix_agent_eval_runs_project_created", "project_id", "created_at", "id"),
        Index("ix_agent_eval_runs_revision", "revision_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_eval_datasets.id"))
    revision_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_eval_dataset_revisions.id")
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    model_name: Mapped[str] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(100))
    graph_version: Mapped[str] = mapped_column(String(100))
    tool_versions: Mapped[dict] = mapped_column(JSONB, default=dict)
    optimization_steps: Mapped[list[str]] = mapped_column(JSONB, default=list)
    sample_count: Mapped[int] = mapped_column(Integer)
    input_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="running")
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = timestamp()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentEvalResult(Base):
    """An explicitly submitted observation for one case. Nothing here is inferred."""

    __tablename__ = "agent_eval_results"
    __table_args__ = (
        UniqueConstraint("run_id", "case_key", name="uq_agent_eval_result_case"),
        CheckConstraint(
            "char_length(case_key) between 1 and 64", name="ck_agent_eval_result_key"
        ),
        CheckConstraint(
            "char_length(payload_sha256) = 64", name="ck_agent_eval_result_sha"
        ),
        CheckConstraint("tool_calls >= 0", name="ck_agent_eval_result_calls"),
        CheckConstraint("tool_errors >= 0", name="ck_agent_eval_result_errors"),
        CheckConstraint("retries >= 0", name="ck_agent_eval_result_retries"),
        CheckConstraint("latency_ms >= 0", name="ck_agent_eval_result_latency"),
        CheckConstraint("tokens >= 0", name="ck_agent_eval_result_tokens"),
        CheckConstraint("cost >= 0", name="ck_agent_eval_result_cost"),
        CheckConstraint(
            "char_length(observed_output) <= 20000",
            name="ck_agent_eval_result_output",
        ),
        Index("ix_agent_eval_results_run_created", "run_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_eval_runs.id", ondelete="CASCADE")
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_eval_cases.id", ondelete="CASCADE")
    )
    case_key: Mapped[str] = mapped_column(String(64))
    submitted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    observed_output: Mapped[str] = mapped_column(Text, default="")
    citations: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    numbers: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    fields: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    artifacts: Mapped[list[str]] = mapped_column(JSONB, default=list)
    no_answer_claimed: Mapped[bool] = mapped_column(Boolean, default=False)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_errors: Mapped[int] = mapped_column(Integer, default=0)
    retries: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0.0)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class ExternalIdentity(Base):
    """A verified external subject linked to one local user (Keycloak/OIDC).

    ``provider`` is the issuer URL, so switching realms cannot silently inherit another
    realm's subject namespace. The unique pair makes repeated logins idempotent.
    """

    __tablename__ = "external_identities"
    __table_args__ = (
        UniqueConstraint("provider", "subject", name="uq_external_identity_provider_subject"),
        CheckConstraint(
            "char_length(provider) between 1 and 255", name="ck_external_identity_provider"
        ),
        CheckConstraint(
            "char_length(subject) between 1 and 255", name="ck_external_identity_subject"
        ),
        Index("ix_external_identities_user", "user_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    provider: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[datetime] = timestamp()


class OidcLoginState(Base):
    """Server-side one-time state/nonce/PKCE transaction for one authorization redirect.

    Keeping this in PostgreSQL rather than a signed cookie makes the state single-use across
    worker processes: the callback atomically marks it consumed before exchanging the code.
    """

    __tablename__ = "oidc_login_states"
    __table_args__ = (
        CheckConstraint("char_length(state_hash) = 64", name="ck_oidc_state_hash"),
        CheckConstraint("char_length(nonce) between 1 and 128", name="ck_oidc_state_nonce"),
        CheckConstraint(
            "char_length(code_verifier) between 43 and 128", name="ck_oidc_state_verifier"
        ),
        CheckConstraint(
            "char_length(redirect_uri) between 1 and 500", name="ck_oidc_state_redirect"
        ),
        Index("ix_oidc_login_states_expires", "expires_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    nonce: Mapped[str] = mapped_column(String(128))
    code_verifier: Mapped[str] = mapped_column(String(128))
    redirect_uri: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = timestamp()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
class GeneratedPresentation(Base):
    """A PPTX generated by Presenton and stored privately, like a delivery attachment."""

    __tablename__ = "generated_presentations"
    __table_args__ = (
        CheckConstraint(
            "char_length(provider) between 1 and 32", name="ck_generated_presentation_provider"
        ),
        CheckConstraint(
            "char_length(template) between 1 and 64", name="ck_generated_presentation_template"
        ),
        CheckConstraint(
            "char_length(language) between 1 and 64", name="ck_generated_presentation_language"
        ),
        CheckConstraint(
            "size_bytes between 1 and 52428800", name="ck_generated_presentation_size"
        ),
        CheckConstraint(
            "slide_count between 1 and 60", name="ck_generated_presentation_slides"
        ),
        CheckConstraint("char_length(source_sha256) = 64", name="ck_generated_presentation_source"),
        CheckConstraint("char_length(sha256) = 64", name="ck_generated_presentation_sha"),
        Index(
            "ix_generated_presentations_project_created",
            "project_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String(32), default="presenton")
    title: Mapped[str] = mapped_column(String(300), default="")
    template: Mapped[str] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(String(64))
    source_sha256: Mapped[str] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    slide_count: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = timestamp()


class RagflowDocument(Base):
    """Map one RAGFlow document back to its immutable paper block."""

    __tablename__ = "ragflow_documents"
    __table_args__ = (
        UniqueConstraint("project_id", "block_id", name="uq_ragflow_document_block"),
        CheckConstraint("status in ('parsed','failed')", name="ck_ragflow_document_status"),
        CheckConstraint(
            "char_length(content_sha256) = 64", name="ck_ragflow_document_sha"
        ),
        Index("ix_ragflow_documents_project", "project_id", "created_at", "id"),
        Index("ix_ragflow_documents_document", "document_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE")
    )
    paper_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper_versions.id", ondelete="CASCADE")
    )
    parse_job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"))
    block_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paper_blocks.id", ondelete="CASCADE")
    )
    dataset_id: Mapped[str] = mapped_column(String(64))
    document_id: Mapped[str] = mapped_column(String(64))
    document_name: Mapped[str] = mapped_column(String(255))
    content_sha256: Mapped[str] = mapped_column(String(64))
    page_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="parsed")
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)
class PaperAgentRun(Base):
    """One external PaperAgent work bound to a project (specs/paperagent-integration.md).

    The row is append-oriented: status and last-seen values change, but the question,
    attachment hashes, external work id and upstream commit are provenance and are never
    rewritten by a later run. No paper text is stored here; only real output imports are.
    """

    __tablename__ = "paperagent_runs"
    __table_args__ = (
        CheckConstraint(
            "status in ('starting','created','running','paused','completed','failed',"
            "'unavailable')",
            name="ck_paperagent_run_status",
        ),
        CheckConstraint("char_length(title) between 1 and 200", name="ck_paperagent_run_title"),
        CheckConstraint(
            "char_length(question) between 1 and 20000", name="ck_paperagent_run_question"
        ),
        CheckConstraint(
            "external_work_id is null or char_length(external_work_id) between 1 and 128",
            name="ck_paperagent_run_work_id",
        ),
        CheckConstraint(
            "char_length(upstream_commit) = 40", name="ck_paperagent_run_commit"
        ),
        CheckConstraint(
            "error_code is null or char_length(error_code) <= 64",
            name="ck_paperagent_run_error_code",
        ),
        CheckConstraint(
            "error_message is null or char_length(error_message) <= 500",
            name="ck_paperagent_run_error_message",
        ),
        Index("ix_paperagent_runs_project_created", "project_id", "created_at", "id"),
        Index("ix_paperagent_runs_project_status", "project_id", "status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    external_work_id: Mapped[str | None] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(String(200))
    question: Mapped[str] = mapped_column(Text)
    manuscript_question_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("research_questions.id")
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"))
    status: Mapped[str] = mapped_column(String(16), default="starting")
    upstream_commit: Mapped[str] = mapped_column(String(64))
    # Filename, SHA-256 and byte size only. Attachment bytes are sent to the external work
    # and are not duplicated in ResearchOS storage.
    attachments: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp(onupdate=utcnow)


class PaperAgentOutput(Base):
    """A bounded, verified copy of a real file returned by PaperAgent.

    Imports are additive: an existing ``(run_id, path)`` row is never overwritten. The stored
    SHA-256 is computed from the bytes received from the external service, not from a
    caller-supplied value.
    """

    __tablename__ = "paperagent_outputs"
    __table_args__ = (
        UniqueConstraint("run_id", "path", name="uq_paperagent_output_path"),
        CheckConstraint("kind in ('file','paper')", name="ck_paperagent_output_kind"),
        CheckConstraint(
            "char_length(filename) between 1 and 255", name="ck_paperagent_output_filename"
        ),
        CheckConstraint(
            "char_length(path) between 1 and 500", name="ck_paperagent_output_path_length"
        ),
        CheckConstraint("char_length(sha256) = 64", name="ck_paperagent_output_sha"),
        CheckConstraint(
            "size_bytes between 0 and 104857600", name="ck_paperagent_output_size"
        ),
        Index("ix_paperagent_outputs_run_created", "run_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("paperagent_runs.id", ondelete="CASCADE")
    )
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    imported_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(String(500))
    kind: Mapped[str] = mapped_column(String(16), default="file")
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    source_modified_at: Mapped[float | None] = mapped_column(Float)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = timestamp()
