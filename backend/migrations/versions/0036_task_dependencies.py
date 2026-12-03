"""Persist same-project task dependencies.

Revision ID: 0036
Revises: 0035
"""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint("uq_tasks_project_id_id", "tasks", ["project_id", "id"])
    op.create_table(
        "task_dependencies",
        sa.Column("project_id", sa.Uuid(), primary_key=True),
        sa.Column("task_id", sa.Uuid(), primary_key=True),
        sa.Column("prerequisite_id", sa.Uuid(), primary_key=True),
        sa.CheckConstraint("task_id <> prerequisite_id", name="ck_task_dependency_not_self"),
        sa.ForeignKeyConstraint(
            ["project_id", "task_id"], ["tasks.project_id", "tasks.id"],
            name="fk_task_dependency_task", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "prerequisite_id"], ["tasks.project_id", "tasks.id"],
            name="fk_task_dependency_prerequisite", ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_task_dependencies_prerequisite", "task_dependencies", ["project_id", "prerequisite_id"]
    )


def downgrade() -> None:
    op.drop_table("task_dependencies")
    op.drop_constraint("uq_tasks_project_id_id", "tasks", type_="unique")
