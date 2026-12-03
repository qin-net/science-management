"""Project memories and decisions with optional review dates (BRAIN-07, BRAIN-10).

Revision ID: 0044
Revises: 0043
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_memories",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("source_refs", JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("updated_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind in ('fact','context','preference','constraint')",
            name="ck_project_memory_kind",
        ),
        sa.CheckConstraint(
            "char_length(title) between 1 and 200",
            name="ck_project_memory_title_length",
        ),
        sa.CheckConstraint(
            "char_length(body) between 1 and 5000",
            name="ck_project_memory_body_length",
        ),
        sa.CheckConstraint("version >= 1", name="ck_project_memory_version"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_memories_workspace_id", "project_memories", ["workspace_id"]
    )
    op.create_index("ix_project_memories_project_id", "project_memories", ["project_id"])
    op.create_index(
        "ix_project_memories_project_created",
        "project_memories",
        ["project_id", "created_at", "id"],
    )

    op.create_table(
        "decisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("alternatives", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("review_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("updated_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status in ('open','superseded','revisit')", name="ck_decision_status"),
        sa.CheckConstraint(
            "char_length(title) between 1 and 200", name="ck_decision_title_length"
        ),
        sa.CheckConstraint(
            "char_length(decision) between 1 and 5000", name="ck_decision_text_length"
        ),
        sa.CheckConstraint(
            "char_length(rationale) <= 5000", name="ck_decision_rationale_length"
        ),
        sa.CheckConstraint(
            "char_length(alternatives) <= 5000", name="ck_decision_alternatives_length"
        ),
        sa.CheckConstraint("version >= 1", name="ck_decision_version"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_decisions_workspace_id", "decisions", ["workspace_id"])
    op.create_index("ix_decisions_project_id", "decisions", ["project_id"])
    op.create_index(
        "ix_decisions_project_review", "decisions", ["project_id", "review_at"]
    )
    op.create_index(
        "ix_decisions_workspace_review", "decisions", ["workspace_id", "review_at"]
    )


def downgrade() -> None:
    op.drop_table("decisions")
    op.drop_table("project_memories")
