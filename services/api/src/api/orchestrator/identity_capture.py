"""Conversational identity capture (replaces the SR-14 up-front name+email form).

When a tenant has the identity gate on, the bot asks only for the visitor's
first name on their first message and answers their question by name. No fixed
turn after that (2026-10-30): the model asks for an email when it genuinely
helps (``EMAIL_GUIDANCE``); the number is asked with the exact call-consent
disclosure (``PHONE_ASK``) right after an email, or when they ask for a call;
and a goodbye with details still missing gets one "before you go" ask.
A name skipped at the start is asked again only together with the email, never on its own
(owner, 2026-12-22).
Anything that looks like an email or number is captured whenever it appears.

Visitor text only reaches a system prompt as a validated first name
(letters only) -- never raw.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from common.auth import AuthClaims
from common.db import Database
from common.logging import get_logger
from common.phone import to_e164

from api.agents import hooks as agent_hooks
from api.intake.parsers import real_number
from api.leads.assignment import assign_lead_fail_open
from api.leads.repository import (
    Lead,
    add_activity,
    create_lead,
    get_lead,
    get_lead_id_by_visitor_id,
    update_lead_contact,
)
from api.llm.provider import ChatMessage
from api.notifications.emit import emit_event_safe

_log = get_logger(__name__)

ASK_NAME_INTENT = "ask_name"
ASK_PHONE_INTENT = "ask_phone"
EMAIL_CAPTURED_INTENT = "email_captured"
PHONE_CAPTURED_INTENT = "phone_captured"
WRAP_UP_INTENT = "wrap_up"  # "before you go" without the number question
WRAP_UP_PHONE_INTENT = "wrap_up_phone"  # with PHONE_ASK: a number after it is call consent
GOODBYE_INTENT = "chat_goodbye"  # the chat is over: a waiting chat call rings now
EMAIL_ONLY_INTENT = "email_only"  # "just email me": no number asked for after this
ASK_EMAIL_INTENT = "ask_email"  # our own email ask, after their first answered question
# A number typed right after a bot message with one of these intents is AI-call consent.
PHONE_ASK_INTENTS = (ASK_PHONE_INTENT, WRAP_UP_PHONE_INTENT)
CHAT_EMAIL_CONSENT_VERSION = "chat-2026-12-a"  # see api.agents.consent_wording

ASK_NAME_REPLY = "Hi there! Before we dive in, may I have your name?"
# The call-consent disclosure: code-owned and exact (the model never writes it).
# Stored as the consent wording (agents.consent_wording, chat-2026-12-a "call" and "sms") --
# a number shared right after this is AI-call and text consent (A1 D5); one shared
# without it is saved but is NOT consent.
PHONE_ASK = ("And what's the best number to reach you? If you share it, our team may call or "
             "text you about your enquiry, including with our AI assistant (up to 2 texts; "
             "msg & data rates may apply; reply STOP to opt out), and you can ask us to stop "
             "anytime.")
# Added by code (once) to the answer of their first real question (2026-11-04: a whole chat
# went by without the model asking). Same promise as the chat email consent wording.
EMAIL_ASK = ("Our team can follow up with more details on this. What's the best email to "
             "reach you?")
# Shown to the model on every turn until they've shared an email: it picks the moment.
# Tester feedback 2026-12-01: a paragraph for every question. A person asks about them first,
# then says briefly how we'd help -- which makes them want to know more.
DISCOVERY_GUIDANCE = (
    "Talk like a person on the team, not a brochure: answer in two or three short sentences. "
    "If the conversation doesn't yet show their situation (for a business: what they do, "
    "where, and how they get customers today; for a homeowner: what's going on at their "
    "home), end with one short, friendly question about it so you can tailor what you say "
    "next. Once they've told you, tie your answers to what they said. Never ask more than "
    "one question in a reply: if you ask about their situation, don't also ask for an email.")
EMAIL_GUIDANCE = (
    "Until they've shared an email: when it would genuinely help them -- they want a price, "
    "a quote, availability, details to look over, or seem ready for a next step -- end your "
    "reply with one short, friendly question offering to send that over or have the team "
    "follow up, and ask for the best email. Give a real reason it helps them. Don't ask if "
    "you already asked in this conversation, and never ask for a phone number yourself.")
NAME_WITH_EMAIL_GUIDANCE = (
    "You don't know their name yet. When you ask for the email, ask for their name in that same "
    "question, for example \"What's your name and the best email to send it to?\". Never ask "
    "for their name at any other time.")

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_LEADIN_RE = re.compile(
    r"^(?:hi|hello|hey)?[\s,!.]*"
    r"(?:my name is|my name's|name is|name:|i am|i'm|im|this is|it's|its)?\s*",
    re.I)
_NAME_RE = re.compile(r"^[^\W\d_]+(?:[ .'-]+[^\W\d_]+){0,5}$")  # <= 3 words checked below
# Short replies that are not names (answers to "what's your name?" that dodge it).
_NOT_NAMES = {
    "no", "nope", "nah", "yes", "yeah", "ok", "okay", "sure", "why", "skip", "later", "none",
    "anonymous", "pass", "hi", "hello", "hey", "thanks", "thank", "you", "price", "pricing",
    "cost", "quote", "roof", "repair", "help", "question", "what", "how", "when", "where",
    "rather", "not", "dont", "don't", "prefer", "say", "tell", "no thanks",
}


# Plan 1.2 (owner, 2026-11-17): once the details are in, an answered question may end with
# one qualification question (at most QUAL_PER_CHAT a conversation). The bot message carries
# QUAL_INTENT_PREFIX + the question key, so the visitor's next message is read as the answer.
QUAL_INTENT_PREFIX = "ask_qual:"
QUAL_PER_CHAT = 2
QUAL_THANKS_REPLY = "Thanks, that's helpful! What else can I help you with?"


# Plan 1.5 (2026-11-18): a visitor who shows they're ready (getting started, a quote, a start
# date, a price for THEIR business) is offered a time once, appended to the answer; "yes"
# opens the booking card filled in. Exploring visitors are never pushed. ponytail: a phrase
# list -- a readiness worded some other way just gets a normal answer.
BOOKING_OFFER_INTENT = "booking_offer"
BOOKING_OFFER = ("If you'd like, I can find a time for you to talk this through with our team "
                 "-- just say yes.")
BOOKING_OFFER_DECLINED_REPLY = "No problem! What else can I help you with?"
# The offer right after their number (2026-11-30): its own intent, so the readiness offer above
# can still come once when they show they're ready; "yes"/"no" are handled the same way.
NUMBER_OFFER_INTENT = "booking_offer_number"
CALL_NOW_INTENT = "call_now"  # "our AI assistant will call you": the chat call rings at once
_READY_RE = re.compile(
    r"\b(?:get(?:ting)? started|sign(?:ing)? up|go ahead|move forward|ready to"
    r"|(?:when|how soon|how quickly|how fast) (?:can|could|would) (?:you|we) "
    r"(?:start|begin|get going)"
    r"|quote|estimate|proposal"
    r"|(?:cost|price|pricing|charge)\b.{0,40}\b"
    r"(?:for (?:us|me|my|our)|my business|our business))\b",
    re.I)


def buying_signal(message: str) -> bool:
    """They sound ready to talk business (plan 1.5), not just exploring."""
    return bool(_READY_RE.search(message))


def qual_ask(ask: str) -> str:
    return f"If you don't mind me asking, {ask[:1].lower()}{ask[1:]}"


def qual_asked(recent_bot: list[str | None]) -> list[str]:
    """The question keys already asked in this conversation, newest first."""
    return [i.removeprefix(QUAL_INTENT_PREFIX) for i in recent_bot
            if i and i.startswith(QUAL_INTENT_PREFIX)]


def name_from_reply(message: str) -> str | None:
    """A first/last name typed in answer to "what's your name?", or ``None``.

    ponytail: heuristic (short, letters only, not a known dodge word); a longer
    sentence or a question is treated as "didn't give a name" and just answered.
    """
    text = message.strip().strip(".!")
    if "?" in text or len(text) > 60 or is_closing(text) or wants_email_only(text):
        return None
    text = _LEADIN_RE.sub("", text).strip(" ,.!")
    if not text or not _NAME_RE.match(text):
        return None
    words = {w.lower() for w in re.split(r"[ .'-]+", text) if w}
    if words & _NOT_NAMES or len(text.split()) > 3:
        return None
    return " ".join(w[:1].upper() + w[1:] for w in text.split())


def safe_first_name(name: str | None) -> str | None:
    """The first name, only if it's plain letters (safe to put in a prompt)."""
    if not name:
        return None
    first = name.strip().split()[0] if name.strip() else ""
    return first if re.fullmatch(r"[^\W\d_](?:[^\W\d_]|['-]){0,29}", first) else None


