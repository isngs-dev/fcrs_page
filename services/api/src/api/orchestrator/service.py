"""Orchestrator turn pipeline -- the brain's judgement layer (S10.2, S10.5).

``answer_turn`` composes the modules S2-S6 already shipped, plus S10.2's own
intent gate + 3-way decision, into one turn: resolve the tenant's LLM config,
resolve the tenant's orchestrator config, get-or-create the conversation,
store the user turn, classify intent, branch on intent (chit-chat -> direct
answer, scheduling_request -> escalate, off_topic -> decline unless the
knowledge base covers it (a call is offered on the 3rd in a row),
question/other -> grounded RAG answer), store the assistant turn, and return the
answer + decision + sources. No new RAG/LLM/store *mechanisms* -- this module
only composes their existing public functions, always with the caller's own
VISITOR ``claims``.

No silent fallback (CLAUDE.md §3): a misconfigured tenant fails before any
store write (decision 9); a runtime classify/RAG/LLM failure fails loud AFTER
the user turn is durably stored -- never a fabricated answer, never data
loss. Branch selection is a PURE function of the closed-set intent label
and whether retrieval found anything -- no fuzzy LLM-decided branching. The
retrieval confidence is still recorded on every grounded turn (analytics),
but no longer gates answering (see "Grounded path" below).

S10.5 splits the pipeline at the LLM call (decision 1): ``_resolve_turn``
runs everything BEFORE a ``generate``/``stream`` call and returns a
discriminated plan (``_ReplayOutcome`` | ``_FixedOutcome`` | ``_GeneratePlan``);
``_finalize_generation`` is the single home of the post-generate guardrail
scan + degrade logic, shared by both the non-streaming ``answer_turn`` and
the streaming ``answer_turn_stream``. This keeps the two delivery modes from
ever drifting -- a turn-cap or guardrail fix is made once, not twice.

Grounded path (answer-directly): any retrieved knowledge goes to the model
with the grounding prompt, whatever its confidence score -- no pre-generation
confidence band. A generation carrying ``_NO_ANSWER_SENTINEL`` escalates to
the booking offer at the post-generation seam; there is no "tell me more"
clarify step, so an unanswerable question never loops the visitor.
"""
from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from common.auth import AuthClaims
from common.db import Database
from common.errors import ValidationError
from common.logging import get_logger

from api.agents import hooks as agent_hooks
from api.agents.repository import get_agent_settings
from api.call_agent.repository import get_call_config
from api.config import get_api_settings
from api.contacts.repository import get_contact_id_by_identity
from api.conversation_store.repository import (
    append_message,
    count_messages,
    create_conversation,
    get_last_assistant_decision,
    get_message,
    get_recent_assistant_actions,
    get_recent_assistant_intents,
    get_working_memory,
)
from api.ingestion.repository import tenant_has_approved_pricing
from api.llm.config_repository import LLMConfig, get_llm_config
from api.llm.factory import provider_for
from api.llm.provider import ChatMessage, LLMError, LLMProvider
from api.orchestrator import identity_capture
from api.orchestrator.config_repository import get_orchestrator_config
from api.orchestrator.guardrails import scan_output, unstated_commitments, unsupported_prices
from api.qualification import repository as qualification
from api.qualification import service as qualification_service
from api.rag.service import HybridMatch, HybridResult, retrieve_hybrid
from api.scheduling.repository import ScheduleEvent, get_availability, get_upcoming_booking

_log = get_logger(__name__)

Decision = Literal["answer", "clarify", "escalate", "blocked"]


@dataclass(frozen=True)
class Source:
    """A cited chunk, surfaced to the caller -- identifiers + score only."""

    doc_id: str
    chunk_id: str
    score: float | None
    matched_by: list[str]


@dataclass(frozen=True)
class TurnResult:
    """The outcome of one turn -- returned by ``answer_turn``.

    ``intent`` and ``guardrail_flag`` are carried for the route's PII-safe log
    line only (closed-set, non-PII labels) -- ``ChatMessageResponse`` does not
    surface them (decision 10/S10.3 decision 6: stored for analytics, not
    part of the public response). ``action`` (S10.3) IS surfaced -- it tells
    the widget whether to render the consent-gated lead form.
    """

    conversation_id: str
    message_id: str
    reply: str
    decision: str
    confidence: float | None
    sources: list[Source]
    intent: str | None = None
    action: str | None = None
    guardrail_flag: str | None = None
    # Booking details read from the visitor's message (name/email/date) --
    # pre-fills the booking card/lead form; never stored, response-only.
    prefill: dict[str, str] | None = None


# -- S10.5 decision 1: the discriminated plan returned by ``_resolve_turn`` --
# everything BEFORE a generate/stream call is single-sourced here; both
# ``answer_turn`` and ``answer_turn_stream`` call it and branch on the type.


@dataclass(frozen=True)
class _ReplayOutcome:
    """A step-4 idempotent-replay hit -- the stored reply, returned verbatim.

    No generation, no stream, no store (the row already exists).
    """

    conversation_id: str
    message_id: str
    reply: str
    decision: str
    confidence: float | None
    sources: list[Source]
    intent: str | None
    action: str | None
    guardrail_flag: str | None


@dataclass(frozen=True)
class _FixedOutcome:
    """A fully-decided, no-generation turn -- the reply is a trusted constant.

    Covers the turn-cap escalate, the ``off_topic``/``scheduling_request``
    escalate, ``clarify``, and the sub-floor-confidence escalate. Never
    scanned by ``scan_output`` (S10.3 decision 4) -- these are our own
    literals, not model output.
    """

    conversation_id: str
    assistant_id: str | None
    reply: str
    decision: str
    confidence: float | None
    sources: list[Source]
    intent: str | None
    action: str | None
    grounded: bool
    tokens: int | None
    prefill: dict[str, str] | None = None


@dataclass(frozen=True)
class _GeneratePlan:
    """The two branches that call the LLM: grounded ``answer`` and ``chitchat``.

    ``grounded`` distinguishes them (True = grounded-answer -> real
    ``sources``/``confidence``; False = chit-chat -> ``sources=[]``/
    ``confidence=None``). ``provider`` is carried alongside ``model`` so the
    caller never re-resolves the tenant's LLM config or re-classifies.
    """

    conversation_id: str
    assistant_id: str | None
    prompt: list[ChatMessage]
    grounded: bool
    decision: str
    confidence: float | None
    sources: list[Source]
    intent: str | None
    model: str
    provider: LLMProvider
    # Code-owned text appended to a successful ``answer`` (never to an escalate
    # or a guardrail block) -- e.g. the phone ask with its call-consent
    # disclosure, which must be exact, so the model never writes it.
    # ``suffix_intent`` replaces the stored intent when the suffix is shown.
    suffix: str | None = None
    suffix_intent: str | None = None
    # Plan 2.6: the retrieved pricing documents' text when this client has approved pricing
    # documents (the strict rule is on); ``None`` when it hasn't (the rule is off).
    pricing_context: str | None = None


@dataclass(frozen=True)
class _FinalizedGeneration:
    """The result of ``_finalize_generation`` -- the field bundle the caller
    stores + returns. ``tokens`` is deliberately NOT included here (decision
    8: streamed turns store ``tokens=None``, non-streaming stores the real
    ``output_tokens`` -- the caller supplies that itself)."""

    reply: str
    decision: str
    sources: list[Source]
    grounded: bool
    action: str | None
    guardrail_flag: str | None
    resolve_escalate_action: bool = False


# -- Intent taxonomy (decision 1) -- a fixed, code-owned label set. Only the
# numeric thresholds are tenant-tunable; the taxonomy itself is not.
_INTENT_LABELS: list[str] = ["question", "chitchat", "scheduling_request", "off_topic", "other"]

# Bare label names alone under-specify "off_topic" vs "question": a
# grammatically well-formed question unrelated to this business (e.g. "What
# is the capital of France?" or "Who is the President of India?") has no
# signal distinguishing it from a genuine on-topic "question" without this.
# Passed to `provider.classify()`'s `label_descriptions` (classify_matching.py)
# so the classify prompt states each label's MEANING, not just its name --
# still code-owned/domain-agnostic (no real tenant/business facts), so this
# stays consistent across every tenant regardless of what they sell.
_INTENT_LABEL_DESCRIPTIONS: dict[str, str] = {
    "question": (
        "a genuine question about THIS business -- its products, services, "
        "pricing, policies, hours, or how to get help from it"
    ),
    "chitchat": "a greeting, pleasantry, or small talk that is not asking anything specific",
    "scheduling_request": (
        "an explicit request to book or schedule a call, meeting, appointment, "
        "visit, inspection, or consultation, or to talk to a person/sales rep"
    ),
    "off_topic": (
        "unrelated to this business -- general knowledge trivia, current "
        "events, other companies, public figures, politics, or any topic "
        "this business's assistant would not be expected to answer"
    ),
    "other": "does not clearly fit any of the above",
}

_NO_ANSWER_SENTINEL = "NO_ANSWER_FOUND"

_FORMATTING_RULES = (
    " Formatting rules: write short plain paragraphs. You may use **bold**, "
    "*italic*, and `inline code`. Never use markdown tables, bullet points "
    "(- or *), headings (#), blockquotes (>), or numbered-list markdown; when "
    "listing or comparing options, write them as short sentences or as plain "
    'lines like "1) ..." on separate lines. Keep the whole reply concise -- '
    "roughly 2-4 sentences, and well under 1000 characters. Cover only what "
    "directly answers the question; do not restate the question, pad with "
    "filler, or add generic caveats. Still give a specific, useful answer -- "
    "do not cut real substance just to hit a shorter length."
    " Tone rules: be factual and measured, like a knowledgeable staff member. "
    "Never overpromise or exaggerate -- no guarantees, superlatives (best, "
    "fastest, #1, unbeatable), hype, urgency, or exclamation-heavy sales talk "
    "unless the context states it verbatim. If something depends on an "
    "inspection, quote, or the customer's situation, say so plainly."
    " If the visitor wants to book an inspection, estimate, or call, ask for "
    "their name, email, and phone number (and their preferred date and time if "
    "they haven't said) -- never an address or other personal details. Never "
    "say a time is available, that anything is booked or confirmed, or that "
    "their details were recorded or someone will contact them: the booking "
    "form checks availability and the visitor confirms there."
)

_GROUNDING_SYSTEM_PROMPT = (
    "You are a helpful assistant for this business. Answer the user's "
    "question using ONLY the context provided below. Do not ask the visitor for details "
    "(ZIP codes, budgets, figures, documents) to work something out yourself unless the "
    "context shows exactly how to use them: custom estimates, quotes and assessments of "
    "their market are done by our team, so say the team can do that and offer to connect "
    "them. If the context does not contain the answer, reply with `NO_ANSWER_FOUND | ` "
    "followed by one or two short sentences to the visitor in your own words: acknowledge "
    "what they asked or shared and say our team can help with exactly that -- offer to "
    "connect them only if you haven't already offered in this conversation -- no prices, "
    "numbers, promises or facts beyond the context. Never "
    "ask for their phone number yourself. Never apologize, never invent facts, prices, or "
    "commitments. Never ask for a date or time, and never say you have noted one: bookings "
    "are made in the booking form, which opens when they ask to book. When the visitor tells "
    "you what they need rather than asking a question (for example, more leads for their "
    "business) and the context shows we offer it, open with one short line such as \"Sure, "
    "we can help with that.\" and then explain how -- this one line is not filler. "
    # Owner, 2026-12-02: as on the calls (T16) -- "how exactly will you help me?" gets one
    # example walked through, not the feature list again.
    "When the visitor asks how it works or how exactly you would help them, or asks again "
    "about something already explained in this conversation, don't repeat what you said "
    "before: walk them through one short example of it working for someone like them, step "
    "by step, in 3 or 4 short sentences, using only what the context says the service does: "
    "for a business, one customer it wants to win -- how that person finds them, what happens "
    "when they reach out, and what the business ends up with; for anyone else, what they "
    "would do and what happens next. Make it a little story, not a list of features: start "
    "with the everyday moment that person needs it (what just happened to them) and follow "
    "them through. Present it as an example, never as a real customer, and add no numbers, "
    "results, names or promises the context doesn't give."
    + _FORMATTING_RULES
)

