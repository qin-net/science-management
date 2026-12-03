"""Project-defined matrix dimensions and their cells.

Revision ID: 0043
Revises: 0042
"""

import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

FIXED = "('question','method','dataset','innovation','limitations')"


def upgrade() -> None:
    op.create_table(
        "matrix_dimensions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("normalized_name", sa.String(120), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(name) between 1 and 40", name="ck_matrix_dimension_name_length"
        ),
        sa.CheckConstraint("position >= 0", name="ck_matrix_dimension_position"),
        sa.CheckConstraint("version >= 1", name="ck_matrix_dimension_version"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "normalized_name", name="uq_matrix_dimensions_project_name"
        ),
    )
    op.create_index(
        "ix_matrix_dimensions_workspace_id", "matrix_dimensions", ["workspace_id"]
    )
    op.create_index("ix_matrix_dimensions_project_id", "matrix_dimensions", ["project_id"])
    op.create_index(
        "ix_matrix_dimensions_project_position",
        "matrix_dimensions",
        ["project_id", "position"],
    )

    # Fixed cells keep dimension_id NULL; custom cells use 'custom:<id>' + the FK.
    op.drop_constraint(
        "ck_matrix_cell_dimension", "literature_matrix_cells", type_="check"
    )
    op.alter_column(
        "literature_matrix_cells",
        "dimension",
        existing_type=sa.String(16),
        type_=sa.String(48),
        existing_nullable=False,
    )
    op.add_column(
        "literature_matrix_cells",
        sa.Column("dimension_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_matrix_cell_dimension",
        "literature_matrix_cells",
        "matrix_dimensions",
        ["dimension_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_literature_matrix_cells_dimension_id",
        "literature_matrix_cells",
        ["dimension_id"],
    )
    op.create_check_constraint(
        "ck_matrix_cell_dimension",
        "literature_matrix_cells",
        f"(dimension_id IS NULL AND dimension IN {FIXED}) OR "
        "(dimension_id IS NOT NULL AND dimension LIKE 'custom:%')",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_literature_matrix_cells_dimension_id", table_name="literature_matrix_cells"
    )
    op.drop_constraint(
        "ck_matrix_cell_dimension", "literature_matrix_cells", type_="check"
    )
    op.drop_constraint(
        "fk_matrix_cell_dimension", "literature_matrix_cells", type_="foreignkey"
    )
    # Custom cells cannot exist after the definitions and narrower CHECK are gone.
    op.execute("DELETE FROM literature_matrix_cells WHERE dimension_id IS NOT NULL")
    op.drop_column("literature_matrix_cells", "dimension_id")
    op.drop_table("matrix_dimensions")
    op.alter_column(
        "literature_matrix_cells",
        "dimension",
        existing_type=sa.String(48),
        type_=sa.String(16),
        existing_nullable=False,
    )
    op.create_check_constraint(
        "ck_matrix_cell_dimension",
        "literature_matrix_cells",
        f"dimension in {FIXED}",
    )
