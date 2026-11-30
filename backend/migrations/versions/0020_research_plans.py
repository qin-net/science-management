"""Immutable research plan versions with original inputs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "research_plans",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "question_id",
            sa.UUID(),
            sa.ForeignKey("research_questions.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("latest_version", sa.Integer(), nullable=False),
    )
    op.create_table(
        "research_plan_versions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "plan_id",
            sa.UUID(),
            sa.ForeignKey("research_plans.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content", JSONB(), nullable=False),
        sa.UniqueConstraint("plan_id", "version_no", name="uq_research_plan_version"),
        sa.CheckConstraint("version_no >= 1", name="ck_research_plan_version_no"),
    )


def downgrade() -> None:
    op.drop_table("research_plan_versions")
    op.drop_table("research_plans")
