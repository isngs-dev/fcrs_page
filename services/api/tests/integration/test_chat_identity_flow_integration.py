"""Name-first, email-later chat flow end to end on a REAL migrated Postgres:
real conversation store, leads and turn pipeline; only the LLM and retrieval
are faked (scripted classify + a generate that records each prompt)."""
from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from common.auth import AuthClaims, Role
from common.db import Database

from api.agents import dispatch, planner
from api.config import get_api_settings
from api.llm.config_repository import LLMConfig
from api.llm.provider import Completion
from api.orchestrator import identity_capture as ic
from api.orchestrator import service
from api.orchestrator.config_repository import upsert_orchestrator_config
from api.rag.service import HybridMatch, HybridResult

pytestmark = pytest.mark.integration

_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")
_DEV_DB_URL = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_URL_DIRECT")
if not _TEST_DB_URL:
    pytest.skip("TEST_DATABASE_URL not set — skipping integration tests", allow_module_level=True)
if _DEV_DB_URL and _TEST_DB_URL == _DEV_DB_URL:
    pytest.skip("TEST_DATABASE_URL equals the dev database — refusing.", allow_module_level=True)


class _Provider:
    def __init__(self) -> None:
        self.prompts: list[Any] = []
        self.classified: list[str] = []
        self.label = "question"

    async def classify(self, text: str, labels: list[str], **_: Any) -> str:
        self.classified.append(text)
        return self.label

    async def generate(self, messages: list[Any], **_: Any) -> Completion:
        self.prompts.append(messages)
        return Completion(text="A grounded answer.", model="m", input_tokens=1, output_tokens=1)

    async def aclose(self) -> None:
        return None


@pytest.fixture
async def chat(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict[str, Any]]:
    get_api_settings.cache_clear()
    assert _TEST_DB_URL is not None
    db = await Database.connect(_TEST_DB_URL, min_size=1, max_size=3, statement_cache_size=0)
    tenant = f"t-{uuid4().hex[:10]}"
    await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", tenant)
    await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                     "VALUES ($1, $1, $1, true, $1)", tenant)
    admin = AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)
    await upsert_orchestrator_config(db, admin, answer_threshold=0.5, escalate_threshold=0.2,
                                     turn_cap=10, identity_gate_enabled=True)
    provider = _Provider()

    async def llm_config(db: Any, claims: Any) -> LLMConfig:
        return LLMConfig(provider="openai", model="m", api_key="k", embedding_model="e")

    async def retrieve(db: Any, claims: Any, query: str, *, k: int) -> HybridResult:
        return HybridResult(chunks=[HybridMatch(doc_id="d", chunk_id="c", content="Roofs.",
                                                score=0.9, rrf_score=0.5, matched_by=["vector"])],
                            confidence=0.9)

    monkeypatch.setattr(service, "get_llm_config", llm_config)
    monkeypatch.setattr(service, "retrieve_hybrid", retrieve)
    monkeypatch.setattr(service, "provider_for", lambda config: provider)
    visitor = AuthClaims(subject=f"v-{uuid4().hex[:8]}", role=Role.VISITOR, tenant_id=tenant)
    yield {"db": db, "visitor": visitor, "provider": provider, "tenant": tenant}
    await db.close()


async def test_name_first_then_answers_by_name_then_asks_for_email(chat: dict[str, Any]) -> None:
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]

    async def say(text: str, conversation_id: str | None) -> Any:
        return await service.answer_turn(db, visitor, message=text,
                                         conversation_id=conversation_id)

    first = await say("How much does a roof repair cost?", None)
    conv = first.conversation_id
    assert first.reply == ic.ASK_NAME_REPLY and "email" not in first.reply.lower()
    assert provider.prompts == []  # no LLM spend on the name question

    second = await say("I'm jane", conv)
    assert second.decision == "answer"
    assert provider.classified[-1] == "How much does a roof repair cost?"
    prompt = provider.prompts[-1]
    assert "first name is Jane" in prompt[0].content
    assert prompt[-1].content == "My name is Jane. How much does a roof repair cost?"
    assert await db.fetchval("SELECT name FROM leads WHERE visitor_id = $1",
                             visitor.subject) == "Jane"

    # Owner, 2026-11-20: an answer is never followed by a forced email ask; the model may ask
    # when it genuinely helps them (a price, a quote, a next step).
    assert second.reply == "A grounded answer."
    assert ic.EMAIL_GUIDANCE in provider.prompts[-1][0].content
    gutters = await say("Do you also do gutters?", conv)
    assert ic.EMAIL_ASK not in gutters.reply

    ack = await say("sure, jane@example.com", conv)
    assert ack.reply == ic.email_ack_reply("Jane", "jane@example.com", ask_phone=True)
    assert await db.fetchval("SELECT email FROM leads WHERE visitor_id = $1",
                             visitor.subject) == "jane@example.com"

    later = await say("And warranties?", conv)  # never asked again, name still used
    assert ic.EMAIL_GUIDANCE not in provider.prompts[-1][0].content
    assert ic.PHONE_ASK not in later.reply  # the number was already asked in the thank-you
    assert "first name is Jane" in provider.prompts[-1][0].content
    asks = await db.fetchval("SELECT count(*) FROM messages WHERE conversation_id = $1 "
                             "AND intent = $2", conv, ic.ASK_NAME_INTENT)
    assert asks == 1


async def test_a_visitor_who_skips_the_name_is_answered_and_not_nagged(
    chat: dict[str, Any],
) -> None:
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]
    first = await service.answer_turn(db, visitor, message="Hi, do you fix leaks?")
    conv = first.conversation_id
    assert first.decision == "identity_gate"
    second = await service.answer_turn(db, visitor, message="Just tell me if you fix leaks?",
                                       conversation_id=conv)
    third = await service.answer_turn(db, visitor, message="What areas do you cover?",
                                      conversation_id=conv)
    assert (second.decision, third.decision) == ("answer", "answer")
    assert provider.classified == ["Just tell me if you fix leaks?", "What areas do you cover?"]
    assert await db.fetchval("SELECT count(*) FROM leads WHERE visitor_id = $1",
                             visitor.subject) == 0


