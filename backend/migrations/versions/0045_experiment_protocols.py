"""Versioned structured experiment protocols (LAB-04, LAB-05).

Revision ID: 0045
Revises: 0044
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "experiment_protocols",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("latest_version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("latest_version >= 1", name="ck_experiment_protocol_version"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name", name="uq_experiment_protocol_name"),
    )

    op.create_table(
        "experiment_protocol_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("protocol_id", sa.UUID(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content", JSONB(), nullable=False),
        sa.CheckConstraint("version_no >= 1", name="ck_experiment_protocol_version_no"),
        sa.ForeignKeyConstraint(
            ["protocol_id"], ["experiment_protocols.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "protocol_id", "version_no", name="uq_experiment_protocol_version_no"
        ),
    )
    op.create_index(
        "ix_experiment_protocol_versions_protocol",
        "experiment_protocol_versions",
        ["protocol_id", "version_no"],
    )


def downgrade() -> None:
    op.drop_table("experiment_protocol_versions")
    op.drop_table("experiment_protocols")