def email_in(message: str) -> str | None:
    match = _EMAIL_RE.search(message)
    return match.group(0).strip(".").lower() if match else None


def is_only_email(message: str, email: str) -> bool:
    """The message is just the email (maybe with a few filler words)."""
    rest = _EMAIL_RE.sub("", message).strip(" .,!-:\n")
    return len(rest.split()) <= 4 and "?" not in rest


def email_ack_reply(first_name: str | None, email: str, *, ask_phone: bool = False) -> str:
    who = f", {first_name}" if first_name else ""
    ack = f"Thanks{who}! I've noted {email} so our team can follow up with you."
    return f"{ack} {PHONE_ASK}" if ask_phone else f"{ack} What else can I help you with?"


_PHONE_RE = re.compile(r"\+?\(?\d[\d\s().-]{8,}\d")


def phone_in(message: str) -> str | None:
    """A dialable phone number (E.164) in the visitor's text, or ``None``."""
    for candidate in reversed(_PHONE_RE.findall(_EMAIL_RE.sub(" ", message))):
        e164 = to_e164(candidate)
        if e164 is not None and real_number(e164):
            return e164
    return None


def bad_phone_in(message: str) -> bool:
    """They typed a number that can't exist -- most often a mobile without its country code
    (live 2026-11-30: 9321865108 became +1 932-186-5108 and the call was refused)."""
    return phone_in(message) is None and any(
        to_e164(c) for c in _PHONE_RE.findall(_EMAIL_RE.sub(" ", message)))


