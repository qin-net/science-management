"""Record the display format of each note without rewriting its body.

Revision ID: 0040
Revises: 0039
"""

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notes", sa.Column("body_format", sa.String(8), server_default="plain", nullable=False)
    )
    op.create_check_constraint(
        "ck_note_body_format", "notes", "body_format in ('plain','markdown')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_note_body_format", "notes", type_="check")
    op.drop_column("notes", "body_format")
