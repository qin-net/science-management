"""Persist object deletion retries when a PDF version leaves the catalog."""

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "storage_cleanup",
        sa.Column("key", sa.String(255), primary_key=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_storage_cleanup_next_attempt_at", "storage_cleanup", ["next_attempt_at"])


def downgrade() -> None:
    op.drop_index("ix_storage_cleanup_next_attempt_at", table_name="storage_cleanup")
    op.drop_table("storage_cleanup")
