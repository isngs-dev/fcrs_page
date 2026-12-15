"""Migration 0088: a client's CC list for Rebecca's emails (owner, 2026-12-15).

Every email Rebecca sends a lead is copied to these addresses (the client's own team).
"""
from __future__ import annotations

from alembic import op

revision = "0088"
down_revision = "0087"
branch_labels: tuple[str, ...] = ()
depends_on: tuple[str, ...] = ()


def upgrade() -> None:
    op.execute("ALTER TABLE tenant_email_agent_configs "
               "ADD COLUMN cc_addresses text[] NOT NULL DEFAULT '{}'")


def downgrade() -> None:
    op.execute("ALTER TABLE tenant_email_agent_configs DROP COLUMN cc_addresses")