async def test_email_then_number_in_chat_gives_the_calling_agent_a_consented_number(
    chat: dict[str, Any],
) -> None:
    """Email -> the thank-you asks for the number with the AI-call disclosure ->
    the number is call consent (exact wording stored) and the not-yet-started
    follow-up plan is rebuilt with a call step in the contact's timezone."""
    from api.agents.repository import AgentSettings, upsert_agent_settings

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    admin = AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)
    await upsert_agent_settings(db, admin, AgentSettings(
        enabled_channels=("call", "email"), inbound_auto_enabled=True,
        physical_address="1 Main St"))

    async def say(text: str, conversation_id: str | None) -> Any:
        return await service.answer_turn(db, visitor, message=text,
                                         conversation_id=conversation_id,
                                         timezone="America/New_York")

    conv = (await say("Do you fix leaks?", None)).conversation_id
    await say("Jane", conv)
    thanks = await say("jane@example.com", conv)
    assert thanks.reply.endswith(ic.PHONE_ASK)
    await dispatch.dispatch_events(db, limit=500)  # email-only plan
    assert [r["channel"] for r in await db.fetch(
        "SELECT channel FROM outreach_tasks t JOIN outreach_plans p USING (tenant_id, plan_id) "
        "WHERE p.tenant_id = $1 AND p.status = 'active'", tenant)] == ["email"] * 3  # day 0/2/7

    ack = await say("(786) 823-3553", conv)
    assert ack.reply == ic.booking_offer_reply("Jane", expert=None, business=True)  # 11-30
    assert await db.fetchval("SELECT phone FROM leads WHERE visitor_id = $1",
                             visitor.subject) == "+17868233553"
    await dispatch.dispatch_events(db, limit=500)
    assert await db.fetchval("SELECT last_error FROM agent_events WHERE tenant_id = $1 "
                             "ORDER BY created_at DESC LIMIT 1", tenant) == "replanned"

    call = await db.fetchrow("SELECT basis, source, wording FROM contact_consents "
                             "WHERE tenant_id = $1 AND channel = 'call'", tenant)
    assert call is not None and call["wording"] == ic.PHONE_ASK
    assert (call["basis"], call["source"]) == ("express_consent", "widget")
    assert await db.fetchval("SELECT timezone FROM contacts WHERE tenant_id = $1",
                             tenant) == "America/New_York"
    steps = [(r["channel"], r["intent"]) for r in await db.fetch(
        "SELECT channel, intent FROM outreach_tasks t JOIN outreach_plans p "
        "USING (tenant_id, plan_id) WHERE p.tenant_id = $1 AND p.status = 'active' "
        "ORDER BY step_index", tenant)]
    # Rebecca rings first, once the chat is over (dispatch waits for the visitor to go quiet).
    assert [c for c, _ in steps] == ["call", "email", "email", "call", "email"]  # plan 1.4: day 0/2/4/7
    assert steps[0][1] == planner.CHAT_CALL_INTENT


async def test_a_number_typed_without_the_disclosure_is_not_call_consent(
    chat: dict[str, Any],
) -> None:
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    conv = (await service.answer_turn(db, visitor, message="Hi")).conversation_id
    await service.answer_turn(db, visitor, message="Sam", conversation_id=conv)
    await service.answer_turn(db, visitor, message="you can reach me at 786 823 3553",
                              conversation_id=conv)
    assert await db.fetchval("SELECT phone FROM leads WHERE visitor_id = $1",
                             visitor.subject) == "+17868233553"
    assert await db.fetchval("SELECT count(*) FROM agent_events WHERE tenant_id = $1",
                             tenant) == 0


# -- Natural asks + "call when the chat ends" (2026-10-30) ---------------------------------


async def _agents_on(db: Database, tenant: str) -> None:
    from api.agents.repository import AgentSettings, upsert_agent_settings

    admin = AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)
    await upsert_agent_settings(db, admin, AgentSettings(
        enabled_channels=("call", "email"), inbound_auto_enabled=True,
        physical_address="1 Main St", min_hours_between_touches=48))


def _sayer(db: Database, visitor: AuthClaims) -> Any:
    state: dict[str, str | None] = {"conv": None}

    async def say(text: str) -> Any:
        turn = await service.answer_turn(db, visitor, message=text,
                                         conversation_id=state["conv"],
                                         timezone="America/New_York")
        state["conv"] = turn.conversation_id
        return turn
    return say


async def test_asking_for_a_call_gets_the_number_question_with_the_disclosure(
    chat: dict[str, Any],
) -> None:
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    say = _sayer(db, visitor)
    await say("Do you fix leaks?")
    await say("Jane")
    asked = await say("Can someone call me about a quote?")
    assert asked.reply.endswith(ic.PHONE_ASK)
    await say("(786) 823-3553")
    assert await db.fetchval("SELECT count(*) FROM agent_events WHERE tenant_id = $1 "
                             "AND kind = 'inbound_lead_created'", tenant) == 1


async def test_an_email_in_a_longer_message_is_followed_by_the_number_question(
    chat: dict[str, Any],
) -> None:
    db, visitor = chat["db"], chat["visitor"]
    say = _sayer(db, visitor)
    await say("Do you fix leaks?")
    await say("Jane")
    reply = await say("Sure, it's jane@example.com. Do you do gutters too?")
    assert reply.reply.endswith(ic.PHONE_ASK)
    assert await db.fetchval("SELECT email FROM leads WHERE visitor_id = $1",
                             visitor.subject) == "jane@example.com"


async def test_saying_goodbye_asks_once_for_what_is_missing_then_says_goodbye(
    chat: dict[str, Any],
) -> None:
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]
    say = _sayer(db, visitor)
    await say("Do you fix leaks?")
    await say("Do you cover Miami?")  # skipped the name
    spent = len(provider.prompts)
    wrap = await say("ok thanks, that's all")
    assert wrap.reply == ic.wrap_up_reply(None, need_name=True, need_email=True,
                                          need_phone=True)
    assert wrap.reply.endswith(ic.PHONE_ASK) and len(provider.prompts) == spent

    await say("Sam Lee, sam@example.com, 786 823 3553")
    lead = await db.fetchrow("SELECT name, email, phone FROM leads WHERE visitor_id = $1",
                             visitor.subject)
    assert tuple(lead) == ("Sam Lee", "sam@example.com", "+17868233553")
    # The number after the wrap-up's disclosure is call consent.
    assert await db.fetchval(
        "SELECT count(*) FROM agent_events WHERE tenant_id = $1 AND kind = "
        "'inbound_lead_created' AND payload->'channels' = '[\"call\"]'::jsonb",
        chat["tenant"]) == 1

    bye = await say("bye")
    assert bye.reply == ic.goodbye_reply("Sam")
    again = await say("thanks, bye")  # never asked twice
    assert again.reply == ic.goodbye_reply("Sam")


async def test_a_missing_name_is_asked_with_the_email_and_never_at_the_end(
    chat: dict[str, Any],
) -> None:
    """Live 2026-12-22: name skipped, email given, "just email me", "Nothing" -- and only then
    "Could I get your name?". It goes with the email ask; after that it's let go."""
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]
    say = _sayer(db, visitor)
    await say("I want leads with Google Ads")
    await say("I want to generate leads with Meta Ads")  # skipped the name
    assert ic.NAME_WITH_EMAIL_GUIDANCE in provider.prompts[-1][0].content
    await say("v@example.com")
    await say("No just email me")
    assert (await say("Nothing")).reply == ic.goodbye_reply(None)


async def test_a_name_given_with_the_email_is_saved(chat: dict[str, Any]) -> None:
    db, visitor = chat["db"], chat["visitor"]
    say = _sayer(db, visitor)
    await say("I want leads with Google Ads")
    await say("I want to generate leads with Meta Ads")
    ack = await say("Vinith, v@example.com")
    assert ack.reply == ic.email_ack_reply("Vinith", "v@example.com", ask_phone=True)
    lead = await db.fetchrow("SELECT name, email FROM leads WHERE visitor_id = $1",
                             visitor.subject)
    assert tuple(lead) == ("Vinith", "v@example.com")


