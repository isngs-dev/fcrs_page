"""AI voice agent -- the "Call Us" button's live phone-style conversation.

Flow: the widget asks ``POST /public/voice-agent/calls`` for a Plivo browser
JWT + a signed call ticket -> the browser dials Plivo (Browser SDK), sending
the ticket as the ``X-PH-Ticket`` header -> Plivo fetches XML from
``/public/voice-agent/answer`` -> we speak the greeting inside ``<GetInput
inputType="speech">`` -> Plivo does the speech-to-text and posts each caller
utterance to ``/public/voice-agent/calls/{call_id}/turn``; ``CallSession``
(persisted on the call row between turns) answers it from the tenant's
knowledge base (same retrieval as the chat) and listens again. When the agent
can't answer, or the caller asks for a person, the turn answers with ``<Dial>``
to the tenant's transfer number at any hour; the agent's own hand-offs
(repeated question, time limit) dial inside business hours only.

Everything here except ``answer_from_knowledge`` is pure, so the transfer
rules are unit-testable without Plivo or an LLM.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import time
from collections.abc import AsyncIterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from common.auth import AuthClaims
from common.db import Database
from common.logging import get_logger

from api.agents.memory import frame as frame_memory
from api.config import get_api_settings
from api.ingestion.repository import tenant_has_approved_pricing
from api.llm.config_repository import LLMConfig, get_llm_config
from api.llm.factory import provider_for
from api.llm.provider import ChatMessage, Chunk, LLMError
from api.orchestrator.guardrails import scan_output, unstated_commitments, unsupported_prices
from api.rag.service import retrieve_hybrid
from api.voice_agent.repository import VoiceAgentConfig

_log = get_logger(__name__)

DEFAULT_GREETING = (
    "Hi, thanks for calling. I'm an AI assistant and I can answer questions about "
    "our services. How can I help you today?"
)
TRANSFER_LINE = "Let me connect you with a member of our team. One moment, please."
AFTER_HOURS_LINE = (
    "Our team isn't available right now. I've opened the booking form in the chat "
    "so you can schedule a call at a time that suits you. Thanks for calling, goodbye."
)
MISS_LINE = f"I'm sorry, I don't have that information. {TRANSFER_LINE}"
GOODBYE_LINE = "Thanks for calling. Have a great day, goodbye."
ERROR_LINE = "Sorry, I'm having trouble on my end."
SILENCE_LINE = "Sorry, I didn't catch that. What can I help you with?"
_MAX_SILENCES = 2  # consecutive turns with no speech -> goodbye

# Reasons recorded on the call row and in the transcript.
TransferReason = Literal[
    "asked_for_person", "could_not_answer", "repeated_question", "time_limit", "agent_error",
]
REASON_TEXT: dict[str, str] = {
    "asked_for_person": "caller asked for a person",
    "could_not_answer": "agent could not answer the question",
    "repeated_question": "caller repeated the same question",
    "time_limit": "call reached the time limit",
    "agent_error": "agent could not reach the knowledge base",
}

_VOICE_SYSTEM_PROMPT = (
    "You are the AI phone assistant for this business, speaking with a caller on "
    "a live call. Answer using ONLY the context below. "
    # Owner, 2026-12-22: good answers, but ~60 words each -- people stop listening.
    "Speak naturally and keep it brief: 1 or 2 short sentences, at most 25 words in all. Say "
    "the one or two things that matter most to this caller and leave the rest out: they will "
    "ask if they want more. Mention prices only when they ask about cost. Use plain words, no "
    "lists, no markdown, no links, no emoji. Say only the words the caller "
    "should hear: never describe their question or how you will answer it. Begin with "
    "the answer itself, never with a filler word such as Sure, Right or Okay. Do not end "
    "your answer with a question such as whether they have other questions: stop when you "
    "have answered, and the caller will speak when ready. Say "
    "numbers and prices the way a person says them aloud. The caller's words come from "
    "speech recognition and can be cut off or wrong: if they make no sense, don't guess, "
    "just ask them to say it again. If the caller only "
    "greets or thanks you, reply briefly and ask how you can help. If the caller asks a "
    "broad question about the business or its service (what else they should know, or to "
    "tell them more), sum up the one or two most useful points from the context. "
    # Dinesh's call 2026-12-10: "What information can you give me before that?" was handed to
    # the specialist; owner: an overview of the services, then what they'd like to know.
    "If the caller asks what you can tell them or what information you can give them (for "
    "example before their call with our team), never hand that to anyone: give a short "
    "overview of what the business does and how it works from the context in 1 or 2 "
    "short sentences, then ask which part they would like to hear more about -- the one time you "
    "end with a question. "
    # Owner, 2026-12-02: "how exactly will you help me get more leads?" got the same feature
    # list again (and the prices a third time); an example is what builds trust on a call.
    # Replayed live on Kaustubh's call: 4 of 4 answers walked through one homeowner.
    "When the caller asks how it works or how exactly you would help them, or asks again "
    "about something already explained on this call, don't repeat what you said before: "
    "walk them through one short example of it working for someone like them, step by step, "
    "in 2 or 3 short sentences, about 40 words, using only what the context says the "
    "service does: for a business, one customer it wants to win -- how that person finds "
    "them, what happens when they reach out, and what the business ends up with; for "
    "anyone else, what they would do and what happens next. Present it as an example, never as "
    "a real customer, and add no numbers, results, names or promises the context doesn't give. "
    # Live call 2026-11-19: "gaining leads using meta ads" was handed off though the FAQ
    # answered "Do you run Facebook and Instagram ads?" (replayed: 3 of 5 missed; 5 of 5
    # answered with this, and questions the context can't answer still hand off).
    "The context is the business's own pages and FAQ (a question, its variations, then "
    "'Answer:'). If it covers what they asked about, even in part or in other words, answer "
    "with what it says, and don't hand the question to our team or their call. Only if the "
    "context says nothing about what they asked, or the question has nothing to do with the "
    "business, reply with exactly NO_ANSWER_FOUND | followed by one or two short sentences "
    # Live 2026-11-30: "Thanks for asking whether the company is based in China." -- the
    # question said back to them, every time.
    "that warmly acknowledge what they asked in a few words, never repeating their question "
    "back to them, and say our marketing expert "
    "will be able to answer it more precisely -- in your own words, offering no call, time "
    "or price. "
    "Never guess, never promise, never say anything is booked, and never "
    "invent prices, dates or commitments. "
    # Live 2026-11-28: "The context I have doesn't say whether same-day service is available".
    "Never mention the context, your notes or what you were given: you speak for the "
    "business. "
    # Owner, 2026-11-20: the call with the team is offered once their questions are done.
    "When you have answered, stop: never end an answer by offering a call, a meeting or a "
    "time, or by saying our team or marketing expert can walk them through it."
)
_NO_ANSWER = "NO_ANSWER_FOUND"
# Who a question she can't answer goes to; each calling chatbot names its own (2026-11-28).
DEFAULT_EXPERT = "marketing expert"
BOOK_A_TIME = "BOOK_A_TIME"  # the Calling Agent's booking flow takes over from the model
_CAN_BOOK_PROMPT = (
    "If the caller wants to book or schedule a call or meeting, or names a day or time for "
    "one, reply with exactly BOOK_A_TIME and nothing else: the booking is handled for you. "
    "Never ask for a day, a time or a time zone yourself."
)
_OPENING_PROMPT = (
    "You are Rebecca, calling someone back for this business. Write the opening of a phone "
    "call to a busy US business owner who will hang up on anything that sounds scripted. "
    "LINE: one warm sentence that comes right after you have said hi and your name. First what "
    "they reached out about, from the notes about the person: when they filled in a form, the "
    "service they picked and, in a few words, what their message said (for example: Thanks for "
    "your message about Google Ads and getting more leads in Tampa). If the service they picked "
    "is Other (or vague) and they wrote no message, never name it as their need: just thank "
    "them for getting in touch. Then the result we help businesses like theirs get, "
    "confident and specific, using ONLY the context below (for example: and I'd love to show "
    "you how we turn ad clicks into booked inspections). No notes: just that result. Sound "
    "like a sharp, upbeat professional, never like a sales script. At most 18 words, no "
    "question. QUESTION: one short, friendly question about what they need that follows up on "
    "what their message or chat said (else what we offer), to get them talking (at most 15 "
    "words). Neither "
    "line has a greeting, a name, prices, dates, discounts, promises, lists or emoji. Reply "
    "with exactly two lines:\nLINE: <sentence>\nQUESTION: <question>"
)
_OPENING_MAX_WORDS = 18  # spoken slowly: ~9 s; the whole opening stays <= 40 words
_QUESTION_MAX_WORDS = 20
_OPENING_RE = re.compile(r"^[ \t]*(LINE|QUESTION)[ \t]*:[ \t]*(.+?)[ \t]*$",
                         re.MULTILINE | re.IGNORECASE)
_HISTORY_TURNS = 6  # recent caller/agent turns sent with each question

_PERSON_RE = re.compile(
    r"\b(?:human|real person|live person|representative|operator)\b"
    r"|\b(?:speak|talk|connect|transfer|put)\b.{0,25}"
    r"\b(?:person|someone|somebody|representative|rep|agent|manager|team|staff)\b",
    re.I,
)
_GOODBYE_RE = re.compile(r"\b(?:bye|goodbye|that's all|that is all|that's it|nothing else)\b", re.I)


_FILLER = {
    "a", "an", "the", "is", "are", "do", "does", "you", "your", "i", "my", "to", "of", "for",
    "um", "uh",
}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9']+", text.lower())) - _FILLER


def is_repeat(previous: str | None, current: str) -> bool:
    """The caller asked (nearly) the same thing again -- the last answer didn't help."""
    if previous is None:
        return False
    a, b = _words(previous), _words(current)
    if len(a) < 3 or len(b) < 3:
        return False
    return len(a & b) / len(a | b) >= 0.8


