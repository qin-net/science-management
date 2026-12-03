"""Imported meeting presentations, slides, simulated questions and follow-up turns (MEET-11).

Revision ID: 0055
Revises: 0054
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "imported_presentations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("meeting_id", sa.UUID(), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("format", sa.String(8), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("slide_count", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "format in ('pptx','pdf','text')", name="ck_imported_presentation_format"
        ),
        sa.CheckConstraint(
            "size_bytes between 1 and 8388608", name="ck_imported_presentation_size"
        ),
        sa.CheckConstraint(
            "slide_count between 1 and 60", name="ck_imported_presentation_slides"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_imported_presentations_workspace_id", "imported_presentations", ["workspace_id"]
    )
    op.create_index(
        "ix_imported_presentations_project_id", "imported_presentations", ["project_id"]
    )
    op.create_index(
        "ix_imported_presentations_meeting_id", "imported_presentations", ["meeting_id"]
    )
    op.create_index(
        "ix_imported_presentations_meeting",
        "imported_presentations",
        ["meeting_id", "created_at", "id"],
    )

    op.create_table(
        "imported_slides",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("presentation_id", sa.UUID(), nullable=False),
        sa.Column("slide_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "slide_number between 1 and 60", name="ck_imported_slide_number"
        ),
        sa.CheckConstraint("char_length(title) <= 300", name="ck_imported_slide_title"),
        sa.CheckConstraint("char_length(body) <= 8000", name="ck_imported_slide_body"),
        sa.CheckConstraint("char_length(notes) <= 4000", name="ck_imported_slide_notes"),
        sa.ForeignKeyConstraint(
            ["presentation_id"], ["imported_presentations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "presentation_id", "slide_number", name="uq_imported_slide_number"
        ),
    )
    op.create_index(
        "ix_imported_slides_presentation_id", "imported_slides", ["presentation_id"]
    )
    op.create_index(
        "ix_imported_slides_presentation",
        "imported_slides",
        ["presentation_id", "slide_number"],
    )

    op.create_table(
        "imported_slide_questions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("presentation_id", sa.UUID(), nullable=False),
        sa.Column("slide_id", sa.UUID(), nullable=False),
        sa.Column("slide_number", sa.Integer(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("evidence", JSONB(), nullable=False),
        sa.Column("dropped_citations", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(64), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "slide_number between 1 and 60", name="ck_imported_question_slide"
        ),
        sa.CheckConstraint(
            "char_length(question) between 1 and 500", name="ck_imported_question_text"
        ),
        sa.CheckConstraint(
            "char_length(rationale) <= 2000", name="ck_imported_question_rationale"
        ),
        sa.CheckConstraint(
            "char_length(quote) between 1 and 500", name="ck_imported_question_quote"
        ),
        sa.CheckConstraint(
            "dropped_citations >= 0", name="ck_imported_question_dropped"
        ),
        sa.ForeignKeyConstraint(
            ["presentation_id"], ["imported_presentations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["slide_id"], ["imported_slides.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_imported_slide_questions_presentation_id",
        "imported_slide_questions",
        ["presentation_id"],
    )
    op.create_index(
        "ix_imported_slide_questions_slide_id", "imported_slide_questions", ["slide_id"]
    )
    op.create_index(
        "ix_imported_questions_presentation",
        "imported_slide_questions",
        ["presentation_id", "slide_number", "created_at"],
    )

    op.create_table(
        "imported_question_turns",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("presentation_id", sa.UUID(), nullable=False),
        sa.Column("question_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("citations", JSONB(), nullable=False),
        sa.Column("dropped_citations", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(64), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role in ('user','assistant')", name="ck_imported_turn_role"),
        sa.CheckConstraint(
            "char_length(body) between 1 and 8000", name="ck_imported_turn_body"
        ),
        sa.CheckConstraint("dropped_citations >= 0", name="ck_imported_turn_dropped"),
        sa.ForeignKeyConstraint(
            ["presentation_id"], ["imported_presentations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["question_id"], ["imported_slide_questions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_imported_question_turns_presentation_id",
        "imported_question_turns",
        ["presentation_id"],
    )
    op.create_index(
        "ix_imported_question_turns_question_id",
        "imported_question_turns",
        ["question_id"],
    )
    op.create_index(
        "ix_imported_turns_question",
        "imported_question_turns",
        ["question_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("imported_question_turns")
    op.drop_table("imported_slide_questions")
    op.drop_table("imported_slides")
    op.drop_table("imported_presentations")