async def test_just_a_name_after_the_name_and_email_question_is_saved(
    chat: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]
    say = _sayer(db, visitor)
    await say("I want leads with Google Ads")

    async def asks(messages: list[Any], **_: Any) -> Completion:
        provider.prompts.append(messages)
        return Completion(text="Sure. What's your name and the best email to send it to?",
                          model="m", input_tokens=1, output_tokens=1)

    monkeypatch.setattr(provider, "generate", asks)
    await say("I want to generate leads with Meta Ads")
    await say("Vinith")
    assert await db.fetchval("SELECT name FROM leads WHERE visitor_id = $1",
                             visitor.subject) == "Vinith"
    assert ic.NAME_WITH_EMAIL_GUIDANCE not in provider.prompts[-1][0].content


async def test_a_goodbye_with_details_missing_but_already_asked_just_says_goodbye(
    chat: dict[str, Any],
) -> None:
    db, visitor = chat["db"], chat["visitor"]
    say = _sayer(db, visitor)
    await say("Do you fix leaks?")
    await say("Jane")
    await say("that's all, thanks")  # the wrap-up ask
    second = await say("bye")
    assert second.reply == ic.goodbye_reply("Jane")


async def _chat_call(db: Database, tenant: str) -> Any:
    from api.agents.outreach_repository import ClaimedTask

    row = await db.fetchrow(
        "SELECT t.tenant_id, t.task_id, t.plan_id, p.contact_id, t.channel, t.goal, t.intent, "
        "t.attempts, t.max_attempts, t.scheduled_at FROM outreach_tasks t "
        "JOIN outreach_plans p USING (tenant_id, plan_id) WHERE t.tenant_id = $1 "
        "AND p.status = 'active' AND t.channel = 'call' "
        "ORDER BY t.step_index LIMIT 1", tenant)  # plan 1.4: the day-0 call, not day 4's
    task = ClaimedTask(tenant_id=row["tenant_id"], task_id=row["task_id"],
                       plan_id=row["plan_id"], contact_id=row["contact_id"],
                       channel=row["channel"], goal=row["goal"], intent=row["intent"],
                       attempts=row["attempts"], max_attempts=row["max_attempts"])
    return task, row["scheduled_at"]


async def test_the_chat_call_waits_for_the_visitor_to_go_quiet_or_say_goodbye(
    chat: dict[str, Any],
) -> None:
    from datetime import UTC, datetime, timedelta

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    claims = dispatch.system_claims(tenant)
    await _agents_on(db, tenant)
    say = _sayer(db, visitor)
    await say("Do you fix leaks?")
    await say("Jane")
    await say("jane@example.com")
    await say("786 823 3553")
    await dispatch.dispatch_events(db, limit=500)
    task, _ = await _chat_call(db, tenant)
    assert task.intent == planner.CHAT_CALL_INTENT
    assert dispatch.gate_purpose(task) == "first_response"  # the email minutes ago won't hold it

    now = datetime.now(UTC)
    wait = await dispatch.chat_call_wait(db, claims, task, now)
    assert wait is not None and now < wait <= now + planner.CHAT_IDLE  # still chatting
    assert await dispatch.chat_call_wait(db, claims, task, wait + timedelta(seconds=1)) is None

    await say("great, bye!")  # goodbye: ring now, don't wait out the quiet time
    _, scheduled_at = await _chat_call(db, tenant)
    assert scheduled_at <= datetime.now(UTC)
    assert await dispatch.chat_call_wait(db, claims, task, datetime.now(UTC)) is None


async def test_another_tenants_chat_never_holds_back_this_tenants_call(
    chat: dict[str, Any],
) -> None:
    from datetime import UTC, datetime

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Jane", "jane@example.com", "786 823 3553", "bye"):
        await say(text)
    await dispatch.dispatch_events(db, limit=500)
    task, _ = await _chat_call(db, tenant)

    other = f"t-{uuid4().hex[:10]}"
    await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", other)
    await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                     "VALUES ($1, $1, $1, true, $1)", other)
    same_visitor = AuthClaims(subject=visitor.subject, role=Role.VISITOR, tenant_id=other)
    await service.answer_turn(db, same_visitor, message="Hello, are you open today?")

    assert await dispatch.chat_call_wait(db, dispatch.system_claims(tenant), task,
                                         datetime.now(UTC)) is None


async def test_a_number_given_after_the_first_email_went_out_still_gets_a_call(
    chat: dict[str, Any],
) -> None:
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    say = _sayer(db, visitor)
    await say("Do you fix leaks?")
    await say("Jane")
    await say("jane@example.com")
    await dispatch.dispatch_events(db, limit=500)  # email-only plan
    await db.execute("UPDATE outreach_tasks SET status = 'completed', completed_at = now() "
                     "WHERE tenant_id = $1 AND step_index = 0", tenant)
    await say("Can you call me instead?")
    await say("786 823 3553")
    await dispatch.dispatch_events(db, limit=500)
    task, _ = await _chat_call(db, tenant)
    assert task.intent == planner.CHAT_CALL_INTENT


async def _dialled(db: Database, tenant: str) -> str | None:
    """The number the calling agent would ring for the chat call's contact."""
    from api.call_agent.service import _contact_phone

    task, _ = await _chat_call(db, tenant)
    return await _contact_phone(db, dispatch.system_claims(tenant), task.contact_id)


async def test_a_number_given_after_the_email_is_the_one_rebecca_dials(
    chat: dict[str, Any],
) -> None:
    """Live 2026-11-02: email first (the contact is made then, with no number), number
    second -> saved on the lead only, so the call had nothing to ring."""
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    say = _sayer(db, visitor)
    for text in ("How much does it cost?", "Sainath", "sainath@example.com"):
        await say(text)
    await dispatch.dispatch_events(db, limit=500)  # contact made now, without a number
    await say("+918828393252")
    await dispatch.dispatch_events(db, limit=500)
    assert await _dialled(db, tenant) == "+918828393252"


async def test_a_returning_visitor_is_rung_on_the_number_they_just_gave(
    chat: dict[str, Any],
) -> None:
    """Same email as an earlier contact: the chat joins that contact, whose old number
    must not be the one rung. Another tenant's contact with the same email is untouched."""
    from api.contacts.repository import add_identity, create_contact

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    admin = AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)
    old = await create_contact(db, admin, account_id=None, lead_id=None, name="Sainath",
                               email="sainath@example.com", phone="+917000000001", consent={})
    await add_identity(db, admin, old, identity_type="email", identity_value="sainath@example.com")
    await add_identity(db, admin, old, identity_type="phone", identity_value="+917000000001")
    other = f"t-{uuid4().hex[:10]}"
    await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", other)
    await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                     "VALUES ($1, $1, $1, true, $1)", other)
    elsewhere = await create_contact(
        db, AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=other),
        account_id=None, lead_id=None, name="Sainath", email="sainath@example.com",
        phone="+917000000001", consent={})

    say = _sayer(db, visitor)
    for text in ("How much does it cost?", "Sainath", "sainath@example.com"):
        await say(text)
    await dispatch.dispatch_events(db, limit=500)
    await say("+918828393252")
    await dispatch.dispatch_events(db, limit=500)
    task, _ = await _chat_call(db, tenant)
    assert task.contact_id == old  # joined by email, as before
    assert await _dialled(db, tenant) == "+918828393252"
    assert await db.fetchval("SELECT phone FROM contacts WHERE tenant_id = $1 AND "
                             "contact_id = $2", other, elsewhere) == "+917000000001"


