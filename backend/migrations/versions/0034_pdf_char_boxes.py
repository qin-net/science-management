"""Store optional character ink boxes for PDF selections.

Revision ID: 0034
Revises: 0033
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("paper_blocks", sa.Column("char_boxes", JSONB(none_as_null=True), nullable=True))


def downgrade() -> None:
    op.drop_column("paper_blocks", "char_boxes")
