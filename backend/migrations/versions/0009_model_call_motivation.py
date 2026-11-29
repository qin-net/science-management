"""allow motivation calls in the model call ledger

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind", "model_calls", "kind in ('ask','summary','translate','motivation')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM model_calls WHERE kind = 'motivation'")
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind", "model_calls", "kind in ('ask','summary','translate')"
    )
