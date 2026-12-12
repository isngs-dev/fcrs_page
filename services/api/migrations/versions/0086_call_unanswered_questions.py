"""Migration 0086: questions the calling agent couldn't answer (owner, 2026-12-12).

Each miss on a call is kept so the Coverage check can list it next to the chat's: the team
teaches an answer (into the knowledge base the calls already search) and the next caller gets
it. Rows go with their call (``ON DELETE CASCADE``), so erasing a contact's calls erases these.
"""
from __future__ import annotations

from alembic import op

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE call_unanswered_questions (
            tenant_id text NOT NULL,
            id text NOT NULL,
            call_id text NOT NULL,
            question text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, id),
            FOREIGN KEY (tenant_id, call_id)
                REFERENCES call_sessions (tenant_id, call_id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX ix_call_unanswered_questions_recent "
               "ON call_unanswered_questions (tenant_id, created_at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS call_unanswered_questions")
