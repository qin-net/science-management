"""Agent executions, source evidence snapshots and immutable artifact versions.

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_executions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("task_id", sa.UUID(), sa.ForeignKey("tasks.id", ondelete="SET NULL")),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("workflow", sa.String(100), nullable=False),
        sa.Column("workflow_version", sa.String(64), nullable=False),
        sa.Column("agent_role", sa.String(64), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("step_budget", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status in ('queued','running','succeeded','failed','cancelled')",
            name="ck_agent_execution_status",
        ),
        sa.CheckConstraint("step_budget between 1 and 100", name="ck_agent_execution_step_budget"),
    )
    op.create_index(
        "ix_agent_executions_project_created",
        "agent_executions",
        ["project_id", "created_at", "id"],
    )
    op.create_table(
        "research_evidence",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("execution_id", sa.UUID(), sa.ForeignKey("agent_executions.id"), nullable=False),
        sa.Column("paper_id", sa.UUID(), nullable=False),
        sa.Column("paper_version_id", sa.UUID(), nullable=False),
        sa.Column("parse_job_id", sa.UUID(), nullable=False),
        sa.Column("block_id", sa.UUID(), nullable=False),
        sa.Column("page_no", sa.Integer(), nullable=False),
        sa.Column("bbox", JSONB(none_as_null=True)),
        sa.Column("content_hash", sa.String(71), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "execution_id", "block_id", name="uq_research_evidence_execution_block"
        ),
        sa.CheckConstraint("page_no >= 1", name="ck_research_evidence_page"),
    )
    op.create_table(
        "artifact_versions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("execution_id", sa.UUID(), sa.ForeignKey("agent_executions.id"), nullable=False),
        sa.Column("artifact_id", sa.UUID(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("media_type", sa.String(32), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "execution_id", "artifact_id", "version_no", name="uq_artifact_execution_version"
        ),
        sa.CheckConstraint("version_no >= 1", name="ck_artifact_version_no"),
        sa.CheckConstraint(
            "media_type in ('text/plain','text/markdown')", name="ck_artifact_media_type"
        ),
        sa.CheckConstraint(
            "octet_length(content) between 1 and 131072", name="ck_artifact_content_size"
        ),
    )


def downgrade() -> None:
    op.drop_table("artifact_versions")
    op.drop_table("research_evidence")
    op.drop_index("ix_agent_executions_project_created", table_name="agent_executions")
    op.drop_table("agent_executions")
