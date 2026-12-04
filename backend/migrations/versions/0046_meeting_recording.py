"""Consent-gated meeting recording, transcript, minutes and virtual advisor (MEET-07/08/09/12).

Revision ID: 0046
Revises: 0045

Only new tables; existing tables are untouched. Audio bytes are bounded and live in the
database, and no ASR/TTS provider is configured by this revision.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

CHUNK_BYTES = 2 * 1024 * 1024


def upgrade() -> None:
    op.create_table(
        "meeting_consents",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("meeting_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "note IS NULL OR char_length(note) <= 200", name="ck_meeting_consent_note"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_meeting_consents_workspace_id", "meeting_consents", ["workspace_id"])
    op.create_index("ix_meeting_consents_project_id", "meeting_consents", ["project_id"])
    op.create_index("ix_meeting_consents_meeting_id", "meeting_consents", ["meeting_id"])
    op.create_index("ix_meeting_consents_user_id", "meeting_consents", ["user_id"])
    op.create_index(
        "ix_meeting_consents_active",
        "meeting_consents",
        ["meeting_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "ix_meeting_consents_meeting_granted",
        "meeting_consents",
        ["meeting_id", "granted_at", "id"],
    )

    op.create_table(
        "meeting_recording_sessions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("meeting_id", sa.UUID(), nullable=False),
        sa.Column("consent_id", sa.UUID(), nullable=False),
        sa.Column("started_by", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("last_seq", sa.Integer(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("total_bytes", sa.BigInteger(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('recording', 'stopped')",
            name="ck_meeting_recording_session_status",
        ),
        sa.CheckConstraint("last_seq >= 0", name="ck_meeting_recording_session_last_seq"),
        sa.CheckConstraint("chunk_count >= 0", name="ck_meeting_recording_session_chunks"),
        sa.CheckConstraint("total_bytes >= 0", name="ck_meeting_recording_session_bytes"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["consent_id"], ["meeting_consents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["started_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_meeting_recording_sessions_workspace_id",
        "meeting_recording_sessions",
        ["workspace_id"],
    )
    op.create_index(
        "ix_meeting_recording_sessions_project_id",
        "meeting_recording_sessions",
        ["project_id"],
    )
    op.create_index(
        "ix_meeting_recording_sessions_meeting_id",
        "meeting_recording_sessions",
        ["meeting_id"],
    )
    op.create_index(
        "ix_meeting_recording_sessions_active",
        "meeting_recording_sessions",
        ["meeting_id"],
        unique=True,
        postgresql_where=sa.text("status = 'recording'"),
    )
    op.create_index(
        "ix_meeting_recording_sessions_meeting_started",
        "meeting_recording_sessions",
        ["meeting_id", "started_at", "id"],
    )

    op.create_table(
        "meeting_recording_chunks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("meeting_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"size_bytes BETWEEN 1 AND {CHUNK_BYTES}", name="ck_meeting_chunk_size"
        ),
        sa.CheckConstraint("sequence >= 1", name="ck_meeting_chunk_sequence"),
        sa.ForeignKeyConstraint(
            ["session_id"], ["meeting_recording_sessions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "sequence", name="uq_meeting_chunk_sequence"),
        sa.UniqueConstraint(
            "session_id", "idempotency_key", name="uq_meeting_chunk_idempotency"
        ),
    )
    op.create_index(
        "ix_meeting_recording_chunks_session_id",
        "meeting_recording_chunks",
        ["session_id"],
    )
    op.create_index(
        "ix_meeting_recording_chunks_session_created",
        "meeting_recording_chunks",
        ["session_id", "created_at", "id"],
    )

    op.create_table(
        "meeting_transcript_segments",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("meeting_id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("speaker_id", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("sequence >= 1", name="ck_meeting_transcript_sequence"),
        sa.CheckConstraint("start_ms >= 0", name="ck_meeting_transcript_start"),
        sa.CheckConstraint("end_ms >= start_ms", name="ck_meeting_transcript_range"),
        sa.CheckConstraint(
            "char_length(text) between 1 and 2000", name="ck_meeting_transcript_text"
        ),
        sa.CheckConstraint(
            "source IN ('browser_speech', 'manual')", name="ck_meeting_transcript_source"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["session_id"], ["meeting_recording_sessions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meeting_id", "sequence", name="uq_meeting_transcript_sequence"),
    )
    op.create_index(
        "ix_meeting_transcript_segments_workspace_id",
        "meeting_transcript_segments",
        ["workspace_id"],
    )
    op.create_index(
        "ix_meeting_transcript_segments_project_id",
        "meeting_transcript_segments",
        ["project_id"],
    )
    op.create_index(
        "ix_meeting_transcript_segments_meeting_id",
        "meeting_transcript_segments",
        ["meeting_id"],
    )
    op.create_index(
        "ix_meeting_transcript_meeting_start",
        "meeting_transcript_segments",
        ["meeting_id", "start_ms", "id"],
    )

    op.create_table(
        "meeting_speaker_labels",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("meeting_id", sa.UUID(), nullable=False),
        sa.Column("speaker_id", sa.String(20), nullable=False),
        sa.Column("display_name", sa.String(50), nullable=False),
        sa.Column("updated_by", sa.UUID(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(display_name) between 1 and 50", name="ck_meeting_speaker_name"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meeting_id", "speaker_id", name="uq_meeting_speaker_label"),
    )
    op.create_index(
        "ix_meeting_speaker_labels_workspace_id", "meeting_speaker_labels", ["workspace_id"]
    )
    op.create_index(
        "ix_meeting_speaker_labels_project_id", "meeting_speaker_labels", ["project_id"]
    )
    op.create_index(
        "ix_meeting_speaker_labels_meeting_id", "meeting_speaker_labels", ["meeting_id"]
    )

    op.create_table(
        "meeting_minutes_revisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("meeting_id", sa.UUID(), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("minutes", sa.Text(), nullable=False),
        sa.Column("key_questions", JSONB(), nullable=False),
        sa.Column("highlights", JSONB(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("revision_no >= 1", name="ck_meeting_minutes_revision_no"),
        sa.CheckConstraint(
            "status IN ('provisional', 'final')", name="ck_meeting_minutes_status"
        ),
        sa.CheckConstraint("char_length(minutes) <= 20000", name="ck_meeting_minutes_text"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meeting_id", "revision_no", name="uq_meeting_minutes_revision"),
    )
    op.create_index(
        "ix_meeting_minutes_revisions_workspace_id",
        "meeting_minutes_revisions",
        ["workspace_id"],
    )
    op.create_index(
        "ix_meeting_minutes_revisions_project_id",
        "meeting_minutes_revisions",
        ["project_id"],
    )
    op.create_index(
        "ix_meeting_minutes_revisions_meeting_id",
        "meeting_minutes_revisions",
        ["meeting_id"],
    )
    op.create_index(
        "ix_meeting_minutes_meeting_revision",
        "meeting_minutes_revisions",
        ["meeting_id", "revision_no"],
    )

    op.create_table(
        "meeting_advisor_turns",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("meeting_id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("answerable", sa.Boolean(), nullable=False),
        sa.Column("citations", JSONB(), nullable=False),
        sa.Column("input_kind", sa.String(8), nullable=False),
        sa.Column("tts_available", sa.Boolean(), nullable=False),
        sa.Column("tts_fallback", sa.String(20), nullable=False),
        sa.Column("dropped_citations", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(64), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(question) between 1 and 2000", name="ck_meeting_advisor_question"
        ),
        sa.CheckConstraint(
            "char_length(answer) between 1 and 8000", name="ck_meeting_advisor_answer"
        ),
        sa.CheckConstraint(
            "input_kind IN ('text', 'asr')", name="ck_meeting_advisor_input_kind"
        ),
        sa.CheckConstraint("dropped_citations >= 0", name="ck_meeting_advisor_dropped"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["session_id"], ["meeting_recording_sessions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_meeting_advisor_turns_workspace_id", "meeting_advisor_turns", ["workspace_id"]
    )
    op.create_index(
        "ix_meeting_advisor_turns_project_id", "meeting_advisor_turns", ["project_id"]
    )
    op.create_index(
        "ix_meeting_advisor_turns_meeting_id", "meeting_advisor_turns", ["meeting_id"]
    )
    op.create_index(
        "ix_meeting_advisor_meeting_created",
        "meeting_advisor_turns",
        ["meeting_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("meeting_advisor_turns")
    op.drop_table("meeting_minutes_revisions")
    op.drop_table("meeting_speaker_labels")
    op.drop_table("meeting_transcript_segments")
    op.drop_table("meeting_recording_chunks")
    op.drop_table("meeting_recording_sessions")
    op.drop_table("meeting_consents")