_NO_CONTEXT_LINE = "(no relevant knowledge was found)"

# Chit-chat branch: a brief, ungrounded reply -- NO RAG context block. The
# model must not answer business-specific questions from this prompt; it
# should redirect the visitor to ask about the business instead.
_CHITCHAT_SYSTEM_PROMPT = (
    "Reply briefly and warmly. Do NOT answer business-specific questions or "
    "invent facts, prices, or commitments; if asked something specific, "
    "invite them to ask about the business."
    + _FORMATTING_RULES
)

# Fixed escalate template (S10.4 decision 7) -- scheduling-forward AND
# consent-forward, phrased to work under EITHER action outcome
# (schedule_cta/lead_form -- decision 5 makes the choice conditional on
# tenant availability, so the copy itself never hard-commits to "book a
# call" being the only path). The widget renders the S8.1 booking UI or the
# S7.1 lead form depending on which `action` the turn carries.
_ESCALATE_REPLY = (
    "I'd like to respond more precisely - let's get you a proper answer "
    "from someone on the team. Book a call if that's available, or share "
    "your name and email below and I'll make sure it gets to the right "
    "person. Happy to help with anything else in the meantime, too."
)

# The same hand-off for a visitor who already gave their details (tester feedback 2026-12-01:
# "share your name and email below" after they had -- asked twice).
_ESCALATE_KNOWN_REPLY = (
    "I'd like to get you a proper answer from someone on the team. You can book a call below, "
    "or I'll pass your question on and they'll reach you at {email}. Happy to help with "
    "anything else in the meantime, too."
)


async def _calls_chat_leads(db: Database, claims: AuthClaims, timezone: str | None) -> bool:
    """The calling agent can ring this chat lead right now: calls are an enabled channel for
    inbound leads and it's inside the calling hours where they are (browser zone)."""
    from api.agents.compliance import in_window  # noqa: PLC0415 -- agents import orchestrator

    settings = await get_agent_settings(db, claims)
    try:
        zone = ZoneInfo(timezone or "America/New_York")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("America/New_York")
    return ("call" in settings.enabled_channels and settings.inbound_auto_enabled
            and in_window(datetime.now(zone), settings))


async def _known_visitor(db: Database, claims: AuthClaims, reply: str, action: str | None,
                         prefill: dict[str, str] | None) -> tuple[str, dict[str, str] | None]:
    """A booking card or lead form for a visitor we know: their details filled in and never
    asked for again (tester feedback 2026-12-01)."""
    if action not in ("schedule_cta", "lead_form"):
        return reply, prefill
    lead = await identity_capture.visitor_lead(db, claims)
    if lead is None:
        return reply, prefill
    known = {k: v for k, v in (("name", lead.name), ("email", lead.email),
                               ("phone", lead.phone)) if v}
    if not known:
        return reply, prefill
    if reply == _ESCALATE_REPLY and lead.email:
        reply = _ESCALATE_KNOWN_REPLY.format(email=lead.email)
    return reply, {**known, **(prefill or {})}


# Off-topic questions (general knowledge, other companies, ...): say so
# plainly and steer back -- no booking push for a question the business
# never offered to answer. Only a visitor who keeps going off-topic
# (_OFF_TOPIC_BOOKING_AFTER in a row) is offered a call instead.
_OFF_TOPIC_REPLY = (
    "That's outside what I can help with here -- I'm set up to answer "
    "questions about our services. Is there anything about those I can help "
    "you with?"
)
_OFF_TOPIC_BOOKING_REPLY = (
    "It looks like these questions are outside what I can help with here. "
    "If it would help, you can book a call with our team below -- they'll be "
    "happy to talk through what you need."
)
_OFF_TOPIC_BOOKING_AFTER = 3  # the Nth off-topic question in a row offers the call
# Plan 2.6: what a visitor hears instead of a price the approved pricing documents don't state.
_QUOTE_REPLY = (
    "Pricing depends on the details of your project, so our team will give you an exact quote. "
    "You can book a short call below, or share your details and they'll be in touch.")

# Fixed scheduling_request template -- the visitor explicitly ASKED to book,
# so ask for the details in the chat (no card yet). Their reply triggers the
# booking-details step (Step 5.6), which opens the booking card pre-filled --
# including any date/time they already gave here. Never promises a slot.
_SCHEDULING_REPLY = (
    "Happy to help you book that! Please share your name, email and phone "
    "number, and I'll bring up the available times for you to confirm."
)

# Fixed turn-cap template (S10.4 decision 7; retuned once the reply text
# actually reaches the screen instead of being overwritten by the widget's
# now-removed hardcoded apology). Same dual-purpose (schedule_cta-or-
# lead_form) phrasing as _ESCALATE_REPLY, but acknowledges the long
# conversation and drops the earlier "if that's available" hedge -- the
# widget already renders whichever card the `action` actually resolves to
# (calendar or lead form) directly beneath this reply, so the copy no longer
# needs to hedge its own uncertainty; it still never hard-promises a
# calendar (dual-purpose, per decision 7 -- the fallback may still resolve
# to lead_form).
_TURN_CAP_REPLY = (
    "We've covered a lot here -- let's connect you with someone from our "
    "team who can help further. Book a call, or share your name and email "
    "below and confirm you're happy for us to contact you, and we'll reach "
    "out."
)

# Booking details typed into the chat (the scheduling reply asks for name,
# email, phone). An email address triggers the booking-details step; so does a
# phone number right after the bot asked for details. Both are found by regex
# in the visitor's own words, never taken from the model.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"\+?\(?\d[\d\s().-]{8,}\d")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_BOOKING_CONTEXT_MESSAGES = 6  # recent visitor messages the extractor reads
# Live 2026-11-29: "2nd Dec at 1.30pm" was classified as a question; the model "noted" the time
# and nothing was booked. A day AND a time in their message is a booking request.
_MONTHS = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
           r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
_A_DAY = re.compile(
    rf"\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{_MONTHS})\b|(?:{_MONTHS})\.?\s+\d{{1,2}}"
    r"(?:st|nd|rd|th)?\b|(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b"
    r"|today\b|tomorrow\b|\d{1,2}[/-]\d{1,2}\b)", re.I)
_A_TIME = re.compile(r"\b\d{1,2}(?:[:.]\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)(?=\W|$)|\b\d{1,2}:\d{2}\b",
                     re.I)


def _names_day_and_time(message: str) -> bool:
    return bool(_A_DAY.search(message) and _A_TIME.search(message))

_BOOKING_EXTRACT_PROMPT = (
    "Extract call-booking details from what the visitor has said in this chat "
    "(their messages, oldest first). Today is {today}. Reply with ONLY a JSON "
    "object with the keys name, date and time. name is the visitor's own name "
    "exactly as they typed it -- a single word (a first name or surname) counts. "
    "date is YYYY-MM-DD, resolving "
    "words like 'tomorrow' or 'next Monday' against today; time is 24-hour "
    "HH:MM (10 AM -> 10:00, 2:30 pm -> 14:30). If something was said more than "
    "once, use the latest. Use null for anything not stated -- never guess."
)


def _find_phone(text: str) -> str | None:
    """The latest phone-number-looking run of 10-15 digits in ``text``."""
    for candidate in reversed(_PHONE_RE.findall(text)):
        digits = re.sub(r"\D", "", candidate)
        if 10 <= len(digits) <= 15:
            return str(candidate).strip()
    return None


_BOOKING_DETAILS_REPLY = (
    "Thanks! I've filled in your details below -- pick a time that works for "
    "you and confirm to book your call."
)
_BOOKING_DETAILS_LEAD_REPLY = (
    "Thanks! I've filled in your details below -- confirm them and our team "
    "will reach out to schedule your call."
)


# Intellishop chat 2026-12-09: "Can you change my phone number?" under the filled-in card got
# "I can't change the phone number here" -- the card's fields are editable.
_CHANGE_DETAIL = re.compile(
    r"\b(?:change|update|edit|correct|fix|wrong|different|new)\b.*?"
    r"\b(phone(?: number)?|mobile(?: number)?|number|e-?mail(?: address)?|name)\b", re.I)


def change_details_reply(detail: str) -> str:
    """Under the booking card: their details can be edited right there."""
    return (f"Sure -- you can change your {detail} right in the form below before you "
            f"confirm. Or type the new one here and I'll update the form for you.")


def wants_detail_changed(message: str) -> str | None:
    """ "Can you change my phone number?" -> "phone number"; ``None`` when they give the new
    value already (an email or number in the message reopens the card filled in with it)."""
    if _EMAIL_RE.search(message) or _find_phone(message):
        return None
    match = _CHANGE_DETAIL.search(message)
    if match is None:
        return None
    detail = match.group(1).lower()
    return ("email" if detail.startswith(("email", "e-mail")) else
            "name" if detail == "name" else "phone number")


# Already booked: offer to move the booking instead of starting a new one.
_RESCHEDULE_OFFER_REPLY = (
    "You already have a call booked for {when}. Would you like to reschedule it? "
    "Reply yes, or tell me the new day and time you'd prefer."
)
_RESCHEDULE_CARD_REPLY = (
    "Sure -- pick a new time below. Once you confirm, your call on {when} will "
    "be moved to it."
)
_RESCHEDULE_KEPT_REPLY = (
    "No problem -- your call on {when} stays as it is. Is there anything else "
    "I can help with?"
)
# Some details given, some missing: ask for the rest before opening the card.
_DETAILS_MISSING_REPLY = (
    "Thanks{greeting}! Could you also share your {missing}? Then I'll bring up "
    "the available times for you."
)
_REQUIRED_DETAILS = (("name", "name"), ("email", "email"), ("phone", "phone number"))
_SAFE_NAME_RE = re.compile(r"^[^\W\d_][\w .'-]{0,79}$")
_YES_WORDS = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "please", "reschedule", "change"}
_NO_WORDS = {"no", "nope", "nah", "keep", "fine", "don't", "dont", "not"}


def _yes_no(text: str) -> str | None:
    """'yes' / 'no' for a short reply to the reschedule question, else ``None``."""
    words = set(re.findall(r"[a-z']+", text.lower()))
    said_yes, said_no = bool(words & _YES_WORDS), bool(words & _NO_WORDS)
    if said_yes == said_no:
        return None
    return "yes" if said_yes else "no"