def in_business_hours(config: VoiceAgentConfig, now: datetime) -> bool:
    local = now.astimezone(ZoneInfo(config.timezone))
    return (
        local.weekday() in config.open_days
        and config.open_time <= f"{local:%H:%M}" < config.close_time
    )


Action = Literal["answer", "transfer", "goodbye"]


@dataclass
class CallSession:
    """Per-call conversation state + the transfer rules (doc: "When the call is transferred").
    Lives on the call row between Plivo turn webhooks (``to_state``/``from_state``)."""

    max_minutes: int
    started: float = field(default_factory=time.time)  # epoch seconds
    silences: int = 0
    last_prompt: str | None = None
    history: list[ChatMessage] = field(default_factory=list)

    def to_state(self) -> dict[str, Any]:
        return {
            "silences": self.silences,
            "last_prompt": self.last_prompt,
            "history": [[m.role, m.content] for m in self.history],
        }

    @classmethod
    def from_state(
        cls, state: dict[str, Any] | None, *, max_minutes: int, started: float,
    ) -> CallSession:
        state = state or {}
        return cls(
            max_minutes=max_minutes,
            started=started,
            silences=int(state.get("silences", 0)),
            last_prompt=state.get("last_prompt"),
            history=[ChatMessage(role=r, content=c) for r, c in state.get("history", [])],
        )

    def on_silence(self) -> bool:
        """The caller said nothing; ``True`` when it's time to hang up."""
        self.silences += 1
        return self.silences >= _MAX_SILENCES

    def before_answer(self, prompt: str) -> tuple[Action, TransferReason | None]:
        """What to do with a caller utterance before looking anything up."""
        self.silences = 0
        repeat = is_repeat(self.last_prompt, prompt)
        self.last_prompt = prompt
        if _PERSON_RE.search(prompt):
            return "transfer", "asked_for_person"
        if _GOODBYE_RE.search(prompt):
            return "goodbye", None
        if repeat:
            return "transfer", "repeated_question"
        return "answer", None

    def after_answer(self, prompt: str, reply: str | None) -> tuple[str, TransferReason | None]:
        """The line to speak for ``reply`` (``None`` = not in the knowledge base),
        plus a transfer reason when the call should now go to the team. A question
        the knowledge base can't answer goes straight to the team."""
        self.history += [ChatMessage(role="user", content=prompt)]
        if reply is None:
            return MISS_LINE, "could_not_answer"
        self.history.append(ChatMessage(role="assistant", content=reply))
        if time.time() - self.started > self.max_minutes * 60:
            return f"{reply} We've been talking for a while. {TRANSFER_LINE}", "time_limit"
        return reply, None


