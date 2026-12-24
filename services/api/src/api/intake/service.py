"""Lead intake pipeline (A10 I1-I4): one path for forms, Meta e-mails and the Meta API.

normalised fields -> A5 row rules -> lead (or the person's existing lead) ->
consent evidence -> the same post-capture steps as a widget lead. Invalid input
is rejected into the intake queue with its reasons -- never guessed or repaired.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from common.auth import AuthClaims
from common.db import Database
from common.errors import ValidationError
from common.logging import get_logger
from common.phone import to_e164

from api.agents import hooks as agent_hooks
from api.agents.imports import check_row
from api.contacts.repository import (
    get_contact,
    get_contact_id_by_identity,
    set_contact_timezone,
    update_contact,
)
from api.intake import meta
from api.intake import repository as repo
from api.intake.parsers import (
    Normalised,
    booking_at,
    infer_timezone,
    normalise,
    phone_country,
)
from api.leads.repository import add_activity, create_lead, update_lead_phone
from api.scheduling.reminder_repository import create_reminder_jobs
from api.scheduling.repository import get_availability, record_form_booking

_MAX_ANSWERS = 30
_log = get_logger(__name__)


def preview(lead: Normalised) -> dict[str, Any]:
    """What the queue shows an admin (the fields we read; never the raw message)."""
    return {"values": lead.values, "answers": dict(list(lead.answers.items())[:_MAX_ANSWERS]),
            "form": lead.form, "campaign": lead.campaign, "call_consent": lead.call_consent,
            "text_consent": lead.text_consent}


async def _existing_lead(db: Database, claims: AuthClaims, email: str | None,
                         phone: str | None) -> tuple[str, str] | None:
    """``(lead_id, contact_id)`` already linked to this person (by email, then phone), if any
    (A10 I2)."""
    for identity_type, value in (("email", email), ("phone", phone)):
        if not value:
            continue
        contact_id = await get_contact_id_by_identity(db, claims, identity_type=identity_type,
                                                      identity_value=value)
        if contact_id is not None:
            contact = await get_contact(db, claims, contact_id)
            if contact is not None and contact.lead_id:
                return contact.lead_id, contact_id
    return None


async def _new_number_hours(db: Database, claims: AuthClaims, contact_id: str, phone: str,
                            timezone: str | None) -> None:
    """A new number from another country brings its own zone (owner, 2026-11-25): the old
    number's zone would ring it at night. No zone for it clears the old one, so the call
    waits with CONTACT_TIMEZONE_UNKNOWN rather than ringing at a guessed hour."""
    contact = await get_contact(db, claims, contact_id)
    if contact is None or not contact.phone or phone_country(contact.phone) == phone_country(phone):
        return
    try:
        await set_contact_timezone(db, claims, contact_id, timezone)
    except ValidationError:  # a zone the form made up
        await set_contact_timezone(db, claims, contact_id, None)


def _consents(lead: Normalised, *, source: str, intake_id: str, email: str | None,
              phone: str | None, config: repo.IntakeConfig, now: datetime
              ) -> list[dict[str, Any]]:
    """I3: the submission is email permission; AI calls only with a yes to the exact
    call-consent wording the client's form shows. Texts (owner, 2026-12-24): only a yes to the
    website form's own texts-only box, with its wording saved -- calls and texts never imply
    each other, and Facebook leads never get texts."""
    origin = "meta" if source.startswith("meta") else "form"
    evidence = {"intake_id": intake_id, "source": source, "form": lead.form,
                "campaign": lead.campaign, "submitted_at": now.isoformat()}
    given: list[dict[str, Any]] = []
    if email:
        given.append({
            "channel": "email", "basis": "express_consent", "source": origin,
            "wording": config.form_consent_wording or (
                f"Submitted the {lead.form or 'lead'} form asking to be contacted."),
            "evidence": evidence})
    if lead.call_consent and phone and config.call_consent_wording:
        given.append({
            "channel": "call", "basis": "express_written_consent", "source": origin,
            "wording": config.call_consent_wording, "evidence": {**evidence, "answer": "yes"}})
    if lead.text_consent and phone and source == "web_form":
        if config.sms_consent_wording:
            given.append({
                "channel": "sms", "basis": "express_written_consent", "source": origin,
                "wording": config.sms_consent_wording,
                "evidence": {**evidence, "answer": "yes", "box": "texts",
                             "number_ends": (to_e164(phone) or "")[-4:]}})
        else:
            _log.warning("form asked for texts but its wording isn't saved",
                         extra={"event": "intake_text_wording_missing"})
    return given


async def _record_booking(db: Database, claims: AuthClaims, lead: Normalised, *, lead_id: str,
                          intake_id: str, email: str | None, name: str | None,
                          timezone: str | None, now: datetime) -> None:
    """A future call booked on the form becomes a ``form`` schedule event (the site already
    sent the invite): the slot counts as taken and Rebecca offers to keep or reschedule it.
    A past one, or one at an already-booked time, is left on the lead's answers only."""
    booked = booking_at(lead, timezone)
    if booked is None or booked[0] <= now:
        return
    starts_at, zone = booked
    availability = await get_availability(db, claims)
    minutes = int((availability.rules if availability else {}).get("slot_minutes", 30))
    event_id = await record_form_booking(
        db, claims, ref=f"form:{intake_id}", starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=minutes), timezone=zone, lead_id=lead_id,
        email=email, name=name,
        consent={"granted": True, "purpose": "booking", "source": "form",
                 "intake_id": intake_id, "captured_at": now.isoformat()})
    if event_id is not None:  # Rebecca sends its 3d/24h/1h reminders (owner, 2026-11-16)
        await create_reminder_jobs(db, claims, event_id=event_id, starts_at=starts_at, now=now)


