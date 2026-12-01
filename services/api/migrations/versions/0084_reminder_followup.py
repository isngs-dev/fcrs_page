"""Migration 0084: a follow-up email after the booked call (tester feedback 2026-12-01).

A tester missed the call and heard nothing afterwards. ``reminder_jobs`` gains the
``followup`` offset: the same idempotent job row, sent an hour after the call.
"""
from __future__ import annotations

from alembic import op

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE reminder_jobs DROP CONSTRAINT reminder_jobs_offset_check, "
               "ADD CONSTRAINT reminder_jobs_offset_check "
               "CHECK (\"offset\" IN ('3d', '24h', '1h', 'followup'))")


def downgrade() -> None:
    op.execute("DELETE FROM reminder_jobs WHERE \"offset\" = 'followup'")
    op.execute("ALTER TABLE reminder_jobs DROP CONSTRAINT reminder_jobs_offset_check, "
               "ADD CONSTRAINT reminder_jobs_offset_check "
               "CHECK (\"offset\" IN ('3d', '24h', '1h'))")
