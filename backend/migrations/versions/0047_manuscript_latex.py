"""Versioned LaTeX source families (WRITE-03).

Revision ID: 0047
Revises: 0046
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "manuscript_latex",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "manuscript_id",
            sa.UUID(),
            nullable=False,
            unique=True,
        ),
        sa.Column("latest_version", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["manuscript_id"],
            ["manuscripts.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "manuscript_latex_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("manuscript_id", sa.UUID(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("template_id", sa.String(40), nullable=False),
        sa.Column("parameters", JSONB(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "version_no >= 1", name="ck_manuscript_latex_version_no"
        ),
        sa.CheckConstraint(
            "char_length(source) between 1 and 200000",
            name="ck_manuscript_latex_source_length",
        ),
        sa.CheckConstraint(
            "char_length(template_id) between 1 and 40",
            name="ck_manuscript_latex_template_length",
        ),
        sa.ForeignKeyConstraint(
            ["manuscript_id"],
            ["manuscripts.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "manuscript_id",
            "version_no",
            name="uq_manuscript_latex_version",
        ),
    )


def downgrade() -> None:
    op.drop_table("manuscript_latex_versions")
    op.drop_table("manuscript_latex")
