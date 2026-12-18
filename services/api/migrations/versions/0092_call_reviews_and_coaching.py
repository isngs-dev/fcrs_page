"""Migration 0092: a detailed summary of every call, and the team's coaching (owner, 2026-12-18).

``call_sessions.review``: written after the call (or when an older call is first opened).
``call_coaching_notes``: the team's guidance, written on a call; the newest ten shape every
later call's answers and openings. A note goes with its call (``ON DELETE CASCADE``), so
erasing a contact's calls erases the notes written on them.
"""
from __future__ import annotations

from alembic import op

revision = "0092"
down_revision = "0091"
branch_labels: tuple[str, ...] = ()
depends_on: tuple[str, ...] = ()


def upgrade() -> None:
    op.execute("ALTER TABLE call_sessions ADD COLUMN review text NULL, "
               "ADD COLUMN review_written_at timestamptz NULL")
    op.execute("""
        CREATE TABLE call_coaching_notes (
            tenant_id text NOT NULL,
            note_id text NOT NULL,
            call_id text NOT NULL,
            note text NOT NULL,
            created_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, note_id),
            FOREIGN KEY (tenant_id, call_id)
                REFERENCES call_sessions (tenant_id, call_id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX ix_call_coaching_notes_recent "
               "ON call_coaching_notes (tenant_id, created_at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS call_coaching_notes")
    op.execute("ALTER TABLE call_sessions DROP COLUMN review_written_at, DROP COLUMN review")
