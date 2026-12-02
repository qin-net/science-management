"""Give tasks an optional start date so the timeline can show real spans (specs/042)."""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("start_date", sa.Date(), nullable=True))
    op.create_check_constraint(
        "ck_task_date_order",
        "tasks",
        "start_date IS NULL OR due_date IS NULL OR start_date <= due_date",
    )


def downgrade() -> None:
    op.drop_constraint("ck_task_date_order", "tasks", type_="check")
    op.drop_column("tasks", "start_date")
