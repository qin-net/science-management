"""Project-scoped experiment flow DAG versions, validation and run records (LAB-18/19/20/22).

Revision ID: 0053
Revises: 0052
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "experiment_flow_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("node_count", sa.Integer(), nullable=False),
        sa.Column("edge_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("version >= 1", name="ck_experiment_flow_version_number"),
        sa.CheckConstraint(
            "char_length(title) between 1 and 200",
            name="ck_experiment_flow_version_title",
        ),
        sa.CheckConstraint(
            "node_count between 1 and 30", name="ck_experiment_flow_version_nodes"
        ),
        sa.CheckConstraint(
            "edge_count between 0 and 60", name="ck_experiment_flow_version_edges"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "version", name="uq_experiment_flow_version"),
    )
    op.create_index(
        "ix_experiment_flow_versions_project_version",
        "experiment_flow_versions",
        ["project_id", "version"],
    )

    op.create_table(
        "experiment_flow_nodes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("flow_version_id", sa.UUID(), nullable=False),
        sa.Column("node_key", sa.String(64), nullable=False),
        sa.Column("node_type", sa.String(16), nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("params", JSONB(), nullable=False),
        sa.Column("input_ports", JSONB(), nullable=False),
        sa.Column("output_ports", JSONB(), nullable=False),
        sa.Column("position", JSONB(), nullable=False),
        sa.CheckConstraint(
            "node_type in ('dataset','preprocess','train','evaluate','statistics','chart')",
            name="ck_experiment_flow_node_type",
        ),
        sa.CheckConstraint(
            "char_length(node_key) between 1 and 64",
            name="ck_experiment_flow_node_key",
        ),
        sa.CheckConstraint(
            "char_length(label) between 1 and 200", name="ck_experiment_flow_node_label"
        ),
        sa.CheckConstraint(
            "octet_length(params::text) <= 16384", name="ck_experiment_flow_node_params"
        ),
        sa.CheckConstraint(
            "octet_length(input_ports::text) <= 8192",
            name="ck_experiment_flow_node_inputs",
        ),
        sa.CheckConstraint(
            "octet_length(output_ports::text) <= 8192",
            name="ck_experiment_flow_node_outputs",
        ),
        sa.CheckConstraint(
            "octet_length(position::text) <= 256", name="ck_experiment_flow_node_position"
        ),
        sa.ForeignKeyConstraint(
            ["flow_version_id"], ["experiment_flow_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "flow_version_id", "node_key", name="uq_experiment_flow_node_key"
        ),
    )

    op.create_table(
        "experiment_flow_edges",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("flow_version_id", sa.UUID(), nullable=False),
        sa.Column("source_node_key", sa.String(64), nullable=False),
        sa.Column("source_port", sa.String(40), nullable=False),
        sa.Column("target_node_key", sa.String(64), nullable=False),
        sa.Column("target_port", sa.String(40), nullable=False),
        sa.CheckConstraint(
            "source_node_key <> target_node_key", name="ck_experiment_flow_edge_loop"
        ),
        sa.CheckConstraint(
            "char_length(source_port) between 1 and 40",
            name="ck_experiment_flow_edge_source_port",
        ),
        sa.CheckConstraint(
            "char_length(target_port) between 1 and 40",
            name="ck_experiment_flow_edge_target_port",
        ),
        sa.ForeignKeyConstraint(
            ["flow_version_id"], ["experiment_flow_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "flow_version_id",
            "source_node_key",
            "source_port",
            "target_node_key",
            "target_port",
            name="uq_experiment_flow_edge",
        ),
    )

    op.create_table(
        "experiment_flow_validations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("flow_version_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid", sa.Boolean(), nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("errors", JSONB(), nullable=False),
        sa.CheckConstraint(
            "octet_length(errors::text) <= 32768", name="ck_experiment_flow_validation_errors"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(
            ["flow_version_id"], ["experiment_flow_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_experiment_flow_validations_version",
        "experiment_flow_validations",
        ["flow_version_id", "created_at"],
    )

    op.create_table(
        "experiment_flow_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("flow_version_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("budget_seconds", sa.Integer(), nullable=False),
        sa.Column("runner_status", sa.String(16), nullable=False),
        sa.Column("runner_code", sa.String(64), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("compiled_job", JSONB(), nullable=False),
        sa.Column("loop", JSONB(), nullable=False),
        sa.CheckConstraint("mode in ('manual','auto_loop')", name="ck_experiment_flow_run_mode"),
        sa.CheckConstraint(
            "status in ('queued','running','succeeded','failed','cancelled','unavailable')",
            name="ck_experiment_flow_run_status",
        ),
        sa.CheckConstraint(
            "runner_status in ('available','unavailable')",
            name="ck_experiment_flow_run_runner",
        ),
        sa.CheckConstraint("attempt between 1 and 20", name="ck_experiment_flow_run_attempt"),
        sa.CheckConstraint(
            "max_attempts between 1 and 20", name="ck_experiment_flow_run_max_attempts"
        ),
        sa.CheckConstraint(
            "budget_seconds between 60 and 86400",
            name="ck_experiment_flow_run_budget",
        ),
        sa.CheckConstraint(
            "failure_reason is null or char_length(failure_reason) <= 1000",
            name="ck_experiment_flow_run_failure",
        ),
        sa.CheckConstraint(
            "octet_length(compiled_job::text) <= 1048576",
            name="ck_experiment_flow_run_job",
        ),
        sa.CheckConstraint(
            "octet_length(loop::text) <= 32768", name="ck_experiment_flow_run_loop"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["flow_version_id"], ["experiment_flow_versions.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_experiment_flow_runs_project_created",
        "experiment_flow_runs",
        ["project_id", "created_at", "id"],
    )
    op.create_index(
        "ix_experiment_flow_runs_version_created",
        "experiment_flow_runs",
        ["flow_version_id", "created_at"],
    )

    op.create_table(
        "experiment_flow_run_nodes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("node_key", sa.String(64), nullable=False),
        sa.Column("node_type", sa.String(16), nullable=False),
        sa.Column(
            "status",
            sa.String(16),
            nullable=False,
        ),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("inputs", JSONB(), nullable=False),
        sa.Column("outputs", JSONB(), nullable=False),
        sa.Column("resources", JSONB(), nullable=False),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status in ('pending','running','succeeded','failed','blocked','skipped',"
            "'cancelled','not_executed')",
            name="ck_experiment_flow_run_node_status",
        ),
        sa.CheckConstraint(
            "node_type in ('dataset','preprocess','train','evaluate','statistics','chart')",
            name="ck_experiment_flow_run_node_type",
        ),
        sa.CheckConstraint(
            "attempt between 0 and 20", name="ck_experiment_flow_run_node_attempt"
        ),
        sa.CheckConstraint(
            "octet_length(inputs::text) <= 32768", name="ck_experiment_flow_run_node_inputs"
        ),
        sa.CheckConstraint(
            "octet_length(outputs::text) <= 32768",
            name="ck_experiment_flow_run_node_outputs",
        ),
        sa.CheckConstraint(
            "octet_length(resources::text) <= 8192",
            name="ck_experiment_flow_run_node_resources",
        ),
        sa.CheckConstraint(
            "duration_ms is null or duration_ms between 0 and 604800000",
            name="ck_experiment_flow_run_node_duration",
        ),
        sa.CheckConstraint(
            "failure_reason is null or char_length(failure_reason) <= 1000",
            name="ck_experiment_flow_run_node_failure",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["experiment_flow_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "node_key", name="uq_experiment_flow_run_node"),
    )
    op.create_index(
        "ix_experiment_flow_run_nodes_run", "experiment_flow_run_nodes", ["run_id"]
    )


def downgrade() -> None:
    op.drop_table("experiment_flow_run_nodes")
    op.drop_table("experiment_flow_runs")
    op.drop_table("experiment_flow_validations")
    op.drop_table("experiment_flow_edges")
    op.drop_table("experiment_flow_nodes")
    op.drop_table("experiment_flow_versions")