# -- "Just email me" (2026-11-03) -------------------------------------------------------------


async def _active_steps(db: Database, tenant: str) -> list[tuple[str, str]]:
    return [(r["channel"], r["status"]) for r in await db.fetch(
        "SELECT t.channel, t.status FROM outreach_tasks t JOIN outreach_plans p "
        "USING (tenant_id, plan_id) WHERE p.tenant_id = $1 AND p.status = 'active' "
        "ORDER BY t.step_index", tenant)]


async def test_just_email_me_starts_the_email_follow_up_and_stops_asking_for_a_number(
    chat: dict[str, Any],
) -> None:
    """A real chat: "No just email me" after the number question got "I can't send an email
    from this chat", and "Just follow-up through email" got the hand-off line."""
    db, visitor, tenant, provider = chat["db"], chat["visitor"], chat["tenant"], chat["provider"]
    await _agents_on(db, tenant)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Jane"):
        await say(text)
    assert (await say("jane@example.com")).reply.endswith(ic.PHONE_ASK)
    spent = len(provider.prompts)

    for text in ("No just email me", "Just follow-up through email"):
        reply = await say(text)
        assert reply.reply == ic.email_only_reply("Jane", "jane@example.com")
        assert reply.decision == "answer"
    assert len(provider.prompts) == spent  # no model reply, so no "I can't email you"
    await dispatch.dispatch_events(db, limit=500)
    assert await _active_steps(db, tenant) == [("email", "scheduled")] * 3  # day 0/2/7
    assert await db.fetchval("SELECT count(*) FROM outreach_plans WHERE tenant_id = $1",
                             tenant) == 1

    bye = await say("ok thanks, that's all")  # no "before you go" number ask
    assert bye.reply == ic.goodbye_reply("Jane")


async def test_dont_call_me_calls_off_a_planned_call_and_keeps_the_emails(
    chat: dict[str, Any],
) -> None:
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Jane", "jane@example.com", "(786) 823-3553"):
        await say(text)
    await dispatch.dispatch_events(db, limit=500)
    assert [c for c, _ in await _active_steps(db, tenant)] == ["call", "email", "email", "call", "email"]

    await say("Please don't call me")
    await dispatch.dispatch_events(db, limit=500)
    assert await _active_steps(db, tenant) == [
        ("call", "cancelled"), ("email", "scheduled"), ("email", "scheduled"),
        ("call", "cancelled"), ("email", "scheduled")]  # both calls off, emails kept
    assert await db.fetchval(
        "SELECT count(*) FROM suppression_list WHERE tenant_id = $1 AND channel = 'call' "
        "AND value_normalised = '+17868233553'", tenant) == 1


async def test_email_only_before_an_email_asks_for_the_email_then_never_for_a_number(
    chat: dict[str, Any],
) -> None:
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Jane"):
        await say(text)
    assert (await say("Just email me please")).reply == ic.email_only_reply("Jane", None)
    ack = await say("jane@example.com")
    assert ack.reply == ic.email_ack_reply("Jane", "jane@example.com", ask_phone=False)
    await dispatch.dispatch_events(db, limit=500)
    assert [c for c, _ in await _active_steps(db, tenant)] == ["email"] * 3


# -- The email ask after an answer (2026-11-04) ---------------------------------------------


async def test_an_answered_question_is_never_followed_by_a_forced_email_ask(
    chat: dict[str, Any],
) -> None:
    """Owner, 2026-11-20 (live: a full answer about services ended "What's the best email to
    reach you?"). Their questions first; an email they give is still taken."""
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]
    say = _sayer(db, visitor)
    await say("Is it just Google and Facebook advertising?")
    provider.label = "chitchat"
    await say("Aastha")
    provider.label = "question"
    answered = await say("So what's included beyond the advertising?")
    assert answered.reply == "A grounded answer."
    assert await db.fetchval("SELECT count(*) FROM messages WHERE conversation_id = $1 "
                             "AND intent = $2", answered.conversation_id, ic.ASK_EMAIL_INTENT) == 0
    ack = await say("aastha@example.com")
    assert ack.reply == ic.email_ack_reply("Aastha", "aastha@example.com", ask_phone=True)


# -- Qualification in the chat (plan 1.2, owner 2026-11-17) ----------------------------------


async def _chatted_and_known(chat: dict[str, Any]) -> Any:
    """Name, email and number given; the agents have made their contact."""
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Jane", "jane@example.com", "786 823 3553"):
        await say(text)
    await dispatch.dispatch_events(db, limit=500)
    return say


async def test_the_chat_asks_two_missing_questions_one_at_a_time_after_an_answer(
    chat: dict[str, Any],
) -> None:
    from api.contacts.repository import get_contact_id_by_identity
    from api.qualification import repository as qrepo

    db, visitor, tenant, provider = chat["db"], chat["visitor"], chat["tenant"], chat["provider"]
    claims = dispatch.system_claims(tenant)
    say = await _chatted_and_known(chat)
    cid = await get_contact_id_by_identity(db, claims, identity_type="visitor_id",
                                           identity_value=visitor.subject)
    assert cid is not None

    first = await say("Do you do gutters too?")
    assert first.reply == ("A grounded answer.\n\nIf you don't mind me asking, roughly how many "
                           "roofing jobs do you do a month?")
    provider.label = "5 to 20"  # the model maps their answer to a choice
    thanks = await say("about 15 a month")
    assert thanks.reply == ic.QUAL_THANKS_REPLY
    record = await qrepo.get_record(db, claims, cid)
    assert record.chosen == {"jobs_per_month": "5 to 20"}
    assert record.answers["jobs_per_month"]["channel"] == "chat"

    provider.label = "question"
    second = await say("Do you cover Miami?")
    assert second.reply.endswith("If you don't mind me asking, what do you spend on marketing "
                                 "a month?")
    provider.label = "$1k to $5k"
    await say("around 3k")
    provider.label = "question"
    third = await say("And how long does a campaign take?")
    assert third.reply == "A grounded answer."  # two a conversation, never more
    assert (await qrepo.get_record(db, claims, cid)).chosen == {
        "jobs_per_month": "5 to 20", "marketing_spend": "$1k to $5k"}


async def test_a_question_back_instead_of_an_answer_is_answered_and_not_saved(
    chat: dict[str, Any],
) -> None:
    from api.contacts.repository import get_contact_id_by_identity
    from api.qualification import repository as qrepo

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    claims = dispatch.system_claims(tenant)
    say = await _chatted_and_known(chat)
    await say("Do you do gutters too?")
    back = await say("Why do you need to know that?")
    assert back.reply == "A grounded answer."
    cid = await get_contact_id_by_identity(db, claims, identity_type="visitor_id",
                                           identity_value=visitor.subject)
    assert (await qrepo.get_record(db, claims, str(cid))).answers == {}


async def test_no_question_is_asked_before_there_is_a_contact_to_keep_the_answer(
    chat: dict[str, Any],
) -> None:
    """Agents off: no contact is made, so nothing could be saved -- nothing is asked."""
    db, visitor = chat["db"], chat["visitor"]
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Jane", "jane@example.com", "786 823 3553"):
        await say(text)
    reply = await say("Do you do gutters too?")
    assert reply.reply == "A grounded answer."