# The number asked for again, with the call-consent disclosure exactly as it was first shown.
PHONE_RETRY_REPLY = ("That number doesn't look quite right. Please include your country code, "
                     f"for example +1 for the US or +91 for India. {PHONE_ASK}")


def is_only_phone(message: str) -> bool:
    rest = _PHONE_RE.sub("", _EMAIL_RE.sub("", message)).strip(" .,!-:\n")
    return len(rest.split()) <= 4 and "?" not in rest


_CALL_RE = re.compile(
    r"\b(?:call me|ring me|phone me|give me a (?:call|ring)|call (?:me )?back|call instead"
    r"|(?:can|could|would|will) (?:someone|somebody|anyone|you) (?:please )?(?:call|ring|phone)"
    r"|(?:talk|speak) (?:to|with) (?:a |an |some )?(?:real )?(?:person|human|someone|somebody"
    r"|agent|rep|representative|specialist|expert)|(?:a )?phone call)\b", re.I)
_CLOSING_RE = re.compile(
    r"\b(?:(?:good)?bye|bye[- ]?bye|see (?:you|ya)|that'?s (?:all|it|everything)"
    r"|no (?:more|other|further) questions?|nothing (?:else|more)|i'?m (?:all set|done|good)"
    r"|(?:have a )?(?:good|great|nice|lovely) (?:day|evening|night|weekend|one)"
    r"|talk (?:to you )?(?:later|soon)|(?:gotta|got to|have to) go|cheers"
    r"|(?:got|have) (?:the|all the|what|everything|all) (?:\w+ ){0,3}?"
    r"(?:need|needed|wanted|info|information|answers?))\b", re.I)


def wants_a_call(message: str) -> bool:
    """They asked to be called or to talk to a person."""
    return bool(_CALL_RE.search(message))


