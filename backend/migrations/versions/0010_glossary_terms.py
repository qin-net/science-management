"""project glossary, and the wording each translation was made with

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "glossary_terms",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("source", sa.String(length=200), nullable=False),
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.Column("target", sa.String(length=200), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("language in ('zh','en')", name="ck_glossary_language"),
        sa.CheckConstraint(
            "char_length(source) between 1 and 200", name="ck_glossary_source_length"
        ),
        sa.CheckConstraint(
            "char_length(target) between 1 and 200", name="ck_glossary_target_length"
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "language", "source_key", name="uq_glossary_project_language_source"
        ),
    )
    op.create_index("ix_glossary_terms_workspace_id", "glossary_terms", ["workspace_id"])
    op.create_index("ix_glossary_terms_project_id", "glossary_terms", ["project_id"])
    op.add_column(
        "block_translations",
        sa.Column("glossary_key", sa.String(length=64), server_default="", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("block_translations", "glossary_key")
    op.drop_index("ix_glossary_terms_project_id", table_name="glossary_terms")
    op.drop_index("ix_glossary_terms_workspace_id", table_name="glossary_terms")
    op.drop_table("glossary_terms")
