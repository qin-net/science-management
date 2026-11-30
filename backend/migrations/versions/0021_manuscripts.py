"""Immutable manuscript versions with original citations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "manuscripts",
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
        "manuscript_versions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "manuscript_id",
            sa.UUID(),
            sa.ForeignKey("manuscripts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content", JSONB(), nullable=False),
        sa.UniqueConstraint("manuscript_id", "version_no", name="uq_manuscript_version"),
        sa.CheckConstraint("version_no >= 1", name="ck_manuscript_version_no"),
    )


def downgrade() -> None:
    op.drop_table("manuscript_versions")
    op.drop_table("manuscripts")
