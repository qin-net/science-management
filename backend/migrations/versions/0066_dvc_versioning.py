"""Optional DVC pointer metadata on experiment datasets, artifacts and eval revisions.

Revision ID: 0066
Revises: 0065

Only nullable JSONB columns are added; nothing is backfilled. The files themselves live in
the configured local DVC repository (DVC_REPO_DIR), never in this database.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("experiment_input_versions", sa.Column("dvc_metadata", JSONB(), nullable=True))
    op.add_column("experiment_artifacts", sa.Column("dvc_metadata", JSONB(), nullable=True))
    op.add_column(
        "agent_eval_dataset_revisions", sa.Column("dvc_metadata", JSONB(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("agent_eval_dataset_revisions", "dvc_metadata")
    op.drop_column("experiment_artifacts", "dvc_metadata")
    op.drop_column("experiment_input_versions", "dvc_metadata")
