"""Cache successful paper summaries and coordinate generation.

Revision ID: 0038
Revises: 0037
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def _version_column() -> sa.Column:
    return sa.Column(
        "paper_version_id",
        sa.Uuid(),
        sa.ForeignKey("paper_versions.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "paper_summary_cache",
        sa.Column("key", sa.String(64), primary_key=True),
        _version_column(),
        sa.Column("answer", JSONB(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("input_tokens", sa.Integer()),
        sa.Column("output_tokens", sa.Integer()),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "paper_summary_leases",
        sa.Column("key", sa.String(64), primary_key=True),
        _version_column(),
        sa.Column("token", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    for table in ("paper_summary_cache", "paper_summary_leases"):
        op.create_index(f"ix_{table}_paper_version_id", table, ["paper_version_id"])


def downgrade() -> None:
    op.drop_table("paper_summary_leases")
    op.drop_table("paper_summary_cache")
