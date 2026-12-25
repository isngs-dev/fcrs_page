"""Send one of Rebecca's two texts (the ``sms_follow_up_due`` event, emitted after her call and
an hour before the meeting). Order: gate -> sender -> claim (dedupe) -> write -> send -> record.

Failure paths: a gate block or no sender returns its code (nothing sent, nothing retried); a
STOP'd number is suppressed; any other refusal fails the row and the event, loudly; a Telnyx
outage releases the claim and re-raises, so the outbox retries with backoff.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from common.auth import AuthClaims
from common.db import Database
from common.errors import NotFoundError, ValidationError
from common.logging import get_logger
from common.phone import to_e164

from api.agents import compliance
from api.agents.repository import add_suppression, finish_run, start_run
from api.config import get_api_settings
from api.llm.config_repository import get_llm_config
from api.rag.service import retrieve_hybrid
from api.sms_agent import repository as repo
from api.sms_agent.provider import SmsOptedOutError, TelnyxSms
from api.sms_agent.text import compose

_log = get_logger(__name__)

# What she says depends on how the call went (``call_agent.service.on_hangup`` outcomes).
MISSED_OUTCOMES = frozenset({"no_answer", "voicemail", "failed", "busy"})
# The first text also promotes the client's services (owner, 2026-12-24); the reminder doesn't.
_PROMOTE = (" Mostly, promote the company: say what one or two of its services (our_services) "
            "do for them, choosing what fits their enquiry. No services given: skip this.")
MISSED_BRIEF = ("She just tried to phone them about their enquiry and couldn't reach them: say "
                "so in a few words and give the easy next step (the booking link if there is "
                "one)." + _PROMOTE)
SPOKE_BRIEF = ("She has just finished a phone call with them: thank them in a few words and "
               "confirm the next step -- their booked meeting time if there is one, otherwise "
               "the booking link if there is one." + _PROMOTE)
REMINDER_BRIEF = ("Remind them that their meeting with the team is in about an hour, at the "
                  "time given, and that they can reply if they can't make it.")


def _telnyx_listed(tenant_id: str) -> bool:
    s = get_api_settings()
    tenants = {t.strip() for t in (s.telnyx_tenants or "").split(",") if t.strip()}
    return bool(s.telnyx_api_key and ("*" in tenants or tenant_id in tenants))


async def sender_number(db: Database, claims: AuthClaims) -> str | None:
    """The client's own Telnyx number (its calling number), or ``None`` when it can't text."""
    from api.call_agent.repository import get_call_config  # noqa: PLC0415 -- cycle

    if not _telnyx_listed(str(claims.tenant_id)):
        return None
    config = await get_call_config(db, claims)
    return to_e164(config.from_number) if config is not None and config.from_number else None


async def require_ready(db: Database, claims: AuthClaims) -> None:
    """Texts can't be switched on without a sender (``SMS_NOT_READY``)."""
    if await sender_number(db, claims) is None:
        raise ValidationError("Texts need the calling number on Telnyx.", code="SMS_NOT_READY")


async def provider_for_tenant(db: Database, claims: AuthClaims) -> Any:
    return TelnyxSms(str(get_api_settings().telnyx_api_key))


def meeting_time(starts_at: datetime, timezone: str) -> str:
    """"Wednesday, December 16 at 10:00 AM EST" in the meeting's own zone."""
    local = starts_at.astimezone(ZoneInfo(timezone))
    return (f"{local:%A, %B} {local.day} at {local.hour % 12 or 12}:{local:%M} "
            f"{'AM' if local.hour < 12 else 'PM'} {local:%Z}")


async def _booking_link(db: Database, claims: AuthClaims) -> str | None:
    """Where they can book: Calendly when connected, else the email sender's booking link."""
    from api.email_agent.config_repository import get_email_agent_config  # noqa: PLC0415
    from api.scheduling.calendar_config_repository import get_calendar_config  # noqa: PLC0415

    calendar = await get_calendar_config(db, claims)
    if calendar is not None and calendar.provider == "calendly" and calendar.scheduling_url:
        return str(calendar.scheduling_url)
    email = await get_email_agent_config(db, claims)
    return email.booking_url if email is not None else None


async def _next_meeting(db: Database, claims: AuthClaims, lead_id: str | None) -> str | None:
    from api.scheduling.repository import list_events_for_timeline  # noqa: PLC0415

    if not lead_id:
        return None
    now = datetime.now(UTC)
    booked = sorted((e for e in await list_events_for_timeline(
        db, claims, lead_ids=[lead_id], visitor_ids=[]) if e.status == "booked"
        and e.starts_at > now), key=lambda e: e.starts_at)
    return meeting_time(booked[0].starts_at, booked[0].timezone) if booked else None


