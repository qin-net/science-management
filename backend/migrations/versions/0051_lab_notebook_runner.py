"""Notebook versions, external runner requests and GPU resource records (LAB-08/09/11).

Revision ID: 0051
Revises: 0050
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notebooks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("current_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("char_length(name) between 1 and 200", name="ck_notebook_name_length"),
        sa.CheckConstraint(
            "char_length(description) <= 2000", name="ck_notebook_description_length"
        ),
        sa.CheckConstraint("current_version >= 1", name="ck_notebook_version"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name", name="uq_notebook_name"),
    )
    op.create_index("ix_notebooks_project_created", "notebooks", ["project_id", "created_at", "id"])

    op.create_table(
        "notebook_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("notebook_id", sa.UUID(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cells", JSONB(), nullable=False),
        sa.CheckConstraint("version_no >= 1", name="ck_notebook_version_no"),
        sa.CheckConstraint("jsonb_array_length(cells) <= 100", name="ck_notebook_cell_count"),
        sa.ForeignKeyConstraint(["notebook_id"], ["notebooks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("notebook_id", "version_no", name="uq_notebook_version_no"),
    )
    op.create_index("ix_notebook_versions_notebook", "notebook_versions", ["notebook_id", "version_no"])

    op.create_table(
        "notebook_executions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("notebook_id", sa.UUID(), nullable=False),
        sa.Column("version_id", sa.UUID(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("cell_id", sa.String(64), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("runner_name", sa.String(64), nullable=True),
        sa.Column("runner_job_id", sa.String(200), nullable=True),
        sa.Column("output", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("requested_by", sa.UUID(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status in ('unavailable','running','succeeded','failed')",
            name="ck_notebook_execution_status",
        ),
        sa.CheckConstraint("char_length(code) <= 20000", name="ck_notebook_execution_code"),
        sa.CheckConstraint(
            "char_length(error_message) <= 500", name="ck_notebook_execution_message"
        ),
        sa.CheckConstraint("version_no >= 1", name="ck_notebook_execution_version"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["notebook_id"], ["notebooks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["notebook_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_notebook_executions_notebook_time",
        "notebook_executions",
        ["notebook_id", "requested_at", "id"],
    )
    op.create_index(
        "ix_notebook_executions_project_time",
        "notebook_executions",
        ["project_id", "requested_at", "id"],
    )
    op.create_index("ix_notebook_executions_version", "notebook_executions", ["version_id"])

    op.create_table(
        "gpu_resources",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("gpu_model", sa.String(100), nullable=False),
        sa.Column("memory_gb", sa.Integer(), nullable=False),
        sa.Column("total_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("char_length(name) between 1 and 100", name="ck_gpu_resource_name"),
        sa.CheckConstraint(
            "char_length(gpu_model) between 1 and 100", name="ck_gpu_resource_model"
        ),
        sa.CheckConstraint("memory_gb between 1 and 1024", name="ck_gpu_resource_memory"),
        sa.CheckConstraint("total_count between 1 and 64", name="ck_gpu_resource_total"),
        sa.CheckConstraint("status in ('active','disabled')", name="ck_gpu_resource_status"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name", name="uq_gpu_resource_name"),
    )
    op.create_index("ix_gpu_resources_project_created", "gpu_resources", ["project_id", "created_at", "id"])

    op.create_table(
        "gpu_allocations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("resource_id", sa.UUID(), nullable=False),
        sa.Column("requested_by", sa.UUID(), nullable=False),
        sa.Column("gpu_count", sa.Integer(), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("purpose", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status in ('queued','granted','denied','cancelled','expired')",
            name="ck_gpu_allocation_status",
        ),
        sa.CheckConstraint("gpu_count between 1 and 64", name="ck_gpu_allocation_count"),
        sa.CheckConstraint(
            "duration_minutes between 1 and 1440", name="ck_gpu_allocation_duration"
        ),
        sa.CheckConstraint("char_length(purpose) <= 200", name="ck_gpu_allocation_purpose"),
        sa.CheckConstraint("char_length(reason) <= 500", name="ck_gpu_allocation_reason"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["resource_id"], ["gpu_resources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_gpu_allocations_project_time", "gpu_allocations", ["project_id", "created_at", "id"]
    )
    op.create_index(
        "ix_gpu_allocations_resource_status",
        "gpu_allocations",
        ["resource_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("gpu_allocations")
    op.drop_table("gpu_resources")
    op.drop_table("notebook_executions")
    op.drop_table("notebook_versions")
    op.drop_table("notebooks")