def _format_when(starts_at: datetime, timezone: str) -> str:
    """'Fri 2 Oct, 10:30 AM (EDT)' in the booking's own timezone."""
    local = starts_at.astimezone(ZoneInfo(timezone))
    hour = local.hour % 12 or 12
    return (
        f"{local:%a} {local.day} {local:%b}, {hour}:{local.minute:02d} "
        f"{'AM' if local.hour < 12 else 'PM'} ({local:%Z})"
    )


_NAME_LEADIN_RE = re.compile(r"^(?:my name is|my name's|name is|name:|i am|i'm|this is)\s+", re.I)
_NAME_PART_RE = re.compile(r"^[^\W\d_]+(?:[ .'-]+[^\W\d_]+){0,2}\.?$")
_NOT_NAME_WORDS = _YES_WORDS | _NO_WORDS | {
    "hi", "hello", "hey", "thanks", "thank", "you", "book", "booking", "schedule",
    "call", "inspection", "today", "tomorrow", "time", "date", "email", "phone",
    "i", "a", "an", "the", "my", "me", "we", "is", "it", "to", "for", "of", "and",
    "or", "need", "want", "roof", "quote", "what", "how", "when", "where", "why",
}


def _name_from_messages(messages: list[str]) -> str | None:
    """A name the visitor typed as its own comma/line-separated part of a
    message ("Shetty, a@b.co, 555 123 4567" or just "Shetty"), newest first.
    Fallback for when the extraction model returns no name.

    ponytail: word-list heuristic, misses names written inside a sentence
    (the model handles those); widen _NOT_NAME_WORDS if false hits show up.
    """
    for message in reversed(messages):
        for part in re.split(r"[,;\n]", _EMAIL_RE.sub(",", message)):
            part = _NAME_LEADIN_RE.sub("", part.strip())
            words = {w.lower().strip(".'-") for w in part.split()}
            if _NAME_PART_RE.match(part) and not words & _NOT_NAME_WORDS:
                return part.rstrip(".")
    return None


async def _lead_details(db: Database, claims: AuthClaims, enabled: bool) -> dict[str, str]:
    """The name, email and number this visitor already gave (their lead), for the card --
    only where the chat captures them (the identity gate); else nothing is looked up."""
    if not enabled:
        return {}
    lead = await identity_capture.visitor_lead(db, claims)
    return {key: str(value) for key, value in (
        ("name", lead.name if lead else None), ("email", lead.email if lead else None),
        ("phone", lead.phone if lead else None)) if value}


def _missing_details_reply(prefill: dict[str, str], missing: list[str]) -> str:
    labels = [label for key, label in _REQUIRED_DETAILS if key in missing]
    joined = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    name = prefill.get("name", "")
    greeting = f", {name.split()[0]}" if name and _SAFE_NAME_RE.match(name) else ""
    return _DETAILS_MISSING_REPLY.format(greeting=greeting, missing=joined)


async def _extract_booking_prefill(
    provider: LLMProvider, model: str, visitor_text: str, today: date,
) -> dict[str, str]:
    """Name/email/phone/date/time from the visitor's recent messages, for
    pre-filling the booking card (``visitor_text``: their messages, newest last).

    Email and phone come from regexes over the visitor's own words, never the
    model. The model's name is kept only if it literally appears in what they
    wrote, its date only if real and not past, its time only if a valid HH:MM
    -- nothing it could invent survives. A model failure degrades to the
    regex-found details (a convenience pre-fill, not data).
    """
    prefill: dict[str, str] = {}
    emails = _EMAIL_RE.findall(visitor_text)
    if emails:
        prefill["email"] = emails[-1].rstrip(".")
    phone = _find_phone(_EMAIL_RE.sub(" ", visitor_text))
    if phone:
        prefill["phone"] = phone
    try:
        completion = await provider.generate(
            [
                ChatMessage(
                    role="system",
                    content=_BOOKING_EXTRACT_PROMPT.format(today=today.strftime("%A, %Y-%m-%d")),
                ),
                ChatMessage(role="user", content=visitor_text),
            ],
            model=model,
            max_tokens=120,
        )
        text = completion.text
        data = json.loads(text[text.find("{"): text.rfind("}") + 1])
    except (LLMError, ValueError):
        return prefill
    if not isinstance(data, dict):
        return prefill
    name = data.get("name")
    name = name.strip() if isinstance(name, str) else ""
    if 0 < len(name) <= 80 and name.lower() in visitor_text.lower():
        prefill["name"] = name
    raw_date = data.get("date")
    if isinstance(raw_date, str):
        try:
            parsed = date.fromisoformat(raw_date)
        except ValueError:
            parsed = None
        if parsed is not None and parsed >= today:
            prefill["date"] = parsed.isoformat()
    raw_time = data.get("time")
    if isinstance(raw_time, str) and _TIME_RE.match(raw_time.strip()):
        prefill["time"] = raw_time.strip()
    return prefill


# Fixed guardrail-block safe reply (S10.3 decision 4) -- substituted for a
# generated reply that trips scan_output. Never the flagged text; also
# consent-forward (same downstream UX as a genuine escalate -- offer a human,
# honestly).
_GUARDRAIL_SAFE_REPLY = (
    "Sorry, I can't help with that here. If you'd like, share your name and "
    "email below and confirm you're happy to be contacted, and I'll connect "
    "you with someone who can."
)

# Maps the store's role column ('user'|'bot'|'system') to the LLM provider's
# expected chat role ('user'|'assistant'|'system') -- the store never sends
# role="bot" to a provider (S4.1 decision 5 vs S10.1 decision 4).
_ROLE_MAP: dict[str, str] = {"user": "user", "bot": "assistant", "system": "system"}


async def _schedule_action(db: Database, claims: AuthClaims) -> str:
    """Resolve the CTA action for an ``escalate`` turn (S10.4 decision 5).

    The ONE sanctioned read-only cross-module call into
    ``api/scheduling/**``: a single-row, tenant-scoped ``get_availability``
    read. Returns ``"schedule_cta"`` when the tenant has availability
    configured (a row exists), else ``"lead_form"`` -- never fetches slots,
    never creates events. Called from every ``escalate`` branch (turn-cap,
    off_topic/scheduling_request, sub-floor-confidence); NEVER called from a
    ``blocked`` branch (decision 4 -- that stays a flat, unconditional
    ``"lead_form"``).
    """
    avail = await get_availability(db, claims)
    return "schedule_cta" if avail is not None else "lead_form"


def _build_prompt(wm: dict[str, Any], chunks: list[HybridMatch]) -> list[ChatMessage]:
    """Build ``[system, ...history]`` for the grounded ``generate`` call.

    The system message carries the grounding instruction, a context block
    (one ``[{chunk_id}] {content}`` line per chunk, or the literal
    "no relevant knowledge was found" line when ``chunks`` is empty), and an
    optional "Conversation summary so far" section. The remaining messages
    are ``wm["messages"]`` role-mapped via ``_ROLE_MAP`` -- the last one is
    the current question (already appended to the store), so it is not
    re-appended separately.
    """
    if chunks:
        context_block = "\n".join(f"[{c.chunk_id}] {c.content}" for c in chunks)
    else:
        context_block = _NO_CONTEXT_LINE

    system_parts = [_GROUNDING_SYSTEM_PROMPT, "", "Context:", context_block]
    summary = wm.get("summary")
    if summary:
        system_parts.append("")
        system_parts.append(f"Conversation summary so far: {summary}")

    prompt = [ChatMessage(role="system", content="\n".join(system_parts))]
    for m in wm["messages"]:
        prompt.append(ChatMessage(role=_ROLE_MAP.get(m.role, m.role), content=m.content))
    return prompt


def _build_chitchat_prompt(wm: dict[str, Any]) -> list[ChatMessage]:
    """Build ``[system, ...history]`` for the chit-chat ``generate`` call --
    no RAG context block, a dedicated brief/warm system prompt."""
    prompt = [ChatMessage(role="system", content=_CHITCHAT_SYSTEM_PROMPT)]
    for m in wm["messages"]:
        prompt.append(ChatMessage(role=_ROLE_MAP.get(m.role, m.role), content=m.content))
    return prompt


def _sources_from_chunks(chunks: list[HybridMatch]) -> list[Source]:
    return [
        Source(doc_id=c.doc_id, chunk_id=c.chunk_id, score=c.score, matched_by=c.matched_by)
        for c in chunks
    ]


def _sources_to_payload(sources: list[Source]) -> list[dict[str, Any]]:
    return [
        {
            "doc_id": s.doc_id,
            "chunk_id": s.chunk_id,
            "score": s.score,
            "matched_by": s.matched_by,
        }
        for s in sources
    ]


def _reschedule_offer(
    conversation_id: str, assistant_id: str | None, upcoming: ScheduleEvent,
) -> _FixedOutcome:
    """'You already have a call booked for ... reschedule?' -- stored as
    intent='reschedule_offer' so Step 5.55 reads the visitor's answer."""
    return _FixedOutcome(
        conversation_id=conversation_id,
        assistant_id=assistant_id,
        reply=_RESCHEDULE_OFFER_REPLY.format(
            when=_format_when(upcoming.starts_at, upcoming.timezone),
        ),
        decision="answer",
        confidence=None,
        sources=[],
        intent="reschedule_offer",
        action=None,
        grounded=False,
        tokens=None,
    )


async def _last_bot_reply(db: Database, claims: AuthClaims, conversation_id: str) -> str | None:
    """Our previous reply in this conversation (the visitor's new turn is already stored)."""
    wm = await get_working_memory(db, claims, conversation_id, keep_recent=4)
    return next((m.content for m in reversed(wm["messages"]) if m.role == "bot"), None)


async def _visitor_contact(db: Database, claims: AuthClaims) -> str | None:
    """The contact the agents made for this visitor (their chat identity), if any yet."""
    return await get_contact_id_by_identity(db, claims, identity_type="visitor_id",
                                            identity_value=claims.subject)


async def _qualification_ask(db: Database, claims: AuthClaims, recent_bot: list[str | None]
                             ) -> tuple[str, str] | None:
    """Plan 1.2: (key, wording) of the next question still unknown and not yet asked here,
    at most ``QUAL_PER_CHAT`` a conversation; ``None`` without a contact to keep the answer."""
    asked = identity_capture.qual_asked(recent_bot)
    if len(asked) >= identity_capture.QUAL_PER_CHAT:
        return None
    contact_id = await _visitor_contact(db, claims)
    if contact_id is None:
        return None
    config = await qualification.get_config(db, claims)
    known = (await qualification.get_record(db, claims, contact_id)).answers
    question = next((q for q in config.questions if q.key not in known and q.key not in asked),
                    None)
    return (question.key, question.ask) if question else None


