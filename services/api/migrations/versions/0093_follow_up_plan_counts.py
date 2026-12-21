"""Migration 0093: how many calls and emails a chatbot's follow-up plan makes (owner, 2026-12-18).

The defaults are the plan every chatbot has today: 2 calls (the first right away when they
leave a number) and 3 emails. The reminder call and email an hour before a booked meeting are
not counted here -- they always happen.
"""
from __future__ import annotations

from alembic import op

revision = "0093"
down_revision = "0092"
branch_labels: tuple[str, ...] = ()
depends_on: tuple[str, ...] = ()


def upgrade() -> None:
    op.execute("ALTER TABLE agent_settings "
               "ADD COLUMN follow_up_calls smallint NOT NULL DEFAULT 2 "
               "CHECK (follow_up_calls BETWEEN 0 AND 5), "
               "ADD COLUMN follow_up_emails smallint NOT NULL DEFAULT 3 "
               "CHECK (follow_up_emails BETWEEN 1 AND 6)")


def downgrade() -> None:
    op.execute("ALTER TABLE agent_settings DROP COLUMN follow_up_emails, "
               "DROP COLUMN follow_up_calls")
