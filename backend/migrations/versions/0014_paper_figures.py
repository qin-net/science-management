"""Record figures from the current successful parse of each paper version.

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("paper_versions", sa.Column("figures", JSONB(none_as_null=True), nullable=True))


def downgrade() -> None:
    op.drop_column("paper_versions", "figures")
