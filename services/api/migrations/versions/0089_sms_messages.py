"""Migration 0089: Rebecca's texts (owner, 2026-12-15).

One text right after her follow-up call, one an hour before the booked meeting -- never more:
``dedupe_key`` (``after_call:{plan_id}`` / ``reminder:{event_id}``) is unique per tenant, so a
retried event can't send twice. ``usage_costs`` may now record an ``sms``.
"""
from __future__ import annotations

from alembic import op

revision = "0089"
down_revision = "0088"
branch_labels: tuple[str, ...] = ()
depends_on: tuple[str, ...] = ()

_KINDS = "'llm', 'asr', 'tts', 'telephony', 'email'"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE sms_messages (
            tenant_id text NOT NULL,
            sms_id text NOT NULL,
            contact_id text NOT NULL,
            dedupe_key text NOT NULL,
            purpose text NOT NULL CHECK (purpose IN ('after_call', 'reminder')),
            to_e164 text NOT NULL,
            from_e164 text NOT NULL,
            body text NULL,
            status text NOT NULL CHECK (status IN ('sending', 'sent', 'failed')),
            provider_message_id text NULL,
            error text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            sent_at timestamptz NULL,
            PRIMARY KEY (tenant_id, sms_id),
            UNIQUE (tenant_id, dedupe_key),
            FOREIGN KEY (tenant_id, contact_id) REFERENCES contacts (tenant_id, contact_id)
                ON DELETE CASCADE
        )""")
    op.execute("CREATE INDEX ix_sms_messages_contact ON sms_messages (tenant_id, contact_id)")
    op.execute("ALTER TABLE usage_costs DROP CONSTRAINT usage_costs_kind_check")
    op.execute("ALTER TABLE usage_costs ADD CONSTRAINT usage_costs_kind_check "
               f"CHECK (kind IN ({_KINDS}, 'sms'))")


def downgrade() -> None:
    # Fixed constants, no input.
    op.execute("DELETE FROM usage_costs WHERE kind = 'sms'")
    op.execute("ALTER TABLE usage_costs DROP CONSTRAINT usage_costs_kind_check")
    op.execute("ALTER TABLE usage_costs ADD CONSTRAINT usage_costs_kind_check "
               f"CHECK (kind IN ({_KINDS}))")
    op.execute("DROP TABLE sms_messages")