async def ingest(db: Database, claims: AuthClaims, *, source: str, intake_id: str,
                 lead: Normalised, config: repo.IntakeConfig) -> str:
    """Turn one recorded intake event into a lead. Returns the event's new status."""
    from api.leads.routes import after_capture  # noqa: PLC0415 -- leads.routes is an app module

    now = datetime.now(UTC)
    row, reasons = check_row(dict(lead.values), 1, now.date())
    if row is None:
        await repo.set_event(db, claims, intake_id, status="rejected",
                             reason=",".join(reasons), fields=preview(lead))
        return "rejected"
    timezone = row.timezone or (lead.booking[1] if lead.booking else None) or infer_timezone(
        row.phone)
    consents = _consents(lead, source=source, intake_id=intake_id, email=row.email,
                         phone=row.phone, config=config, now=now)
    # Texts follow the call plan (sms_agent); they are consent, not a plan channel.
    channels = [c["channel"] for c in consents if c["channel"] != "sms"]
    answers = {"form": lead.form, "campaign": lead.campaign, "source": source,
               "answers": dict(list(lead.answers.items())[:_MAX_ANSWERS])}

    found = await _existing_lead(db, claims, row.email, row.phone)
    if found is not None:  # a known person: same lead, same contact, no second plan
        existing, contact_id = found
        if row.name:  # the name they just typed wins (live 2026-11-19: it was dropped)
            await update_contact(db, claims, contact_id, name=row.name)
        if row.phone and "call" in channels:  # owner, 2026-11-25: ring the number just given
            await _new_number_hours(db, claims, contact_id, row.phone, timezone)
            await update_lead_phone(db, claims, existing, row.phone)
        await add_activity(db, claims, existing, type="intake_form_answers", payload=answers,
                           actor="system:intake")
        await _record_booking(db, claims, lead, lead_id=existing, intake_id=intake_id,
                              email=row.email, name=row.name, timezone=timezone, now=now)
        await agent_hooks.inbound_lead_created(
            db, claims, lead_id=existing, channels=channels, version=None, timezone=timezone,
            form=lead.form or source, consents=consents, answers=lead.answers)
        await repo.set_event(db, claims, intake_id, status="accepted", reason="EXISTING_LEAD",
                             lead_id=existing, fields=preview(lead))
        return "accepted"

    lead_id = await create_lead(
        db, claims, visitor_id=f"intake:{intake_id}", name=row.name, email=row.email,
        phone=row.phone, source=source,
        consent={"granted": True, "purpose": "lead_followup",
                 "text": consents[0]["wording"] if consents else "", "source": source,
                 "captured_at": now.isoformat()})
    await add_activity(db, claims, lead_id, type="intake_form_answers", payload=answers,
                       actor="system:intake")
    await _record_booking(db, claims, lead, lead_id=lead_id, intake_id=intake_id,
                          email=row.email, name=row.name, timezone=timezone, now=now)
    await after_capture(db, claims, lead_id, channels=channels, version=None,
                        timezone=timezone, form=lead.form or source, consents=consents,
                        answers=lead.answers)
    await repo.set_event(db, claims, intake_id, status="accepted", lead_id=lead_id,
                         fields=preview(lead))
    return "accepted"


async def receive(db: Database, claims: AuthClaims, *, source: str, external_id: str,
                  lead: Normalised) -> str:
    """Record (once per source id) and ingest. A repeat returns ``duplicate``."""
    config = await repo.get_config(db, claims)
    intake_id, created = await repo.record_event(
        db, claims, source=source, external_id=external_id, status="pending",
        fields=preview(lead))
    if not created:
        return "duplicate"
    if not config.enabled:
        await repo.set_event(db, claims, intake_id, status="rejected", reason="INTAKE_DISABLED")
        return "rejected"
    return await ingest(db, claims, source=source, intake_id=intake_id, lead=lead, config=config)


async def handle_meta_lead(db: Database, claims: AuthClaims, payload: dict[str, Any]) -> str:
    """Outbox handler (A10 I7): fetch the lead from the Graph API, then ingest it.
    Transient Graph errors propagate (the outbox retries with backoff)."""
    event = await repo.get_event(db, claims, payload["intake_id"])
    if event is None or event.status != "pending":
        return "ALREADY_HANDLED"
    config = await repo.get_config(db, claims)
    token = await repo.get_page_token(db, claims)
    if token is None or not config.enabled:
        reason = "META_NOT_CONNECTED" if token is None else "INTAKE_DISABLED"
        await repo.set_event(db, claims, event.intake_id, status="rejected", reason=reason)
        return reason
    try:
        fields = await meta.graph_client.fetch_lead(event.external_id, token)
    except meta.MetaLeadError as exc:
        await repo.set_event(db, claims, event.intake_id, status="rejected", reason=exc.code)
        return exc.code
    return await ingest(db, claims, source="meta_api", intake_id=event.intake_id,
                        lead=normalise(fields), config=config)
