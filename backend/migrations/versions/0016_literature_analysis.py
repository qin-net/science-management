"""Durable checkpoints for project-local literature analysis."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "analysis_checkpoints",
        sa.Column(
            "execution_id", sa.UUID(), sa.ForeignKey("agent_executions.id"), primary_key=True
        ),
        sa.Column("question", sa.String(1000)),
        sa.Column("query", sa.String(1000)),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column("block_ids", JSONB(), nullable=False),
        sa.Column("events", JSONB(), nullable=False),
        sa.Column("call_id", sa.UUID(), sa.ForeignKey("model_calls.id")),
        sa.Column("deadline", sa.DateTime(timezone=True)),
        sa.Column("reason", sa.String(64)),
        sa.CheckConstraint("step between 0 and 3", name="ck_analysis_checkpoint_step"),
        sa.CheckConstraint(
            "(call_id IS NULL) = (deadline IS NULL)", name="ck_analysis_checkpoint_reservation"
        ),
    )


def downgrade() -> None:
    op.drop_table("analysis_checkpoints")
