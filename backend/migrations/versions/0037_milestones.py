"""Add project milestones and immutable revisions.

Revision ID: 0037
Revises: 0036
"""

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "milestones",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("current_version", sa.Integer(), nullable=False),
        sa.CheckConstraint("current_version > 0", name="ck_milestone_current_version"),
    )
    op.create_index("ix_milestones_project_id", "milestones", ["project_id"])
    op.create_table(
        "milestone_versions",
        sa.Column("milestone_id", sa.Uuid(), sa.ForeignKey("milestones.id"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("criteria", sa.Text(), nullable=False),
        sa.Column("due_date", sa.Date()),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("verification", sa.Text()),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_milestone_version"),
        sa.CheckConstraint("state IN ('planned','accepted','archived')", name="ck_milestone_state"),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_milestone_title"),
        sa.CheckConstraint("char_length(criteria) BETWEEN 1 AND 2000", name="ck_milestone_criteria"),
        sa.CheckConstraint(
            "(state = 'accepted' AND verification IS NOT NULL "
            "AND char_length(verification) BETWEEN 1 AND 2000) "
            "OR (state <> 'accepted' AND verification IS NULL)",
            name="ck_milestone_verification",
        ),
    )


def downgrade() -> None:
    op.drop_table("milestone_versions")
    op.drop_table("milestones")
