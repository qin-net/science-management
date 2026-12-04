"""Versioned agent evaluation datasets, explicit results and deterministic reports (AUDIT-09).

Revision ID: 0061
Revises: 0060
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_eval_datasets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("task_kind", sa.String(32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("latest_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "task_kind in ('retrieval_qa','matrix_writing','experiment_repro',"
            "'ppt_meeting','agent_flow')",
            name="ck_agent_eval_dataset_kind",
        ),
        sa.CheckConstraint(
            "char_length(name) between 1 and 200", name="ck_agent_eval_dataset_name"
        ),
        sa.CheckConstraint("latest_revision >= 1", name="ck_agent_eval_dataset_revision"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name", name="uq_agent_eval_dataset_name"),
    )
    op.create_index(
        "ix_agent_eval_datasets_project_created",
        "agent_eval_datasets",
        ["project_id", "created_at", "id"],
    )

    op.create_table(
        "agent_eval_dataset_revisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("dataset_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("case_count", sa.Integer(), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("revision_no >= 1", name="ck_agent_eval_revision_no"),
        sa.CheckConstraint("case_count between 1 and 100", name="ck_agent_eval_revision_count"),
        sa.CheckConstraint(
            "char_length(input_sha256) = 64", name="ck_agent_eval_revision_sha"
        ),
        sa.CheckConstraint(
            "note is null or char_length(note) <= 500", name="ck_agent_eval_revision_note"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["agent_eval_datasets.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dataset_id", "revision_no", name="uq_agent_eval_revision_no"),
    )
    op.create_index(
        "ix_agent_eval_revisions_dataset_created",
        "agent_eval_dataset_revisions",
        ["dataset_id", "created_at", "id"],
    )

    op.create_table(
        "agent_eval_cases",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("revision_id", sa.UUID(), nullable=False),
        sa.Column("case_key", sa.String(64), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("task_kind", sa.String(32), nullable=False),
        sa.Column("input", JSONB(), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("expected_evidence", JSONB(), nullable=False),
        sa.Column("expected_numbers", JSONB(), nullable=False),
        sa.Column("expected_fields", JSONB(), nullable=False),
        sa.Column("limits", JSONB(), nullable=False),
        sa.Column("no_answer", sa.Boolean(), nullable=False),
        sa.CheckConstraint("position between 0 and 99", name="ck_agent_eval_case_position"),
        sa.CheckConstraint(
            "char_length(case_key) between 1 and 64", name="ck_agent_eval_case_key"
        ),
        sa.CheckConstraint(
            "char_length(input_sha256) = 64", name="ck_agent_eval_case_sha"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["agent_eval_dataset_revisions.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("revision_id", "case_key", name="uq_agent_eval_case_key"),
        sa.UniqueConstraint("revision_id", "position", name="uq_agent_eval_case_position"),
    )
    op.create_index(
        "ix_agent_eval_cases_revision_position",
        "agent_eval_cases",
        ["revision_id", "position"],
    )

    op.create_table(
        "agent_eval_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("dataset_id", sa.UUID(), nullable=False),
        sa.Column("revision_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("model_name", sa.String(200), nullable=False),
        sa.Column("prompt_version", sa.String(100), nullable=False),
        sa.Column("graph_version", sa.String(100), nullable=False),
        sa.Column("tool_versions", JSONB(), nullable=False),
        sa.Column("optimization_steps", JSONB(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status in ('running','completed','failed','unavailable')",
            name="ck_agent_eval_run_status",
        ),
        sa.CheckConstraint("sample_count between 1 and 100", name="ck_agent_eval_run_sample"),
        sa.CheckConstraint(
            "char_length(model_name) between 1 and 200", name="ck_agent_eval_run_model"
        ),
        sa.CheckConstraint(
            "char_length(prompt_version) between 1 and 100",
            name="ck_agent_eval_run_prompt",
        ),
        sa.CheckConstraint(
            "char_length(graph_version) between 1 and 100",
            name="ck_agent_eval_run_graph",
        ),
        sa.CheckConstraint(
            "char_length(input_sha256) = 64", name="ck_agent_eval_run_sha"
        ),
        sa.CheckConstraint(
            "error_message is null or char_length(error_message) <= 500",
            name="ck_agent_eval_run_message",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["dataset_id"], ["agent_eval_datasets.id"]),
        sa.ForeignKeyConstraint(
            ["revision_id"], ["agent_eval_dataset_revisions.id"]
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_agent_eval_runs_project_created",
        "agent_eval_runs",
        ["project_id", "created_at", "id"],
    )
    op.create_index("ix_agent_eval_runs_revision", "agent_eval_runs", ["revision_id"])

    op.create_table(
        "agent_eval_results",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("case_id", sa.UUID(), nullable=False),
        sa.Column("case_key", sa.String(64), nullable=False),
        sa.Column("submitted_by", sa.UUID(), nullable=False),
        sa.Column("observed_output", sa.Text(), nullable=False),
        sa.Column("citations", JSONB(), nullable=False),
        sa.Column("numbers", JSONB(), nullable=False),
        sa.Column("fields", JSONB(), nullable=False),
        sa.Column("artifacts", JSONB(), nullable=False),
        sa.Column("no_answer_claimed", sa.Boolean(), nullable=False),
        sa.Column("completed", sa.Boolean(), nullable=False),
        sa.Column("tool_calls", sa.Integer(), nullable=False),
        sa.Column("tool_errors", sa.Integer(), nullable=False),
        sa.Column("retries", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("tokens", sa.BigInteger(), nullable=False),
        sa.Column("cost", sa.Float(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(case_key) between 1 and 64", name="ck_agent_eval_result_key"
        ),
        sa.CheckConstraint(
            "char_length(payload_sha256) = 64", name="ck_agent_eval_result_sha"
        ),
        sa.CheckConstraint("tool_calls >= 0", name="ck_agent_eval_result_calls"),
        sa.CheckConstraint("tool_errors >= 0", name="ck_agent_eval_result_errors"),
        sa.CheckConstraint("retries >= 0", name="ck_agent_eval_result_retries"),
        sa.CheckConstraint("latency_ms >= 0", name="ck_agent_eval_result_latency"),
        sa.CheckConstraint("tokens >= 0", name="ck_agent_eval_result_tokens"),
        sa.CheckConstraint("cost >= 0", name="ck_agent_eval_result_cost"),
        sa.CheckConstraint(
            "char_length(observed_output) <= 20000",
            name="ck_agent_eval_result_output",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["agent_eval_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["case_id"], ["agent_eval_cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["submitted_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "case_key", name="uq_agent_eval_result_case"),
    )
    op.create_index(
        "ix_agent_eval_results_run_created",
        "agent_eval_results",
        ["run_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("agent_eval_results")
    op.drop_table("agent_eval_runs")
    op.drop_table("agent_eval_cases")
    op.drop_table("agent_eval_dataset_revisions")
    op.drop_table("agent_eval_datasets")
