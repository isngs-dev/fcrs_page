"""Migration 0094: the wording of the website form's texts-only box (owner, 2026-12-24).

Carriers want consent to texts in a box of its own, so its wording is saved apart from the
call wording. Empty means no form lead is ever recorded as agreeing to texts.
"""
from __future__ import annotations

from alembic import op

revision = "0094"
down_revision = "0093"
branch_labels: tuple[str, ...] = ()
depends_on: tuple[str, ...] = ()


def upgrade() -> None:
    op.execute("ALTER TABLE tenant_lead_intake_configs ADD COLUMN sms_consent_wording text NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE tenant_lead_intake_configs DROP COLUMN sms_consent_wording")
