"""Planner: default cadence (A1 D3) -> policy -> campaign + plan + tasks in one transaction."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from common.auth import AuthClaims
from common.db import Database
from common.errors import NotFoundError
from common.phone import to_e164

from api.agents.compliance import consent_allows
from api.agents.models import AgentTask, ConsentRef, OutreachPlan, PlanKind, PolicyNote
from api.agents.outreach_repository import (
    PlannedTask,
    create_campaign,
    create_plan_with_tasks,
    touch_stats,
)
from api.agents.policy import GateInputs, validate
from api.agents.repository import AgentSettings, get_agent_settings, latest_consent
from api.contacts.repository import get_contact, get_contact_timezone
from api.intake.parsers import phone_zones

_DAY = timedelta(days=2)


ACK_INTENT = ("Acknowledge their enquiry: thank them, give a short, useful overview related to "
              "what they asked about, and offer a time with our team.")
HELPFUL_INTENT = ("Day-2 follow-up: share something genuinely helpful related to their need, "
                  "and offer a short call.")
SECOND_CALL_INTENT = "Second call: answer questions and offer to book a meeting."
FINAL_INTENT = "Last friendly check-in; easy way to book or opt out."
MORE_HELP_INTENT = ("Another follow-up: share something new and genuinely helpful related to "
                    "their need -- not a repeat of an earlier email -- and offer a short call.")
_LAST_GAP = timedelta(days=3)  # the final check-in comes a little after the rest
# With a call first, the acknowledgment waits this long: a call that connects turns it into
# the thank-you (``after_call``), so the lead gets one email, not an acknowledgment AND a
# thank-you minutes apart; an unanswered call still gets it within 15 minutes.
ACK_AFTER_CALL = timedelta(minutes=15)


def inbound_steps(settings: AgentSettings, call_intent: str | None = None) -> list[AgentTask]:
    """Plan 1.4 (2026-11-17), the new-enquiry sequence, sized per chatbot (owner, 2026-12-18:
    ``follow_up_calls`` / ``follow_up_emails``). The first call rings right away when they
    asked for one (with no number to ring that call isn't made); the acknowledgment follows;
    the other emails and calls alternate two days apart; the last email is a final check-in
    three days on -- then nothing more. The defaults (2 calls, 3 emails) are the original day
    0/2/4/7 plan. Each call is one attempt: the next call is the retry. Consent, window, gap
    and touch limits still apply (``policy.validate``)."""
    calls, emails = settings.follow_up_calls, settings.follow_up_emails
    start = timedelta(minutes=settings.first_inbound_email_delay_minutes)
    first: list[AgentTask] = []
    if calls:
        calls -= 1  # the right-away call's slot, used only when they asked for a call
        if call_intent:  # a call that connects turns the acknowledgment into its thank-you
            start = max(start, ACK_AFTER_CALL)
            first = [AgentTask(channel="call", offset=timedelta(0), goal="book_meeting",
                               intent=call_intent, max_attempts=1)]
    steps = [*first, AgentTask(channel="email", offset=start, goal="acknowledge",
                               intent=ACK_INTENT, max_attempts=3)]
    helpful, final = max(emails - 2, 0), emails >= 2
    at = start
    while helpful or calls:
        if helpful:
            at += _DAY
            steps.append(AgentTask(channel="email", offset=at, goal="follow_up",
                                   intent=HELPFUL_INTENT if helpful == emails - 2
                                   else MORE_HELP_INTENT, max_attempts=3))
            helpful -= 1
        if calls:
            at += _DAY
            steps.append(AgentTask(channel="call", offset=at, goal="book_meeting",
                                   intent=SECOND_CALL_INTENT, max_attempts=1))
            calls -= 1
    if final:
        steps.append(AgentTask(channel="email", offset=at + _LAST_GAP, goal="re_engage",
                               intent=FINAL_INTENT, max_attempts=3))
    return steps


def default_plan(kind: PlanKind, settings: AgentSettings) -> OutreachPlan:
    """Inbound: the day 0/2/4/7 sequence (``inbound_steps``). Outbound: email d0, call d2,
    email d4."""
    if kind == "inbound_auto":
        return OutreachPlan(kind=kind, steps=inbound_steps(settings))
    start = timedelta(0)
    return OutreachPlan(kind=kind, steps=[
        AgentTask(channel="email", offset=start, goal="follow_up",
                  intent="Follow up on their enquiry and offer help or a meeting.",
                  max_attempts=3),
        AgentTask(channel="call", offset=start + _DAY, goal="book_meeting",
                  intent="Answer questions and offer to book a meeting.",
                  max_attempts=settings.max_call_attempts),
        AgentTask(channel="email", offset=start + 2 * _DAY, goal="re_engage",
                  intent="Last friendly check-in; easy way to book or opt out.",
                  max_attempts=3),
    ])


FORM_CALL_INTENT = ("They just filled in the contact form on our website a moment ago: thank "
                    "them, follow up on the service they picked and the message they wrote, "
                    "answer questions and offer to book a meeting.")


CHAT_CALL_INTENT = ("They were just chatting with us on our website and shared their number: "
                    "thank them, pick up where the chat left off, answer questions and offer to "
                    "book a meeting.")
# A chat call waits until the visitor has gone this quiet (or said goodbye) -- dispatch.
# Owner, 2026-11-17: 30 s (was 2 min) -- the call must not depend on a goodbye being typed.
CHAT_IDLE = timedelta(seconds=30)


def call_first_steps(settings: AgentSettings, intent: str = FORM_CALL_INTENT
                     ) -> list[AgentTask]:
    """A website form (or a chat) that asked for a call: ring right away (speed to lead),
    then the day 0/2/4/7 sequence. The gate still keeps the call inside the contact's window."""
    return inbound_steps(settings, call_intent=intent)


@dataclass(frozen=True)
class PlanOutcome:
    plan_id: str | None
    notes: list[PolicyNote]


async def create_plan(
    db: Database,
    claims: AuthClaims,
    *,
    contact_id: str,
    kind: PlanKind,
    goal: str | None,
    now: datetime,
    campaign_id: str | None = None,
    channels: list[str] | None = None,
    steps: list[AgentTask] | None = None,
) -> PlanOutcome:
    """Plan outreach for a contact. ``plan_id`` is ``None`` when policy allows nothing
    (``NO_ALLOWED_CHANNEL`` in the notes). A second active plan -> ``PLAN_ALREADY_ACTIVE``.

    ``campaign_id`` puts the plan in an existing campaign (one per import/command,
    A5 J8) instead of a new one; ``channels`` limits the plan to those channels."""
    contact = await get_contact(db, claims, contact_id)
    if contact is None:
        raise NotFoundError("Contact not found.", code="CONTACT_NOT_FOUND")
    settings = await get_agent_settings(db, claims)
    if channels is not None:
        settings = replace(settings, enabled_channels=tuple(
            ch for ch in settings.enabled_channels if ch in channels))
    consents = {ch: await latest_consent(db, claims, contact_id, ch) for ch in ("email", "call")}
    stats = await touch_stats(db, claims, contact_id, now=now)
    inputs = GateInputs(
        consent_ok={ch: consent_allows(ch, c) for ch, c in consents.items()},
        timezone=await get_contact_timezone(db, claims, contact_id),
        touches=stats.touches,
        last_touch_at=stats.last_touch_at,
        phone_zones=phone_zones(to_e164(contact.phone or "")),
    )
    proposal = OutreachPlan(kind=kind, steps=steps) if steps else default_plan(kind, settings)
    plan, notes = validate(proposal, settings, inputs, now)
    if plan is None:
        return PlanOutcome(plan_id=None, notes=notes)

    used = {s.channel for s in plan.steps}
    plan = plan.model_copy(update={"lawful_basis": {
        ch: ConsentRef(consent_id=c.consent_id, basis=c.basis)
        for ch, c in consents.items() if c is not None and ch in used
    }})
    tasks = [
        PlannedTask(step_index=i, channel=s.channel, goal=s.goal, intent=s.intent,
                    scheduled_at=now + s.offset, max_attempts=s.max_attempts)
        for i, s in enumerate(plan.steps)
    ]
    async with db.acquire() as conn, conn.transaction():
        if campaign_id is None:
            campaign_id = await create_campaign(
                conn, claims, name=f"{kind} {now:%Y-%m-%d}", kind=kind, goal=goal)
        plan_id = await create_plan_with_tasks(
            conn, claims, campaign_id=campaign_id, contact_id=contact_id,
            plan=plan.model_dump(mode="json"),
            policy_notes=[n.model_dump() for n in notes], tasks=tasks,
        )
    return PlanOutcome(plan_id=plan_id, notes=notes)
