"""Version-scoped manuscript comments and Yjs collaboration rooms (WRITE-02).

Revision ID: 0054
Revises: 0053
"""

import sqlalchemy as sa
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "manuscript_comment_threads",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("manuscript_id", sa.UUID(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("field", sa.String(16), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_by", sa.UUID(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "version_no >= 1", name="ck_manuscript_comment_thread_version_no"
        ),
        sa.CheckConstraint(
            "field in ('title','outline','draft')",
            name="ck_manuscript_comment_thread_field",
        ),
        sa.CheckConstraint(
            "start_offset >= 0 and end_offset > start_offset",
            name="ck_manuscript_comment_thread_range",
        ),
        sa.CheckConstraint(
            "char_length(quote) between 1 and 2000",
            name="ck_manuscript_comment_thread_quote",
        ),
        sa.CheckConstraint(
            "status in ('open','resolved')", name="ck_manuscript_comment_thread_status"
        ),
        sa.CheckConstraint("version >= 1", name="ck_manuscript_comment_thread_version"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["manuscript_id"], ["manuscripts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["resolved_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_manuscript_comment_threads_scope",
        "manuscript_comment_threads",
        ["project_id", "manuscript_id", "version_no", "created_at", "id"],
    )

    op.create_table(
        "manuscript_comments",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("thread_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "char_length(body) between 1 and 5000", name="ck_manuscript_comment_body"
        ),
        sa.CheckConstraint("version >= 1", name="ck_manuscript_comment_version"),
        sa.ForeignKeyConstraint(
            ["thread_id"], ["manuscript_comment_threads.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_manuscript_comments_thread_created",
        "manuscript_comments",
        ["thread_id", "created_at", "id"],
    )

    op.create_table(
        "manuscript_collab_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("manuscript_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("seq >= 1", name="ck_manuscript_collab_event_seq"),
        sa.CheckConstraint(
            "kind in ('update','awareness')", name="ck_manuscript_collab_event_kind"
        ),
        sa.CheckConstraint(
            "size_bytes between 1 and 262144", name="ck_manuscript_collab_event_size"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["manuscript_id"], ["manuscripts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("manuscript_id", "seq", name="uq_manuscript_collab_event_seq"),
    )
    op.create_index(
        "ix_manuscript_collab_events_room_seq", "manuscript_collab_events", ["manuscript_id", "seq"]
    )

    op.create_table(
        "manuscript_collab_snapshots",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("manuscript_id", sa.UUID(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("version_no >= 1", name="ck_manuscript_collab_snapshot_version"),
        sa.CheckConstraint(
            "size_bytes between 1 and 1048576", name="ck_manuscript_collab_snapshot_size"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["manuscript_id"], ["manuscripts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "manuscript_id", "version_no", name="uq_manuscript_collab_snapshot_version"
        ),
    )
    op.create_index(
        "ix_manuscript_collab_snapshots_room_version",
        "manuscript_collab_snapshots",
        ["manuscript_id", "version_no"],
    )


def downgrade() -> None:
    op.drop_table("manuscript_collab_snapshots")
    op.drop_table("manuscript_collab_events")
    op.drop_table("manuscript_comments")
    op.drop_table("manuscript_comment_threads")
