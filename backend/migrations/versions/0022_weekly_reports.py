"""Immutable weekly report versions and event snapshots."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "weekly_report_versions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("timezone", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content", JSONB(), nullable=False),
        sa.UniqueConstraint(
            "project_id",
            "start_date",
            "end_date",
            "timezone",
            "version",
            name="uq_weekly_report_period_version",
        ),
        sa.CheckConstraint("version >= 1", name="ck_weekly_report_version"),
        sa.CheckConstraint("end_date - start_date between 0 and 6", name="ck_weekly_report_period"),
        sa.CheckConstraint("timezone in ('UTC','Asia/Shanghai')", name="ck_weekly_report_timezone"),
    )


def downgrade() -> None:
    op.drop_table("weekly_report_versions")