async def _resolve_turn(
    db: Database,
    claims: AuthClaims,
    *,
    message: str,
    conversation_id: str | None,
    message_id: str | None,
    timezone: str | None = None,
) -> _ReplayOutcome | _FixedOutcome | _GeneratePlan:
    """Run steps 1-8 of the turn pipeline (S10.5 decision 1) -- everything
    BEFORE a ``generate``/``stream`` call. Single-sourced by both
    ``answer_turn`` and ``answer_turn_stream`` so the two delivery modes
    cannot drift.

    Raises
    ------
    ValidationError (``LLM_NOT_CONFIGURED``)
        No LLM config for this tenant -- raised BEFORE any store write.
    ValidationError (``RAG_EMBEDDING_NOT_CONFIGURED``)
        Propagates from ``retrieve_hybrid`` -- AFTER the user turn is stored.
    NotFoundError (``CONVERSATION_NOT_FOUND``)
        A supplied ``conversation_id`` is not visible to this visitor.
    LLMError
        Propagates untouched from ``classify`` (via ``retrieve_hybrid``'s
        ``embed`` too) -- the user turn is preserved; nothing is stored on a
        pre-generation failure beyond the already-durable user turn.
    """
    settings = get_api_settings()

    # Step 1: resolve the tenant's LLM config up front -- fail fast BEFORE
    # any store write (deterministic misconfiguration).
    config = await get_llm_config(db, claims)
    if config is None:
        raise ValidationError(
            "LLM is not configured for this tenant.",
            code="LLM_NOT_CONFIGURED",
        )

    # Step 2: resolve the tenant's orchestrator thresholds -- read-only,
    # tenant-scoped, no side effects. Never None (get-or-default).
    cfg = await get_orchestrator_config(db, claims)

    # Step 3: get-or-create the conversation.
    client_supplied_conversation_id = conversation_id is not None
    if conversation_id is None:
        conversation_id = await create_conversation(db, claims)

    # Step 4: turn-idempotency replay check -- only when the CLIENT supplied
    # BOTH message_id and conversation_id (a first-turn retry can't dedup;
    # the client never received the server-generated conversation_id yet).
    # On a hit, classify/retrieve_hybrid/generate are ALL skipped and the
    # stored decision/reply/confidence/sources are returned verbatim.
    assistant_id: str | None = None
    if message_id is not None:
        assistant_id = f"{message_id}-a"
        if client_supplied_conversation_id:
            existing = await get_message(db, claims, conversation_id, assistant_id)
            if existing is not None:
                existing_decision = existing.decision or "answer"
                return _ReplayOutcome(
                    conversation_id=conversation_id,
                    message_id=existing.message_id,
                    reply=existing.content,
                    decision=existing_decision,
                    confidence=existing.confidence,
                    sources=[Source(**s) for s in (existing.sources or [])],
                    intent=existing.intent,
                    action=existing.action,
                    guardrail_flag=existing.guardrail_flag,
                )

    # Step 5: store the user turn BEFORE classify/RAG/LLM -- idempotent
    # (ON CONFLICT DO NOTHING); a later 5xx never loses the visitor's message.
    await append_message(
        db, claims, conversation_id, role="user", content=message, message_id=message_id,
    )

    provider = provider_for(config)

    # Step 5.5: conversational identity capture (replaces SR-14's up-front
    # name+email form). With the tenant's identity gate on: the first message
    # gets a fixed "what's your name?" (zero LLM cost; decision="identity_gate"
    # so it never spends turn_cap budget, SR-14 D10); the next message, if it
    # is a name, is saved and the ORIGINAL question is answered by name. A
    # visitor who skips it is simply answered -- asked once, never nagged.
    # An email typed at any point is captured (and acknowledged when that's
    # all the message was); the thank-you then asks for a phone number with
    # the call-consent disclosure. A number shared right after that
    # disclosure is AI-call consent; one shared without it is just saved.
    # Asking for a call gets the number question; a goodbye with details still
    # missing gets one "before you go" ask, then a goodbye that rings any chat
    # call waiting for them. The model picks its moment for the email (6.5).
    first_name: str | None = None
    deferred: str | None = None
    lead_has_email = True
    lead_has_name = True
    lead_has_phone = True
    captured_email = False
    captured_phone = False
    asked_phone = False
    recent_bot: list[str | None] = []
    if cfg.identity_gate_enabled:
        lead = await identity_capture.visitor_lead(db, claims)
        recent_bot = await get_recent_assistant_intents(db, claims, conversation_id, limit=20)
        asked_phone = any(i in recent_bot for i in identity_capture.PHONE_ASK_INTENTS)
        number_asked_last = (recent_bot[:1] != []
                             and recent_bot[0] in identity_capture.PHONE_ASK_INTENTS)
        wrapped_up = recent_bot[:1] in ([identity_capture.WRAP_UP_INTENT],
                                        [identity_capture.WRAP_UP_PHONE_INTENT])
        if not (lead and lead.name):
            asked = await count_messages(
                db, claims, conversation_id, role="bot", decision="identity_gate",
            )
            if not asked:
                await provider.aclose()
                return _FixedOutcome(
                    conversation_id=conversation_id,
                    assistant_id=assistant_id,
                    reply=identity_capture.ASK_NAME_REPLY,
                    decision="identity_gate",
                    confidence=None,
                    sources=[],
                    intent=identity_capture.ASK_NAME_INTENT,
                    action=None,
                    grounded=False,
                    tokens=None,
                )
            name = identity_capture.name_from_reply(message)
            if recent_bot[:1] == [identity_capture.ASK_NAME_INTENT] and name:
                lead = await identity_capture.save_name(db, claims, lead, name)
                memory = await get_working_memory(db, claims, conversation_id, keep_recent=6)
                deferred = identity_capture.deferred_question(memory["messages"])
                if deferred:
                    message = deferred  # classify/retrieve the question they actually asked
            else:
                if wrapped_up or identity_capture.email_in(message):
                    name = identity_capture.name_in_details(message)
                elif name and not identity_capture.asked_name(
                        await _last_bot_reply(db, claims, conversation_id)):
                    name = None
                if name:
                    lead = await identity_capture.save_name(db, claims, lead, name)
        phone = identity_capture.phone_in(message)
        # A number that can't exist (a mobile without its country code, live 2026-11-30):
        # asked again with the disclosure, so the real number is consent as before.
        if (phone is None and not (lead and lead.phone) and identity_capture.is_only_phone(message)
                and identity_capture.bad_phone_in(message)):
            await provider.aclose()
            return _FixedOutcome(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                reply=identity_capture.PHONE_RETRY_REPLY,
                decision="answer",
                confidence=None,
                sources=[],
                intent=identity_capture.ASK_PHONE_INTENT,
                action=None,
                grounded=False,
                tokens=None,
            )
        if phone and not (lead and lead.phone):
            consented = number_asked_last
            lead = await identity_capture.save_phone(
                db, claims, lead, phone, consented=consented, timezone=timezone)
            captured_phone = True
        email = identity_capture.email_in(message)
        if email and not (lead and lead.email):
            lead = await identity_capture.save_email(db, claims, lead, email)
            captured_email = True
        first_name = identity_capture.safe_first_name(lead.name if lead else None)
        declined_call = identity_capture.EMAIL_ONLY_INTENT in recent_bot
        # The booking asked for these details (Step 5.6 opens its card): not follow-up contact
        # (live 2026-11-29: the email got the follow-up "best number?" and the booking was lost).
        booking_details = recent_bot[:1] == ["scheduling_request"]
        if not booking_details and identity_capture.wants_email_only(message):
            if lead is not None and (lead.email or lead.phone):
                await identity_capture.email_only(db, claims, lead)
            await provider.aclose()
            return _FixedOutcome(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                reply=identity_capture.email_only_reply(
                    first_name, lead.email if lead else None,
                    need_name=not (lead and lead.name)),
                decision="answer",
                confidence=None,
                sources=[],
                intent=identity_capture.EMAIL_ONLY_INTENT,
                action=None,
                grounded=False,
                tokens=None,
            )
        if (not booking_details and captured_email and email
                and identity_capture.is_only_email(message, email)):
            ask_number = not (lead and lead.phone) and not asked_phone and not declined_call
            await provider.aclose()
            return _FixedOutcome(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                reply=identity_capture.email_ack_reply(first_name, email, ask_phone=ask_number),
                decision="answer",
                confidence=None,
                sources=[],
                intent=(identity_capture.ASK_PHONE_INTENT if ask_number
                        else identity_capture.EMAIL_CAPTURED_INTENT),
                action=None,
                grounded=False,
                tokens=None,
            )
        if not booking_details and captured_phone and identity_capture.is_only_phone(message):
            await provider.aclose()
            # Tester feedback 2026-11-30: their details are in -- offer the call with the
            # expert (once, and never with a call already booked); "yes" opens the card.
            offer = (identity_capture.BOOKING_OFFER_INTENT not in recent_bot
                     and identity_capture.NUMBER_OFFER_INTENT not in recent_bot
                     and await get_upcoming_booking(db, claims, claims.subject) is None)
            call_cfg = await get_call_config(db, claims) if offer else None
            # Owner, 2026-12-02: when the calling agent can ring now and the number came
            # after the call disclosure (consent), it just calls -- no "now or book?" question.
            call_phone = (lead.phone if lead and offer and number_asked_last and call_cfg
                          and call_cfg.enabled and await _calls_chat_leads(db, claims, timezone)
                          else None)
            if call_phone and lead:
                await agent_hooks.chat_ended(db, claims, lead_id=lead.lead_id)  # ring now
            return _FixedOutcome(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                reply=(identity_capture.call_now_reply(first_name, call_phone) if call_phone
                       else identity_capture.booking_offer_reply(
                           first_name, expert=call_cfg.expert_title if call_cfg else None,
                           business=call_cfg.ask_company if call_cfg else True) if offer
                       else identity_capture.phone_ack_reply(first_name,
                                                             consented=number_asked_last)),
                decision="answer",
                confidence=None,
                sources=[],
                intent=(identity_capture.CALL_NOW_INTENT if call_phone
                        else identity_capture.NUMBER_OFFER_INTENT if offer
                        else identity_capture.PHONE_CAPTURED_INTENT),
                action=None,
                grounded=False,
                tokens=None,
            )
        lead_has_email = bool(lead and lead.email)
        lead_has_name = bool(lead and lead.name)
        lead_has_phone = bool(lead and lead.phone)
        if not lead_has_phone and identity_capture.wants_a_call(message):
            await provider.aclose()
            return _FixedOutcome(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                reply=identity_capture.call_offer_reply(first_name),
                decision="answer",
                confidence=None,
                sources=[],
                intent=identity_capture.ASK_PHONE_INTENT,
                action=None,
                grounded=False,
                tokens=None,
            )
        if identity_capture.is_closing(message) or (
                identity_capture.is_short_no(message)
                and identity_capture.asked_what_else(
                    await _last_bot_reply(db, claims, conversation_id))):
            # The name only together with the email, never on its own at the end (2026-12-22).
            need = {"need_name": not (lead and lead.name) and not lead_has_email,
                    "need_email": not lead_has_email,
                    "need_phone": not lead_has_phone and not declined_call}
            already = any(i in recent_bot for i in (identity_capture.WRAP_UP_INTENT,
                                                    identity_capture.WRAP_UP_PHONE_INTENT))
            if any(need.values()) and not already:
                reply = identity_capture.wrap_up_reply(first_name, **need)
                closing_intent = (identity_capture.WRAP_UP_PHONE_INTENT if need["need_phone"]
                                  else identity_capture.WRAP_UP_INTENT)
            else:
                reply = identity_capture.goodbye_reply(first_name)
                closing_intent = identity_capture.GOODBYE_INTENT
            await provider.aclose()
            outcome = _FixedOutcome(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                reply=reply,
                decision="answer",
                confidence=None,
                sources=[],
                intent=closing_intent,
                action=None,
                grounded=False,
                tokens=None,
            )
            if closing_intent == identity_capture.GOODBYE_INTENT and lead is not None:
                await agent_hooks.chat_ended(db, claims, lead_id=lead.lead_id)
            return outcome
        # Plan 1.2: the reply to our qualification question. A question back isn't an
        # answer: it is answered below and the question dropped.
        if (recent_bot[:1] and (recent_bot[0] or "").startswith(
                identity_capture.QUAL_INTENT_PREFIX) and "?" not in message):
            key = str(recent_bot[0]).removeprefix(identity_capture.QUAL_INTENT_PREFIX)
            contact_id = await _visitor_contact(db, claims)
            if contact_id is not None:
                async def classify(text: str, labels: list[str]) -> str:
                    return await provider.classify(text, labels, model=config.model)
                await qualification_service.record_answer(db, claims, contact_id, key, message,
                                                          channel="chat", classify=classify)
            await provider.aclose()
            return _FixedOutcome(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                reply=identity_capture.QUAL_THANKS_REPLY,
                decision="answer",
                confidence=None,
                sources=[],
                intent="qual_answer",
                action=None,
                grounded=False,
                tokens=None,
            )

    # Step 5.55: the visitor's answer to "would you like to reschedule?" --
    # "no" keeps the booking; "yes" or a new day/time opens the booking card in
    # reschedule mode (the old booking is only cancelled once they confirm the
    # new slot); anything else falls through to the normal pipeline.
    last_intents = await get_recent_assistant_intents(db, claims, conversation_id, limit=1)
    last_intent = last_intents[0] if last_intents else None
    if last_intent == "reschedule_offer":
        upcoming = await get_upcoming_booking(db, claims, claims.subject)
        if upcoming is not None:
            when = _format_when(upcoming.starts_at, upcoming.timezone)
            wanted = await _extract_booking_prefill(
                provider, config.model, message, datetime.now(UTC).date(),
            )
            answer = _yes_no(message)
            if "date" in wanted or "time" in wanted or answer == "yes":
                card_prefill: dict[str, str] = {
                    k: wanted[k] for k in ("date", "time") if k in wanted
                }
                if upcoming.email:
                    card_prefill["email"] = upcoming.email
                if upcoming.name:
                    card_prefill["name"] = upcoming.name
                card_prefill["reschedule"] = "true"
                action = await _schedule_action(db, claims)
                await provider.aclose()
                return _FixedOutcome(
                    conversation_id=conversation_id,
                    assistant_id=assistant_id,
                    reply=_RESCHEDULE_CARD_REPLY.format(when=when),
                    decision="answer",
                    confidence=None,
                    sources=[],
                    intent="scheduling_request",
                    action=action,
                    grounded=False,
                    tokens=None,
                    prefill=card_prefill,
                )
            if answer == "no":
                await provider.aclose()
                return _FixedOutcome(
                    conversation_id=conversation_id,
                    assistant_id=assistant_id,
                    reply=_RESCHEDULE_KEPT_REPLY.format(when=when),
                    decision="answer",
                    confidence=None,
                    sources=[],
                    intent="reschedule_declined",
                    action=None,
                    grounded=False,
                    tokens=None,
                )

    # Step 5.56: under the filled-in card, "can you change my number?" -- it's editable there.
    detail = wants_detail_changed(message) if last_intent == "scheduling_request" else None
    if detail is not None:
        shown = await get_recent_assistant_actions(db, claims, conversation_id, limit=1)
        if shown and shown[0] in ("schedule_cta", "lead_form"):
            await provider.aclose()
            return _FixedOutcome(
                conversation_id=conversation_id, assistant_id=assistant_id,
                reply=change_details_reply(detail), decision="answer", confidence=None,
                sources=[], intent="scheduling_request", action=None, grounded=False,
                tokens=None)

    # Step 5.57 (plan 1.5): the reply to our booking offer. "Yes" opens the booking card filled
    # in from what they already gave (only missing details are asked for); "no" is respected;
    # anything else (a question) falls through and is answered.
    if last_intent in (identity_capture.BOOKING_OFFER_INTENT, identity_capture.NUMBER_OFFER_INTENT
                       ) and "?" not in message:
        answer = _yes_no(message)
        if answer == "no":
            await provider.aclose()
            return _FixedOutcome(
                conversation_id=conversation_id, assistant_id=assistant_id,
                reply=identity_capture.BOOKING_OFFER_DECLINED_REPLY, decision="answer",
                confidence=None, sources=[], intent="booking_offer_declined", action=None,
                grounded=False, tokens=None)
        if answer == "yes":
            await provider.aclose()
            upcoming = await get_upcoming_booking(db, claims, claims.subject)
            if upcoming is not None:
                return _reschedule_offer(conversation_id, assistant_id, upcoming)
            lead_now = await identity_capture.visitor_lead(db, claims)
            offer_prefill = {key: str(value) for key, value in (
                ("name", lead_now.name if lead_now else None),
                ("email", lead_now.email if lead_now else None),
                ("phone", lead_now.phone if lead_now else None)) if value}
            missing = [key for key, _ in _REQUIRED_DETAILS if key not in offer_prefill]
            if missing:  # their reply opens the card via Step 5.6
                return _FixedOutcome(
                    conversation_id=conversation_id, assistant_id=assistant_id,
                    reply=_missing_details_reply(offer_prefill, missing), decision="escalate",
                    confidence=None, sources=[], intent="scheduling_request", action=None,
                    grounded=False, tokens=None)
            action = await _schedule_action(db, claims)
            return _FixedOutcome(
                conversation_id=conversation_id, assistant_id=assistant_id,
                reply=(_BOOKING_DETAILS_REPLY if action == "schedule_cta"
                       else _BOOKING_DETAILS_LEAD_REPLY),
                decision="answer", confidence=None, sources=[], intent="scheduling_request",
                action=action, grounded=False, tokens=None, prefill=offer_prefill)

    # Step 5.6: booking details typed into the chat (name/email/phone, as the
    # scheduling reply asks for). Triggered by an email address; by a phone
    # number right after a booking turn; or by ANY reply right after the bot
    # asked for details (so a name alone gets "please also share..."). Reads
    # the visitor's recent messages too, so details and a date/time said
    # earlier carry over. Name, email and phone are all required before the
    # card opens. A visitor who already has an upcoming booking is offered a
    # reschedule instead. Pre-empts the turn cap. The card is the existing
    # consent-gated booking flow, pre-filled: nothing is booked from chat text.
    # An email just captured as follow-up contact (Step 5.5) isn't a booking request.
    # Live 2026-11-20: an email + number sent right after our booking ask were saved as
    # follow-up contact, then ignored here -- the bot answered an earlier question instead.
    booking_ask = last_intent == "scheduling_request"
    has_email = _EMAIL_RE.search(message) is not None and (not captured_email or booking_ask)
    has_phone = _find_phone(message) is not None and (not captured_phone or booking_ask)
    after_ask = (
        last_intent == "scheduling_request"
        and await get_last_assistant_decision(db, claims, conversation_id) == "escalate"
    )
    # "No, just send me an email" when the booking asked for a number: no calls, and the card
    # opens without one (live 2026-11-29: it ended the chat with nothing booked).
    no_number = booking_ask and identity_capture.wants_email_only(message)
    if no_number and cfg.identity_gate_enabled:
        lead_now = await identity_capture.visitor_lead(db, claims)
        if lead_now is not None and (lead_now.email or lead_now.phone):
            await identity_capture.email_only(db, claims, lead_now)
    if has_email or (last_intent == "scheduling_request" and (has_phone or after_ask)):
        upcoming = await get_upcoming_booking(db, claims, claims.subject)
        if upcoming is not None:
            await provider.aclose()
            return _reschedule_offer(conversation_id, assistant_id, upcoming)
        wm = await get_working_memory(
            db, claims, conversation_id, keep_recent=settings.orchestrator_history_turns,
        )
        visitor_messages = [m.content for m in wm["messages"] if m.role == "user"]
        if not visitor_messages or visitor_messages[-1] != message:
            visitor_messages.append(message)
        prefill = {**await _lead_details(db, claims, cfg.identity_gate_enabled),
                   **await _extract_booking_prefill(
            provider,
            config.model,
            "\n".join(visitor_messages[-_BOOKING_CONTEXT_MESSAGES:]),
            datetime.now(UTC).date(),
        )}  # what they gave before (or just now) fills in what the messages don't say
        if "name" not in prefill:
            fallback_name = _name_from_messages(visitor_messages[-_BOOKING_CONTEXT_MESSAGES:])
            if fallback_name:
                prefill["name"] = fallback_name
        gave_details = (
            has_email or has_phone or no_number
            or prefill.get("name", "\0").lower() in message.lower()
        )
        if gave_details:
            missing = [key for key, _ in _REQUIRED_DETAILS
                       if key not in prefill and not (key == "phone" and no_number)]
            if missing:
                await provider.aclose()
                return _FixedOutcome(
                    conversation_id=conversation_id,
                    assistant_id=assistant_id,
                    reply=_missing_details_reply(prefill, missing),
                    decision="escalate",
                    confidence=None,
                    sources=[],
                    intent="scheduling_request",
                    action=None,
                    grounded=False,
                    tokens=None,
                )
            action = await _schedule_action(db, claims)
            await provider.aclose()
            return _FixedOutcome(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                reply=(
                    _BOOKING_DETAILS_REPLY
                    if action == "schedule_cta"
                    else _BOOKING_DETAILS_LEAD_REPLY
                ),
                decision="answer",
                confidence=None,
                sources=[],
                intent="scheduling_request",
                action=action,
                grounded=False,
                tokens=None,
                prefill=prefill or None,
            )
        # A reply after the ask that carries no details (e.g. a question) is
        # answered by the normal pipeline below.

    # Step 6 (S10.4 decision 1): the turn-count cap -- an INDEPENDENT,
    # pre-empting trigger, counted AFTER the user turn is stored, strict `>`.
    # Counts this conversation's visitor turns (role="user"), including the
    # one just stored, MINUS any identity-gate turns (SR-14 D10): each gate
    # bot reply (decision="identity_gate") corresponds 1:1 to a visitor turn
    # that was never substantively answered, so it must not consume any of
    # the visitor's limited turn_cap budget -- otherwise D3's deferred
    # re-send would double-count the same original question. When capped,
    # classify/retrieve_hybrid/generate are skipped entirely (no LLM cost) --
    # a deterministic, honest 200 escalate.
    raw_turns = await count_messages(db, claims, conversation_id, role="user")
    gate_turns = await count_messages(
        db, claims, conversation_id, role="bot", decision="identity_gate",
    )
    turns = raw_turns - gate_turns

    # Step 6.5: until there's an email the model may ask for one when it fits
    # (no fixed turn, 2026-10-30). An email given inside a longer message gets
    # the number question -- a code-owned suffix so the disclosure is exact.
    # Live 2026-11-18: once our own email ask has gone out, the model isn't told to ask again.
    ask_email = (cfg.identity_gate_enabled and not lead_has_email
                 and identity_capture.ASK_EMAIL_INTENT not in recent_bot)
    phone_ask = (cfg.identity_gate_enabled and captured_email and not lead_has_phone
                 and not asked_phone)
    suffix = identity_capture.PHONE_ASK if phone_ask else None
    suffix_intent = identity_capture.ASK_PHONE_INTENT if phone_ask else None

    def _personal(prompt: list[ChatMessage]) -> list[ChatMessage]:
        # A code-owned question (the number, a booking offer, a qualification question)
        # already ends the answer: the model asks none of its own (one question a reply).
        return identity_capture.personalize(prompt, first_name=first_name, deferred=deferred,
                                            ask_email=ask_email, ask_name=not lead_has_name,
                                            discover=cfg.identity_gate_enabled and suffix is None)

    if turns > cfg.turn_cap:
        action = await _schedule_action(db, claims)
        # Turn-cap short-circuits before classify -- provider was resolved
        # but never used; close it here since no _GeneratePlan will carry it
        # onward for the caller to close.
        await provider.aclose()
        return _FixedOutcome(
            conversation_id=conversation_id,
            assistant_id=assistant_id,
            reply=_TURN_CAP_REPLY,
            decision="escalate",
            confidence=None,
            sources=[],
            intent=None,
            action=action,
            grounded=False,
            tokens=None,
        )

    # Step 7: classify intent -- runs AFTER the user turn is durably
    # stored, so a classify failure never loses the visitor's message. On
    # LLMError this propagates untouched -> LLM_ERROR 502 (decision 9,
    # fail-loud, same class of failure as generate).
    # `label_descriptions` tells the model what each label MEANS (not just
    # its bare name) so a well-formed but off-topic question ("What's the
    # capital of France?") is reliably distinguished from an on-topic one --
    # see _INTENT_LABEL_DESCRIPTIONS's own comment.
    intent = await provider.classify(
        message, _INTENT_LABELS, model=config.model, label_descriptions=_INTENT_LABEL_DESCRIPTIONS,
    )

    if intent != "scheduling_request" and _names_day_and_time(message):
        intent = "scheduling_request"  # live 2026-11-29: "2nd Dec at 1.30pm"

    known = None
    if intent == "off_topic":
        known = await _covered_by_knowledge(db, claims, config, message,
                                            threshold=cfg.escalate_threshold)
        intent = "question" if known else intent

    # (Step 7.5, our own email ask after the first clean answer, was removed by the owner on
    # 2026-11-20: their questions first. The model still asks when it genuinely helps them --
    # Step 6.5 -- and a question it can't answer brings up the lead/booking card.)

    # Step 7.55 (plan 1.5): a ready visitor (getting started, a quote, a start date, a price
    # for their business) is offered a time, once a conversation, never over a booking.
    if intent == "question" and suffix is None and identity_capture.buying_signal(message):
        intents = recent_bot if cfg.identity_gate_enabled else await get_recent_assistant_intents(
            db, claims, conversation_id, limit=20)
        if (identity_capture.BOOKING_OFFER_INTENT not in intents
                and await get_upcoming_booking(db, claims, claims.subject) is None):
            suffix = identity_capture.BOOKING_OFFER
            suffix_intent = identity_capture.BOOKING_OFFER_INTENT

    # Step 7.6 (plan 1.2): with the details in, an answered question may end with one
    # qualification question -- only once there is a contact to keep the answer, and never on
    # the turn they've just given their details.
    if (cfg.identity_gate_enabled and intent == "question" and suffix is None
            and lead_has_email and (lead_has_phone or asked_phone)
            and not (captured_email or captured_phone)
            # They answered our last question with a question: never a second one straight on.
            and not (recent_bot[:1] and (recent_bot[0] or "").startswith(
                identity_capture.QUAL_INTENT_PREFIX))):
        qual = await _qualification_ask(db, claims, recent_bot)
        if qual is not None:
            suffix = identity_capture.qual_ask(qual[1])
            suffix_intent = identity_capture.QUAL_INTENT_PREFIX + qual[0]

    # Step 8: branch on intent -> decision -> plan (decisions 2 + 6).
    if intent == "chitchat":
        wm = await get_working_memory(
            db, claims, conversation_id, keep_recent=settings.orchestrator_history_turns,
        )
        prompt = _personal(_build_chitchat_prompt(wm))
        return _GeneratePlan(
            conversation_id=conversation_id,
            assistant_id=assistant_id,
            prompt=prompt,
            grounded=False,
            decision="answer",
            confidence=None,
            sources=[],
            intent=intent,
            model=config.model,
            provider=provider,
            suffix=suffix,
            suffix_intent=suffix_intent,
        )

    if intent == "off_topic":
        # Fixed templates, never scanned; classify already ran, nothing will
        # generate, so close the provider here. Stored intent="off_topic" on
        # each reply is what the streak counts; any other kind of turn in
        # between (a real question, chitchat, booking) resets it.
        await provider.aclose()
        recent = await get_recent_assistant_intents(
            db, claims, conversation_id, limit=_OFF_TOPIC_BOOKING_AFTER - 1,
        )
        streak = 0
        for prior in recent:
            if prior != "off_topic":
                break
            streak += 1
        if streak + 1 >= _OFF_TOPIC_BOOKING_AFTER:
            action = await _schedule_action(db, claims)
            return _FixedOutcome(
                conversation_id=conversation_id,
                assistant_id=assistant_id,
                reply=_OFF_TOPIC_BOOKING_REPLY,
                decision="escalate",
                confidence=None,
                sources=[],
                intent=intent,
                action=action,
                grounded=False,
                tokens=None,
            )
        # "clarify" (steer back), not "escalate": nothing is handed to a
        # human, so analytics' escalation counts stay honest.
        return _FixedOutcome(
            conversation_id=conversation_id,
            assistant_id=assistant_id,
            reply=_OFF_TOPIC_REPLY,
            decision="clarify",
            confidence=None,
            sources=[],
            intent=intent,
            action=None,
            grounded=False,
            tokens=None,
        )

    if intent == "scheduling_request":
        # No RAG, no generate -- a fixed, trusted-constant reply that asks for
        # the visitor's details in the chat; no card yet (their reply opens the
        # pre-filled booking card via Step 5.6). Never scanned (decision 4).
        # Already booked -> offer to reschedule instead of booking again.
        await provider.aclose()
        upcoming = await get_upcoming_booking(db, claims, claims.subject)
        if upcoming is not None:
            return _reschedule_offer(conversation_id, assistant_id, upcoming)
        # Live 2026-11-20: name, email and number were all known, and all asked for again.
        given = await _lead_details(db, claims, cfg.identity_gate_enabled)
        missing = [key for key, _ in _REQUIRED_DETAILS if key not in given]
        if given and not missing:
            action = await _schedule_action(db, claims)
            return _FixedOutcome(
                conversation_id=conversation_id, assistant_id=assistant_id,
                reply=(_BOOKING_DETAILS_REPLY if action == "schedule_cta"
                       else _BOOKING_DETAILS_LEAD_REPLY),
                decision="answer", confidence=None, sources=[], intent=intent, action=action,
                grounded=False, tokens=None, prefill=given)
        return _FixedOutcome(
            conversation_id=conversation_id,
            assistant_id=assistant_id,
            reply=_missing_details_reply(given, missing) if given else _SCHEDULING_REPLY,
            decision="escalate",
            confidence=None,
            sources=[],
            intent=intent,
            action=None,
            grounded=False,
            tokens=None,
        )

    # "question" | "other" -- the grounded path, or its ungrounded fallback
    # (SR-23) when the tenant has no embedding_model configured. RAG is
    # otherwise a hard requirement of this branch (retrieve_hybrid raises
    # RAG_EMBEDDING_NOT_CONFIGURED), which would make EVERY turn fail for a
    # tenant that has an LLM configured but hasn't set up embeddings yet --
    # never a graceful "answer without documents" path. Skipping retrieval
    # entirely here (rather than letting the exception propagate) reuses
    # _build_chitchat_prompt rather than _build_prompt(wm, []): the grounded
    # prompt's system message instructs the model to reply with the literal
    # NO_ANSWER_FOUND sentinel whenever context doesn't contain the answer,
    # and that instruction is unconditional -- it fires just as reliably on
    # an empty context block as on a real one, so re-using it here would
    # leak the raw sentinel string to the visitor on almost every real
    # question (the no-answer interception in finalize_generation only
    # runs for grounded=True). Chit-chat's prompt has no such constraint and
    # no sentinel instruction, which is exactly the shape an ungrounded,
    # general-knowledge answer needs. Mirrors chitchat's outcome shape too:
    # grounded=False, confidence=None, sources=[].
    if not config.embedding_model:
        wm = await get_working_memory(
            db, claims, conversation_id, keep_recent=settings.orchestrator_history_turns,
        )
        prompt = _personal(_build_chitchat_prompt(wm))
        return _GeneratePlan(
            conversation_id=conversation_id,
            assistant_id=assistant_id,
            prompt=prompt,
            grounded=False,
            decision="answer",
            confidence=None,
            sources=[],
            intent=intent,
            model=config.model,
            provider=provider,
            suffix=suffix,
            suffix_intent=suffix_intent,
        )

    result = known or await retrieve_hybrid(db, claims, message, k=settings.orchestrator_rag_k)
    confidence = result.confidence

    # Any retrieved knowledge -> let the model answer directly, grounded on it
    # (what "Suggest a reply" drafts), whatever the confidence score: the
    # grounding prompt's ONLY-the-context rule + NO_ANSWER_FOUND sentinel
    # (_finalize_generation) are the guard against invented answers, not a
    # pre-generation threshold. No fixed "tell me more" clarify step -- a
    # question the model can't answer goes straight to the booking offer,
    # so the visitor is never looped.
    if result.chunks:
        wm = await get_working_memory(
            db, claims, conversation_id, keep_recent=settings.orchestrator_history_turns,
        )
        prompt = _personal(_build_prompt(wm, result.chunks))
        sources = _sources_from_chunks(result.chunks)
        pricing = ("\n".join(c.content for c in result.chunks if c.category == "pricing")
                   if await tenant_has_approved_pricing(db, claims) else None)
        return _GeneratePlan(
            conversation_id=conversation_id,
            assistant_id=assistant_id,
            prompt=prompt,
            grounded=True,
            decision="answer",
            confidence=confidence,
            sources=sources,
            intent=intent,
            model=config.model,
            provider=provider,
            suffix=suffix,
            suffix_intent=suffix_intent,
            pricing_context=pricing,
        )

    # Nothing retrieved at all -- offer the booking call directly (fixed
    # template, never scanned; no point paying for a generate call).
    action = await _schedule_action(db, claims)
    await provider.aclose()
    return _FixedOutcome(
        conversation_id=conversation_id,
        assistant_id=assistant_id,
        reply=_ESCALATE_REPLY,
        decision="escalate",
        confidence=confidence,
        sources=[],
        intent=intent,
        action=action,
        grounded=False,
        tokens=None,
    )


