"""Structured research questions and manually recorded falsifiable hypotheses."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def tracking_columns():
    return (
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade() -> None:
    op.create_table(
        "research_questions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("paper_ids", JSONB(), nullable=False),
        *tracking_columns(),
        sa.CheckConstraint("status in ('open','closed')", name="ck_research_question_status"),
    )
    op.create_index(
        "ix_research_questions_project_created",
        "research_questions",
        ["project_id", "created_at", "id"],
    )
    op.create_table(
        "research_hypotheses",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "question_id",
            sa.UUID(),
            sa.ForeignKey("research_questions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("falsification", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        *tracking_columns(),
        sa.CheckConstraint(
            "status in ('draft','pending','dropped')", name="ck_research_hypothesis_status"
        ),
    )
    op.create_index(
        "ix_research_hypotheses_question_created",
        "research_hypotheses",
        ["question_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("research_hypotheses")
    op.drop_table("research_questions")
