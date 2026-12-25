"""Rebecca's texts (owner, 2026-12-15) against a REAL migrated Postgres: one text per enquiry
after her call and one per booking before the meeting (never twice, even when an event is
retried), only with text consent, a STOP reply that blocks the number, the switch that needs a
sender, and tenant isolation throughout. The AI writer and Telnyx are faked (no network).
"""
from __future__ import annotations

import base64
import json
import os
import time as clock
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from common.auth import AuthClaims, Role
from common.cache import InMemoryCache
from common.db import Database
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from httpx import ASGITransport, AsyncClient

from api.agents.executors import TransientExecutorError
from api.agents.repository import (
    AgentSettings,
    add_consent,
    is_suppressed,
    upsert_agent_settings,
)
from api.auth.tokens import create_access_token
from api.call_agent.repository import register_number, upsert_call_config
from api.config import get_api_settings
from api.contacts.repository import add_identity, create_contact, set_contact_timezone
from api.leads.repository import create_lead
from api.sms_agent import service
from api.sms_agent.provider import SentSms, SmsOptedOutError

pytestmark = pytest.mark.integration

_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")
_DEV_DB_URL = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_URL_DIRECT")
if not _TEST_DB_URL:
    pytest.skip("TEST_DATABASE_URL not set -- skipping integration tests", allow_module_level=True)
if _DEV_DB_URL and _TEST_DB_URL == _DEV_DB_URL:
    pytest.skip("TEST_DATABASE_URL equals the dev database -- refusing.", allow_module_level=True)

_JWT = "x" * 48
_PRIVATE = Ed25519PrivateKey.generate()
_PUBLIC = base64.b64encode(_PRIVATE.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
_ENV = {
    "DEPLOYMENT_MODE": "saas", "DATABASE_URL": "postgres://stub-host:5432/appdb",
    "REDIS_URL": "redis://stub-host:6379", "JWT_SECRET": _JWT,
    "SECRET_ENCRYPTION_KEY": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    "SERVICE_NAME": "api", "LOG_LEVEL": "WARNING", "COOKIE_SECURE": "false",
    "PUBLIC_API_BASE_URL": "https://api.example.com",
    "TELNYX_API_KEY": "KEY-test", "TELNYX_PUBLIC_KEY": _PUBLIC.decode(),
}
_PHONE = "+12025550123"


def _open_zone() -> str:
    """A timezone where it's mid-day right now, so the calling window is open."""
    now = datetime.now(UTC)
    for zone in ("America/New_York", "America/Los_Angeles", "Pacific/Honolulu", "Europe/London",
                 "Asia/Kolkata", "Asia/Tokyo", "Australia/Sydney", "Pacific/Auckland"):
        if 10 <= now.astimezone(ZoneInfo(zone)).hour < 18:
            return zone
    raise AssertionError("no zone in the calling window")


class _Redis:
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        return None

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class _Telnyx:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []
        self.fail_with: Exception | None = None

    async def send(self, *, from_e164: str, to_e164: str, text: str) -> SentSms:
        if self.fail_with is not None:
            error, self.fail_with = self.fail_with, None
            raise error
        self.sent.append({"from": from_e164, "to": to_e164, "text": text})
        return SentSms(provider_message_id=f"msg-{len(self.sent)}")


def _claims(tenant: str) -> AuthClaims:
    return AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)


async def _tenant(db: Database, number: str) -> str:
    tid = f"t-{uuid4().hex[:10]}"
    await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", tid)
    await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                     "VALUES ($1, $1, $1, true, $1)", tid)
    claims = _claims(tid)
    await upsert_call_config(db, claims, auth_token=uuid4().hex, values={
        "enabled": True, "plivo_auth_id": "MAXXXXXXXXXXXXXXXXXX", "from_number": number,
        "transfer_number": None, "company_name": "Acme Roofing", "voice": "Polly.Joanna-Neural",
        "voice_model": None, "voicemail_policy": "hangup", "voicemail_message": None,
        "max_call_seconds": 300, "max_concurrent_calls": 2, "recording_enabled": True})
    await register_number(db, claims, number)
    await upsert_agent_settings(db, claims, AgentSettings(enabled_channels=("call", "sms")))
    return tid


