"""Append-only result attachments for externally executed experiments."""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "experiment_artifacts",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("run_id", sa.UUID(), sa.ForeignKey("experiment_runs.id"), nullable=False),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("size_bytes between 1 and 1048576", name="ck_experiment_artifact_size"),
    )
    op.create_index(
        "ix_experiment_artifacts_run_created",
        "experiment_artifacts",
        ["run_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("experiment_artifacts")