# -- Readiness: offer a time when they're ready, never push explorers (plan 1.5) -------------


async def _detailed_visitor(chat: dict[str, Any]) -> Any:
    """Name, email and number given; agents off, so no qualification questions get in the way."""
    say = _sayer(chat["db"], chat["visitor"])
    for text in ("Do you fix leaks?", "Jane", "jane@example.com", "786 823 3553"):
        await say(text)
    return say


async def test_a_ready_visitor_is_offered_a_time_once(chat: dict[str, Any]) -> None:
    say = await _detailed_visitor(chat)
    offered = await say("How do I get started with you?")
    assert offered.reply == f"A grounded answer.\n\n{ic.BOOKING_OFFER}"
    again = await say("Can you send me a quote?")
    assert again.reply == "A grounded answer."  # offered once a conversation


async def test_yes_to_the_offer_opens_the_card_filled_in_without_asking_again(
    chat: dict[str, Any],
) -> None:
    say = await _detailed_visitor(chat)
    await say("When can you start?")
    yes = await say("yes please")
    assert yes.action in ("schedule_cta", "lead_form")  # the card, pre-filled
    assert yes.prefill is not None and {k: yes.prefill[k] for k in ("name", "email", "phone")} == {
        "name": "Jane", "email": "jane@example.com", "phone": "+17868233553"}
    assert "share your name" not in yes.reply  # nothing they already gave is asked again


async def test_asking_to_change_a_detail_under_the_card_points_to_the_form(
    chat: dict[str, Any],
) -> None:
    """Intellishop chat 2026-12-09: "Can you change my phone number?" under the filled-in card
    got "I can't change the phone number here" -- the card's fields are editable."""
    say = await _detailed_visitor(chat)
    await say("When can you start?")
    card = await say("yes please")
    assert card.prefill is not None
    change = await say("Can you change my phone number?")
    assert change.reply == service.change_details_reply("phone number")
    assert "form below" in change.reply and change.action is None
    assert chat["provider"].prompts[-1][-1].content != "Can you change my phone number?"
    # The new number typed next opens the card again, filled in with it.
    new = await say("+1 305 555 0100")
    assert new.action in ("schedule_cta", "lead_form")
    assert new.prefill is not None and new.prefill["phone"] == "+1 305 555 0100"


async def test_a_change_question_with_no_card_shown_is_answered_normally(
    chat: dict[str, Any],
) -> None:
    say = await _detailed_visitor(chat)
    reply = await say("Can you change my email address?")
    assert reply.reply == "A grounded answer."


async def test_no_to_the_offer_is_respected(chat: dict[str, Any]) -> None:
    say = await _detailed_visitor(chat)
    await say("How do I get started with you?")
    no = await say("no thanks, not yet")
    assert no.reply == ic.BOOKING_OFFER_DECLINED_REPLY and no.action is None


async def test_an_exploring_visitor_is_answered_and_never_pushed(chat: dict[str, Any]) -> None:
    say = await _detailed_visitor(chat)
    for question in ("Do you do gutters?", "What areas do you cover?",
                     "How much does SEO usually cost?"):
        reply = await say(question)
        assert reply.reply == "A grounded answer." and reply.action is None


async def test_without_details_yes_asks_only_for_what_is_missing(chat: dict[str, Any]) -> None:
    db, visitor = chat["db"], chat["visitor"]
    say = _sayer(db, visitor)
    await say("Do you fix leaks?")
    await say("Jane")
    offered = await say("How do I get started with you?")
    assert offered.reply.endswith(ic.BOOKING_OFFER)
    yes = await say("yes")
    assert yes.action is None and "email and phone number" in yes.reply
    assert "name" not in yes.reply.split("share")[-1]  # her name is already known


# -- Live chat 2026-11-18: the email asked twice; "Nothing" not heard as a goodbye ------------


async def test_until_there_is_an_email_only_the_model_may_ask_when_it_helps(
    chat: dict[str, Any],
) -> None:
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]
    say = _sayer(db, visitor)
    await say("Do you fix leaks?")
    answered = await say("Vinith")  # the deferred question, answered -- nothing tacked on
    assert answered.reply == "A grounded answer."
    await say("So how can roofengine help me get roofers?")
    assert ic.EMAIL_GUIDANCE in provider.prompts[-1][0].content


async def test_nothing_after_what_else_is_a_goodbye_and_rings_the_waiting_call(
    chat: dict[str, Any],
) -> None:
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Jane", "jane@example.com"):
        await say(text)
    offer = await say("786 823 3553")  # 11-30: the call with the expert is offered first
    assert offer.reply == ic.booking_offer_reply("Jane", expert=None, business=True)
    no = await say("no thanks")
    assert no.reply == ic.BOOKING_OFFER_DECLINED_REPLY  # "...What else can I help you with?"
    bye = await say("Nothing")
    assert bye.reply == ic.goodbye_reply("Jane")


async def test_a_short_no_after_what_else_is_a_goodbye_but_not_after_the_offer(
    chat: dict[str, Any],
) -> None:
    say = await _detailed_visitor(chat)
    assert (await say("no thanks")).reply == ic.BOOKING_OFFER_DECLINED_REPLY  # the call offer
    no_more = await say("no thanks")  # after "What else can I help you with?"
    assert no_more.reply == ic.goodbye_reply("Jane")
    say = await _detailed_visitor({**chat, "visitor": AuthClaims(
        subject=f"v-{uuid4().hex[:8]}", role=Role.VISITOR, tenant_id=chat["tenant"])})
    await say("How do I get started with you?")  # ends with the booking offer
    declined = await say("no thanks")
    assert declined.reply == ic.BOOKING_OFFER_DECLINED_REPLY  # the offer's own "no"


# -- One person per phone number (plan 1.1, owner 2026-11-17: "same person") -----------------


async def _known_by_phone(db: Database, tenant: str) -> str:
    """A contact from an earlier website form: name, email, number and a note."""
    from api.agents import memory
    from api.contacts.repository import add_identity, create_contact

    admin = AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)
    old = await create_contact(db, admin, account_id=None, lead_id=None, name="Kaustubh",
                               email="kaustubh@example.com", phone="+17868233553", consent={})
    await add_identity(db, admin, old, identity_type="email",
                       identity_value="kaustubh@example.com")
    await add_identity(db, admin, old, identity_type="phone", identity_value="+17868233553")
    await memory.remember(db, admin, old, channel="web_form", kind="need",
                          text="service: meta_ads")
    return old


async def _contact_ids(db: Database, tenant: str) -> list[str]:
    return [r["contact_id"] for r in await db.fetch(
        "SELECT contact_id FROM contacts WHERE tenant_id = $1", tenant)]