async def _contact(db: Database, tenant: str, *, texts: bool = True) -> tuple[str, str]:
    claims = _claims(tenant)
    lead_id = await create_lead(db, claims, visitor_id=uuid4().hex, name="Jane Doe",
                                email="jane@example.com", phone=_PHONE, consent={},
                                source="widget")
    contact_id = await create_contact(db, claims, account_id=None, lead_id=lead_id,
                                      name="Jane Doe", email="jane@example.com", phone=_PHONE,
                                      consent={})
    await add_identity(db, claims, contact_id, identity_type="phone", identity_value=_PHONE)
    await set_contact_timezone(db, claims, contact_id, _open_zone())
    await add_consent(db, claims, contact_id, channel="call", status="granted",
                      basis="express_written_consent", source="widget")
    if texts:
        await add_consent(db, claims, contact_id, channel="sms", status="granted",
                          basis="express_written_consent", source="form",
                          evidence={"box": "texts", "number_ends": _PHONE[-4:]})
    return contact_id, lead_id


@pytest.fixture
async def env(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict[str, Any]]:
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    from common.settings import get_settings

    get_settings.cache_clear()
    get_api_settings.cache_clear()
    assert _TEST_DB_URL is not None
    db = await Database.connect(_TEST_DB_URL, min_size=1, max_size=5, statement_cache_size=0)
    await db.execute("UPDATE platform_flags SET value = 'false' WHERE key = 'outreach_paused'")
    a = await _tenant(db, f"+1786555{uuid4().int % 10000:04d}")
    b = await _tenant(db, f"+1305555{uuid4().int % 10000:04d}")
    monkeypatch.setenv("TELNYX_TENANTS", f"{a},{b}")
    get_api_settings.cache_clear()
    telnyx = _Telnyx()

    async def sender(db: Any, claims: Any) -> _Telnyx:
        return telnyx

    written: list[dict[str, Any]] = []

    async def compose(db: Any, claims: Any, **kw: Any) -> str:
        written.append(kw)
        return "Acme Roofing: Hi Jane, thanks for your time. Reply STOP to opt out."

    searched: list[str | None] = []

    async def knowledge(db: Any, claims: Any, query: str, **kw: Any) -> Any:
        searched.append(claims.tenant_id)
        return SimpleNamespace(chunks=[SimpleNamespace(content="We run Google ads.")])

    async def llm(db: Any, claims: Any) -> Any:
        return SimpleNamespace(embedding_model="m")

    monkeypatch.setattr(service, "get_llm_config", llm)
    monkeypatch.setattr(service, "retrieve_hybrid", knowledge)
    monkeypatch.setattr(service, "provider_for_tenant", sender)
    monkeypatch.setattr(service, "compose", compose)
    from api.app import create_app

    app = create_app()
    app.state.db, app.state.redis, app.state.cache = db, _Redis(), InMemoryCache()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield {"db": db, "a": a, "b": b, "telnyx": telnyx, "written": written,
               "searched": searched, "client": client}
    await db.close()
    get_settings.cache_clear()
    get_api_settings.cache_clear()


def _due(contact_id: str, key: str, purpose: str = "after_call", **extra: Any) -> dict[str, Any]:
    return {"contact_id": contact_id, "purpose": purpose, "dedupe_key": key, **extra}


async def test_the_text_after_the_call_goes_once_per_enquiry(env: dict[str, Any]) -> None:
    db, a, telnyx = env["db"], env["a"], env["telnyx"]
    contact_id, lead_id = await _contact(db, a)
    key = f"after_call:{uuid4().hex}"
    payload = _due(contact_id, key, outcome="no_answer")
    assert await service.handle_sms_due(db, _claims(a), payload) == "sent"
    # The event comes again (a retry, or the day-4 call of the same plan): no second text.
    assert await service.handle_sms_due(db, _claims(a), payload) == "ALREADY_SENT"
    [sms] = telnyx.sent
    from_number = await db.fetchval("SELECT number_e164 FROM telephony_numbers "
                                    "WHERE tenant_id = $1", a)
    assert sms == {"from": from_number, "to": _PHONE,
                   "text": "Acme Roofing: Hi Jane, thanks for your time. Reply STOP to opt out."}
    assert "couldn't reach" in env["written"][0]["brief"]  # a missed call says so
    row = await db.fetchrow("SELECT status, purpose, body, provider_message_id FROM sms_messages "
                            "WHERE tenant_id = $1", a)
    assert dict(row) == {"status": "sent", "purpose": "after_call", "body": sms["text"],
                         "provider_message_id": "msg-1"}
    activity = await db.fetchrow("SELECT type, payload FROM lead_activities WHERE tenant_id = $1 "
                                 "AND lead_id = $2 AND type = 'agent_sms_sent'", a, lead_id)
    assert activity is not None and activity["payload"]["text"] == sms["text"]