class LiveVoice(Protocol):
    """A streamed call's voice: ``sentence`` says a finished, checked sentence now; ``bridge``
    says a short natural word ("Right.") while the answer is still being worked out."""

    async def sentence(self, text: str) -> None: ...

    async def bridge(self) -> None: ...


# Live 2026-12-22: "I'm sorry, I can't book calls or confirm times on this line. You can use
# the booking form on the Roof Engine page". The calling agent books; the website's does not.
_BOOKS_CALLS_PROMPT = (
    " You book calls with our team yourself, on this call: never say you can't book, schedule "
    "or confirm a time, and never send the caller to a booking form, a web page or a link for it.")
_DENIES_BOOKING = re.compile(
    r"\b(?:i|we)\b.{0,20}?\b(?:can['’]?t|cannot|can not|not able to|unable to|don['’]?t)\b.{0,30}"
    r"\b(?:book|schedule|confirm|arrange|set up)\b.{0,30}\b(?:calls?|meetings?|appointments?"
    r"|times?|dates?|days?|it|that|one)\b"
    r"|\b(?:you can|you could|you['’]ll need to|please|just)\s+(?:also |always )?(?:"
    r"(?:use|visit|go to|head to|fill (?:in|out))\b.{0,30}\bbooking (?:form|page|link)"
    r"|(?:use|visit|go to|head to|fill (?:in|out))\b.{0,40}\bto (?:book|schedule|pick|choose)"
    r"|(?:book|schedule|pick a time|choose a time)\b.{0,30}"
    r"\b(?:form|page|website|site|link|online))\b", re.IGNORECASE)