async def _our_services(db: Database, claims: AuthClaims, summary: str | None) -> str | None:
    """What the client offers, from its own knowledge only (``None``: nothing to promote)."""
    config = await get_llm_config(db, claims)
    if config is None or not config.embedding_model:
        return None
    query = f"What services do you offer and how do they help? {summary or ''}".strip()
    found = await retrieve_hybrid(db, claims, query, k=get_api_settings().orchestrator_rag_k)
    return "\n".join(c.content for c in found.chunks) or None


async def _brief_and_facts(db: Database, claims: AuthClaims, contact: Any,
                           payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if payload["purpose"] == "reminder":
        starts = datetime.fromisoformat(payload["starts_at"])
        return REMINDER_BRIEF, {"meeting_time": meeting_time(starts, payload["timezone"])}
    outcome = payload.get("outcome")
    meeting = await _next_meeting(db, claims, contact.lead_id)
    facts = {"call_outcome": outcome, "call_summary": payload.get("summary"),
             "booked_meeting_time": meeting,
             "booking_link": None if meeting else await _booking_link(db, claims),
             "our_services": await _our_services(db, claims, payload.get("summary"))}
    return (MISSED_BRIEF if outcome in MISSED_OUTCOMES else SPOKE_BRIEF), facts


async def handle_sms_due(db: Database, claims: AuthClaims, payload: dict[str, Any]) -> str:
    from api.call_agent.repository import get_call_config  # noqa: PLC0415 -- cycle
    from api.contacts.repository import get_contact  # noqa: PLC0415
    from api.leads.repository import add_activity  # noqa: PLC0415

    contact_id, purpose = payload["contact_id"], payload["purpose"]
    run_id = await start_run(db, claims, agent="orchestrator")
    gate = await compliance.check(db, claims, contact_id=contact_id, channel="sms",
                                  now=datetime.now(UTC), run_id=run_id, purpose=purpose)
    await finish_run(db, claims, run_id, ok=True)  # a block is a decision, not a failure
    if not gate.ok:
        return str(gate.code)
    from_number = await sender_number(db, claims)
    if from_number is None:
        _log.warning("text not sent: no sender", extra={"event": "sms_not_ready"})
        return "SMS_NOT_READY"
    contact = await get_contact(db, claims, contact_id)
    to_number = to_e164(contact.phone or "") if contact is not None else None
    if contact is None or to_number is None:
        raise NotFoundError("The contact's number is gone.", code="CONTACT_NOT_FOUND")
    sms_id = await repo.claim(db, claims, dedupe_key=payload["dedupe_key"], contact_id=contact_id,
                              purpose=purpose, to_e164=to_number, from_e164=from_number)
    if sms_id is None:
        return "ALREADY_SENT"
    body: str | None = None
    try:
        brief, facts = await _brief_and_facts(db, claims, contact, payload)
        config = await get_call_config(db, claims)
        body = await compose(db, claims, brief=brief, company=config.company_name if config
                             else "our team", first_name=(contact.name or "").split(" ")[0] or None,
                             facts=facts)
        sent = await (await provider_for_tenant(db, claims)).send(
            from_e164=from_number, to_e164=to_number, text=body)
    except SmsOptedOutError as exc:  # they replied STOP: honour it everywhere we text from
        await repo.mark_failed(db, claims, sms_id, body=body, error=exc.code)
        await add_suppression(db, claims, channel="sms", value=to_number, reason="stop",
                              source="sms")
        return exc.code
    except ValidationError as exc:  # deterministic: fail the row and the event, loudly
        await repo.mark_failed(db, claims, sms_id, body=body, error=exc.code)
        raise
    except Exception:  # transient (or unknown): let the outbox retry it
        await repo.release(db, claims, sms_id)
        raise
    await repo.mark_sent(db, claims, sms_id, body=body,
                         provider_message_id=sent.provider_message_id)
    await db.execute(
        "INSERT INTO usage_costs (tenant_id, cost_id, kind, units, unit, cost_micros, ref_type, "
        "ref_id) VALUES ($1, $2, 'sms', 1, 'message', $3, 'sms', $2)",
        claims.tenant_id, sms_id, get_api_settings().sms_cost_micros)
    if contact.lead_id:
        await add_activity(db, claims, contact.lead_id, type="agent_sms_sent",
                           payload={"sms_id": sms_id, "purpose": purpose, "text": body},
                           actor="system:agents")
    return "sent"