async def _covered_by_knowledge(db: Database, claims: AuthClaims, config: LLMConfig, message: str,
                                *, threshold: float) -> HybridResult | None:
    """The retrieval when this tenant's knowledge base covers an "off-topic" message, else
    ``None``. The classifier sees only the message, not what the business does, so "Can you
    explain performance marketing?" reads as general knowledge even at a marketing agency
    (2026-11-02). The answer stays grounded: only the knowledge base can bring it back, and
    search always returns something, so it's the confidence that decides."""
    if not config.embedding_model:
        return None
    result = await retrieve_hybrid(db, claims, message, k=get_api_settings().orchestrator_rag_k)
    covered = bool(result.chunks) and result.confidence >= threshold
    _log.info("off-topic message checked against the knowledge base", extra={
        "event": "off_topic_checked", "kind": "answered" if covered else "declined",
        "reason": f"confidence {result.confidence:.2f}, needs {threshold:.2f}"})
    return result if covered else None


def _with_suffix(final: _FinalizedGeneration, plan: _GeneratePlan) -> tuple[str, str | None]:
    """``(reply, intent)`` with the plan's code-owned suffix on a clean answer."""
    if plan.suffix and final.decision == "answer" and final.guardrail_flag is None:
        return f"{final.reply.rstrip()}\n\n{plan.suffix}", plan.suffix_intent or plan.intent
    return final.reply, plan.intent


