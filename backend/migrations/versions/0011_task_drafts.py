"""task drafts: a ledger kind for them, and where each task came from

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind",
        "model_calls",
        "kind in ('ask','summary','translate','motivation','task_draft')",
    )
    op.add_column(
        "tasks",
        sa.Column("origin", sa.String(length=16), server_default="user", nullable=False),
    )
    op.create_check_constraint("ck_task_origin", "tasks", "origin in ('user','ai_draft')")


def downgrade() -> None:
    op.drop_constraint("ck_task_origin", "tasks", type_="check")
    op.drop_column("tasks", "origin")
    op.execute("DELETE FROM model_calls WHERE kind = 'task_draft'")
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind", "model_calls", "kind in ('ask','summary','translate','motivation')"
    )