@pytest.mark.parametrize("outcome", ["no_answer", "completed"])
async def test_the_first_text_promotes_the_clients_own_services(
        env: dict[str, Any], outcome: str) -> None:
    db, a = env["db"], env["a"]
    contact_id, _ = await _contact(db, a)
    await service.handle_sms_due(db, _claims(a), _due(contact_id, "after_call:s1",
                                                      outcome=outcome))
    [written] = env["written"]
    assert "promote" in written["brief"]
    assert written["facts"]["our_services"] == "We run Google ads."
    assert env["searched"] == [a]  # only this client's own knowledge


async def test_the_reminder_does_not_promote(env: dict[str, Any]) -> None:
    db, a = env["db"], env["a"]
    contact_id, _ = await _contact(db, a)
    await service.handle_sms_due(db, _claims(a), _due(
        contact_id, "reminder:s2", purpose="reminder", timezone="America/New_York",
        starts_at=datetime(2026, 12, 16, 15, 0, tzinfo=UTC).isoformat()))
    assert "promote" not in env["written"][0]["brief"]
    assert env["searched"] == []


async def test_the_queued_event_sends_the_text_within_one_dispatch(env: dict[str, Any]) -> None:
    from api.agents import dispatch
    from api.agents.events import emit

    db, a = env["db"], env["a"]
    contact_id, _ = await _contact(db, a)
    await emit(db, _claims(a), "sms_follow_up_due", _due(contact_id, "after_call:p9",
                                                         outcome="completed"))
    await dispatch.dispatch_events(db, limit=20)
    assert len(env["telnyx"].sent) == 1
    assert await db.fetchval("SELECT status FROM agent_events WHERE tenant_id = $1 AND "
                             "kind = 'sms_follow_up_due'", a) == "done"


async def test_the_reminder_text_names_the_meeting_time(env: dict[str, Any]) -> None:
    db, a = env["db"], env["a"]
    contact_id, _ = await _contact(db, a)
    starts = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)
    payload = _due(contact_id, f"reminder:{uuid4().hex}", purpose="reminder",
                   starts_at=starts.isoformat(), timezone="America/New_York")
    assert await service.handle_sms_due(db, _claims(a), payload) == "sent"
    facts = env["written"][0]["facts"]
    assert facts["meeting_time"] == "Wednesday, December 16 at 10:00 AM EST"
    assert "in about an hour" in env["written"][0]["brief"]


async def test_no_text_without_text_consent(env: dict[str, Any]) -> None:
    db, a = env["db"], env["a"]
    contact_id, _ = await _contact(db, a, texts=False)  # agreed to calls only (old wording)
    result = await service.handle_sms_due(db, _claims(a), _due(contact_id, "after_call:p1"))
    assert result == "NO_CONSENT"
    assert env["telnyx"].sent == []
    assert await db.fetchval("SELECT count(*) FROM sms_messages WHERE tenant_id = $1", a) == 0


async def test_another_tenant_cannot_text_the_contact(env: dict[str, Any]) -> None:
    db, a, b = env["db"], env["a"], env["b"]
    contact_id, _ = await _contact(db, a)
    result = await service.handle_sms_due(db, _claims(b), _due(contact_id, "after_call:p1"))
    assert result == "CONTACT_NOT_FOUND"
    assert env["telnyx"].sent == []


async def test_a_number_that_replied_stop_is_blocked_not_retried(env: dict[str, Any]) -> None:
    db, a, telnyx = env["db"], env["a"], env["telnyx"]
    contact_id, _ = await _contact(db, a)
    telnyx.fail_with = SmsOptedOutError("stopped")
    assert await service.handle_sms_due(db, _claims(a), _due(contact_id, "after_call:p1")) == (
        "SMS_OPTED_OUT")
    assert await is_suppressed(db, _claims(a), channel="sms", values=[_PHONE])
    assert await db.fetchval("SELECT status FROM sms_messages WHERE tenant_id = $1", a) == "failed"
    assert not await is_suppressed(db, _claims(env["b"]), channel="sms", values=[_PHONE])