_HANDOFF_MAX_WORDS = 45  # live replies ran 23-35 words; a speech runs longer
# Any form of a promise word ("guarantees", "promised"): a hand-off never commits to anything.
_HANDOFF_PROMISE = re.compile(
    r"\b(?:guarant\w*|promis\w*|discount\w*|refund\w*|warrant\w*|free|risk-free)\b", re.I)


def _written_handoff(text: str) -> str | None:
    """The hand-off the model wrote after ``NO_ANSWER_FOUND |`` (2026-11-13: one fixed line
    for every question sounded canned), or ``None`` -> the fixed line. Accepted only when
    it's short, has no number, price, percentage or commitment word (it must not slip an
    answer in), and passes the output guardrails."""
    handoff = text.split(_NO_ANSWER_SENTINEL, 1)[1].lstrip(" |:-—\n").strip()
    if (not handoff or len(handoff.split()) > _HANDOFF_MAX_WORDS
            or re.search(r"\d", handoff) or _NO_ANSWER_SENTINEL in handoff):
        return None
    if (not scan_output(handoff).ok or unstated_commitments(handoff, "")
            or _HANDOFF_PROMISE.search(handoff)):
        return None
    return handoff


def _finalize_generation(text: str, plan: _GeneratePlan) -> _FinalizedGeneration:
    """The single home of the post-generate scan/degrade logic (decision 4).

    Runs ``scan_output(text)`` on the COMPLETE generated text. On a
    violation, returns the safe reply + ``decision="blocked"`` +
    ``action="lead_form"`` + ``grounded=False`` + ``sources=[]`` +
    ``guardrail_flag=<rule>``. A clean grounded response containing the
    no-answer protocol sentinel gets the escalation reply (the booking offer)
    and the caller lazily resolves its CTA action -- never a "tell me more"
    clarify, so an unanswerable question can't loop the visitor.
    Otherwise returns the clean text + the plan's own decision/sources/
    grounded, ``action=None``, ``guardrail_flag=None``.
    Shared verbatim by ``answer_turn`` (non-streaming) and
    ``answer_turn_stream`` (streaming) -- the caller does the ``append_message``
    write and builds its own return/``done`` payload (so ``tokens`` can differ
    per path, decision 8).
    """
    guardrail = scan_output(text)
    if not guardrail.ok:
        return _FinalizedGeneration(
            reply=_GUARDRAIL_SAFE_REPLY,
            decision="blocked",
            sources=[],
            grounded=False,
            action="lead_form",
            guardrail_flag=guardrail.rule,
        )
    if (plan.grounded and plan.pricing_context is not None
            and unsupported_prices(text, plan.pricing_context)):
        # Plan 2.6: a price no approved pricing document states is never shown -- an exact
        # quote from the team instead (the booking/lead card follows, like any escalate).
        return _FinalizedGeneration(
            reply=_QUOTE_REPLY,
            decision="escalate",
            sources=[],
            grounded=False,
            action=None,
            guardrail_flag=None,
            resolve_escalate_action=True,
        )
    if plan.grounded and _NO_ANSWER_SENTINEL in text:
        return _FinalizedGeneration(
            reply=_written_handoff(text) or _ESCALATE_REPLY,
            decision="escalate",
            sources=[],
            grounded=False,
            action=None,
            guardrail_flag=None,
            resolve_escalate_action=True,
        )
    return _FinalizedGeneration(
        reply=text,
        decision=plan.decision,
        sources=plan.sources,
        grounded=plan.grounded,
        action=None,
        guardrail_flag=None,
    )