async def test_a_chat_number_already_on_a_contact_joins_that_contact(
    chat: dict[str, Any],
) -> None:
    """Demo 2026-11-17: the chat made a new contact at the email, then the number turned out
    to be an earlier form contact's -> two contacts on one phone, two sets of call limits.
    Now the chat's contact folds into the earlier one; the newest name and email win and
    the old email still finds them."""
    from datetime import UTC, datetime

    from api.contacts.repository import get_contact_by_lead_id, get_contact_id_by_identity

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    claims = dispatch.system_claims(tenant)
    await _agents_on(db, tenant)
    old = await _known_by_phone(db, tenant)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Vinith", "vinith@example.com"):
        await say(text)
    await dispatch.dispatch_events(db, limit=500)  # the chat's own contact, no number yet
    assert len(await _contact_ids(db, tenant)) == 2
    from api.agents import memory

    chat_contact = next(c for c in await _contact_ids(db, tenant) if c != old)
    await memory.remember(db, claims, chat_contact, channel="chat", kind="need",
                          text="Asked about leak repairs")
    await say("786 823 3553")
    await dispatch.dispatch_events(db, limit=500)

    assert await _contact_ids(db, tenant) == [old]
    task, _ = await _chat_call(db, tenant)
    assert task.contact_id == old and task.intent == planner.CHAT_CALL_INTENT
    row = await db.fetchrow("SELECT name, email, phone, lead_id FROM contacts "
                            "WHERE tenant_id = $1 AND contact_id = $2", tenant, old)
    lead_id = await db.fetchval("SELECT lead_id FROM leads WHERE visitor_id = $1",
                                visitor.subject)
    assert tuple(row) == ("Vinith", "vinith@example.com", "+17868233553", lead_id)
    for email in ("vinith@example.com", "kaustubh@example.com"):
        assert await get_contact_id_by_identity(db, claims, identity_type="email",
                                                identity_value=email) == old
    assert (await get_contact_by_lead_id(db, claims, lead_id)).contact_id == old  # type: ignore[union-attr]
    # The chat's consents and the form's note are both on the one contact now.
    assert await db.fetchval("SELECT wording FROM contact_consents WHERE tenant_id = $1 "
                             "AND contact_id = $2 AND channel = 'call'", tenant, old) == ic.PHONE_ASK
    assert [i["text"] for i in await memory.items(db, claims, old)] == [
        "service: meta_ads", "Asked about leak repairs"]
    # Still waits for the visitor to go quiet: the chat's visitor id moved with them.
    assert await dispatch.chat_call_wait(db, claims, task, datetime.now(UTC)) is not None


async def test_a_new_lead_on_a_known_number_is_that_contact_and_other_tenants_are_untouched(
    chat: dict[str, Any],
) -> None:
    """Email and number in one message: no new contact; another tenant's contact on the same
    number is neither joined nor changed."""
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    old = await _known_by_phone(db, tenant)
    other = f"t-{uuid4().hex[:10]}"
    await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", other)
    await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                     "VALUES ($1, $1, $1, true, $1)", other)
    elsewhere = await _known_by_phone(db, other)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "ok thanks, that's all",
                 "Sam Lee, sam@example.com, 786 823 3553"):
        await say(text)
    await dispatch.dispatch_events(db, limit=500)

    assert await _contact_ids(db, tenant) == [old]
    assert tuple(await db.fetchrow("SELECT name, email FROM contacts WHERE contact_id = $1",
                                   old)) == ("Sam Lee", "sam@example.com")
    assert await _contact_ids(db, other) == [elsewhere]
    assert tuple(await db.fetchrow("SELECT name, email FROM contacts WHERE contact_id = $1",
                                   elsewhere)) == ("Kaustubh", "kaustubh@example.com")


async def test_a_chat_contact_that_was_already_emailed_is_not_folded_in(
    chat: dict[str, Any],
) -> None:
    """Folding is only for a contact made moments ago by this chat with nothing sent yet:
    one with history keeps it (it is rung on the number they just gave, as before)."""
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    old = await _known_by_phone(db, tenant)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Vinith", "vinith@example.com"):
        await say(text)
    await dispatch.dispatch_events(db, limit=500)
    await db.execute("UPDATE outreach_tasks SET status = 'completed', completed_at = now() "
                     "WHERE tenant_id = $1 AND step_index = 0", tenant)
    await say("786 823 3553")
    await dispatch.dispatch_events(db, limit=500)

    ids = await _contact_ids(db, tenant)
    assert len(ids) == 2 and old in ids
    task, _ = await _chat_call(db, tenant)
    assert task.contact_id != old
    assert await _dialled(db, tenant) == "+17868233553"



# -- Live chat 2026-11-20: details asked for, given, then ignored; asked for again -----------


async def test_details_given_after_the_booking_ask_open_the_card_the_first_time(
    chat: dict[str, Any],
) -> None:
    """Harshal gave his email and +91 number when asked; the bot answered an earlier question
    instead (the details had just been saved as follow-up contact), then asked again."""
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]
    say = _sayer(db, visitor)
    await say("Do you fix leaks?")
    await say("Jane")
    provider.label = "scheduling_request"
    asked = await say("Can you share your sales team contact?")
    assert asked.action is None and "email and phone number" in asked.reply
    assert "name" not in asked.reply.split("share")[-1]  # her name is already known
    provider.label = "other"
    card = await say("jane@example.com this is my email and +91 98765 43210 this is my number")
    assert card.action in ("schedule_cta", "lead_form")
    assert card.prefill is not None
    assert (card.prefill["name"], card.prefill["email"]) == ("Jane", "jane@example.com")
    # as they typed it; the booking stores it as +919876543210
    assert card.prefill["phone"].replace(" ", "") == "+919876543210"


async def test_a_booking_request_uses_what_they_already_gave(chat: dict[str, Any]) -> None:
    say = await _detailed_visitor(chat)
    chat["provider"].label = "scheduling_request"
    card = await say("I've shared my information earlier, can't you schedule a call with that?")
    assert card.action in ("schedule_cta", "lead_form")
    assert card.prefill is not None and {k: card.prefill[k] for k in ("name", "email", "phone")} == {
        "name": "Jane", "email": "jane@example.com", "phone": "+17868233553"}
    assert "share your name" not in card.reply


async def test_a_hello_gets_a_greeting_before_the_name_question(chat: dict[str, Any]) -> None:
    first = await _sayer(chat["db"], chat["visitor"])("Hello")
    assert first.reply == ic.ASK_NAME_REPLY
    assert ic.ASK_NAME_REPLY.startswith("Hi there!") and "Happy to help with that" not in first.reply


# -- Option A (owner, 2026-11-20): a chat booking with call consent is rung now ----------------