_EMAIL_ONLY_RE = re.compile(
    r"\b(?:(?:just|only)\s+(?:send\s+(?:me\s+)?(?:an?\s+)?)?e-?mail"
    r"|e-?mail\s+(?:me\s+)?(?:only|instead)|e-?mail\s+is\s+(?:fine|better|best|enough|ok(?:ay)?)"
    r"|(?:follow(?:\s*-\s*|\s+)?up|contact|reach|get back to|write to)\s+(?:with\s+)?(?:me\s+)?"
    r"(?:by|through|via|over|on|in)\s+(?:an?\s+)?e-?mail"
    r"|prefer\s+(?:an?\s+)?e-?mail|rather\s+(?:get\s+)?(?:an?\s+)?e-?mail"
    r"|(?:don'?t|do\s+not|never)\s+(?:want\s+(?:a\s+|any\s+)?(?:phone\s+)?calls?|call\s+me"
    r"|ring\s+me|phone\s+me)"
    r"|no\s+(?:phone\s+)?calls?"
    r"|(?:don'?t|do\s+not|rather\s+not|won'?t|prefer\s+not\s+to)\s+(?:want\s+to\s+)?"
    r"(?:share|give)\s+(?:you\s+)?my\s+(?:phone\s+)?number)\b", re.I)


def wants_email_only(message: str) -> bool:
    """A short "just email me" / "don't call me" (not a question).
    ponytail: phrase list; a longer or odd wording just gets a normal answer."""
    text = message.strip()
    return "?" not in text and len(text.split()) <= 12 and bool(_EMAIL_ONLY_RE.search(text))


def email_only_reply(first_name: str | None, email: str | None, *,
                     need_name: bool = False) -> str:
    who = f", {first_name}" if first_name else ""
    if email:
        return (f"No problem{who}, we won't call. We'll follow up by email at {email}. "
                "What else can I help you with?")
    ask = "your name and the best email" if need_name else "the best email"
    return f"No problem{who}, we won't call. What's {ask} for us to follow up on?"


_BARE_NOTHING = re.compile(r"^\s*nothing(?:\s*,?\s*(?:else|more|thanks?|thank you))?\W*$", re.I)
_SHORT_NO = re.compile(r"^\s*(?:no|nope|nah|not really|i'?m good|i am good)"
                       r"(?:\s*,?\s*(?:thanks?|thank you))?\W*$", re.I)
_WHAT_ELSE = re.compile(r"\b(?:what else|anything else)\b[^?]*\?\s*$", re.I)


def is_closing(message: str) -> bool:
    """A short goodbye ("ok thanks, that's all", or a bare "nothing" -- live 2026-11-18). A
    bare "thanks"/"ok" mid-chat isn't one. ponytail: phrase list; a closing worded some other
    way just gets a normal answer."""
    text = message.strip()
    if _BARE_NOTHING.match(text):
        return True
    return "?" not in text and len(text.split()) <= 10 and bool(_CLOSING_RE.search(text))


def is_short_no(message: str) -> bool:
    """ "no" / "no thanks" / "nope" / "I'm good" and nothing more."""
    return bool(_SHORT_NO.match(message))


def asked_what_else(reply: str | None) -> bool:
    """Our reply ended with "what else / anything else ...?" -- a short no to it is a goodbye."""
    return bool(reply and _WHAT_ELSE.search(reply.strip()))


def call_offer_reply(first_name: str | None) -> str:
    who = f", {first_name}" if first_name else ""
    return f"Happy to set that up{who}! {PHONE_ASK}"


def wrap_up_reply(first_name: str | None, *, need_name: bool, need_email: bool,
                  need_phone: bool) -> str:
    """One "before you go" ask for whatever is still missing (the number with the exact
    disclosure, so a number typed after it is consent)."""
    who = f", {first_name}" if first_name else ""
    wants = [w for w, need in (("your name", need_name), ("the best email for you", need_email))
             if need]
    parts = [f"Before you go{who}, I'd love for our team to follow up properly."]
    if wants:
        parts.append(f"Could I get {' and '.join(wants)}?")
    if need_phone:
        parts.append(PHONE_ASK)
    return " ".join(parts)


