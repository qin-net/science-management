"""plain-language search: the requests and what the model made of them

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind",
        "model_calls",
        "kind in ('ask','summary','translate','motivation','task_draft','search_plan')",
    )
    op.create_table(
        "search_plans",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("topic", sa.String(length=200), nullable=False),
        sa.Column("field", sa.String(length=200), nullable=False),
        sa.Column("year_from", sa.Integer(), nullable=True),
        sa.Column("year_to", sa.Integer(), nullable=True),
        sa.Column("keywords", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(query) between 1 and 500", name="ck_search_plan_query_length"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_search_plans_workspace_id", "search_plans", ["workspace_id"])
    op.create_index("ix_search_plans_project_id", "search_plans", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_search_plans_project_id", table_name="search_plans")
    op.drop_index("ix_search_plans_workspace_id", table_name="search_plans")
    op.drop_table("search_plans")
    op.execute("DELETE FROM model_calls WHERE kind = 'search_plan'")
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind",
        "model_calls",
        "kind in ('ask','summary','translate','motivation','task_draft')",
    )
