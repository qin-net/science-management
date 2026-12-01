"""Immutable dataset/environment metadata and optional run references."""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "experiment_input_versions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("version", sa.String(100), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64)),
        sa.UniqueConstraint(
            "project_id", "kind", "name", "version", name="uq_experiment_input_version"
        ),
        sa.CheckConstraint("kind in ('dataset','environment')", name="ck_experiment_input_kind"),
    )
    for name in ("dataset_input_id", "environment_input_id"):
        op.add_column("experiment_runs", sa.Column(name, sa.UUID()))
        op.create_foreign_key(
            f"fk_experiment_run_{name}",
            "experiment_runs",
            "experiment_input_versions",
            [name],
            ["id"],
        )


def downgrade() -> None:
    for name in ("dataset_input_id", "environment_input_id"):
        op.drop_constraint(f"fk_experiment_run_{name}", "experiment_runs", type_="foreignkey")
        op.drop_column("experiment_runs", name)
    op.drop_table("experiment_input_versions")
