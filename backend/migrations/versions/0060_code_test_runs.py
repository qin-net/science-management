"""Project test executions through the external Runner bridge (AUDIT-06 / code.test).

Revision ID: 0060
Revises: 0059
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "code_test_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("change_set_id", sa.UUID(), nullable=False),
        sa.Column("commit", sa.String(64), nullable=False),
        sa.Column("input_file_count", sa.Integer(), nullable=False),
        sa.Column("command_label", sa.String(32), nullable=False),
        sa.Column("command_text", sa.String(200), nullable=False),
        sa.Column("language", sa.String(32), nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("runner_name", sa.String(64), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("passed_count", sa.Integer(), nullable=True),
        sa.Column("failed_count", sa.Integer(), nullable=True),
        sa.Column("skipped_count", sa.Integer(), nullable=True),
        sa.Column("failed_cases", JSONB(), nullable=False),
        sa.Column("log", sa.Text(), nullable=True),
        sa.Column("log_truncated", sa.Boolean(), nullable=False),
        sa.Column("log_parsed", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("requested_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status in ('unavailable','running','succeeded','failed','timeout','error')",
            name="ck_code_test_run_status",
        ),
        sa.CheckConstraint(
            "timeout_seconds between 1 and 600", name="ck_code_test_run_timeout"
        ),
        sa.CheckConstraint(
            "input_file_count between 0 and 500", name="ck_code_test_run_file_count"
        ),
        sa.CheckConstraint(
            "exit_code is null or exit_code between -255 and 255",
            name="ck_code_test_run_exit_code",
        ),
        sa.CheckConstraint(
            "duration_ms is null or duration_ms >= 0", name="ck_code_test_run_duration"
        ),
        sa.CheckConstraint(
            "passed_count is null or passed_count >= 0",
            name="ck_code_test_run_passed",
        ),
        sa.CheckConstraint(
            "failed_count is null or failed_count >= 0",
            name="ck_code_test_run_failed",
        ),
        sa.CheckConstraint(
            "skipped_count is null or skipped_count >= 0",
            name="ck_code_test_run_skipped",
        ),
        sa.CheckConstraint(
            "char_length(commit) between 1 and 64", name="ck_code_test_run_commit"
        ),
        sa.CheckConstraint(
            "char_length(command_label) between 1 and 32",
            name="ck_code_test_run_label",
        ),
        sa.CheckConstraint(
            "char_length(command_text) between 1 and 200",
            name="ck_code_test_run_command",
        ),
        sa.CheckConstraint(
            "char_length(language) between 1 and 32", name="ck_code_test_run_language"
        ),
        sa.CheckConstraint(
            "error_message is null or char_length(error_message) <= 500",
            name="ck_code_test_run_message",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_code_test_runs_project_created",
        "code_test_runs",
        ["project_id", "created_at", "id"],
    )
    op.create_index(
        "ix_code_test_runs_project_change",
        "code_test_runs",
        ["project_id", "change_set_id"],
    )


def downgrade() -> None:
    op.drop_table("code_test_runs")
