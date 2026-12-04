"""Real ASR transcript rows and nullable speakers (specs/media-asr-tts.md).

Revision ID: 0063
Revises: 0062

A real ASR backend may return no diarization, so ``speaker_id`` becomes nullable and
``source`` gains ``asr``. Manual and browser-speech rows still require a speaker because the
API schema for those paths is unchanged.
"""

import sqlalchemy as sa
from alembic import op

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The advisor and project-assistant calls were introduced after migration 0013 but the
    # model_calls check was never widened. Without these values every advisor call fails.
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind",
        "model_calls",
        "kind in ('ask','summary','translate','motivation','task_draft','search_plan',"
        "'memory','meeting','meeting_advisor')",
    )
    op.alter_column(
        "meeting_transcript_segments",
        "speaker_id",
        existing_type=sa.String(20),
        nullable=True,
    )
    op.drop_constraint(
        "ck_meeting_transcript_source", "meeting_transcript_segments", type_="check"
    )
    op.create_check_constraint(
        "ck_meeting_transcript_source",
        "meeting_transcript_segments",
        "source IN ('browser_speech', 'manual', 'asr')",
    )


def downgrade() -> None:
    # Rows produced by the real ASR path have no meaning in the pre-0062 schema.
    op.execute(
        "DELETE FROM meeting_transcript_segments WHERE source = 'asr' OR speaker_id IS NULL"
    )
    op.drop_constraint(
        "ck_meeting_transcript_source", "meeting_transcript_segments", type_="check"
    )
    op.create_check_constraint(
        "ck_meeting_transcript_source",
        "meeting_transcript_segments",
        "source IN ('browser_speech', 'manual')",
    )
    op.alter_column(
        "meeting_transcript_segments",
        "speaker_id",
        existing_type=sa.String(20),
        nullable=False,
    )
    op.drop_constraint("ck_model_call_kind", "model_calls", type_="check")
    op.create_check_constraint(
        "ck_model_call_kind",
        "model_calls",
        "kind in ('ask','summary','translate','motivation','task_draft','search_plan','memory')",
    )
