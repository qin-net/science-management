"""Bounded hyper-parameter search, AutoML, active learning and budgets (LAB-14..17).

Revision ID: 0052
Revises: 0051
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lab_search_studies",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("engine", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.CheckConstraint("engine in ('optuna','fallback')", name="ck_lab_study_engine"),
        sa.CheckConstraint("status in ('ready','completed')", name="ck_lab_study_status"),
        sa.CheckConstraint(
            "char_length(name) between 1 and 200", name="ck_lab_study_name"
        ),
        sa.CheckConstraint("seed between 0 and 2147483647", name="ck_lab_study_seed"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_lab_search_studies_project_created",
        "lab_search_studies",
        ["project_id", "created_at", "id"],
    )

    op.create_table(
        "lab_search_spaces",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("study_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.CheckConstraint(
            "kind in ('numeric','enum','categorical')", name="ck_lab_space_kind"
        ),
        sa.CheckConstraint("position between 0 and 19", name="ck_lab_space_position"),
        sa.CheckConstraint(
            "char_length(name) between 1 and 80", name="ck_lab_space_name"
        ),
        sa.CheckConstraint("jsonb_typeof(config) = 'object'", name="ck_lab_space_config"),
        sa.ForeignKeyConstraint(["study_id"], ["lab_search_studies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("study_id", "name", name="uq_lab_space_name"),
        sa.UniqueConstraint("study_id", "position", name="uq_lab_space_position"),
    )

    op.create_table(
        "lab_search_objectives",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("study_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("metric_name", sa.String(80), nullable=False),
        sa.Column("unit", sa.String(40), nullable=False),
        sa.Column("direction", sa.String(9), nullable=False),
        sa.CheckConstraint(
            "direction in ('minimize','maximize')", name="ck_lab_objective_direction"
        ),
        sa.CheckConstraint("position between 0 and 3", name="ck_lab_objective_position"),
        sa.CheckConstraint(
            "char_length(name) between 1 and 80", name="ck_lab_objective_name"
        ),
        sa.CheckConstraint(
            "char_length(metric_name) between 1 and 80", name="ck_lab_objective_metric"
        ),
        sa.CheckConstraint("char_length(unit) <= 40", name="ck_lab_objective_unit"),
        sa.ForeignKeyConstraint(["study_id"], ["lab_search_studies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("study_id", "name", name="uq_lab_objective_name"),
        sa.UniqueConstraint("study_id", "position", name="uq_lab_objective_position"),
    )

    op.create_table(
        "lab_search_trials",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("study_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("params", JSONB(), nullable=False),
        sa.Column("readings", JSONB(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("tokens", sa.BigInteger(), nullable=False),
        sa.Column("gpu_seconds", sa.Float(), nullable=False),
        sa.CheckConstraint("number >= 1", name="ck_lab_trial_number"),
        sa.CheckConstraint(
            "status in ('completed','failed')", name="ck_lab_trial_status"
        ),
        sa.CheckConstraint(
            "source in ('injected','experiment_run')", name="ck_lab_trial_source"
        ),
        sa.CheckConstraint("duration_seconds >= 0", name="ck_lab_trial_duration"),
        sa.CheckConstraint("tokens >= 0", name="ck_lab_trial_tokens"),
        sa.CheckConstraint("gpu_seconds >= 0", name="ck_lab_trial_gpu"),
        sa.CheckConstraint(
            "char_length(failure_reason) <= 500", name="ck_lab_trial_failure"
        ),
        sa.CheckConstraint("jsonb_typeof(params) = 'object'", name="ck_lab_trial_params"),
        sa.CheckConstraint(
            "jsonb_typeof(readings) = 'object'", name="ck_lab_trial_readings"
        ),
        sa.ForeignKeyConstraint(["study_id"], ["lab_search_studies.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["experiment_runs.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("study_id", "number", name="uq_lab_trial_number"),
    )
    op.create_index(
        "ix_lab_search_trials_study_number",
        "lab_search_trials",
        ["study_id", "number"],
    )

    op.create_table(
        "lab_study_budgets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("study_id", sa.UUID(), nullable=False),
        sa.Column("max_trials", sa.Integer(), nullable=False),
        sa.Column("max_seconds", sa.Float(), nullable=True),
        sa.Column("max_tokens", sa.BigInteger(), nullable=True),
        sa.Column("max_gpu_seconds", sa.Float(), nullable=True),
        sa.Column("warning_ratio", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("max_trials between 1 and 1000", name="ck_lab_budget_trials"),
        sa.CheckConstraint(
            "max_seconds is null or (max_seconds > 0 and max_seconds <= 31536000)",
            name="ck_lab_budget_seconds",
        ),
        sa.CheckConstraint(
            "max_tokens is null or (max_tokens > 0 and max_tokens <= 1000000000000)",
            name="ck_lab_budget_tokens",
        ),
        sa.CheckConstraint(
            "max_gpu_seconds is null or "
            "(max_gpu_seconds > 0 and max_gpu_seconds <= 1000000000)",
            name="ck_lab_budget_gpu",
        ),
        sa.CheckConstraint(
            "warning_ratio > 0 and warning_ratio < 1", name="ck_lab_budget_warning"
        ),
        sa.ForeignKeyConstraint(["study_id"], ["lab_search_studies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("study_id", name="uq_lab_budget_study"),
    )

    op.create_table(
        "lab_budget_alerts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("study_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resource", sa.String(16), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("measured", sa.Float(), nullable=False),
        sa.Column("limit_value", sa.Float(), nullable=False),
        sa.Column("ratio", sa.Float(), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "resource in ('trials','seconds','tokens','gpu_seconds')",
            name="ck_lab_alert_resource",
        ),
        sa.CheckConstraint(
            "severity in ('warning','critical')", name="ck_lab_alert_severity"
        ),
        sa.CheckConstraint("measured >= 0", name="ck_lab_alert_measured"),
        sa.CheckConstraint("limit_value > 0", name="ck_lab_alert_limit"),
        sa.CheckConstraint("ratio >= 0", name="ck_lab_alert_ratio"),
        sa.ForeignKeyConstraint(["study_id"], ["lab_search_studies.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("study_id", "resource", "severity", name="uq_lab_alert_key"),
    )
    op.create_index(
        "ix_lab_budget_alerts_study_created",
        "lab_budget_alerts",
        ["study_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_table("lab_budget_alerts")
    op.drop_table("lab_study_budgets")
    op.drop_table("lab_search_trials")
    op.drop_table("lab_search_objectives")
    op.drop_table("lab_search_spaces")
    op.drop_table("lab_search_studies")
