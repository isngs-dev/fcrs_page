"""Migration 0091: a client's videos for Rebecca's follow-up emails (owner, 2026-12-17).

``[{"label": ..., "url": ...}]``, up to 3. Code adds them after the text of every follow-up
email (``composer.assemble_body``); the model never writes a link itself.
"""
from __future__ import annotations

from alembic import op

revision = "0091"
down_revision = "0090"
branch_labels: tuple[str, ...] = ()
depends_on: tuple[str, ...] = ()


def upgrade() -> None:
    op.execute("ALTER TABLE tenant_email_agent_configs "
               "ADD COLUMN video_links jsonb NOT NULL DEFAULT '[]'::jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE tenant_email_agent_configs DROP COLUMN video_links")
