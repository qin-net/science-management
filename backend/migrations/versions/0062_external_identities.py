"""External identities and one-time OIDC login state (AUDIT-11).

Revision ID: 0062
Revises: 0061
"""

import sqlalchemy as sa
from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "external_identities",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(255), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "char_length(provider) between 1 and 255",
            name="ck_external_identity_provider",
        ),
        sa.CheckConstraint(
            "char_length(subject) between 1 and 255",
            name="ck_external_identity_subject",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider", "subject", name="uq_external_identity_provider_subject"
        ),
    )
    op.create_index("ix_external_identities_user", "external_identities", ["user_id"])

    op.create_table(
        "oidc_login_states",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("state_hash", sa.String(64), nullable=False),
        sa.Column("nonce", sa.String(128), nullable=False),
        sa.Column("code_verifier", sa.String(128), nullable=False),
        sa.Column("redirect_uri", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("char_length(state_hash) = 64", name="ck_oidc_state_hash"),
        sa.CheckConstraint("char_length(nonce) between 1 and 128", name="ck_oidc_state_nonce"),
        sa.CheckConstraint(
            "char_length(code_verifier) between 43 and 128",
            name="ck_oidc_state_verifier",
        ),
        sa.CheckConstraint(
            "char_length(redirect_uri) between 1 and 500",
            name="ck_oidc_state_redirect",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("state_hash"),
    )
    op.create_index("ix_oidc_login_states_expires", "oidc_login_states", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_oidc_login_states_expires", table_name="oidc_login_states")
    op.drop_table("oidc_login_states")
    op.drop_index("ix_external_identities_user", table_name="external_identities")
    op.drop_table("external_identities")
