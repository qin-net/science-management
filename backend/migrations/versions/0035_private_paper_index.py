"""Versioned vector index over private paper blocks.

Revision ID: 0035
Revises: 0034
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "paper_indexes",
        sa.Column("parse_job_id", sa.Uuid(), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status in ('ready','retry','too_large')", name="ck_paper_index_status"),
        sa.ForeignKeyConstraint(["parse_job_id"], ["jobs.id"], ondelete="CASCADE"),
    )
    op.create_table(
        "paper_chunks",
        sa.Column("parse_job_id", sa.Uuid(), primary_key=True),
        sa.Column("block_id", sa.Uuid(), primary_key=True),
        sa.Column("start_char", sa.Integer(), primary_key=True),
        sa.Column("end_char", sa.Integer(), nullable=False),
        sa.Column("embedding", VECTOR(384), nullable=False),
        sa.CheckConstraint(
            "start_char >= 0 AND end_char > start_char", name="ck_paper_chunk_range"
        ),
        sa.ForeignKeyConstraint(["parse_job_id"], ["paper_indexes.parse_job_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["block_id"], ["paper_blocks.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_paper_chunks_block_id", "paper_chunks", ["block_id"])


def downgrade() -> None:
    op.drop_table("paper_chunks")
    op.drop_table("paper_indexes")