async def answer_turn(
    db: Database,
    claims: AuthClaims,
    *,
    message: str,
    conversation_id: str | None = None,
    message_id: str | None = None,
    timezone: str | None = None,
) -> TurnResult:
    """Run one visitor turn end-to-end (decision 8, the extended pipeline).

    Every downstream call carries ``claims`` (the caller's own VISITOR
    session) -- cross-tenant/cross-visitor context is impossible.

    Internally (S10.5 decision 1) this delegates steps 1-8 to
    ``_resolve_turn`` and the post-generate scan/degrade to
    ``_finalize_generation`` -- the externally-visible contract (signature,
    ``TurnResult``, every S10.1-S10.4 behavior) is UNCHANGED.

    Raises
    ------
    ValidationError (``LLM_NOT_CONFIGURED``)
        No LLM config for this tenant -- raised BEFORE any store write.
    ValidationError (``RAG_EMBEDDING_NOT_CONFIGURED``)
        Propagates from ``retrieve_hybrid`` -- AFTER the user turn is stored.
    NotFoundError (``CONVERSATION_NOT_FOUND``)
        A supplied ``conversation_id`` is not visible to this visitor.
    LLMError
        Propagates untouched from ``classify``, ``embed`` (via
        ``retrieve_hybrid``), or ``generate`` -- the user turn is preserved;
        the assistant turn is never written on a failed completion.
    """
    settings = get_api_settings()

    plan = await _resolve_turn(
        db, claims, message=message, conversation_id=conversation_id, message_id=message_id,
        timezone=timezone,
    )

    if isinstance(plan, _ReplayOutcome):
        return TurnResult(
            conversation_id=plan.conversation_id,
            message_id=plan.message_id,
            reply=plan.reply,
            decision=plan.decision,
            confidence=plan.confidence,
            sources=plan.sources,
            intent=plan.intent,
            action=plan.action,
            guardrail_flag=plan.guardrail_flag,
        )

    if isinstance(plan, _FixedOutcome):
        fixed_reply, fixed_prefill = await _known_visitor(db, claims, plan.reply, plan.action,
                                                          plan.prefill)
        stored_message_id = await append_message(
            db,
            claims,
            plan.conversation_id,
            role="bot",
            content=fixed_reply,
            intent=plan.intent,
            decision=plan.decision,
            grounded=plan.grounded,
            confidence=plan.confidence,
            tokens=plan.tokens,
            message_id=plan.assistant_id,
            sources=_sources_to_payload(plan.sources),
            guardrail_flag=None,
            action=plan.action,
        )
        return TurnResult(
            conversation_id=plan.conversation_id,
            message_id=stored_message_id,
            reply=fixed_reply,
            decision=plan.decision,
            confidence=plan.confidence,
            sources=plan.sources,
            intent=plan.intent,
            action=plan.action,
            guardrail_flag=None,
            prefill=fixed_prefill,
        )

    # _GeneratePlan -- the two generate branches (grounded answer, chitchat).
    # `plan.provider` is this call's sole owner from here on -- close it
    # after generate regardless of success/failure (LLMError still needs the
    # connection pool released before propagating).
    try:
        completion = await plan.provider.generate(
            plan.prompt, model=plan.model, max_tokens=settings.llm_max_tokens,
        )
    finally:
        await plan.provider.aclose()
    final = _finalize_generation(completion.text, plan)
    action = final.action
    if final.resolve_escalate_action:
        action = await _schedule_action(db, claims)
        _log.info("post-generation no-answer escalate", extra={"event": "chat_no_answer_escalate"})
    elif final.decision == "clarify":
        _log.info("post-generation no-answer clarify", extra={"event": "chat_no_answer_clarify"})
    reply, intent = _with_suffix(final, plan)
    reply, prefill = await _known_visitor(db, claims, reply, action, None)

    stored_message_id = await append_message(
        db,
        claims,
        plan.conversation_id,
        role="bot",
        content=reply,
        intent=intent,
        decision=final.decision,
        grounded=final.grounded,
        confidence=plan.confidence,
        tokens=completion.output_tokens,
        message_id=plan.assistant_id,
        sources=_sources_to_payload(final.sources),
        guardrail_flag=final.guardrail_flag,
        action=action,
    )

    return TurnResult(
        conversation_id=plan.conversation_id,
        message_id=stored_message_id,
        reply=reply,
        decision=final.decision,
        confidence=plan.confidence,
        sources=final.sources,
        intent=intent,
        action=action,
        guardrail_flag=final.guardrail_flag,
        prefill=prefill,
    )


# =====================================================================================
# S10.5: streaming delivery
# =====================================================================================


@dataclass(frozen=True)
class StreamEvent:
    """One SSE event -- ``type`` + the wire ``data`` payload.

    ``log_fields`` (when present) carries fields useful for the route's
    PII-safe log line (``intent``/``guardrail_flag``) that are deliberately
    NOT part of the wire payload (decision 5's leak-free ``done`` field set).
    ``render()`` formats the standard SSE frame; it only ever serializes
    ``data``, never ``log_fields``.
    """

    type: Literal["delta", "done", "error"]
    data: dict[str, Any]
    log_fields: dict[str, Any] | None = None

    @staticmethod
    def delta(text: str) -> StreamEvent:
        return StreamEvent(type="delta", data={"text": text})

    @staticmethod
    def done(
        *,
        conversation_id: str,
        message_id: str,
        reply: str,
        decision: str,
        confidence: float | None,
        sources: list[dict[str, Any]],
        action: str | None,
        intent: str | None = None,
        guardrail_flag: str | None = None,
        prefill: dict[str, str] | None = None,
    ) -> StreamEvent:
        return StreamEvent(
            type="done",
            data={
                "conversation_id": conversation_id,
                "message_id": message_id,
                "reply": reply,
                "decision": decision,
                "confidence": confidence,
                "sources": sources,
                "action": action,
                "prefill": prefill,
            },
            log_fields={
                "decision": decision,
                "action": action,
                "intent": intent,
                "guardrail_flag": guardrail_flag,
            },
        )

    @staticmethod
    def error(code: str) -> StreamEvent:
        return StreamEvent(type="error", data={"code": code})

    def render(self) -> str:
        """Format the standard SSE frame: ``event: <type>\\ndata: <json>\\n\\n``."""
        return f"event: {self.type}\ndata: {json.dumps(self.data)}\n\n"


