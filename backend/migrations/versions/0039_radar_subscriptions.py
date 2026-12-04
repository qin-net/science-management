"""Schedule daily literature Radar samples for existing saved watches.

Revision ID: 0039
Revises: 0038
"""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "radar_subscriptions",
        sa.Column(
            "watch_id",
            sa.Uuid(),
            sa.ForeignKey("radar_watches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("timezone", sa.String(16), nullable=False),
        sa.Column("minute_of_day", sa.Integer(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_scheduled_at", sa.DateTime(timezone=True)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("last_state", sa.String(16)),
        sa.CheckConstraint("minute_of_day between 0 and 1439", name="ck_radar_subscription_minute"),
        sa.CheckConstraint(
            "timezone in ('UTC','Asia/Shanghai')", name="ck_radar_subscription_zone"
        ),
    )
    op.create_index("ix_radar_subscription_due", "radar_subscriptions", ["next_run_at"])
    op.create_index("ix_radar_subscription_lease", "radar_subscriptions", ["lease_until"])


def downgrade() -> None:
    op.drop_table("radar_subscriptions")
