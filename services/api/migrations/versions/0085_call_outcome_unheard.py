"""Migration 0085: the ``unheard`` call outcome (owner, 2026-12-09).

A caller answered and not one word reached Rebecca (one-way audio). She now says she can't hear
them and the call is tried again once, a few minutes later; ``unheard`` marks that call.
"""
from __future__ import annotations

from alembic import op

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None

_OUTCOMES = ("'booked', 'interested', 'callback', 'not_interested', 'no_answer', 'voicemail', "
             "'wrong_number', 'opted_out', 'escalated', 'failed', 'completed'")


def upgrade() -> None:
    op.execute("ALTER TABLE call_sessions DROP CONSTRAINT call_sessions_outcome_check, "
               "ADD CONSTRAINT call_sessions_outcome_check "
               f"CHECK (outcome IN ({_OUTCOMES}, 'unheard'))")


def downgrade() -> None:
    op.execute("UPDATE call_sessions SET outcome = 'completed' WHERE outcome = 'unheard'")
    op.execute("ALTER TABLE call_sessions DROP CONSTRAINT call_sessions_outcome_check, "
               "ADD CONSTRAINT call_sessions_outcome_check "
               f"CHECK (outcome IN ({_OUTCOMES}))")