async def test_a_telnyx_outage_is_retried_and_then_sends_once(env: dict[str, Any]) -> None:
    db, a, telnyx = env["db"], env["a"], env["telnyx"]
    contact_id, _ = await _contact(db, a)
    telnyx.fail_with = TransientExecutorError("Telnyx HTTP 503")
    payload = _due(contact_id, "after_call:p1")
    with pytest.raises(TransientExecutorError):  # the event retries with backoff
        await service.handle_sms_due(db, _claims(a), payload)
    assert await db.fetchval("SELECT count(*) FROM sms_messages WHERE tenant_id = $1", a) == 0
    assert await service.handle_sms_due(db, _claims(a), payload) == "sent"
    assert len(telnyx.sent) == 1


async def test_no_text_when_the_client_has_no_telnyx_sender(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    db, a = env["db"], env["a"]
    contact_id, _ = await _contact(db, a)
    monkeypatch.setenv("TELNYX_TENANTS", env["b"])
    get_api_settings.cache_clear()
    assert await service.handle_sms_due(db, _claims(a), _due(contact_id, "after_call:p1")) == (
        "SMS_NOT_READY")
    assert env["telnyx"].sent == []


# -- STOP replies (Telnyx messaging webhook) ------------------------------------------------


async def _inbound(env: dict[str, Any], *, to: str, text: str, signer: Any = _PRIVATE) -> Any:
    body = json.dumps({"data": {"event_type": "message.received", "id": uuid4().hex,
                                "payload": {"from": {"phone_number": _PHONE},
                                            "to": [{"phone_number": to}], "text": text}}}).encode()
    stamp = str(int(clock.time()))
    signature = base64.b64encode(signer.sign(stamp.encode() + b"|" + body)).decode()
    return await env["client"].post("/public/sms/telnyx", content=body, headers={
        "telnyx-signature-ed25519": signature, "telnyx-timestamp": stamp,
        "content-type": "application/json"})


async def test_a_stop_reply_blocks_texts_from_that_client_only(env: dict[str, Any]) -> None:
    db, a, b = env["db"], env["a"], env["b"]
    number_a = await db.fetchval("SELECT number_e164 FROM telephony_numbers WHERE tenant_id = $1",
                                 a)
    assert (await _inbound(env, to=number_a, text="Hello there")).status_code == 200
    assert not await is_suppressed(db, _claims(a), channel="sms", values=[_PHONE])
    assert (await _inbound(env, to=number_a, text=" stop ")).status_code == 200
    assert await is_suppressed(db, _claims(a), channel="sms", values=[_PHONE])
    assert not await is_suppressed(db, _claims(b), channel="sms", values=[_PHONE])
    # A forged one is refused, and a number nobody owns changes nothing.
    forged = await _inbound(env, to=number_a, text="STOP", signer=Ed25519PrivateKey.generate())
    assert forged.status_code == 401
    assert (await _inbound(env, to="+15005550000", text="STOP")).status_code == 200


# -- The switch --------------------------------------------------------------------------


def _cookie(tenant: str, role: Role = Role.CLIENT_ADMIN) -> dict[str, str]:
    token, _ = create_access_token(AuthClaims(subject="u-1", role=role, tenant_id=tenant),
                                   secret=_JWT, ttl_seconds=300)
    return {"access_token": token}


async def test_texts_can_be_switched_on_only_with_a_sender(
        env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    a, client = env["a"], env["client"]
    body = {"enabled_channels": ["sms"]}
    assert (await client.put("/admin/outreach/settings", json=body,
                             cookies=_cookie(a, Role.CLIENT_AGENT))).status_code == 403
    ok = await client.put("/admin/outreach/settings", json=body, cookies=_cookie(a))
    assert ok.status_code == 200 and ok.json()["enabled_channels"] == ["sms"]
    monkeypatch.setenv("TELNYX_TENANTS", env["b"])  # a is no longer on Telnyx
    get_api_settings.cache_clear()
    refused = await client.put("/admin/outreach/settings", json=body, cookies=_cookie(a))
    assert refused.status_code == 422 and refused.json()["error_code"] == "SMS_NOT_READY"
