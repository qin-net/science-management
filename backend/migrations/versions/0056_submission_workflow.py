"""Submission targets, frozen checklist attempts and reviewer-comment mappings (WRITE-14).

Revision ID: 0056
Revises: 0055
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "manuscript_submission_targets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("manuscript_id", sa.UUID(), nullable=False),
        sa.Column("task_id", sa.UUID(), nullable=True),
        sa.Column("venue", sa.Text(), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone", sa.String(128), nullable=False),
        sa.Column("requirements", JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(venue) between 1 and 200", name="ck_submission_target_venue_length"
        ),
        sa.CheckConstraint(
            "char_length(timezone) between 1 and 128", name="ck_submission_target_timezone"
        ),
        sa.CheckConstraint(
            "status in ('preparing','submitted','closed')", name="ck_submission_target_status"
        ),
        sa.CheckConstraint("version >= 1", name="ck_submission_target_version"),
        sa.CheckConstraint(
            "jsonb_typeof(requirements) = 'array'", name="ck_submission_target_requirements"
        ),
        sa.CheckConstraint(
            "jsonb_array_length(requirements) <= 100",
            name="ck_submission_target_requirements_limit",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["manuscript_id"], ["manuscripts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_manuscript_submission_targets_workspace_id",
        "manuscript_submission_targets",
        ["workspace_id"],
    )
    op.create_index(
        "ix_manuscript_submission_targets_project_id",
        "manuscript_submission_targets",
        ["project_id"],
    )
    op.create_index(
        "ix_manuscript_submission_targets_manuscript_id",
        "manuscript_submission_targets",
        ["manuscript_id"],
    )
    op.create_index(
        "ix_submission_targets_manuscript",
        "manuscript_submission_targets",
        ["project_id", "manuscript_id", "created_at", "id"],
    )

    op.create_table(
        "submission_attempts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("target_id", sa.UUID(), nullable=False),
        sa.Column("manuscript_id", sa.UUID(), nullable=False),
        sa.Column("manuscript_version_no", sa.Integer(), nullable=False),
        sa.Column("requirements_snapshot", JSONB(), nullable=False),
        sa.Column("checklist", JSONB(), nullable=False),
        sa.Column("satisfied", sa.Integer(), nullable=False),
        sa.Column("missing", sa.Integer(), nullable=False),
        sa.Column("not_checkable", sa.Integer(), nullable=False),
        sa.Column("ready", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("manuscript_version_no >= 1", name="ck_submission_attempt_version"),
        sa.CheckConstraint(
            "status in ('prepared','submitted','withdrawn')", name="ck_submission_attempt_status"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(requirements_snapshot) = 'array'",
            name="ck_submission_attempt_snapshot",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(checklist) = 'array'", name="ck_submission_attempt_checklist"
        ),
        sa.CheckConstraint(
            "satisfied >= 0 and missing >= 0 and not_checkable >= 0",
            name="ck_submission_attempt_counts",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(
            ["target_id"], ["manuscript_submission_targets.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["manuscript_id"], ["manuscripts.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_submission_attempts_project_id", "submission_attempts", ["project_id"]
    )
    op.create_index("ix_submission_attempts_target_id", "submission_attempts", ["target_id"])
    op.create_index(
        "ix_submission_attempts_target", "submission_attempts", ["target_id", "created_at", "id"]
    )

    op.create_table(
        "review_comments",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("target_id", sa.UUID(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("mapping", JSONB(none_as_null=True), nullable=True),
        sa.Column("mapping_origin", sa.String(8), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(body) between 1 and 4000", name="ck_review_comment_body_length"
        ),
        sa.CheckConstraint(
            "severity in ('minor','major','critical')", name="ck_review_comment_severity"
        ),
        sa.CheckConstraint(
            "status in ('open','addressed','rejected')", name="ck_review_comment_status"
        ),
        sa.CheckConstraint(
            "(status = 'rejected') = (reject_reason IS NOT NULL AND "
            "char_length(reject_reason) between 1 and 500)",
            name="ck_review_comment_reject_reason",
        ),
        sa.CheckConstraint(
            "status <> 'addressed' OR mapping IS NOT NULL",
            name="ck_review_comment_addressed_mapping",
        ),
        sa.CheckConstraint(
            "mapping_origin in ('manual','ai')", name="ck_review_comment_mapping_origin"
        ),
        sa.CheckConstraint("version >= 1", name="ck_review_comment_version"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(
            ["target_id"], ["manuscript_submission_targets.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_review_comments_project_id", "review_comments", ["project_id"])
    op.create_index("ix_review_comments_target_id", "review_comments", ["target_id"])
    op.create_index(
        "ix_review_comments_target", "review_comments", ["target_id", "created_at", "id"]
    )


def downgrade() -> None:
    op.drop_table("review_comments")
    op.drop_table("submission_attempts")
    op.drop_table("manuscript_submission_targets")
