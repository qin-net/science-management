"""Manually maintained submission deadlines for the home countdown.

Revision ID: 0042
Revises: 0041
"""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "submission_deadlines",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("venue", sa.String(200), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone", sa.String(128), nullable=False),
        sa.Column("date_source", sa.Text(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(venue) between 1 and 200", name="ck_submission_venue_length"
        ),
        sa.CheckConstraint(
            "char_length(date_source) between 1 and 2000",
            name="ck_submission_date_source_length",
        ),
        sa.CheckConstraint(
            "char_length(timezone) between 1 and 128", name="ck_submission_timezone_length"
        ),
        sa.CheckConstraint("version >= 1", name="ck_submission_version"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_submission_deadlines_workspace_id", "submission_deadlines", ["workspace_id"]
    )
    op.create_index(
        "ix_submission_deadlines_project_id", "submission_deadlines", ["project_id"]
    )


def downgrade() -> None:
    op.drop_table("submission_deadlines")