async def answer_turn_stream(
    db: Database,
    claims: AuthClaims,
    *,
    message: str,
    conversation_id: str | None = None,
    message_id: str | None = None,
    timezone: str | None = None,
) -> AsyncIterator[StreamEvent]:
    """Run one visitor turn, streaming the assistant reply over SSE events
    (S10.5 decisions 2/3/5).

    ``_resolve_turn`` (steps 1-8, shared with ``answer_turn``) runs FIRST --
    its exceptions (``LLM_NOT_CONFIGURED``, ``RAG_EMBEDDING_NOT_CONFIGURED``,
    ``CONVERSATION_NOT_FOUND``, a ``classify`` ``LLMError``) propagate before
    any ``StreamEvent`` is yielded, so the route can let them surface as real
    HTTP statuses before the SSE body opens (decision 7).

    - ``_ReplayOutcome`` -> one ``done``, zero ``delta``s, no store
      (decision 9).
    - ``_FixedOutcome`` -> the fixed assistant turn is stored, then one
      ``done``, zero ``delta``s (decision 2).
    - ``_GeneratePlan`` -> ``provider.stream(...)`` is iterated; each
      ``Chunk.text`` is yielded as a ``delta`` and accumulated. On a clean
      exhaustion, ``_finalize_generation`` runs on the complete accumulated
      text (decisions 3/4), the assistant turn is stored with
      ``tokens=None`` (decision 8), and one authoritative ``done`` is
      yielded -- superseding the streamed deltas on a guardrail block
      (decision 5). A mid-stream ``LLMError`` yields one ``error`` event and
      returns -- NO assistant turn is stored (decision 7/10).
    """
    plan = await _resolve_turn(
        db, claims, message=message, conversation_id=conversation_id, message_id=message_id,
        timezone=timezone,
    )

    if isinstance(plan, _ReplayOutcome):
        yield StreamEvent.done(
            conversation_id=plan.conversation_id,
            message_id=plan.message_id,
            reply=plan.reply,
            decision=plan.decision,
            confidence=plan.confidence,
            sources=_sources_to_payload(plan.sources),
            action=plan.action,
            intent=plan.intent,
            guardrail_flag=plan.guardrail_flag,
        )
        return

    if isinstance(plan, _FixedOutcome):
        fixed_reply, fixed_prefill = await _known_visitor(db, claims, plan.reply, plan.action,
                                                          plan.prefill)
        stored_message_id = await append_message(
            db,
            claims,
            plan.conversation_id,
            role="bot",
            content=fixed_reply,
            intent=plan.intent,
            decision=plan.decision,
            grounded=plan.grounded,
            confidence=plan.confidence,
            tokens=plan.tokens,
            message_id=plan.assistant_id,
            sources=_sources_to_payload(plan.sources),
            guardrail_flag=None,
            action=plan.action,
        )
        yield StreamEvent.done(
            conversation_id=plan.conversation_id,
            message_id=stored_message_id,
            reply=fixed_reply,
            decision=plan.decision,
            confidence=plan.confidence,
            sources=_sources_to_payload(plan.sources),
            action=plan.action,
            intent=plan.intent,
            guardrail_flag=None,
            prefill=fixed_prefill,
        )
        return

    # _GeneratePlan -- stream, accumulate, finalize (decisions 2/3/4/5).
    # `plan.provider` is this call's sole owner from here on -- close it only
    # AFTER the stream is fully consumed or has failed (never mid-stream, so
    # a partial-consumer never severs the connection under a live chunk).
    settings = get_api_settings()
    parts: list[str] = []
    try:
        try:
            async for chunk in plan.provider.stream(
                plan.prompt, model=plan.model, max_tokens=settings.llm_max_tokens,
            ):
                parts.append(chunk.text)
                yield StreamEvent.delta(chunk.text)
        except LLMError:
            # Mid-stream failure: the 200 body is already open, so this cannot
            # become an HTTP status (decision 7). No assistant turn is stored --
            # only the user turn (step 5, already durable) persists (decision 10).
            yield StreamEvent.error("LLM_ERROR")
            return
    finally:
        await plan.provider.aclose()

    full_text = "".join(parts)
    final = _finalize_generation(full_text, plan)
    action = final.action
    if final.resolve_escalate_action:
        action = await _schedule_action(db, claims)
        _log.info("post-generation no-answer escalate", extra={"event": "chat_no_answer_escalate"})
    elif final.decision == "clarify":
        _log.info("post-generation no-answer clarify", extra={"event": "chat_no_answer_clarify"})
    reply, intent = _with_suffix(final, plan)
    if reply != final.reply:
        yield StreamEvent.delta(reply[len(final.reply):])
    # A known visitor's hand-off (12-01): ``done`` carries the reply the widget shows.
    reply, prefill = await _known_visitor(db, claims, reply, action, None)

    stored_message_id = await append_message(
        db,
        claims,
        plan.conversation_id,
        role="bot",
        content=reply,
        intent=intent,
        decision=final.decision,
        grounded=final.grounded,
        confidence=plan.confidence,
        tokens=None,  # decision 8: stream carries no usage counts.
        message_id=plan.assistant_id,
        sources=_sources_to_payload(final.sources),
        guardrail_flag=final.guardrail_flag,
        action=action,
    )

    if final.guardrail_flag is not None:
        # Decision 4: the residual gap is explicit, loudly logged, never
        # silent -- the flagged text is discarded from storage/the
        # authoritative result; only the rule (closed-set, non-PII) is
        # logged, never the flagged text itself. The rule is embedded in the
        # message text (not `extra`) because `common.logging`'s extra-field
        # allowlist (`services/common`, out of scope for S10.5) does not
        # include a "rule" key -- the message text itself has no such
        # restriction and never carries anything but the closed-set rule name.
        _log.warning(
            "chat stream guardrail block: rule=%s",
            final.guardrail_flag,
            extra={"event": "chat_stream_guardrail_block"},
        )

    yield StreamEvent.done(
        conversation_id=plan.conversation_id,
        message_id=stored_message_id,
        reply=reply,
        decision=final.decision,
        confidence=plan.confidence,
        sources=_sources_to_payload(final.sources),
        action=action,
        intent=intent,
        guardrail_flag=final.guardrail_flag,
        prefill=prefill,
    )


@dataclass(frozen=True)
class PreviewResult:
    """The outcome of one stateless preview turn (Train the Agent's admin-only
    "Test the bot") -- same public shape as ``TurnResult``, minus everything
    that only makes sense for a real, persisted conversation."""

    reply: str
    decision: str
    confidence: float | None
    sources: list[Source]


async def preview_answer(db: Database, claims: AuthClaims, message: str) -> PreviewResult:
    """Stateless, single-turn preview of the real RAG/orchestrator pipeline
    (Train the Agent's admin-only "Test the bot"). Reuses the SAME tenant
    config resolution, intent classification, RAG retrieval, prompt-building,
    confidence-band decision, and post-generate guardrail scan as a real
    visitor turn (``_resolve_turn``'s steps 1-2/7/8 + ``_finalize_generation``)
    -- but writes NOTHING to ``conversation_store``: no conversation, no
    message rows, ever (the test suite spies on ``append_message``/
    ``create_conversation`` and asserts zero calls).

    Deliberately simpler than a real turn in one respect: no conversation
    history. Each call is independent (empty working memory), so there is no
    turn-cap, no low-confidence-streak early escalate, and no identity gate --
    all three depend on conversation state a stateless preview has none of.
    This answers "what would the bot say to this ONE question right now",
    which is what an admin verifying a taught answer needs -- it is not a
    multi-turn conversation simulator.

    Raises ``ValidationError`` (``LLM_NOT_CONFIGURED``) exactly like
    ``answer_turn``. ``RAG_EMBEDDING_NOT_CONFIGURED``/``LLMError`` propagate
    untouched, same as a real turn's runtime failures.
    """
    config = await get_llm_config(db, claims)
    if config is None:
        raise ValidationError(
            "LLM is not configured for this tenant.",
            code="LLM_NOT_CONFIGURED",
        )
    settings = get_api_settings()
    empty_wm: dict[str, Any] = {"summary": None, "summary_message_count": 0, "messages": []}

    provider = provider_for(config)
    try:
        intent = await provider.classify(
            message,
            _INTENT_LABELS,
            model=config.model,
            label_descriptions=_INTENT_LABEL_DESCRIPTIONS,
        )

        known = None
        if intent == "off_topic":
            cfg = await get_orchestrator_config(db, claims)
            known = await _covered_by_knowledge(db, claims, config, message,
                                                threshold=cfg.escalate_threshold)
            if known is None:
                return PreviewResult(
                    reply=_OFF_TOPIC_REPLY, decision="clarify", confidence=None, sources=[],
                )
            intent = "question"
        if intent == "scheduling_request":
            return PreviewResult(
                reply=_SCHEDULING_REPLY, decision="escalate", confidence=None, sources=[],
            )

        if intent == "chitchat" or not config.embedding_model:
            plan = _GeneratePlan(
                conversation_id="",
                assistant_id=None,
                prompt=_build_chitchat_prompt(empty_wm),
                grounded=False,
                decision="answer",
                confidence=None,
                sources=[],
                intent=intent,
                model=config.model,
                provider=provider,
                )
        else:
            result = known or await retrieve_hybrid(db, claims, message,
                                                    k=settings.orchestrator_rag_k)
            # Same rule as a live turn: answer from whatever was retrieved.
            if not result.chunks:
                return PreviewResult(
                    reply=_ESCALATE_REPLY, decision="escalate",
                    confidence=result.confidence, sources=[],
                )
            plan = _GeneratePlan(
                conversation_id="",
                assistant_id=None,
                prompt=_build_prompt(empty_wm, result.chunks),
                grounded=True,
                decision="answer",
                confidence=result.confidence,
                sources=_sources_from_chunks(result.chunks),
                intent=intent,
                model=config.model,
                provider=provider,
                )

        completion = await provider.generate(
            plan.prompt, model=plan.model, max_tokens=settings.llm_max_tokens,
        )
        finalized = _finalize_generation(completion.text, plan)
        # Mirrors answer_turn's own TurnResult construction: confidence is
        # always the ORIGINALLY computed value, even when finalize flips the
        # decision (guardrail block / no-answer sentinel) -- never blanked.
        return PreviewResult(
            reply=finalized.reply,
            decision=finalized.decision,
            confidence=plan.confidence,
            sources=finalized.sources,
        )
    finally:
        await provider.aclose()


async def suggest_draft_answer(db: Database, claims: AuthClaims, question: str) -> str:
    """Best-effort DRAFT answer for the "Teach the correct answer" textarea
    (Train the Agent) -- called only after ``preview_answer``/a real turn has
    ALREADY failed to answer this exact question (``decision != "answer"``),
    to give the admin a starting point instead of a blank box.

    Unlike ``preview_answer``, this deliberately bypasses the confidence-band
    decision entirely: it always asks the LLM to draft something, grounded on
    whatever chunks retrieval turns up (even ones too low-scoring to have
    cleared the answer/clarify threshold) or no context at all. It also never
    runs `_finalize_generation`'s guardrail/no-answer-sentinel pass -- that
    pass exists to protect a REAL visitor-facing reply, not an admin-reviewed
    draft. The caller (training/routes.py) returns this as a raw suggestion
    the admin must read, edit, and explicitly save -- it is never persisted
    or shown to a visitor by this function itself (no silent fallback,
    CLAUDE.md §3).

    Raises ``ValidationError`` (``LLM_NOT_CONFIGURED``) like ``preview_answer``.
    """
    config = await get_llm_config(db, claims)
    if config is None:
        raise ValidationError(
            "LLM is not configured for this tenant.",
            code="LLM_NOT_CONFIGURED",
        )
    settings = get_api_settings()
    provider = provider_for(config)
    try:
        chunks: list[HybridMatch] = []
        if config.embedding_model:
            result = await retrieve_hybrid(db, claims, question, k=settings.orchestrator_rag_k)
            chunks = result.chunks

        wm: dict[str, Any] = {
            "summary": None,
            "summary_message_count": 0,
            "messages": [ChatMessage(role="user", content=question)],
        }
        completion = await provider.generate(
            _build_prompt(wm, chunks), model=config.model, max_tokens=settings.llm_max_tokens,
        )
        return completion.text.strip()
    finally:
        await provider.aclose()