def goodbye_reply(first_name: str | None) -> str:
    who = f", {first_name}" if first_name else ""
    return f"Thanks for chatting{who}, it was great to help! Have a lovely day."


_ASKS_NAME = re.compile(r"\byour (?:(?:first|full) )?name\b[^?]*\?", re.I)
_EMAIL_LABEL = re.compile(r"\b(?:and\s+)?(?:(?:my|the)\s+)?(?:best\s+)?e-?mail"
                          r"(?:\s+(?:id|address))?(?:\s+is)?\b", re.I)
# Words around an email that aren't a name ("send it to ...", "use this one: ...").
_FILLER = {"send", "use", "try", "it", "its", "it's", "is", "to", "at", "on", "me", "my", "mine",
           "the", "this", "that", "one", "here", "please", "and", "contact", "reach", "write"}


def asked_name(reply: str | None) -> bool:
    """Our reply asked for their name (on its own or together with the email)."""
    return bool(reply and _ASKS_NAME.search(reply))


def name_in_details(message: str) -> str | None:
    """The name in a "Sam Lee, sam@x.com, 786 823 3553" reply (given with other details)."""
    rest = _EMAIL_LABEL.sub(" ", _PHONE_RE.sub(" ", _EMAIL_RE.sub(" ", message)))
    rest = re.sub(r"\s+and\W*$", "", re.sub(r"[,;:]+", " ", rest).rstrip(), flags=re.I)
    name = name_from_reply(" ".join(rest.split()))
    return None if name and set(name.lower().split()) & _FILLER else name


def phone_ack_reply(first_name: str | None, *, consented: bool) -> str:
    who = f", {first_name}" if first_name else ""
    if consented:
        return f"Thanks{who}! Our team will be in touch. What else can I help you with?"
    return f"Thanks{who}, got it! What else can I help you with?"


def booking_offer_reply(first_name: str | None, *, expert: str | None, business: bool) -> str:
    """Their number is in (tester feedback 2026-11-30: "Our team will be in touch" let the chat
    go flat): offer the call with this chatbot's expert. "Yes" opens the booking card filled in.
    ``business=False``: a chatbot for people, not businesses (homeowners)."""
    who = f", {first_name}" if first_name else ""
    about = "a strategy tailored to your business" if business else "exactly what you need"
    return (f"Thanks{who}! Would you like to book a short call with our {expert or 'team'} "
            f"to talk through {about}?")


def call_now_reply(first_name: str | None, phone: str) -> str:
    """The calling agent will ring the number they just gave (owner, 2026-12-02: no "a call
    now, or book one?" question -- the call itself offers the expert)."""
    who = f", {first_name}" if first_name else ""
    return (f"Thanks{who}! Our AI assistant will call you at {phone} in a few minutes to have "
            "a quick chat with you.")


async def visitor_lead(db: Database, claims: AuthClaims) -> Lead | None:
    lead_id = await get_lead_id_by_visitor_id(db, claims, claims.subject)
    return await get_lead(db, claims, lead_id) if lead_id else None


async def _save(db: Database, claims: AuthClaims, lead: Lead | None, *, name: str | None,
                email: str | None, purpose: str, text: str,
                phone: str | None = None) -> Lead | None:
    now = datetime.now(UTC).isoformat()
    consent: dict[str, Any] = {**(lead.consent if lead else {}), "granted": True,
                               "purpose": purpose, "text": text, "captured_at": now,
                               f"{purpose}_captured_at": now}
    if lead is None:
        lead_id = await create_lead(db, claims, visitor_id=claims.subject, name=name,
                                    email=email, phone=phone, consent=consent,
                                    source="chat_identity")
        await assign_lead_fail_open(db, claims, lead_id=lead_id)
        await emit_event_safe(db, claims, kind="lead_captured", category="leads",
                              target_type="lead", target_id=lead_id,
                              payload={"lead_id": lead_id}, actor_id=None)
    else:
        lead_id = lead.lead_id
        await update_lead_contact(db, claims, lead_id, name=name, email=email, consent=consent,
                                  phone=phone)
    field = "email" if email else "phone" if phone else "name"
    await add_activity(db, claims, lead_id, type="identified_in_chat",
                       payload={"field": field}, actor="visitor")
    return await get_lead(db, claims, lead_id)


