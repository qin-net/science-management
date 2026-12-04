"""Project paper outcomes with an append-only status history (WRITE-16).

Revision ID: 0048
Revises: 0047
"""

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_outcomes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("venue", sa.Text(), nullable=False),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("manuscript_version_id", sa.UUID(), nullable=True),
        sa.Column("submitted_on", sa.Date(), nullable=True),
        sa.Column("revised_on", sa.Date(), nullable=True),
        sa.Column("accepted_on", sa.Date(), nullable=True),
        sa.Column("published_on", sa.Date(), nullable=True),
        sa.Column("doi", sa.Text(), nullable=True),
        sa.Column("code_url", sa.Text(), nullable=True),
        sa.Column("data_url", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("updated_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "stage in ('draft','submitted','under_review','revision',"
            "'accepted','published','withdrawn')",
            name="ck_project_outcome_stage",
        ),
        sa.CheckConstraint(
            "char_length(title) between 1 and 200",
            name="ck_project_outcome_title_length",
        ),
        sa.CheckConstraint(
            "char_length(venue) between 1 and 200",
            name="ck_project_outcome_venue_length",
        ),
        sa.CheckConstraint(
            "char_length(notes) between 0 and 2000",
            name="ck_project_outcome_notes_length",
        ),
        sa.CheckConstraint(
            "doi is null or (char_length(doi) between 5 and 255"
            " and doi ~ '^10\\.[0-9]{4,9}/\\S+$')",
            name="ck_project_outcome_doi",
        ),
        sa.CheckConstraint(
            "code_url is null or (char_length(code_url) between 8 and 500"
            " and code_url ~ '^https://\\S+$')",
            name="ck_project_outcome_code_url",
        ),
        sa.CheckConstraint(
            "data_url is null or (char_length(data_url) between 8 and 500"
            " and data_url ~ '^https://\\S+$')",
            name="ck_project_outcome_data_url",
        ),
        sa.CheckConstraint("version >= 1", name="ck_project_outcome_version"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["manuscript_version_id"], ["manuscript_versions.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_outcomes_workspace_id", "project_outcomes", ["workspace_id"]
    )
    op.create_index("ix_project_outcomes_project_id", "project_outcomes", ["project_id"])
    op.create_index(
        "ix_project_outcomes_project_updated",
        "project_outcomes",
        ["project_id", "updated_at", "id"],
    )
    op.create_index(
        "ix_project_outcomes_project_stage", "project_outcomes", ["project_id", "stage"]
    )

    op.create_table(
        "project_outcome_history",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("outcome_id", sa.UUID(), nullable=False),
        sa.Column("from_stage", sa.String(16), nullable=True),
        sa.Column("to_stage", sa.String(16), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "from_stage is null or from_stage in ('draft','submitted','under_review',"
            "'revision','accepted','published','withdrawn')",
            name="ck_project_outcome_history_from_stage",
        ),
        sa.CheckConstraint(
            "to_stage in ('draft','submitted','under_review','revision',"
            "'accepted','published','withdrawn')",
            name="ck_project_outcome_history_to_stage",
        ),
        sa.CheckConstraint(
            "reason is null or char_length(reason) between 1 and 1000",
            name="ck_project_outcome_history_reason",
        ),
        sa.ForeignKeyConstraint(
            ["outcome_id"], ["project_outcomes.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_outcome_history_outcome_created",
        "project_outcome_history",
        ["outcome_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("project_outcome_history")
    op.drop_table("project_outcomes")