# Set by a streamed call (call_agent/realtime.py): answer_from_knowledge then streams the model
# and hands each finished sentence that passes the output checks to this, while it keeps
# writing. Unset (XML calls, the browser "Call Us"): one reply, checked whole, as before.
SPEAK_AS_WRITTEN: ContextVar[LiveVoice | None] = ContextVar("speak_as_written", default=None)
_SENTENCE_END = re.compile(r"[.!?](?=\s)")  # a full stop followed by more text, not "2.5"
# Models that accept reasoning_effort "none" (OpenAI's own 400 for gpt-6-luna lists it).
# Live 2026-11-12: first sentence ~0.6-0.7 s on "none" vs ~1.1-1.4 s on "low", same answers.
# Claude: AnthropicProvider maps "none" to each model's fastest setting (thinking off where
# the model allows it, low effort) -- 2026-11-13.
# ponytail: name-prefix match, like the provider's; add a family here once it's verified.
_NO_REASONING_MODELS = ("gpt-6", "claude-")


def _streamed_effort(model: str) -> str:
    return "none" if model.startswith(_NO_REASONING_MODELS) else "low"


# Owner, 2026-11-20 (live: "Would you like to set up a time to talk with our team about it?",
# "Our marketing expert can walk you through how this would work"): an answer never pushes the
# call -- it's offered once their questions are done. Such a sentence is left out, said or not.
_CALL_PUSH = re.compile(
    r"\b(?:would you like|shall i|should i|do you want|want me to|(?:i'?d|i would) be happy to)"
    r"\b.{0,60}\b(?:set up|book|schedule|arrange|find a time)\b"
    r"|\b(?:our|the) (?:\w+ )?(?:experts?|team|specialists?|pros?)\b.{0,40}"
    r"\b(?:can|will|could|would)\b.{0,30}"
    r"\b(?:walk you through|help you decide|go over|talk you through|discuss|explain)\b",
    re.IGNORECASE)


# Replayed 2026-12-22 (Claude): "The caller asks how exactly we help get leads... Walk through one
# example, in 2 or 3 short sentences, at most 45 words." -- its own plan, said aloud.
_THINKS_ALOUD = re.compile(
    r"^\W*the caller (?:asks|asked|is asking|wants|wanted)\b"
    r"|\b\d+ words\b|\bshort sentences\b"
    r"|^\W*(?:this|the) question (?:asks|is)\b|^\W*this is an? [\w\s-]{0,30}?(?:request|question)\b"
    r"|\b(?:follow|against) (?:the|my) rules\b|\blet me correct (?:that|myself)\b"
    r"|\bi (?:must|should) (?:just |only |never |not )*(?:say|ask|answer|reply|mention)\b",
    re.IGNORECASE)


def _left_out(sentence: str) -> bool:
    """Not said, and not in the final reply either: a call push, or its own planning."""
    return bool(_CALL_PUSH.search(sentence) or _THINKS_ALOUD.search(sentence))