async def save_name(db: Database, claims: AuthClaims, lead: Lead | None, name: str
                    ) -> Lead | None:
    return await _save(db, claims, lead, name=name, email=None, purpose="chat_name",
                       text=ASK_NAME_REPLY)


async def save_email(db: Database, claims: AuthClaims, lead: Lead | None, email: str
                     ) -> Lead | None:
    """Store the email and hand it to the agents as email follow-up consent (A4)."""
    updated = await _save(
        db, claims, lead, name=None, email=email, purpose="chat_email",
        text="The visitor typed their email in the chat after being asked for the best "
             "email so the team could follow up.")
    if updated is not None:
        await agent_hooks.inbound_lead_created(
            db, claims, lead_id=updated.lead_id, channels=["email"],
            version=CHAT_EMAIL_CONSENT_VERSION, timezone=None, form="chat")
    return updated


async def save_phone(db: Database, claims: AuthClaims, lead: Lead | None, phone: str, *,
                     consented: bool, timezone: str | None) -> Lead | None:
    """Store the number. Only right after ``PHONE_ASK`` is it AI-call consent for the
    agents (A4 hook, ``call`` channel, with the browser timezone for call windows)."""
    text = PHONE_ASK if consented else "The visitor typed a phone number in the chat."
    updated = await _save(db, claims, lead, name=None, email=None, phone=phone,
                          purpose="chat_phone", text=text)
    if updated is not None and consented:
        await agent_hooks.inbound_lead_created(
            db, claims, lead_id=updated.lead_id, channels=["call"],
            version=CHAT_EMAIL_CONSENT_VERSION, timezone=timezone, form="chat")
    return updated


async def email_only(db: Database, claims: AuthClaims, lead: Lead) -> None:
    """"Just email me": the email follow-up starts (one already running carries on) and any
    planned call is called off, the way an emailed "don't call" is (A11 M5)."""
    await agent_hooks.inbound_lead_created(
        db, claims, lead_id=lead.lead_id, channels=["email"] if lead.email else [],
        version=CHAT_EMAIL_CONSENT_VERSION, timezone=None, form="chat", no_calls=True)


def deferred_question(messages: list[Any]) -> str | None:
    """The visitor message the name question interrupted (just before our ask)."""
    for i in range(len(messages) - 1, 0, -1):
        if messages[i].role == "bot" and messages[i].intent == ASK_NAME_INTENT:
            prior = messages[i - 1]
            return str(prior.content) if prior.role == "user" else None
    return None


def personalize(prompt: list[ChatMessage], *, first_name: str | None,
                deferred: str | None, ask_email: bool,
                discover: bool = False, ask_name: bool = False) -> list[ChatMessage]:
    """Add name/email-ask guidance to the system message; re-ask the deferred question.
    ``discover``: no code-owned question follows the answer, so it may ask about them."""
    notes = []
    if first_name:
        notes.append(f"The visitor's first name is {first_name}. Use it naturally now and "
                     "then (not in every message).")
    if discover:
        notes.append(DISCOVERY_GUIDANCE)
    if ask_email:
        notes.append(EMAIL_GUIDANCE)
        if ask_name:
            notes.append(NAME_WITH_EMAIL_GUIDANCE)
    if not notes and not deferred:
        return prompt
    out = list(prompt)
    if notes and out and out[0].role == "system":
        out[0] = ChatMessage(role="system", content=out[0].content + "\n\n" + " ".join(notes))
    if deferred and out and out[-1].role == "user":
        intro = f"My name is {first_name}. " if first_name else ""
        out[-1] = ChatMessage(role="user", content=f"{intro}{deferred}")
    return out
