"""Reserve one public literature search per analysis."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

TABLE = "analysis_checkpoints"
CONSTRAINT = "ck_analysis_checkpoint_external_reservation"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("public_keywords", sa.String(120)))
    op.add_column(TABLE, sa.Column("external_status", sa.String(32)))
    op.add_column(TABLE, sa.Column("external_deadline", sa.DateTime(timezone=True)))
    op.add_column(TABLE, sa.Column("external_leads", JSONB, nullable=False, server_default="[]"))
    op.create_check_constraint(
        CONSTRAINT,
        TABLE,
        "(external_status IS NOT DISTINCT FROM 'pending') = (external_deadline IS NOT NULL) "
        "AND (external_deadline IS NULL OR call_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    for column in ("external_leads", "external_deadline", "external_status", "public_keywords"):
        op.drop_column(TABLE, column)
