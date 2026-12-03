"""Persist timezone, recurrence rules and effective meeting occurrences.

Revision ID: 0041
Revises: 0040
"""

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("meetings", sa.Column("timezone", sa.String(128)))
    op.add_column("meetings", sa.Column("repeat_weeks", sa.Integer()))
    op.add_column("meetings", sa.Column("repeat_until", sa.Date()))
    op.add_column("meetings", sa.Column("duration_minutes", sa.Integer()))
    op.add_column("meetings", sa.Column("cancelled_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        "ck_meeting_recurrence", "meetings",
        "(repeat_weeks IS NULL AND repeat_until IS NULL) OR "
        "(repeat_weeks IS NOT NULL AND repeat_weeks IN (1, 2) AND "
        "repeat_until IS NOT NULL AND timezone IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_meeting_duration", "meetings", "duration_minutes BETWEEN 1 AND 1440",
    )
    op.create_table(
        "meeting_occurrences",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("meeting_id", sa.Uuid(), sa.ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("original_starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(10), nullable=False),
        sa.CheckConstraint("state IN ('scheduled', 'cancelled', 'replaced')", name="ck_occurrence_state"),
    )
    op.create_index(
        "ix_meeting_occurrences_active_start", "meeting_occurrences", ["meeting_id", "starts_at"],
        unique=True, postgresql_where=sa.text("state = 'scheduled'"),
    )
    op.create_index(
        "ix_meeting_occurrences_original", "meeting_occurrences", ["meeting_id", "original_starts_at"],
        unique=True, postgresql_where=sa.text("state != 'replaced'"),
    )
    op.create_index("ix_meeting_occurrences_meeting_id", "meeting_occurrences", ["meeting_id"])


def downgrade() -> None:
    op.drop_table("meeting_occurrences")
    op.drop_constraint("ck_meeting_duration", "meetings", type_="check")
    op.drop_constraint("ck_meeting_recurrence", "meetings", type_="check")
    for column in ("cancelled_at", "duration_minutes", "repeat_until", "repeat_weeks", "timezone"):
        op.drop_column("meetings", column)
