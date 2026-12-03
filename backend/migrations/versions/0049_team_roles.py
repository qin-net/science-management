"""Workspace research roles, explicit capabilities and shared literature views.

TEAM-02/TEAM-03. Legacy rows are backfilled so the old owner/admin/member/viewer
semantics are preserved exactly:
    owner/admin -> all capabilities
    member      -> view, edit, run
    viewer      -> view

Revision ID: 0049
Revises: 0048
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspace_members",
        sa.Column(
            "research_role",
            sa.String(16),
            nullable=False,
            server_default="student",
        ),
    )
    op.add_column(
        "workspace_members",
        sa.Column(
            "capabilities",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[\"view\"]'::jsonb"),
        ),
    )
    op.add_column(
        "workspace_members",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )

    # Backfill before dropping the server defaults, so every legacy row keeps its rank.
    op.execute(
        """
        UPDATE workspace_members
        SET research_role = CASE role
            WHEN 'owner' THEN 'owner'
            WHEN 'admin' THEN 'admin'
            ELSE 'student'
        END
        """
    )
    op.execute(
        """
        UPDATE workspace_members
        SET capabilities = CASE role
            WHEN 'owner' THEN '["view", "edit", "run", "share", "manage"]'::jsonb
            WHEN 'admin' THEN '["view", "edit", "run", "share", "manage"]'::jsonb
            WHEN 'member' THEN '["view", "edit", "run"]'::jsonb
            ELSE '["view"]'::jsonb
        END
        """
    )
    op.alter_column("workspace_members", "research_role", server_default=None)
    op.alter_column("workspace_members", "capabilities", server_default=None)

    op.create_check_constraint(
        "ck_member_research_role",
        "workspace_members",
        "research_role in ('student','advisor','admin','owner','external')",
    )
    op.create_check_constraint(
        "ck_member_capabilities",
        "workspace_members",
        "capabilities <@ '[\"view\", \"edit\", \"run\", \"share\", \"manage\"]'::jsonb",
    )
    op.create_check_constraint(
        "ck_member_external_expiry",
        "workspace_members",
        "research_role <> 'external' OR expires_at IS NOT NULL",
    )

    op.create_table(
        "shared_literature_lists",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(name) between 1 and 200",
            name="ck_shared_literature_name",
        ),
        sa.CheckConstraint(
            "char_length(description) <= 5000",
            name="ck_shared_literature_description",
        ),
        sa.CheckConstraint("version >= 1", name="ck_shared_literature_version"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "name", name="uq_shared_literature_name"),
    )
    op.create_index(
        "ix_shared_literature_lists_workspace_id",
        "shared_literature_lists",
        ["workspace_id"],
    )

    op.create_table(
        "shared_literature_items",
        sa.Column("list_id", sa.UUID(), nullable=False),
        sa.Column("paper_id", sa.UUID(), nullable=False),
        sa.Column("added_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["list_id"], ["shared_literature_lists.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["added_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("list_id", "paper_id"),
    )
    op.create_index(
        "ix_shared_literature_items_list_created",
        "shared_literature_items",
        ["list_id", "created_at", "paper_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_shared_literature_items_list_created", table_name="shared_literature_items"
    )
    op.drop_table("shared_literature_items")
    op.drop_index(
        "ix_shared_literature_lists_workspace_id", table_name="shared_literature_lists"
    )
    op.drop_table("shared_literature_lists")
    op.drop_constraint("ck_member_external_expiry", "workspace_members", type_="check")
    op.drop_constraint("ck_member_capabilities", "workspace_members", type_="check")
    op.drop_constraint("ck_member_research_role", "workspace_members", type_="check")
    op.drop_column("workspace_members", "expires_at")
    op.drop_column("workspace_members", "capabilities")
    op.drop_column("workspace_members", "research_role")
