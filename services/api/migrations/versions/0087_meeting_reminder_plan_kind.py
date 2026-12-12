"""Migration 0087: the ``meeting_reminder`` plan kind (owner, 2026-12-12).

An hour before their booked call, Rebecca rings to remind them: a one-call plan of its own
(stored on the campaign, like the Phase 2 kinds of 0080).
"""
from __future__ import annotations

from alembic import op

revision = "0087"
down_revision = "0086"
branch_labels: tuple[str, ...] = ()
depends_on: tuple[str, ...] = ()

_OLD = ("'inbound_auto', 'outbound_manual', 'outbound_csv', 'no_show_recovery', "
        "'after_meeting', 'nurture'")


def upgrade() -> None:
    op.execute("ALTER TABLE outreach_campaigns DROP CONSTRAINT outreach_campaigns_kind_check")
    op.execute("ALTER TABLE outreach_campaigns ADD CONSTRAINT outreach_campaigns_kind_check "
               f"CHECK (kind IN ({_OLD}, 'meeting_reminder'))")


def downgrade() -> None:
    # Fixed constants, no input.
    op.execute("DELETE FROM outreach_plans WHERE (tenant_id, campaign_id) IN (SELECT tenant_id, "
               "campaign_id FROM outreach_campaigns WHERE kind = 'meeting_reminder')")
    op.execute("DELETE FROM outreach_campaigns WHERE kind = 'meeting_reminder'")
    op.execute("ALTER TABLE outreach_campaigns DROP CONSTRAINT outreach_campaigns_kind_check")
    op.execute("ALTER TABLE outreach_campaigns ADD CONSTRAINT outreach_campaigns_kind_check "
               f"CHECK (kind IN ({_OLD}))")