def without_call_pushes(text: str) -> str:
    """The reply without its call-pushing sentences (split as the streamed call splits it)."""
    kept, rest = [], text.strip()
    while rest:
        end = _SENTENCE_END.search(rest)
        sentence, rest = ((rest[:end.end()], rest[end.end():].strip()) if end else (rest, ""))
        if not _left_out(sentence):
            kept.append(sentence.strip())
    return " ".join(kept)


# Live 2026-11-28: the model talked about its own input ("The context I have doesn't say...").
_ABOUT_ITS_CONTEXT = re.compile(
    r"\b(?:the|my|this|that|your) context\b|\bcontext (?:i have|provided|given|below)\b"
    r"|\bknowledge base\b", re.IGNORECASE)


def _sayable(sentence: str, context: str, pricing: str | None = None) -> bool:
    """The whole reply's checks, on one sentence: no model signal, nothing the output
    guardrails block, no price or promise the knowledge base doesn't state -- and, once the
    client has approved pricing documents (``pricing``), no price they don't state (2.6)."""
    return (_NO_ANSWER not in sentence and BOOK_A_TIME not in sentence
            and not _ABOUT_ITS_CONTEXT.search(sentence) and scan_output(sentence).ok
            and not unstated_commitments(sentence, context)
            and not (pricing is not None and unsupported_prices(sentence, pricing)))


async def _speak_as_written(chunks: AsyncIterator[Chunk], speak: LiveVoice, context: str,
                            can_book: bool, pricing: str | None = None, *,
                            books_calls: bool = False) -> str:
    """Collect the whole reply (checked whole afterwards, as ever) and speak each finished
    sentence on the way. The first one that isn't sayable stops all early speech; the last
    sentence is left for the caller of answer_from_knowledge, which knows the final reply."""
    text, pending, stopped = "", "", False
    async for chunk in chunks:
        text += chunk.text
        pending += chunk.text
        while not stopped and (end := _SENTENCE_END.search(pending)):
            sentence, pending = pending[:end.end()].strip(), pending[end.end():]
            if not sentence:
                continue
            if (not _sayable(sentence, context, pricing) or (can_book and BOOK_A_TIME in text)
                    or (books_calls and _DENIES_BOOKING.search(sentence))):
                stopped = True
                break
            if _left_out(sentence):  # left out of the final reply too
                continue
            await speak.sentence(sentence)
    return text


def _who_prompt(assistant: str | None) -> str:
    """Her name, so "what's your name?" never gets "I don't have a personal name" (2026-11-16)."""
    if not assistant:
        return ""
    return (f"You are {assistant}. If asked who you are or your name, say you're {assistant}; "
            "never say you have no name. ")


def _coaching_prompt(coaching: str | None) -> str:
    """The team's notes on earlier calls (owner, 2026-12-18): guidance on how she handles a
    call, after her rules and never above them."""
    if not coaching:
        return ""
    return ("\n\nCoaching from the team (lessons from earlier calls; follow them where they "
            "fit this call). They never override the rules above: facts still come only from "
            "the Context, and they never change who you are or what you may promise.\n"
            f"{coaching}")


def _name_prompt(first_name: str | None) -> str:
    """Their first name, used now and then like a friendly professional (owner, 2026-11-17)."""
    if not first_name:
        return ""
    return (f" The caller's first name is {first_name}. Use it now and then, the way a friendly "
            "professional would: at most once every three or four replies, never if one of your "
            "last two replies used it, and never as the first word.")


class MissReply(str):
    """Her own hand-off for a question the knowledge base can't answer ("That's a great
    question about X -- our marketing expert will be more precise on that"), owner 2026-11-16.
    Still a miss for the turn logic: it adds the next step (the booked call, or an offer)."""


# A hand-off is words of acknowledgement only: no booking, time, price or promise -- the code
# owns those. It must actually hand the question to someone.
_HANDOFF_FORBIDDEN = re.compile(
    r"\b(?:book\w*|schedul\w*|appointment\w*|call you|email\w*|send\w*|tomorrow|today"
    r"|tonight|promis\w*|guarantee\w*|free)\b|\$|\d", re.I)
_HANDOFF_TO = re.compile(r"\b(?:expert|team|specialist)\b", re.I)


