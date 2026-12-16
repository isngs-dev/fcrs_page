"""``sms_messages``: one row per text, claimed BEFORE sending by its ``dedupe_key`` (unique per
tenant), so the same text can never go twice. Every method is tenant-scoped."""
from __future__ import annotations

from uuid import uuid4

from common.auth import AuthClaims
from common.db import Database

from api.agents.repository import _reject_global


async def claim(db: Database, claims: AuthClaims, *, dedupe_key: str, contact_id: str,
                purpose: str, to_e164: str, from_e164: str) -> str | None:
    """A new ``sending`` row, or ``None`` when this text was already claimed (sent)."""
    _reject_global(claims)
    value = await db.fetchval(
        "INSERT INTO sms_messages (tenant_id, sms_id, contact_id, dedupe_key, purpose, to_e164, "
        "from_e164, status) VALUES ($1, $2, $3, $4, $5, $6, $7, 'sending') "
        "ON CONFLICT (tenant_id, dedupe_key) DO NOTHING RETURNING sms_id",
        claims.tenant_id, uuid4().hex, contact_id, dedupe_key, purpose, to_e164, from_e164)
    return str(value) if value is not None else None


async def release(db: Database, claims: AuthClaims, sms_id: str) -> None:
    """A transient failure: drop the claim so the retried event can send it."""
    _reject_global(claims)
    await db.execute("DELETE FROM sms_messages WHERE tenant_id = $1 AND sms_id = $2 "
                     "AND status = 'sending'", claims.tenant_id, sms_id)


async def mark_sent(db: Database, claims: AuthClaims, sms_id: str, *, body: str,
                    provider_message_id: str | None) -> None:
    _reject_global(claims)
    await db.execute(
        "UPDATE sms_messages SET status = 'sent', body = $3, provider_message_id = $4, "
        "sent_at = now() WHERE tenant_id = $1 AND sms_id = $2",
        claims.tenant_id, sms_id, body, provider_message_id)


async def mark_failed(db: Database, claims: AuthClaims, sms_id: str, *, body: str | None,
                      error: str) -> None:
    _reject_global(claims)
    await db.execute(
        "UPDATE sms_messages SET status = 'failed', body = $3, error = $4 "
        "WHERE tenant_id = $1 AND sms_id = $2", claims.tenant_id, sms_id, body, error[:200])
