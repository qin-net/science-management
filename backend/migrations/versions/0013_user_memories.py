"""user memory: a researcher's own directions and preferences

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind",
        "model_calls",
        "kind in ('ask','summary','translate','motivation','task_draft','search_plan','memory')",
    )
    op.alter_column("model_calls", "project_id", existing_type=sa.UUID(), nullable=True)
    op.create_table(
        "user_memories",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("text", sa.String(length=500), nullable=False),
        sa.Column("text_key", sa.Text(), nullable=False),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("basis", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind in ('direction','preference')", name="ck_user_memory_kind"),
        sa.CheckConstraint("origin in ('stated','inferred')", name="ck_user_memory_origin"),
        sa.CheckConstraint(
            "char_length(text) between 1 and 500", name="ck_user_memory_text_length"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "kind", "text_key", name="uq_user_memory_text"),
    )
    op.create_index("ix_user_memories_user_id", "user_memories", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_user_memories_user_id", table_name="user_memories")
    op.drop_table("user_memories")
    op.execute("DELETE FROM model_calls WHERE kind = 'memory' OR project_id IS NULL")
    op.alter_column("model_calls", "project_id", existing_type=sa.UUID(), nullable=False)
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind",
        "model_calls",
        "kind in ('ask','summary','translate','motivation','task_draft','search_plan')",
    )