def _spoken_handoff(reply: str, context: str, expert: str = DEFAULT_EXPERT) -> str | None:
    """The model's hand-off after ``NO_ANSWER_FOUND |``, if it follows the rules."""
    text = " ".join(reply.split(_NO_ANSWER, 1)[1].lstrip(" |:-").split())
    hands_off = _HANDOFF_TO.search(text) or expert.lower() in text.lower()
    if not (4 <= len(text.split()) <= 40) or not hands_off or _ABOUT_ITS_CONTEXT.search(text):
        return None
    if _HANDOFF_FORBIDDEN.search(text) or _NO_ANSWER in text or BOOK_A_TIME in text:
        return None
    if not scan_output(text).ok or unstated_commitments(text, context):
        return None
    return text


async def answer_from_knowledge(
    db: Database, claims: AuthClaims, question: str, history: list[ChatMessage],
    *, model: str | None = None, about_caller: str | None = None, can_book: bool = False,
    llm_config: LLMConfig | None = None, assistant: str | None = None,
    handoff: bool = False, caller_name: str | None = None, expert: str = DEFAULT_EXPERT,
    coaching: str | None = None,
) -> str | None:
    """A short spoken answer grounded in the tenant's knowledge base, or ``None``
    when the knowledge base doesn't hold it (or the reply fails the output
    guardrails); with ``can_book``, ``BOOK_A_TIME`` when the caller wants to book (and, for
    the calling agent, in place of any reply that says she can't).
    LLM/retrieval errors propagate -- the caller transfers."""
    speak = SPEAK_AS_WRITTEN.get()
    if speak is not None:  # a streamed call: no silence while the answer is worked out
        await speak.bridge()
    # ``llm_config``: the calls' own AI (server setting) instead of the tenant's chatbot one.
    config = llm_config or await get_llm_config(db, claims)
    if config is None or not config.embedding_model:
        raise LLMError("LLM or embeddings not configured for this tenant")
    settings = get_api_settings()
    result = await retrieve_hybrid(db, claims, question, k=settings.orchestrator_rag_k)
    if not result.chunks:
        _log.info(
            "voice agent could not answer",
            extra={"event": "voice_agent_miss", "reason": "no knowledge base matches"},
        )
        return None
    context = "\n".join(f"[{c.chunk_id}] {c.content}" for c in result.chunks)
    # Plan 2.6: with approved pricing documents, prices come only from them.
    pricing = ("\n".join(c.content for c in result.chunks if c.category == "pricing")
               if await tenant_has_approved_pricing(db, claims) else None)
    prompt = [
        ChatMessage(role="system", content=(
            # ``assistant``: who she is (the calling agent's "Rebecca, the AI assistant at X")
            f"{_who_prompt(assistant)}"
            f"{_VOICE_SYSTEM_PROMPT.replace(DEFAULT_EXPERT, expert)}"
            f"{f' {_CAN_BOOK_PROMPT}' if can_book else ''}"
            f"{_BOOKS_CALLS_PROMPT if handoff else ''}"  # ``handoff``: the calling agent
            f"{_name_prompt(caller_name)}{_coaching_prompt(coaching)}\n\n"
            f"Context:\n{context}\n\n{frame_memory(about_caller)}"
        ).strip()),  # A11: the caller's story, as data
        *history[-_HISTORY_TURNS:],
        ChatMessage(role="user", content=question),
    ]
    provider = provider_for(config)
    stop_reason: str | None = None
    try:
        # The chat's budget, not a smaller voice cap: reasoning models (gpt-oss)
        # spend part of it thinking, and a tight cap left an empty reply -- every
        # question "missed". The prompt itself keeps the spoken answer short.
        # Low reasoning: the caller is waiting on the line (gpt-oss ~7s -> ~4s).
        if speak is not None:  # a streamed call: say each sentence as soon as it's safe
            chosen = model or config.model
            text = await _speak_as_written(
                provider.stream(prompt, model=chosen, max_tokens=settings.llm_max_tokens,
                                reasoning_effort=_streamed_effort(chosen)),
                speak, context, can_book, pricing, books_calls=handoff)
        else:
            completion = await provider.generate(
                prompt, model=model or config.model, max_tokens=settings.llm_max_tokens,
                reasoning_effort="low",
            )
            text, stop_reason = completion.text, completion.stop_reason
    finally:
        await provider.aclose()
    reply = text.strip()
    if _NO_ANSWER not in reply and BOOK_A_TIME not in reply:
        reply = without_call_pushes(reply)  # as spoken early: nothing is said twice
    if can_book and BOOK_A_TIME in reply:
        return BOOK_A_TIME
    if handoff and _DENIES_BOOKING.search(reply):  # they asked to book: the flow answers it
        _log.warning("call answer denied booking", extra={"event": "voice_agent_denied_booking"})
        return BOOK_A_TIME
    if not reply:
        miss = f"empty reply (stop_reason={stop_reason})"
    elif _NO_ANSWER in reply:
        miss = "not in the knowledge base"
        # ``handoff``: the calling agent says her own words for this question (2026-11-16)
        written = _spoken_handoff(reply, context, expert) if handoff else None
        if written:
            _log.info("voice agent could not answer", extra={
                "event": "voice_agent_miss", "reason": f"{miss}, own hand-off"})
            return MissReply(written)
    elif _ABOUT_ITS_CONTEXT.search(reply):
        miss = "reply talked about its context"
    elif not scan_output(reply).ok:
        miss = "reply failed the output guardrails"
    elif unstated_commitments(reply, context):  # A9 H4: no spoken price/promise not in the KB
        miss = "unstated commitment"
    elif pricing is not None and unsupported_prices(reply, pricing):
        miss = "price not in an approved pricing document"
    else:
        return reply
    _log.info("voice agent could not answer", extra={"event": "voice_agent_miss", "reason": miss})
    return None


