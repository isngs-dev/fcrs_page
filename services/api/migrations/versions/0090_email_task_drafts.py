"""Migration 0090: drafts of Rebecca's scheduled emails (owner, 2026-12-16).

One row per scheduled email task, written when an admin opens it. ``saved_at`` set = the team
saved it: that text is sent at the scheduled time. Unsaved rows are only a preview; the email is
rewritten when it's due. ``task_id`` has no FK, like ``email_messages.task_id``;
``contact_id`` lets a GDPR erase remove the drafts with the contact's other email data.
"""
from __future__ import annotations

from alembic import op

revision = "0090"
down_revision = "0089"
branch_labels: tuple[str, ...] = ()
depends_on: tuple[str, ...] = ()


def upgrade() -> None:
    op.execute("""
        CREATE TABLE email_task_drafts (
            tenant_id text NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
            task_id text NOT NULL,
            contact_id text NOT NULL,
            subject text NOT NULL,
            body_text text NOT NULL,
            saved_by text NULL,
            saved_at timestamptz NULL,
            written_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, task_id)
        )
    """)
    op.execute("CREATE INDEX ix_email_task_drafts_contact "
               "ON email_task_drafts (tenant_id, contact_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS email_task_drafts")
