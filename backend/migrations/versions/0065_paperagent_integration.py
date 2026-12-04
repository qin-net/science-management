"""External PaperAgent autonomous-research runs and verified output imports.

Revision ID: 0065
Revises: 0064

PaperAgent is a separately deployed service pinned to upstream commit
275ef880dcd9da68d0e10afca629cadbed3219c8. Its upstream project has no LICENSE; the project
owner authorized external use only. No upstream source is stored in this repository.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "paperagent_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("external_work_id", sa.String(128), nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("manuscript_question_id", sa.UUID(), nullable=True),
        sa.Column("task_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("upstream_commit", sa.String(64), nullable=False),
        sa.Column(
            "attachments",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status in ('starting','created','running','paused','completed','failed',"
            "'unavailable')",
            name="ck_paperagent_run_status",
        ),
        sa.CheckConstraint("char_length(title) between 1 and 200", name="ck_paperagent_run_title"),
        sa.CheckConstraint(
            "char_length(question) between 1 and 20000", name="ck_paperagent_run_question"
        ),
        sa.CheckConstraint(
            "external_work_id is null or char_length(external_work_id) between 1 and 128",
            name="ck_paperagent_run_work_id",
        ),
        sa.CheckConstraint("char_length(upstream_commit) = 40", name="ck_paperagent_run_commit"),
        sa.CheckConstraint(
            "error_code is null or char_length(error_code) <= 64",
            name="ck_paperagent_run_error_code",
        ),
        sa.CheckConstraint(
            "error_message is null or char_length(error_message) <= 500",
            name="ck_paperagent_run_error_message",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["manuscript_question_id"], ["research_questions.id"]),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_paperagent_runs_project_created",
        "paperagent_runs",
        ["project_id", "created_at", "id"],
    )
    op.create_index(
        "ix_paperagent_runs_project_status", "paperagent_runs", ["project_id", "status"]
    )

    op.create_table(
        "paperagent_outputs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("imported_by", sa.UUID(), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("path", sa.String(500), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("source_modified_at", sa.Float(), nullable=True),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind in ('file','paper')", name="ck_paperagent_output_kind"),
        sa.CheckConstraint(
            "char_length(filename) between 1 and 255",
            name="ck_paperagent_output_filename",
        ),
        sa.CheckConstraint(
            "char_length(path) between 1 and 500",
            name="ck_paperagent_output_path_length",
        ),
        sa.CheckConstraint("char_length(sha256) = 64", name="ck_paperagent_output_sha"),
        sa.CheckConstraint("size_bytes between 0 and 104857600", name="ck_paperagent_output_size"),
        sa.ForeignKeyConstraint(["run_id"], ["paperagent_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["imported_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "path", name="uq_paperagent_output_path"),
    )
    op.create_index(
        "ix_paperagent_outputs_run_created",
        "paperagent_outputs",
        ["run_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_paperagent_outputs_run_created", table_name="paperagent_outputs")
    op.drop_table("paperagent_outputs")
    op.drop_index("ix_paperagent_runs_project_status", table_name="paperagent_runs")
    op.drop_index("ix_paperagent_runs_project_created", table_name="paperagent_runs")
    op.drop_table("paperagent_runs")
