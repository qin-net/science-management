"""Generated Presenton decks and project-scoped RAGFlow document mappings.

Revision ID: 0064
Revises: 0063
"""

import sqlalchemy as sa
from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generated_presentations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("template", sa.String(64), nullable=False),
        sa.Column("language", sa.String(64), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("slide_count", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(provider) between 1 and 32",
            name="ck_generated_presentation_provider",
        ),
        sa.CheckConstraint(
            "char_length(template) between 1 and 64",
            name="ck_generated_presentation_template",
        ),
        sa.CheckConstraint(
            "char_length(language) between 1 and 64",
            name="ck_generated_presentation_language",
        ),
        sa.CheckConstraint(
            "size_bytes between 1 and 52428800", name="ck_generated_presentation_size"
        ),
        sa.CheckConstraint(
            "slide_count between 1 and 60", name="ck_generated_presentation_slides"
        ),
        sa.CheckConstraint(
            "char_length(source_sha256) = 64", name="ck_generated_presentation_source"
        ),
        sa.CheckConstraint("char_length(sha256) = 64", name="ck_generated_presentation_sha"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_generated_presentations_project_created",
        "generated_presentations",
        ["project_id", "created_at", "id"],
    )

    op.create_table(
        "ragflow_documents",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("paper_id", sa.UUID(), nullable=False),
        sa.Column("paper_version_id", sa.UUID(), nullable=False),
        sa.Column("parse_job_id", sa.UUID(), nullable=False),
        sa.Column("block_id", sa.UUID(), nullable=False),
        sa.Column("dataset_id", sa.String(64), nullable=False),
        sa.Column("document_id", sa.String(64), nullable=False),
        sa.Column("document_name", sa.String(255), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("page_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status in ('parsed','failed')", name="ck_ragflow_document_status"
        ),
        sa.CheckConstraint(
            "char_length(content_sha256) = 64", name="ck_ragflow_document_sha"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["paper_version_id"], ["paper_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["parse_job_id"], ["jobs.id"]),
        sa.ForeignKeyConstraint(["block_id"], ["paper_blocks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "block_id", name="uq_ragflow_document_block"
        ),
    )
    op.create_index(
        "ix_ragflow_documents_project",
        "ragflow_documents",
        ["project_id", "created_at", "id"],
    )
    op.create_index("ix_ragflow_documents_document", "ragflow_documents", ["document_id"])


def downgrade() -> None:
    op.drop_index("ix_ragflow_documents_document", table_name="ragflow_documents")
    op.drop_index("ix_ragflow_documents_project", table_name="ragflow_documents")
    op.drop_table("ragflow_documents")
    op.drop_index(
        "ix_generated_presentations_project_created",
        table_name="generated_presentations",
    )
    op.drop_table("generated_presentations")
