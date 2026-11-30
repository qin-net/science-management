"""Fixed-dimension, evidence-linked literature matrix cells."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "literature_matrix_cells",
        sa.Column(
            "paper_id", sa.UUID(), sa.ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("dimension", sa.String(16), primary_key=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source", JSONB(none_as_null=True)),
        sa.CheckConstraint(
            "dimension in ('question','method','dataset','innovation','limitations')",
            name="ck_matrix_cell_dimension",
        ),
        sa.CheckConstraint("version >= 1", name="ck_matrix_cell_version"),
    )


def downgrade() -> None:
    op.drop_table("literature_matrix_cells")
