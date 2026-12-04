"""Browser Worker fetch records, screenshots and staged downloads (AUDIT-01).

Revision ID: 0058
Revises: 0057
"""

import sqlalchemy as sa
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "browser_fetches",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("requested_url", sa.String(2048), nullable=False),
        sa.Column("final_url", sa.String(2048), nullable=True),
        sa.Column("title", sa.String(500), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("text_truncated", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error_code", sa.String(48), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status in ('succeeded','failed')", name="ck_browser_fetch_status"
        ),
        sa.CheckConstraint(
            "char_length(requested_url) between 1 and 2048",
            name="ck_browser_fetch_requested_url",
        ),
        sa.CheckConstraint(
            "char_length(final_url) <= 2048", name="ck_browser_fetch_final_url"
        ),
        sa.CheckConstraint("char_length(title) <= 500", name="ck_browser_fetch_title"),
        sa.CheckConstraint("char_length(text) <= 100000", name="ck_browser_fetch_text"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_browser_fetches_workspace_id", "browser_fetches", ["workspace_id"]
    )
    op.create_index("ix_browser_fetches_project_id", "browser_fetches", ["project_id"])
    op.create_index(
        "ix_browser_fetches_project_created",
        "browser_fetches",
        ["project_id", "created_at", "id"],
    )
    op.create_index(
        "ix_browser_fetches_user_created",
        "browser_fetches",
        ["created_by", "created_at"],
    )

    op.create_table(
        "browser_artifacts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("fetch_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("filename", sa.String(255), nullable=True),
        sa.Column("media_type", sa.String(128), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(512), nullable=False),
        sa.Column("import_status", sa.String(16), nullable=True),
        sa.Column("paper_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind in ('screenshot','download')", name="ck_browser_artifact_kind"
        ),
        sa.CheckConstraint(
            "size_bytes between 1 and 10485760", name="ck_browser_artifact_size"
        ),
        sa.CheckConstraint(
            "char_length(storage_key) between 1 and 512", name="ck_browser_artifact_key"
        ),
        sa.CheckConstraint(
            "(kind = 'screenshot' AND import_status IS NULL) OR "
            "(kind = 'download' AND import_status IN ('staged','imported','rejected'))",
            name="ck_browser_artifact_import_status",
        ),
        sa.ForeignKeyConstraint(
            ["fetch_id"], ["browser_fetches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_browser_artifacts_fetch", "browser_artifacts", ["fetch_id", "created_at", "id"]
    )
    op.create_index(
        "ix_browser_artifacts_project", "browser_artifacts", ["project_id"]
    )


def downgrade() -> None:
    op.drop_table("browser_artifacts")
    op.drop_table("browser_fetches")
