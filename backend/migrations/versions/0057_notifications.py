"""Lightweight in-app notifications with a PostgreSQL outbox (AUDIT-08).

Revision ID: 0057
Revises: 0056
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notification_preferences",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "inapp_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column(
            "email_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("quiet_start_minute", sa.Integer(), nullable=True),
        sa.Column("quiet_end_minute", sa.Integer(), nullable=True),
        sa.Column(
            "timezone", sa.String(128), nullable=False, server_default=sa.text("'UTC'")
        ),
        sa.Column(
            "event_opt_outs", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("unsubscribed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "(quiet_start_minute IS NULL AND quiet_end_minute IS NULL) OR "
            "(quiet_start_minute IS NOT NULL AND quiet_end_minute IS NOT NULL)",
            name="ck_notification_quiet_both",
        ),
        sa.CheckConstraint(
            "quiet_start_minute IS NULL OR quiet_start_minute between 0 and 1439",
            name="ck_notification_quiet_start",
        ),
        sa.CheckConstraint(
            "quiet_end_minute IS NULL OR quiet_end_minute between 0 and 1439",
            name="ck_notification_quiet_end",
        ),
        sa.CheckConstraint(
            "quiet_start_minute IS NULL OR quiet_start_minute <> quiet_end_minute",
            name="ck_notification_quiet_order",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("user_id"),
    )

    op.create_table(
        "notification_outbox",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("recipient_id", sa.UUID(), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("event_id", sa.UUID(), nullable=True),
        sa.Column("object_type", sa.String(40), nullable=False),
        sa.Column("object_id", sa.UUID(), nullable=True),
        sa.Column("object_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("workspace_id", sa.UUID(), nullable=True),
        sa.Column("project_id", sa.UUID(), nullable=True),
        sa.Column("dedupe_key", sa.String(240), nullable=False),
        sa.Column("title", sa.String(200), nullable=False, server_default=""),
        sa.Column("body", sa.String(1000), nullable=False, server_default=""),
        sa.Column(
            "status", sa.String(16), nullable=False, server_default=sa.text("'pending'")
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(200), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("channel in ('inapp','email')", name="ck_notification_channel"),
        sa.CheckConstraint(
            "status in ('pending','sent','failed','suppressed','read')",
            name="ck_notification_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_notification_attempts"),
        sa.CheckConstraint("object_version >= 0", name="ck_notification_object_version"),
        sa.CheckConstraint(
            "char_length(title) <= 200", name="ck_notification_title_length"
        ),
        sa.CheckConstraint(
            "char_length(body) <= 1000", name="ck_notification_body_length"
        ),
        sa.CheckConstraint(
            "char_length(dedupe_key) between 1 and 240", name="ck_notification_key"
        ),
        sa.ForeignKeyConstraint(["recipient_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "recipient_id", "dedupe_key", name="uq_notification_dedupe"
        ),
    )
    op.create_index(
        "ix_notification_outbox_recipient_id", "notification_outbox", ["recipient_id"]
    )
    op.create_index(
        "ix_notification_outbox_recipient",
        "notification_outbox",
        ["recipient_id", "created_at", "id"],
    )
    op.create_index(
        "ix_notification_outbox_due", "notification_outbox", ["status", "retry_at"]
    )


def downgrade() -> None:
    op.drop_table("notification_outbox")
    op.drop_table("notification_preferences")