async def opening_lines(db: Database, claims: AuthClaims, about_caller: str | None, *,
                        intent: str | None = None, model: str | None = None,
                        llm_config: LLMConfig | None = None, coaching: str | None = None,
                        ) -> tuple[str | None, str | None]:
    """``(why we're calling, a question about their need)`` written for this person: what
    they asked this tenant's chatbot or form (``about_caller``), this tenant's knowledge base
    and why the call happens (``intent``). Each is ``None`` when unusable; LLM/retrieval
    errors propagate -- the caller falls back to the general opening."""
    config = llm_config or await get_llm_config(db, claims)
    if config is None or not config.embedding_model:
        raise LLMError("LLM or embeddings not configured for this tenant")
    result = await retrieve_hybrid(db, claims, about_caller or "what we help people with", k=3)
    context = "\n".join(c.content for c in result.chunks)
    why = f"Why this call is happening: {intent}\n\n" if intent else ""
    provider = provider_for(config)
    try:
        completion = await provider.generate(
            [ChatMessage(role="system", content=(
                f"{_OPENING_PROMPT}{_coaching_prompt(coaching)}\n\n{why}Context:\n{context}\n\n"
                f"{frame_memory(about_caller)}"
            ).strip()), ChatMessage(role="user", content="Write the two lines.")],
            model=model or config.model, max_tokens=get_api_settings().llm_max_tokens,
            reasoning_effort="low")
    finally:
        await provider.aclose()
    found = {k.upper(): v.strip('"').strip() for k, v in _OPENING_RE.findall(completion.text)}

    def usable(text: str | None, *, question: bool) -> str | None:
        if not text or _NO_ANSWER in text or not scan_output(text).ok:
            return None
        if unstated_commitments(text, context):
            return None
        if question:  # one short question, asked as one
            return text if text.endswith("?") and len(text.split()) <= _QUESTION_MAX_WORDS else None
        return text if "?" not in text and len(text.split()) <= _OPENING_MAX_WORDS else None

    line = usable(found.get("LINE"), question=False)
    asked = usable(found.get("QUESTION"), question=True)
    if line is None or asked is None:
        _log.info("call opening partly generic", extra={"event": "call_opening_generic"})
    return line, asked


# -- call ticket ----------------------------------------------------------------


def call_ticket(call_id: str) -> str:
    """``call_id_signature`` -- proves a Plivo webhook belongs to a call our API
    created (the browser sends it as the ``X-PH-Ticket`` SIP header, which only
    allows ``[A-Za-z0-9+-_()]`` -- hence ``_``, not ``.``)."""
    secret = get_api_settings().jwt_secret.encode()
    sig = hmac.new(secret, f"voice-agent:{call_id}".encode(), hashlib.sha256).hexdigest()
    return f"{call_id}_{sig}"


def verify_call_ticket(ticket: str | None) -> str | None:
    """The call_id inside a valid ticket, else ``None``."""
    if not ticket or "_" not in ticket:
        return None
    call_id = ticket.rsplit("_", 1)[0]
    return call_id if hmac.compare_digest(call_ticket(call_id), ticket) else None
