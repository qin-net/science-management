"""Validated project.update writes, policy and confirmation proposals (AUDIT-07).

Revision ID: 0059
Revises: 0058
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_update_settings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("summary", sa.Text(), server_default="", nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "update_policy", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("updated_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(summary) <= 2000", name="ck_project_update_settings_summary"
        ),
        sa.CheckConstraint(
            "char_length(description) <= 20000",
            name="ck_project_update_settings_description",
        ),
        sa.CheckConstraint("version >= 1", name="ck_project_update_settings_version"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", name="uq_project_update_settings_project"),
    )
    op.create_index(
        "ix_project_update_settings_project_id", "project_update_settings", ["project_id"]
    )

    op.create_table(
        "project_update_proposals",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("proposed_fields", JSONB(), nullable=False),
        sa.Column("evidence", JSONB(), nullable=False),
        sa.Column("source_event_id", sa.UUID(), nullable=True),
        sa.Column("requested_by", sa.UUID(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.UUID(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("result", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action in ('update_summary','refresh_statistics','create_tasks','update_goal',"
            "'start_paid_experiment','widen_sharing','archive_project','delete_project')",
            name="ck_project_update_proposal_action",
        ),
        sa.CheckConstraint(
            "status in ('pending_confirmation','confirmed','rejected','expired')",
            name="ck_project_update_proposal_status",
        ),
        sa.CheckConstraint(
            "decision_reason is null or char_length(decision_reason) between 1 and 1000",
            name="ck_project_update_proposal_reason",
        ),
        sa.CheckConstraint(
            "expires_at > created_at", name="ck_project_update_proposal_expiry"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_update_proposals_workspace_id",
        "project_update_proposals",
        ["workspace_id"],
    )
    op.create_index(
        "ix_project_update_proposals_project_id", "project_update_proposals", ["project_id"]
    )
    op.create_index(
        "ix_project_update_proposals_project_status",
        "project_update_proposals",
        ["project_id", "status", "created_at", "id"],
    )

    op.create_table(
        "project_update_task_requests",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(120), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(idempotency_key) between 8 and 120",
            name="ck_project_update_task_request_key_length",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "idempotency_key", name="uq_project_update_task_request_key"
        ),
    )
    op.create_index(
        "ix_project_update_task_requests_project_id",
        "project_update_task_requests",
        ["project_id"],
    )
    op.create_index(
        "ix_project_update_task_requests_task_id",
        "project_update_task_requests",
        ["task_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_project_update_task_requests_task_id",
        table_name="project_update_task_requests",
    )
    op.drop_index(
        "ix_project_update_task_requests_project_id",
        table_name="project_update_task_requests",
    )
    op.drop_table("project_update_task_requests")

    op.drop_index(
        "ix_project_update_proposals_project_status",
        table_name="project_update_proposals",
    )
    op.drop_index(
        "ix_project_update_proposals_project_id", table_name="project_update_proposals"
    )
    op.drop_index(
        "ix_project_update_proposals_workspace_id", table_name="project_update_proposals"
    )
    op.drop_table("project_update_proposals")

    op.drop_index(
        "ix_project_update_settings_project_id", table_name="project_update_settings"
    )
    op.drop_table("project_update_settings")