async def test_a_booking_with_call_consent_is_rung_now_for_that_tenant_only(
    chat: dict[str, Any],
) -> None:
    from api.agents import hooks as agent_hooks
    from api.agents.consent_wording import WORDING, widget_consent
    from api.leads.repository import create_lead

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    lead_id = await create_lead(db, visitor, visitor_id=visitor.subject, name="Harshal",
                                email="h@example.com", phone="+919876543210",
                                consent={"granted": True}, source="booking")
    await agent_hooks.inbound_lead_created(
        db, visitor, lead_id=lead_id, channels=["call"], version="2026-10-a",
        timezone="Asia/Kolkata", form="booking",
        consents=[widget_consent("call", "2026-10-a", lead_id=lead_id)])
    await dispatch.dispatch_events(db, limit=50)
    contact_id = await db.fetchval("SELECT contact_id FROM contacts WHERE tenant_id = $1 "
                                   "AND lead_id = $2", tenant, lead_id)
    first = await db.fetchrow("SELECT t.channel, t.scheduled_at <= now() AS due FROM "
                              "outreach_tasks t JOIN outreach_plans p USING (tenant_id, plan_id) "
                              "WHERE p.contact_id = $1 ORDER BY t.step_index LIMIT 1", contact_id)
    assert first is not None and first["channel"] == "call" and first["due"]
    consent = await db.fetchrow("SELECT basis, wording FROM contact_consents WHERE "
                                "contact_id = $1 AND channel = 'call'", contact_id)
    assert consent is not None and tuple(consent) == ("express_written_consent",
                                                      WORDING["2026-10-a"]["call"])
    assert await db.fetchval("SELECT timezone FROM contacts WHERE contact_id = $1",
                             contact_id) == "Asia/Kolkata"
    assert await db.fetchval("SELECT count(*) FROM outreach_tasks WHERE tenant_id <> $1 AND "
                             "plan_id IN (SELECT plan_id FROM outreach_plans WHERE contact_id = $2)",
                             tenant, contact_id) == 0


# -- Live chat 2026-11-29 (HomeOwners): a day and time was "noted", nothing was booked --------


async def test_a_day_and_time_in_the_chat_opens_the_booking_even_without_a_number(
    chat: dict[str, Any],
) -> None:
    """Vinith typed "2nd Dec at 1.30pm"; the model said it had his preferred time, asked for an
    email, then the number; "No just send me an email" ended it -- no card, no booking, and the
    follow-up email asked him to book a call."""
    db, visitor, provider, tenant = chat["db"], chat["visitor"], chat["provider"], chat["tenant"]
    say = _sayer(db, visitor)
    await say("I want to get an estimate for my roof repair")
    await say("Vinith")
    system = provider.prompts[-1][0].content
    assert "Never ask for a date or time" in system  # the booking form takes the time
    provider.label = "question"  # the classifier sees only the bare words
    asked = await say("2nd Dec at 1.30pm")
    assert asked.action is None and "email and phone number" in asked.reply
    number = await say("vinith@example.com")
    assert number.action is None and "phone number" in number.reply
    assert "follow up with you" not in number.reply  # the booking asks, not the follow-up
    card = await say("No just send me an email")
    assert card.action in ("schedule_cta", "lead_form")
    assert card.prefill is not None
    assert (card.prefill["name"], card.prefill["email"]) == ("Vinith", "vinith@example.com")
    assert "phone" not in card.prefill
    other = AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=f"t-{uuid4().hex[:10]}")
    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1",
                             other.tenant_id) == 0
    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1 AND email = $2",
                             tenant, "vinith@example.com") == 1


async def test_an_email_already_on_a_contact_becomes_its_main_email_again(
    chat: dict[str, Any],
) -> None:
    """Tester feedback 2026-11-30: the chat took their own email (already one of the contact's
    addresses), but the contact's main email was still an older one from a test call -- so
    Rebecca read out someone else's address. The email given most recently is the one used;
    another tenant's contact with the same addresses is untouched."""
    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _agents_on(db, tenant)
    old = await _known_by_phone(db, tenant)
    await db.execute("UPDATE contacts SET email = 'someone.else@example.com' "
                     "WHERE contact_id = $1", old)  # left by an earlier call
    other = f"t-{uuid4().hex[:10]}"
    await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", other)
    await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                     "VALUES ($1, $1, $1, true, $1)", other)
    elsewhere = await _known_by_phone(db, other)
    await db.execute("UPDATE contacts SET email = 'someone.else@example.com' "
                     "WHERE contact_id = $1", elsewhere)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Kaustubh", "kaustubh@example.com"):
        await say(text)
    await dispatch.dispatch_events(db, limit=500)

    assert await _contact_ids(db, tenant) == [old]
    assert await db.fetchval("SELECT email FROM contacts WHERE contact_id = $1",
                             old) == "kaustubh@example.com"
    assert await db.fetchval("SELECT email FROM contacts WHERE contact_id = $1",
                             elsewhere) == "someone.else@example.com"


async def test_after_email_and_number_the_expert_call_is_offered_and_yes_opens_the_card(
    chat: dict[str, Any],
) -> None:
    """Tester feedback 2026-11-30: email and number in, the bot just said "Our team will be in
    touch". Now it offers the call with this chatbot's expert; "yes" opens the booking card
    filled in with what they gave."""
    from api.call_agent.repository import upsert_call_config

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    admin = AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)
    await upsert_call_config(db, admin, auth_token=uuid4().hex, values={
        "enabled": False, "plivo_auth_id": "MAXXXXXXXXXXXXXXXXXX", "from_number": "+17865550000",
        "transfer_number": None, "company_name": "Roof Engine", "voice": "Polly.Joanna-Neural",
        "voice_model": None, "voicemail_policy": "hangup", "voicemail_message": None,
        "max_call_seconds": 300, "max_concurrent_calls": 2, "recording_enabled": True,
        "expert_title": "marketing expert"})
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Kaustubh", "kaustubh@example.com"):
        await say(text)
    offer = await say("786 823 3553")
    assert offer.reply == ic.booking_offer_reply("Kaustubh", expert="marketing expert",
                                                 business=True)
    card = await say("yes please")
    assert card.intent == "scheduling_request"
    assert card.prefill == {"name": "Kaustubh", "email": "kaustubh@example.com",
                            "phone": "+17868233553"}


async def test_a_number_that_cant_exist_is_asked_again_and_the_real_one_is_consent(
    chat: dict[str, Any],
) -> None:
    """Live 2026-11-30: "9321865108" (an Indian mobile, no +91) was saved as +1 932-186-5108;
    Rebecca's call was refused. Now it's asked again with the country code -- and the
    disclosure -- and the number given then is the call consent."""
    from api.agents.repository import AgentSettings, upsert_agent_settings

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await upsert_agent_settings(db, AuthClaims(subject="admin", role=Role.CLIENT_ADMIN,
                                               tenant_id=tenant), AgentSettings(
        enabled_channels=("call", "email"), inbound_auto_enabled=True,
        physical_address="1 Main St"))

    async def say(text: str, conversation_id: str | None) -> Any:
        return await service.answer_turn(db, visitor, message=text,
                                         conversation_id=conversation_id,
                                         timezone="Asia/Kolkata")

    conv = (await say("Do you fix leaks?", None)).conversation_id
    await say("Jane", conv)
    assert (await say("jane@example.com", conv)).reply.endswith(ic.PHONE_ASK)
    again = await say("9321865108", conv)
    assert again.reply == ic.PHONE_RETRY_REPLY
    assert await db.fetchval("SELECT phone FROM leads WHERE visitor_id = $1",
                             visitor.subject) is None
    await say("+91 93218 65108", conv)
    assert await db.fetchval("SELECT phone FROM leads WHERE visitor_id = $1",
                             visitor.subject) == "+919321865108"
    await dispatch.dispatch_events(db, limit=500)
    call = await db.fetchrow("SELECT wording FROM contact_consents "
                             "WHERE tenant_id = $1 AND channel = 'call'", tenant)
    assert call is not None and call["wording"] == ic.PHONE_ASK


