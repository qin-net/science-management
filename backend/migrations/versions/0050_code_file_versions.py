"""Immutable, versioned code file snapshots for the project code workspace (LAB-06/07/10).

Revision ID: 0050
Revises: 0049
"""

import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "code_file_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("path", sa.String(length=300), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("change_set_id", sa.UUID(), nullable=False),
        sa.Column("message", sa.String(length=200), nullable=False),
        sa.Column("source_url", sa.String(length=2000), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version >= 1", name="ck_code_file_version_number"),
        sa.CheckConstraint(
            "char_length(path) between 1 and 300", name="ck_code_file_version_path_length"
        ),
        sa.CheckConstraint(
            "char_length(content) <= 200000", name="ck_code_file_version_content_length"
        ),
        sa.CheckConstraint(
            "size_bytes between 0 and 800000", name="ck_code_file_version_size"
        ),
        sa.CheckConstraint(
            "char_length(message) <= 200", name="ck_code_file_version_message_length"
        ),
        sa.CheckConstraint(
            "char_length(source_url) <= 2000", name="ck_code_file_version_source_length"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "path", "version", name="uq_code_file_version_path_version"
        ),
    )
    op.create_index(
        "ix_code_file_versions_project_path",
        "code_file_versions",
        ["project_id", "path", "version"],
    )
    op.create_index(
        "ix_code_file_versions_project_change",
        "code_file_versions",
        ["project_id", "change_set_id"],
    )
    op.create_index(
        "ix_code_file_versions_project_created",
        "code_file_versions",
        ["project_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("code_file_versions")