async def test_a_known_visitor_is_never_asked_for_their_details_again(
    chat: dict[str, Any],
) -> None:
    """Tester feedback 2026-12-01: name and email given at the start, then "share your name and
    email below" when the bot couldn't answer -- the same details asked for twice. The card is
    filled in, and the reply says where the team will reach them."""
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]

    async def say(text: str, conversation_id: str | None) -> Any:
        return await service.answer_turn(db, visitor, message=text,
                                         conversation_id=conversation_id)

    conv = (await say("Do you fix leaks?", None)).conversation_id
    await say("Patricia", conv)
    await say("patricia@example.com", conv)

    async def no_answer(messages: list[Any], **_: Any) -> Completion:
        return Completion(text=service._NO_ANSWER_SENTINEL, model="m", input_tokens=1,
                          output_tokens=1)

    provider.generate = no_answer
    turn = await say("I have a set call on the 30th", conv)
    assert turn.decision == "escalate"
    assert "name and email" not in turn.reply and "patricia@example.com" in turn.reply
    assert turn.prefill is not None
    assert (turn.prefill["name"], turn.prefill["email"]) == ("Patricia", "patricia@example.com")


async def test_a_new_visitor_still_gets_the_plain_escalate(chat: dict[str, Any]) -> None:
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]

    async def no_answer(messages: list[Any], **_: Any) -> Completion:
        return Completion(text=service._NO_ANSWER_SENTINEL, model="m", input_tokens=1,
                          output_tokens=1)

    provider.generate = no_answer
    conv = (await service.answer_turn(db, visitor, message="Hi")).conversation_id
    turn = await service.answer_turn(db, visitor, message="Can you do my state?",
                                     conversation_id=conv)
    assert turn.reply == service._ESCALATE_REPLY and turn.prefill is None


async def test_answers_ask_about_them_unless_another_question_is_already_added(
    chat: dict[str, Any],
) -> None:
    db, visitor, provider = chat["db"], chat["visitor"], chat["provider"]

    async def say(text: str, conversation_id: str | None) -> Any:
        return await service.answer_turn(db, visitor, message=text,
                                         conversation_id=conversation_id)

    conv = (await say("How do you get me more roof inspections?", None)).conversation_id
    await say("Patricia", conv)  # the deferred question is answered now
    assert ic.DISCOVERY_GUIDANCE in provider.prompts[-1][0].content
    await say("Sure, it's patricia@example.com -- and how much is it?", conv)  # number asked
    assert ic.DISCOVERY_GUIDANCE not in provider.prompts[-1][0].content


async def _calls_on(db: Database, tenant: str) -> None:
    from api.call_agent.repository import upsert_call_config

    admin = AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)
    await upsert_call_config(db, admin, auth_token=uuid4().hex, values={
        "enabled": True, "plivo_auth_id": "MAXXXXXXXXXXXXXXXXXX", "from_number": "+17865550000",
        "transfer_number": None, "company_name": "Roof Engine", "voice": "Polly.Joanna-Neural",
        "voice_model": None, "voicemail_policy": "hangup", "voicemail_message": None,
        "max_call_seconds": 300, "max_concurrent_calls": 2, "recording_enabled": True,
        "expert_title": "marketing expert"})
    from datetime import time as dtime

    from api.agents.repository import AgentSettings, upsert_agent_settings

    await upsert_agent_settings(db, admin, AgentSettings(  # calling hours: all day
        enabled_channels=("call", "email"), inbound_auto_enabled=True,
        physical_address="1 Main St", call_window_start=dtime(0, 0),
        call_window_end=dtime(23, 59)))


async def test_with_calls_on_the_number_gets_the_ai_call_at_once_no_question(
    chat: dict[str, Any],
) -> None:
    """Owner, 2026-12-02: with the calling agent on and the number given after the disclosure,
    don't ask "a call now, or book one?" -- say the AI assistant will call, and ring without
    waiting for the chat to go quiet (the call itself offers the expert)."""
    from datetime import UTC, datetime

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _calls_on(db, tenant)
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Patricia", "patricia@example.com"):
        await say(text)
    now = await say("786 823 3553")
    assert now.reply == ic.call_now_reply("Patricia", "+17868233553")
    assert now.intent == ic.CALL_NOW_INTENT
    assert "?" not in now.reply and "book" not in now.reply
    await dispatch.dispatch_events(db, limit=500)  # the chat call is planned
    task = await db.fetchrow(
        "SELECT t.task_id, t.scheduled_at FROM outreach_tasks t JOIN outreach_plans p "
        "USING (tenant_id, plan_id) WHERE p.tenant_id = $1 AND t.channel = 'call' "
        "ORDER BY t.step_index LIMIT 1", tenant)
    assert task is not None and task["scheduled_at"] <= datetime.now(UTC)
    from api.agents.outreach_repository import ClaimedTask

    row = await db.fetchrow(
        "SELECT t.tenant_id, t.task_id, t.plan_id, p.contact_id, t.channel, t.goal, t.intent, "
        "t.attempts, t.max_attempts, t.step_index FROM outreach_tasks t "
        "JOIN outreach_plans p USING (tenant_id, plan_id) WHERE t.task_id = $1", task["task_id"])
    assert row is not None
    wait = await dispatch.chat_call_wait(db, AuthClaims(subject="system", role=Role.CLIENT_ADMIN,
                                                        tenant_id=tenant),
                                         ClaimedTask(**dict(row)), datetime.now(UTC))
    assert wait is None  # rings now: not held until the chat goes quiet


async def test_with_calls_off_only_the_booking_is_offered(chat: dict[str, Any]) -> None:
    db, visitor = chat["db"], chat["visitor"]
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Patricia", "patricia@example.com"):
        await say(text)
    offer = await say("786 823 3553")
    assert offer.reply == ic.booking_offer_reply("Patricia", expert=None, business=True)
    assert offer.intent == ic.NUMBER_OFFER_INTENT


async def test_outside_the_calling_hours_only_the_booking_is_offered(
    chat: dict[str, Any],
) -> None:
    """"Right now" can't be promised when the call would wait until morning."""
    from datetime import UTC, datetime, timedelta
    from datetime import time as dtime
    from zoneinfo import ZoneInfo

    from api.agents.repository import AgentSettings, upsert_agent_settings

    db, visitor, tenant = chat["db"], chat["visitor"], chat["tenant"]
    await _calls_on(db, tenant)
    later = (datetime.now(UTC).astimezone(ZoneInfo("America/New_York")) + timedelta(hours=3))
    await upsert_agent_settings(db, AuthClaims(subject="admin", role=Role.CLIENT_ADMIN,
                                               tenant_id=tenant), AgentSettings(
        enabled_channels=("call", "email"), inbound_auto_enabled=True,
        physical_address="1 Main St", call_window_start=dtime(later.hour, 0),
        call_window_end=dtime(later.hour, 30)))
    say = _sayer(db, visitor)
    for text in ("Do you fix leaks?", "Patricia", "patricia@example.com"):
        await say(text)
    offer = await say("786 823 3553")
    assert offer.intent == ic.NUMBER_OFFER_INTENT and "right now" not in offer.reply
