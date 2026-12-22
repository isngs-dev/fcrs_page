"""AI voice agent ("Call Us", api.voice_agent): transfer rules, business hours,
call ticket, Plivo signatures + browser JWT, and the Plivo turn webhooks."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlencode

import httpx
import pytest
from common.cache import InMemoryCache
from httpx import ASGITransport, AsyncClient

from api.voice_agent.agent import (
    AFTER_HOURS_LINE,
    GOODBYE_LINE,
    MISS_LINE,
    TRANSFER_LINE,
    CallSession,
    answer_from_knowledge,
    call_ticket,
    in_business_hours,
    is_repeat,
    opening_lines,
    verify_call_ticket,
)
from api.voice_agent.plivo import compute_signature, mint_browser_token, verify_signature
from api.voice_agent.repository import VoiceAgentCall, VoiceAgentConfig

_BASE = "https://api.example.test"
_AUTH = "plivo" + "-" + "auth" + "-" + "value"  # not a real credential
_ENV = {
    "DEPLOYMENT_MODE": "saas",
    "DATABASE_URL": "postgres://stub-host:5432/appdb",
    "REDIS_URL": "redis://stub-host:6379",
    "JWT_SECRET": "x" * 48,
    "SECRET_ENCRYPTION_KEY": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    "SERVICE_NAME": "api",
    "LOG_LEVEL": "WARNING",
    "COOKIE_SECURE": "false",
    "PUBLIC_API_BASE_URL": _BASE,
    "PLATFORM_PLIVO_AUTH_ID": "MAtest",
    "PLATFORM_PLIVO_AUTH_TOKEN": _AUTH,
    "PLATFORM_PLIVO_FROM_NUMBER": "+15005550006",
    "PLATFORM_PLIVO_APP_ID": "1234567890",
    "PLATFORM_PLIVO_ENDPOINT_USERNAME": "voiceagent",
}


def _reset_settings() -> None:
    import sys

    from common.settings import get_settings

    get_settings.cache_clear()
    # Another test file drops `api.config` from sys.modules, so modules may hold
    # an older get_api_settings than a fresh import -- clear every live copy.
    for name in ("api.config", "api.voice_agent.agent", "api.voice_agent.routes"):
        module = sys.modules.get(name)
        if module is not None:
            module.get_api_settings.cache_clear()


@pytest.fixture(autouse=True)
def _no_pricing_documents() -> Iterator[None]:
    """Plan 2.6: the strict pricing rule is off unless a test switches it on."""
    with patch("api.voice_agent.agent.tenant_has_approved_pricing", AsyncMock(return_value=False)):
        yield


@pytest.fixture
def env() -> Iterator[None]:
    with patch.dict("os.environ", _ENV, clear=False):
        _reset_settings()
        yield
    _reset_settings()


def _call(**overrides: Any) -> VoiceAgentCall:
    fields: dict[str, Any] = {
        "call_id": "call1", "tenant_id": "tenant-a", "visitor_id": "visitor-1",
        "conversation_id": "conv-1", "status": "starting", "transfer_reason": None,
        "started_at": None, "ended_at": None, "session": None,
    }
    fields.update(overrides)
    return VoiceAgentCall(**fields)


def _unxml(text: str) -> str:
    return text.replace("&apos;", "'").replace("&#x27;", "'")


# -- transfer rules ---------------------------------------------------------------


def test_asking_for_a_person_transfers_right_away() -> None:
    session = CallSession(max_minutes=10)
    assert session.before_answer("Can I talk to someone from your team?") == (
        "transfer", "asked_for_person",
    )
    assert session.before_answer("I want a real person") == ("transfer", "asked_for_person")


def test_an_ordinary_question_is_answered() -> None:
    assert CallSession(max_minutes=10).before_answer("How much is a roof inspection?") == (
        "answer", None,
    )


def test_goodbye_ends_the_call() -> None:
    assert CallSession(max_minutes=10).before_answer("ok thanks, bye") == ("goodbye", None)


def test_a_question_it_cant_answer_transfers_right_away() -> None:
    session = CallSession(max_minutes=10)
    assert session.after_answer("do you do pools?", None) == (MISS_LINE, "could_not_answer")
    assert MISS_LINE.endswith(TRANSFER_LINE)


def test_an_answered_question_keeps_the_conversation_going() -> None:
    session = CallSession(max_minutes=10)
    assert session.after_answer("do you fix roofs?", "Yes, we repair roofs.") == (
        "Yes, we repair roofs.", None,
    )


def test_asking_the_same_question_again_transfers() -> None:
    session = CallSession(max_minutes=10)
    session.before_answer("how long does a roof inspection take")
    assert session.before_answer("how long does the roof inspection take") == (
        "transfer", "repeated_question",
    )
    assert not is_repeat("hi", "hi")  # too short to judge


def test_session_state_round_trips_between_turns() -> None:
    session = CallSession(max_minutes=10)
    session.before_answer("do you fix roofs?")
    session.after_answer("do you fix roofs?", "Yes, we repair roofs.")
    session.on_silence()
    restored = CallSession.from_state(session.to_state(), max_minutes=10, started=session.started)
    assert restored.to_state() == session.to_state()
    assert restored.history == session.history


def test_two_silences_in_a_row_end_the_call() -> None:
    session = CallSession(max_minutes=10)
    assert session.on_silence() is False
    session.before_answer("hello?")  # speech resets the count
    assert session.on_silence() is False
    assert session.on_silence() is True


def test_the_time_limit_hands_over_after_answering() -> None:
    session = CallSession(max_minutes=1, started=0.0)
    line, reason = session.after_answer("one more thing", "Sure, we do that.")
    assert reason == "time_limit"
    assert line.startswith("Sure, we do that.")


async def _answer_with(completion_text: str, stop_reason: str = "stop", *, can_book: bool = False,
                       assistant: str | None = None, handoff: bool = False,
                       caller_name: str | None = None, expert: str | None = None,
                       coaching: str | None = None,
                       ) -> tuple[str | None, AsyncMock]:
    from api.llm.provider import Completion

    generate = AsyncMock(return_value=Completion(
        text=completion_text, model="gpt-oss:20b", input_tokens=1, output_tokens=1,
        stop_reason=stop_reason,
    ))
    provider = SimpleNamespace(generate=generate, aclose=AsyncMock())
    chunk = SimpleNamespace(chunk_id="c1", content="We repair roofs.")
    with (
        patch("api.voice_agent.agent.get_llm_config", AsyncMock(return_value=SimpleNamespace(
            embedding_model="emb", model="gpt-oss:20b",
        ))),
        patch("api.voice_agent.agent.retrieve_hybrid", AsyncMock(return_value=SimpleNamespace(chunks=[chunk]))),
        patch("api.voice_agent.agent.provider_for", return_value=provider),
    ):
        reply = await answer_from_knowledge(object(), object(), "do you fix roofs?", [],  # type: ignore[arg-type]
                                            can_book=can_book, assistant=assistant,
                                            handoff=handoff, caller_name=caller_name,
                                            **({"expert": expert} if expert else {}),
                                            **({"coaching": coaching} if coaching else {}))
    return reply, generate


async def _lines_with(text: str, about: str | None = None, intent: str | None = None,
                      coaching: str | None = None,
                      ) -> tuple[tuple[str | None, str | None], AsyncMock]:
    from api.llm.provider import Completion

    generate = AsyncMock(return_value=Completion(
        text=text, model="m", input_tokens=1, output_tokens=1, stop_reason="stop"))
    provider = SimpleNamespace(generate=generate, aclose=AsyncMock())
    chunk = SimpleNamespace(chunk_id="c1", content="We repair storm-damaged roofs and gutters.")
    with (
        patch("api.voice_agent.agent.get_llm_config", AsyncMock(return_value=SimpleNamespace(
            embedding_model="emb", model="m"))),
        patch("api.voice_agent.agent.retrieve_hybrid", AsyncMock(return_value=SimpleNamespace(
            chunks=[chunk]))),
        patch("api.voice_agent.agent.provider_for", return_value=provider),
    ):
        lines = await opening_lines(object(), object(), about, intent=intent,  # type: ignore[arg-type]
                                    **({"coaching": coaching} if coaching else {}))
    return lines, generate


_Q = "What's going on with your roof at the moment?"


@pytest.mark.parametrize(("line", "expected"), [
    ("I saw you were asking about gutter guards for your home.",
     "I saw you were asking about gutter guards for your home."),
    ('"I saw you were asking about gutters."', "I saw you were asking about gutters."),
    # 2026-11-07: what they reached out about + what we do for businesses like theirs
    ("You reached out about Google Ads, and I'd love to show you how roofers fill their "
     "calendars.", "You reached out about Google Ads, and I'd love to show you how roofers "
     "fill their calendars."),
    ("Do you still need a new roof?", None),  # the opening asks its own question
    ("", None),
    ("We help " + "really " * 35 + "a lot.", None),  # a speech, not a sentence
    # the line Rebecca actually said on 2026-10-29: 23 words was too long to hold the floor
    ("I'm calling back to answer your questions and chat about how we help roofing "
     "businesses get homeowner inquiries through digital marketing.", None),
    ("NO_ANSWER_FOUND", None),
])
async def test_opening_line_is_one_short_spoken_sentence(
        env: None, line: str, expected: str | None) -> None:
    (hook, question), _ = await _lines_with(f"LINE: {line}\nQUESTION: {_Q}")
    assert (hook, question) == (expected, _Q)


@pytest.mark.parametrize("question", [
    "Tell me about your roof.",  # not a question
    "What's going on with " + "your " * 25 + "roof?",  # too long to say
    "",
])
async def test_follow_up_question_is_one_short_question(env: None, question: str) -> None:
    (hook, asked), _ = await _lines_with(f"LINE: I saw you were asking about gutters.\n"
                                         f"QUESTION: {question}")
    assert hook == "I saw you were asking about gutters." and asked is None


async def test_opening_lines_come_from_the_landing_page_and_why_we_call(env: None) -> None:
    _, generate = await _lines_with("LINE: Thanks for filling in our form.\nQUESTION: " + _Q,
                                    about="Website chat: asked about gutter guards",
                                    intent="They just filled in the contact form on our website.")
    system = generate.await_args.args[0][0].content
    assert "gutter guards" in system  # the person's chat on that site's chatbot
    assert "We repair storm-damaged roofs" in system  # that site's knowledge base
    assert "just filled in the contact form" in system  # why this call is happening


async def test_the_opening_follows_up_on_the_form_they_filled_in(env: None) -> None:
    """Owner, 2026-11-17: the call starts from the service they picked and their message."""
    _, generate = await _lines_with("LINE: Thanks for your message.\nQUESTION: " + _Q,
                                    about="2026-11-17 form: They told us: service: SEO")
    system = generate.await_args.args[0][0].content
    assert "service they picked" in system and "message" in system
    assert "Other" in system  # a vague "Other" is never named as their need


async def test_the_callers_first_name_is_offered_for_occasional_use(env: None) -> None:
    """Owner, 2026-11-17: her name for them now and then, not in every reply."""
    _, generate = await _answer_with("Yes, we repair roofs.", caller_name="Jane")
    system = generate.await_args.args[0][0].content
    assert "Jane" in system and "now and then" in system
    _, generate = await _answer_with("Yes, we repair roofs.")
    assert "now and then" not in generate.await_args.args[0][0].content


async def test_the_spoken_answer_gets_the_same_token_budget_as_the_chat(env: None) -> None:
    from api.config import get_api_settings

    reply, generate = await _answer_with("Yes, we repair roofs.")

    assert reply == "Yes, we repair roofs."
    # Reasoning models (gpt-oss) spend part of max_tokens thinking -- a small
    # voice-only cap left nothing for the answer, so every question "missed".
    assert generate.await_args.kwargs["max_tokens"] == get_api_settings().llm_max_tokens
    # Callers wait on the line: low reasoning roughly halves gpt-oss reply time.
    assert generate.await_args.kwargs["reasoning_effort"] == "low"


async def test_an_empty_or_cut_off_completion_counts_as_a_miss(env: None) -> None:
    reply, _ = await _answer_with("", stop_reason="length")
    assert reply is None


@pytest.mark.parametrize(
    ("when", "open_"),
    [
        (datetime(2026, 10, 5, 14, 0, tzinfo=UTC), True),   # Mon 10:00 EDT
        (datetime(2026, 10, 5, 22, 0, tzinfo=UTC), False),  # Mon 18:00 EDT (closing)
        (datetime(2026, 10, 3, 14, 0, tzinfo=UTC), False),  # Saturday
    ],
)
def test_business_hours(when: datetime, open_: bool) -> None:
    assert in_business_hours(VoiceAgentConfig(), when) is open_


# -- ticket, signature, token -------------------------------------------------------------


def test_call_ticket_round_trips_and_rejects_tampering(env: None) -> None:
    ticket = call_ticket("call1")
    assert verify_call_ticket(ticket) == "call1"
    assert verify_call_ticket(ticket.replace("call1", "call2")) is None
    assert verify_call_ticket(None) is None
    # Only [A-Za-z0-9+-_()] survive as a Browser SDK extra header.
    assert all(c.isalnum() or c in "+-_()" for c in ticket)


def test_plivo_signature_matches_the_documented_layout() -> None:
    # plivo-python's construct_post_url: "?" + re-sorted query + "." then sorted body.
    url = "https://api.example.test/p?ticket=t1&a=1"
    params = {"Speech": "hiThere", "CallUUID": "u1"}
    signed = "https://api.example.test/p?a=1&ticket=t1.CallUUIDu1SpeechhiThere.n1"
    expected = base64.b64encode(hmac.new(b"tok", signed.encode(), hashlib.sha256).digest()).decode()
    assert compute_signature(url, params, "n1", "tok") == expected
    # Several signatures may arrive comma-separated; any match passes.
    verify_signature(url=url, params=params, auth_token="tok", signature=f"other,{expected}", nonce="n1")


async def test_browser_token_comes_from_the_plivo_rest_api() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"api_id": "x", "token": "jwt-from-plivo"})

    real_client = httpx.AsyncClient
    with patch(
        "api.voice_agent.plivo.httpx.AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    ):
        token = await mint_browser_token(
            auth_id="MAx", auth_token="t", endpoint_username="voiceagent", app_id="42",
        )

    assert token == "jwt-from-plivo"
    [request] = seen
    assert str(request.url) == "https://api.plivo.com/v1/Account/MAx/JWT/Token/"
    body = json.loads(request.content)
    assert body["sub"] == "voiceagent" and body["app"] == "42"
    assert body["per"] == {"voice": {"incoming_allow": False, "outgoing_allow": True}}
    assert body["exp"] - body["nbf"] == 300


# -- Plivo webhooks ---------------------------------------------------------------------


class _StubRedis:
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        pass

    async def getdel(self, key: str) -> str | None:
        return None

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        pass


def _app() -> Any:
    from api.app import create_app

    app = create_app()
    app.state.db = object()
    app.state.redis = _StubRedis()
    app.state.cache = InMemoryCache()
    app.state.rate_limiter = None
    return app


async def _post(
    path: str, params: dict[str, str], *, call: VoiceAgentCall | None = None,
    signature: str | None = None, answer: AsyncMock | None = None, open_: bool = True,
) -> tuple[httpx.Response, AsyncMock, AsyncMock, AsyncMock]:
    update, save, record = AsyncMock(), AsyncMock(), AsyncMock()
    with (
        patch("api.voice_agent.routes.get_voice_agent_call", AsyncMock(return_value=call or _call())),
        patch(
            "api.voice_agent.routes.get_voice_agent_config_by_tenant_id",
            AsyncMock(return_value=VoiceAgentConfig(enabled=True)),
        ),
        patch("api.voice_agent.routes.update_voice_agent_call", update),
        patch("api.voice_agent.routes.save_voice_agent_session", save),
        patch("api.voice_agent.routes.append_message", record),
        patch("api.voice_agent.routes.answer_from_knowledge", answer or AsyncMock(return_value=None)),
        patch("api.voice_agent.routes.in_business_hours", return_value=open_),
    ):
        async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://api_1:8000") as c:
            response = await c.post(
                path,
                content=urlencode(params),
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "X-Plivo-Signature-V3": (
                        signature or compute_signature(_BASE + path, params, "n1", _AUTH)
                    ),
                    "X-Plivo-Signature-V3-Nonce": "n1",
                },
            )
    return response, update, save, record


def _turn(call_id: str = "call1") -> str:
    return f"/public/voice-agent/calls/{call_id}/turn?ticket={call_ticket(call_id)}"


async def test_answer_greets_and_listens_for_speech(env: None) -> None:
    response, update, _, record = await _post(
        "/public/voice-agent/answer", {"CallUUID": "uuid-1", "X-PH-Ticket": call_ticket("call1")},
    )

    assert response.status_code == 200
    assert '<GetInput action="https://api.example.test/public/voice-agent/calls/call1/turn' in response.text
    assert 'inputType="speech"' in response.text
    assert "thanks for calling" in response.text
    assert update.await_args.kwargs["status"] == "in_progress"
    assert update.await_args.kwargs["plivo_call_uuid"] == "uuid-1"
    # messages.role CHECK allows only user/bot/system -- "assistant" was
    # rejected by the database, so no agent line ever reached the transcript.
    assert record.await_args.kwargs["role"] == "bot"


async def test_webhooks_reject_a_bad_signature_or_ticket(env: None) -> None:
    bad_sig, *_ = await _post(
        "/public/voice-agent/answer", {"X-PH-Ticket": call_ticket("call1")}, signature="nope",
    )
    bad_ticket, *_ = await _post("/public/voice-agent/answer", {"X-PH-Ticket": "call1_forged"})
    other_call, *_ = await _post(
        f"/public/voice-agent/calls/call2/turn?ticket={call_ticket('call1')}", {"Speech": "hi"},
    )
    assert bad_sig.status_code == 401
    assert bad_ticket.status_code == 401
    assert other_call.status_code == 401


async def test_a_turn_answers_from_the_knowledge_base_and_keeps_listening(env: None) -> None:
    answer = AsyncMock(return_value="We inspect roofs Monday to Friday.")
    response, _, save, record = await _post(_turn(), {"Speech": "When do you inspect?"}, answer=answer)

    assert "We inspect roofs Monday to Friday." in response.text
    assert "<GetInput" in response.text
    contents = [c.kwargs["content"] for c in record.await_args_list]
    assert contents == ["When do you inspect?", "We inspect roofs Monday to Friday."]
    assert [c.kwargs["role"] for c in record.await_args_list] == ["user", "bot"]
    assert all(c.kwargs["intent"] == "voice_call" for c in record.await_args_list)
    assert save.await_args.args[2]["last_prompt"] == "When do you inspect?"


@pytest.mark.parametrize("open_", [True, False])
async def test_a_question_it_cant_answer_dials_the_saved_number_at_any_hour(
    env: None, open_: bool,
) -> None:
    response, update, _, record = await _post(
        _turn(), {"Speech": "do you do pools?"}, answer=AsyncMock(return_value=None), open_=open_,
    )

    assert "don't have that information" in _unxml(response.text)
    assert "<Number>+17868233553</Number>" in response.text
    assert 'callerId="+15005550006"' in response.text
    assert "dial-status" in response.text
    assert update.await_args.kwargs["status"] == "transferring"
    assert update.await_args.kwargs["transfer_reason"] == "could_not_answer"
    assert any(c.kwargs["content"].startswith("[Call handed to the team") for c in record.await_args_list)


async def test_a_knowledge_base_failure_dials_the_saved_number_after_hours(env: None) -> None:
    broken = AsyncMock(side_effect=RuntimeError("LLM down"))
    response, update, *_ = await _post(_turn(), {"Speech": "do you do pools?"}, answer=broken, open_=False)

    assert "<Number>+17868233553</Number>" in response.text
    assert update.await_args.kwargs["transfer_reason"] == "agent_error"


async def test_asking_for_a_person_dials_the_saved_number_after_hours(env: None) -> None:
    response, update, *_ = await _post(_turn(), {"Speech": "Transfer me to a human"}, open_=False)

    assert "<Number>+17868233553</Number>" in response.text
    assert update.await_args.kwargs["status"] == "transferring"
    assert update.await_args.kwargs["transfer_reason"] == "asked_for_person"


async def test_a_repeated_question_outside_business_hours_offers_booking_instead(env: None) -> None:
    session = CallSession(max_minutes=10)
    session.before_answer("how long does a roof inspection take")
    response, update, *_ = await _post(
        _turn(), {"Speech": "how long does the roof inspection take"},
        call=_call(session=session.to_state()), open_=False,
    )

    assert AFTER_HOURS_LINE in _unxml(response.text)
    assert "<Hangup/>" in response.text
    assert update.await_args.kwargs["status"] == "after_hours"
    assert update.await_args.kwargs["transfer_reason"] == "repeated_question"


async def test_silence_reprompts_once_then_hangs_up(env: None) -> None:
    first, *_ = await _post(_turn(), {"Speech": ""})
    assert "didn't catch that" in _unxml(first.text)
    assert "<GetInput" in first.text

    silent_once = CallSession(max_minutes=10)
    silent_once.on_silence()
    second, update, *_ = await _post(_turn(), {"Speech": ""}, call=_call(session=silent_once.to_state()))
    assert GOODBYE_LINE in second.text
    assert "<Hangup/>" in second.text
    assert update.await_args.kwargs["status"] == "completed"


async def test_an_unanswered_transfer_offers_booking(env: None) -> None:
    path = f"/public/voice-agent/calls/call1/dial-status?ticket={call_ticket('call1')}"
    response, update, *_ = await _post(path, {"DialStatus": "no-answer"})

    assert "booking form" in response.text
    assert update.await_args.kwargs["status"] == "transfer_unanswered"


async def test_hangup_mid_call_closes_the_call_row(env: None) -> None:
    response, update, *_ = await _post(
        "/public/voice-agent/hangup",
        {"CallUUID": "uuid-1", "X-PH-Ticket": call_ticket("call1")},
        call=_call(status="in_progress"),
    )

    assert response.status_code == 200
    assert update.await_args.kwargs == {"status": "completed", "ended": True}


# -- visitor start ---------------------------------------------------------------------


def _visitor_app() -> Any:
    from common.auth import AuthClaims, Role

    from api.gateway.dependencies import get_visitor_claims

    app = _app()
    claims = AuthClaims(subject="visitor-1", role=Role.VISITOR, tenant_id="tenant-a")
    app.dependency_overrides[get_visitor_claims] = lambda: claims
    return app


async def _start(mint: AsyncMock, update: AsyncMock | None = None) -> httpx.Response:
    with (
        patch(
            "api.voice_agent.routes.get_voice_agent_config",
            AsyncMock(return_value=VoiceAgentConfig(enabled=True)),
        ),
        patch("api.voice_agent.routes.get_conversation", AsyncMock(return_value=object())),
        patch("api.voice_agent.routes.create_voice_agent_call", AsyncMock(return_value="call1")),
        patch("api.voice_agent.routes.update_voice_agent_call", update or AsyncMock()),
        patch("api.voice_agent.routes.mint_browser_token", mint),
    ):
        async with AsyncClient(transport=ASGITransport(app=_visitor_app()), base_url="http://test") as c:
            return await c.post("/public/voice-agent/calls", json={"conversation_id": "conv-1"})


async def test_start_call_returns_a_token_and_ticket_on_the_visitors_conversation(env: None) -> None:
    mint = AsyncMock(return_value="jwt-from-plivo")
    response = await _start(mint)

    body = response.json()
    assert response.status_code == 200
    assert body["conversation_id"] == "conv-1"
    assert verify_call_ticket(body["ticket"]) == "call1"
    assert body["token"] == "jwt-from-plivo"
    assert mint.await_args.kwargs["endpoint_username"] == "voiceagent"


@pytest.mark.parametrize(("override", "limit"), [(None, 20), ("7", 7)])
async def test_start_call_rate_limit_comes_from_settings(
    env: None, override: str | None, limit: int,
) -> None:
    limiter = AsyncMock()
    extra = {"VOICE_AGENT_CALLS_PER_HOUR": override} if override else {}
    with patch.dict("os.environ", extra), patch("api.voice_agent.routes.enforce_rate_limit", limiter):
        _reset_settings()
        response = await _start(AsyncMock(return_value="jwt"))

    assert response.status_code == 200
    scopes = {c.kwargs["scope"]: c.kwargs for c in limiter.await_args_list}
    assert set(scopes) == {"voice_agent_visitor", "voice_agent_ip"}
    assert all(k["limit"] == limit and k["window_seconds"] == 3600 for k in scopes.values())


async def test_start_call_fails_loudly_when_plivo_refuses_the_token(env: None) -> None:
    update = AsyncMock()
    response = await _start(AsyncMock(side_effect=httpx.ConnectError("down")), update)

    assert response.status_code == 500
    assert response.json()["error_code"] == "VOICE_AGENT_TOKEN_FAILED"
    assert update.await_args.kwargs == {"status": "failed", "ended": True}


async def test_start_call_is_refused_when_the_chatbot_has_it_off(env: None) -> None:
    with patch(
        "api.voice_agent.routes.get_voice_agent_config", AsyncMock(return_value=VoiceAgentConfig()),
    ):
        async with AsyncClient(transport=ASGITransport(app=_visitor_app()), base_url="http://test") as c:
            response = await c.post("/public/voice-agent/calls", json={})

    assert response.status_code == 422
    assert response.json()["error_code"] == "VOICE_AGENT_UNAVAILABLE"


@pytest.mark.parametrize(("stored", "spoken"), [
    ("Polly.Joanna-Neural", "Polly.Joanna"),  # Twilio's name: Plivo stays SILENT on it
    ("Polly.Joanna", "Polly.Joanna"),
    ("Polly.Raveena", "Polly.Raveena"),
])
def test_speak_uses_a_voice_name_plivo_knows(stored: str, spoken: str) -> None:
    """Plivo documents Polly voices as ``Polly.<Name>`` with no ``-Neural`` variants; a
    live call with ``Polly.Joanna-Neural`` was answered but completely silent. Polly voices
    speak a little slower so callers catch every word (SSML is Polly-only on Plivo)."""
    from api.voice_agent.plivo import SPEAKING_RATE, speak  # noqa: PLC0415

    assert speak("Hi & bye", stored) == (
        f'<Speak voice="{spoken}"><prosody rate="{SPEAKING_RATE}">Hi &amp; bye</prosody></Speak>')


def test_plivo_built_in_voices_get_no_ssml() -> None:
    from api.voice_agent.plivo import speak  # noqa: PLC0415

    assert speak("Hi", "WOMAN") == '<Speak voice="WOMAN">Hi</Speak>'


def test_listening_keeps_the_recogniser_settings_that_heard_callers() -> None:
    # en-IN + hints (2026-10-29) made Plivo hear nothing: every turn timed out silent.
    from api.voice_agent.plivo import listen  # noqa: PLC0415

    xml = listen("Have you got a minute?", "https://x.test/turn", "Polly.Joanna")
    assert 'language="en-US" speechModel="phone_call"' in xml
    assert "hints=" not in xml


def test_a_missed_reply_is_re_asked_before_the_caller_gives_up() -> None:
    # 2026-10-29: a person heard the opening, got ~5 s of dead air and hung up; Rebecca
    # waited 20 s (counted after she stops speaking, per Plivo's logs) before re-asking.
    from api.voice_agent.plivo import OPENING_WAIT, listen  # noqa: PLC0415

    xml = listen("Have you got a minute?", "https://x.test/turn", "Polly.Joanna",
                 wait=OPENING_WAIT)
    assert 'executionTimeout="6"' in xml


def test_a_long_answer_is_not_cut_off() -> None:
    # 2026-10-30: "Will the leads generated be genuine" came back as "so when", then "genuine".
    # executionTimeout is the total listening time (Plivo docs), so 6 s ended a slow sentence.
    from api.voice_agent.plivo import listen  # noqa: PLC0415

    assert 'executionTimeout="12"' in listen("What do you need?", "https://x.test/turn",
                                             "Polly.Joanna")


async def test_the_model_hands_a_booking_request_to_the_booking_flow() -> None:
    """Live 2026-10-30: the model asked for the day, time and time zone itself, so nothing it
    heard reached the booking flow."""
    from api.voice_agent.agent import BOOK_A_TIME  # noqa: PLC0415

    reply, generate = await _answer_with("BOOK_A_TIME", can_book=True)
    assert reply == BOOK_A_TIME
    system = generate.call_args.args[0][0].content
    assert "BOOK_A_TIME" in system and "time zone" in system
    # The browser "Call Us" agent has no booking flow: it never sees the token.
    _, generate = await _answer_with("We repair roofs.")
    assert "BOOK_A_TIME" not in generate.call_args.args[0][0].content


async def test_a_garbled_utterance_is_asked_again_not_guessed_at() -> None:
    _, generate = await _answer_with("Sorry, could you say that again?")
    assert "speech recognition" in generate.call_args.args[0][0].content


# -- Streamed answers on a streamed call (2026-11-12) -------------------------------------


async def _streamed(pieces: list[str], *, can_book: bool = False, model: str = "gpt-6-luna",
                    has_pricing: bool = False, category: str = "general", handoff: bool = False,
                    ) -> tuple[str | None, list[str], MagicMock]:
    """answer_from_knowledge with a sentence sink set (a realtime call): the model's reply
    arrives in ``pieces``; returns (final reply, sentences spoken early, the stream mock)."""
    from api.llm.provider import Chunk
    from api.voice_agent.agent import SPEAK_AS_WRITTEN

    spoken: list[str] = []

    class _Speak:
        async def sentence(self, text: str) -> None:
            spoken.append(text)

        async def bridge(self) -> None:
            spoken.append("<bridge>")

    speak = _Speak()

    async def chunks(*args: object, **kwargs: object) -> Any:
        for piece in pieces:
            yield Chunk(text=piece)

    stream = MagicMock(side_effect=chunks)
    provider = SimpleNamespace(stream=stream, generate=AsyncMock(), aclose=AsyncMock())
    chunk = SimpleNamespace(chunk_id="c1", content="We repair roofs for $200 within a week.",
                            category=category)
    token = SPEAK_AS_WRITTEN.set(speak)
    try:
        with (
            patch("api.voice_agent.agent.tenant_has_approved_pricing",
                  AsyncMock(return_value=has_pricing)),
            patch("api.voice_agent.agent.get_llm_config", AsyncMock(return_value=SimpleNamespace(
                embedding_model="emb", model=model))),
            patch("api.voice_agent.agent.retrieve_hybrid", AsyncMock(
                return_value=SimpleNamespace(chunks=[chunk]))),
            patch("api.voice_agent.agent.provider_for", return_value=provider),
        ):
            reply = await answer_from_knowledge(object(), object(), "do you fix roofs?", [],  # type: ignore[arg-type]
                                                can_book=can_book, handoff=handoff)
    finally:
        SPEAK_AS_WRITTEN.reset(token)
    provider.generate.assert_not_awaited()  # streamed, not waited for in one piece
    return reply, spoken, stream


async def test_each_sentence_is_spoken_as_soon_as_it_is_written(env: None) -> None:
    reply, spoken, stream = await _streamed(
        ["Yes, we repair ", "roofs. A repair is ", "$200. We can usually ", "start within a week."])
    # A short bridge at once (2026-11-13), then each sentence as it's written.
    assert spoken == ["<bridge>", "Yes, we repair roofs.", "A repair is $200."]
    assert reply == "Yes, we repair roofs. A repair is $200. We can usually start within a week."
    # 2026-11-12, live: "none" put the first sentence at ~0.6-0.7 s vs ~1.1-1.4 s on "low".
    assert stream.call_args.kwargs["reasoning_effort"] == "none"


@pytest.mark.parametrize(("model", "effort"), [("gpt-6-luna", "none"), ("gpt-6.1-sol", "none"),
                                               ("gpt-oss:20b", "low"), ("o3-mini", "low"),
                                               # Claude: the provider maps "none" to each
                                               # model's own fastest setting (2026-11-13)
                                               ("claude-haiku-5-5", "none"),
                                               ("claude-sonnet-5-5", "none")])
async def test_streamed_answers_skip_reasoning_only_where_the_model_allows_it(
        env: None, model: str, effort: str) -> None:
    _, _, stream = await _streamed(["Yes, we repair roofs. ", "Anything else?"], model=model)
    assert stream.call_args.kwargs["reasoning_effort"] == effort


async def test_a_sentence_that_fails_the_checks_stops_her_and_the_answer_is_a_miss(
        env: None) -> None:
    reply, spoken, _ = await _streamed(
        ["Yes, we repair roofs. ", "We guarantee a 50% discount. ", "Call us anytime."])
    assert spoken == ["<bridge>", "Yes, we repair roofs."]  # the made-up discount: never said
    assert reply is None  # the turn logic answers with "a good question for our team"


async def test_a_price_no_approved_pricing_document_states_is_never_spoken(env: None) -> None:
    """Plan 2.6: once the client has approved pricing documents, a price only comes from
    them -- one from any other document stops her, and the turn is a miss (the team quotes)."""
    reply, spoken, _ = await _streamed(
        ["Yes, we repair roofs. ", "A repair is $200. ", "Anything else?"], has_pricing=True)
    assert spoken == ["<bridge>", "Yes, we repair roofs."]
    assert reply is None


async def test_a_price_from_an_approved_pricing_document_is_spoken(env: None) -> None:
    reply, spoken, _ = await _streamed(
        ["Yes, we repair roofs. ", "A repair is $200. ", "Anything else?"],
        has_pricing=True, category="pricing")
    assert spoken == ["<bridge>", "Yes, we repair roofs.", "A repair is $200."]
    assert reply == "Yes, we repair roofs. A repair is $200. Anything else?"


@pytest.mark.parametrize("pieces", [["NO_ANSWER_", "FOUND. Sorry."], ["BOOK_A_TIME. "]])
async def test_the_models_signals_are_never_spoken(env: None, pieces: list[str]) -> None:
    reply, spoken, _ = await _streamed(pieces, can_book=True)
    assert spoken == ["<bridge>"]
    assert reply in (None, "BOOK_A_TIME")


async def test_a_calls_ai_setting_replaces_the_tenants_for_the_answer(env: None) -> None:
    """The calls' own AI (Claude, server setting) answers; the tenant's chatbot setting is
    never loaded for it."""
    from api.llm.config_repository import LLMConfig
    from api.llm.provider import Completion

    generate = AsyncMock(return_value=Completion(text="Yes, we do.", model="claude-haiku-5-5",
                                                 input_tokens=1, output_tokens=1))
    provider = SimpleNamespace(generate=generate, aclose=AsyncMock())
    chosen: list[LLMConfig] = []

    def factory(config: LLMConfig) -> SimpleNamespace:
        chosen.append(config)
        return provider

    calls = LLMConfig(provider="anthropic", model="claude-haiku-5-5", api_key="x",
                      embedding_model="emb")
    chunk = SimpleNamespace(chunk_id="c1", content="We repair roofs.")
    tenant = AsyncMock()
    with (
        patch("api.voice_agent.agent.get_llm_config", tenant),
        patch("api.voice_agent.agent.retrieve_hybrid", AsyncMock(
            return_value=SimpleNamespace(chunks=[chunk]))),
        patch("api.voice_agent.agent.provider_for", side_effect=factory),
    ):
        reply = await answer_from_knowledge(object(), object(), "do you fix roofs?", [],  # type: ignore[arg-type]
                                            llm_config=calls)
    assert reply == "Yes, we do."
    tenant.assert_not_awaited()
    assert chosen == [calls] and generate.await_args.kwargs["model"] == "claude-haiku-5-5"



async def test_the_model_knows_her_name_and_the_business() -> None:
    """Live 2026-11-16: she opened "Rebecca here" but told the caller "I don't have a personal
    name". The calling agent now tells the model who she is."""
    _, generate = await _answer_with("Sure.", assistant="Rebecca, the AI assistant at Acme Roofing")
    system = generate.call_args.args[0][0].content
    assert system.startswith("You are Rebecca, the AI assistant at Acme Roofing")
    assert "never say you have no name" in system
    _, plain = await _answer_with("Sure.")  # the website's "Call us" agent: unchanged
    assert "You are Rebecca" not in plain.call_args.args[0][0].content


async def test_a_broad_question_gets_a_short_summary_not_a_miss() -> None:
    """Live 2026-11-16: "Is there anything else I should know about Roof Engine?" -> "That's a
    good question for our team"."""
    _, generate = await _answer_with("Sure.")
    system = generate.call_args.args[0][0].content
    assert "broad question" in system and "most useful points" in system



async def test_the_model_is_told_not_to_end_every_answer_with_a_question() -> None:
    """Owner, 2026-11-16: "Is there anything else you'd like to know?" after every answer."""
    _, generate = await _answer_with("Sure.")
    system = generate.call_args.args[0][0].content
    assert "Do not end your answer with a question" in system



async def test_the_model_starts_with_the_answer_not_a_filler_word() -> None:
    """Owner, 2026-11-16: "Sure..." before "No, we don't do that" sounded wrong."""
    _, generate = await _answer_with("Sure.")
    system = generate.call_args.args[0][0].content
    assert "Begin with the answer itself" in system


async def test_a_question_the_context_covers_in_other_words_is_answered_not_handed_off(
        ) -> None:
    """Live call 2026-11-19: "gaining leads using meta ads" was handed to the expert though the
    retrieved FAQ answered "Do you run Facebook and Instagram ads?" (replayed: 3 of 5 runs
    missed; with this rule 5 of 5 answered, and questions the KB can't answer still hand off)."""
    _, generate = await _answer_with("Sure.")
    system = generate.call_args.args[0][0].content
    assert "even in part or in other words" in system
    assert "Only if the context says nothing about what they asked" in system
    assert "don't hand the question to our team or their call" in system



_HANDOFF = ("That's a great question about insurance claims. I believe our marketing expert "
            "will be more precise in answering that.")


async def test_a_question_she_cannot_answer_gets_her_own_contextual_hand_off() -> None:
    """Owner, 2026-11-16: "That's a great question, I believe our marketing expert will be more
    precise in answering that" -- worded for THIS question, not the same line every time."""
    from api.voice_agent.agent import MissReply

    reply, generate = await _answer_with(f"NO_ANSWER_FOUND | {_HANDOFF}", handoff=True)
    assert isinstance(reply, MissReply) and reply == _HANDOFF
    system = generate.call_args.args[0][0].content
    assert "NO_ANSWER_FOUND |" in system and "marketing expert" in system


@pytest.mark.parametrize("handoff_text", [
    "I'll book you a call with our marketing expert tomorrow.",  # a promise / booking offer
    "Our marketing expert can schedule that with you.",  # a word form: "schedule"
    "Our marketing expert charges $500 for that.",  # a price the knowledge base doesn't state
    "That's a great question.",  # doesn't hand off to anyone
    "",  # nothing after the sentinel
])
async def test_a_hand_off_that_breaks_the_rules_falls_back_to_the_code(handoff_text: str) -> None:
    reply, _ = await _answer_with(f"NO_ANSWER_FOUND | {handoff_text}", handoff=True)
    assert reply is None  # the turn logic says one of its own lines instead


async def test_without_hand_offs_a_miss_is_still_none() -> None:
    """The website's "Call us" agent: unchanged."""
    reply, _ = await _answer_with(f"NO_ANSWER_FOUND | {_HANDOFF}")
    assert reply is None


# -- An answer ends when it has answered (owner, 2026-11-20) -----------------------------------
# Live call 2026-11-20: answers ended "Would you like to set up a time to talk with our team
# about it?" and "Our marketing expert can walk you through how this would work for your area."
# The call is offered once their questions are done -- an answer never pushes it.


@pytest.mark.parametrize("sentence", [
    "Would you like to set up a time to talk with our team about it?",
    "Our marketing expert can walk you through how this would work for your area.",
    "Our marketing expert can help you decide which mix fits your business.",
    "I'd be happy to book a call with our team for you.",
    "Shall I schedule a quick call?"])
def test_a_sentence_that_pushes_a_call_is_dropped(sentence: str) -> None:
    from api.voice_agent.agent import without_call_pushes

    assert without_call_pushes(f"Google Ads reach searching homeowners. {sentence}") == (
        "Google Ads reach searching homeowners.")


@pytest.mark.parametrize("sentence", [
    "Campaigns can drive calls, form submissions, or visits to a landing page.",
    "Homeowners can book inspections straight from the ad.",
    "Our team sets up the tracking for every campaign."])
def test_ordinary_answers_are_kept(sentence: str) -> None:
    from api.voice_agent.agent import without_call_pushes

    assert without_call_pushes(sentence) == sentence


async def test_a_streamed_answer_never_says_the_push_and_never_repeats_itself() -> None:
    reply, spoken, _ = await _streamed([
        "We repair roofs for $200. ", "Our marketing expert can walk you through it. ",
        "It takes a week."])
    assert "marketing expert" not in " ".join(spoken) and "marketing expert" not in (reply or "")
    assert reply == "We repair roofs for $200. It takes a week."


def test_the_prompt_says_an_answer_ends_without_offering_a_call() -> None:
    from api.voice_agent.agent import _VOICE_SYSTEM_PROMPT

    assert "never end an answer by offering a call" in _VOICE_SYSTEM_PROMPT


def test_a_how_exactly_question_gets_one_example_not_the_same_answer_again() -> None:
    """Owner, 2026-12-02: "how exactly will you help me get more leads?" got the feature list a
    second time. Replayed live: with this rule, 4 of 4 answers walked through one homeowner."""
    from api.voice_agent.agent import _VOICE_SYSTEM_PROMPT

    assert "don't repeat what you said before" in _VOICE_SYSTEM_PROMPT
    assert "one short example" in _VOICE_SYSTEM_PROMPT
    assert "never as a real customer" in _VOICE_SYSTEM_PROMPT


def test_what_can_you_tell_me_gets_an_overview_and_what_they_want_to_know() -> None:
    """Dinesh's call 2026-12-10: "What information can you give me before that?" was handed to
    the specialist -- owner: a short overview of the services, then what they'd like to know."""
    from api.voice_agent.agent import _VOICE_SYSTEM_PROMPT

    assert "what information you can give them" in _VOICE_SYSTEM_PROMPT
    assert "which part they would like to hear more about" in _VOICE_SYSTEM_PROMPT


def test_she_may_still_describe_what_she_can_do() -> None:
    from api.voice_agent.agent import without_call_pushes

    line = "I can explain how booking inspections works with Roof Engine."
    assert without_call_pushes(line) == line


# -- Live 2026-11-28 (HomeOwners): "our marketing expert" on a homeowner's roofing call, and
# "The context I have doesn't say whether same-day service is available" said aloud.


async def test_the_hand_off_names_this_chatbots_own_expert() -> None:
    from api.voice_agent.agent import MissReply

    _, generate = await _answer_with("Sure.", expert="roofing specialist")
    system = generate.call_args.args[0][0].content
    assert "roofing specialist" in system and "marketing expert" not in system
    handoff = ("That's a great question about gutters. Our roofing pro will be able to answer "
               "it more precisely.")
    reply, _ = await _answer_with(f"NO_ANSWER_FOUND | {handoff}", handoff=True,
                                  expert="roofing pro")
    assert isinstance(reply, MissReply) and reply == handoff


async def test_she_never_talks_about_her_context() -> None:
    _, generate = await _answer_with("Sure.")
    assert "Never mention the context" in generate.call_args.args[0][0].content
    reply, _ = await _answer_with(
        "The context I have doesn't say whether same-day service is available.")
    assert reply is None  # a miss: the turn logic hands it to the expert in its own words


async def test_a_streamed_answer_stops_before_a_sentence_about_its_context() -> None:
    reply, spoken, _ = await _streamed([
        "Thanks, Sandhya. ",
        "The context I have doesn't say whether same-day service is available. ",
        "Our marketing expert will know."])
    assert reply is None
    assert not any("context" in line for line in spoken)


async def test_the_teams_coaching_shapes_her_answers_and_openings_never_the_rules(
        env: None) -> None:
    """Owner, 2026-12-18: the team's notes on earlier calls guide her next calls; they come
    after her rules and never outrank them (facts still only from the Context)."""
    coaching = "- Mention the free inspection earlier."
    _, generate = await _answer_with("Sure.", coaching=coaching)
    system = generate.call_args.args[0][0].content
    assert "Coaching from the team" in system and "free inspection earlier" in system
    assert "never override" in system
    assert system.index("free inspection earlier") < system.index("Context:")
    _, plain = await _answer_with("Sure.")
    assert "Coaching from the team" not in plain.call_args.args[0][0].content
    _, lines = await _lines_with("LINE: Thanks for your message.\nQUESTION: " + _Q,
                                 coaching=coaching)
    assert "free inspection earlier" in lines.await_args.args[0][0].content


# -- Live 2026-12-22 (Roof Engine): "I'm sorry, I can't book calls or confirm times on this line.
# You can use the booking form on the Roof Engine page" -- she books calls herself. And her
# answers ran 60 words: too long to listen to.

_DENIAL = ("I'm sorry, I can't book calls or confirm times on this line. You can use the booking "
           "form on the Roof Engine page to pick a time that works for you.")


async def test_the_calling_agent_never_says_she_cannot_book() -> None:
    from api.voice_agent.agent import BOOK_A_TIME

    reply, generate = await _answer_with(_DENIAL, handoff=True)
    assert reply == BOOK_A_TIME  # the booking flow answers instead
    assert "never say you can't book" in generate.call_args.args[0][0].content
    # The website's "Call us" agent has no booking flow: the form is its real answer.
    reply, generate = await _answer_with(_DENIAL)
    assert reply == _DENIAL
    assert "never say you can't book" not in generate.call_args.args[0][0].content


async def test_a_streamed_call_never_speaks_that_she_cannot_book() -> None:
    from api.voice_agent.agent import BOOK_A_TIME

    reply, spoken, _ = await _streamed([_DENIAL[:60], _DENIAL[60:]], handoff=True)
    assert reply == BOOK_A_TIME and spoken == ["<bridge>"]


@pytest.mark.parametrize("line", [
    "Homeowners can book an inspection from the landing page.",
    "The landing page has a booking form that goes to your calendar.",
    "We can't guarantee a number of leads.",
    "You can send ads to a landing page where homeowners book a time.",
    "You can add a booking form to your page.",
    "The AI Sales Assistant books inspections on your calendar."])
async def test_what_the_service_does_is_not_mistaken_for_it(line: str) -> None:
    reply, _ = await _answer_with(line, handoff=True)
    assert reply != "BOOK_A_TIME"


def test_answers_are_short_enough_to_listen_to() -> None:
    from api.voice_agent.agent import _VOICE_SYSTEM_PROMPT

    assert "at most 25 words" in _VOICE_SYSTEM_PROMPT
    assert "prices only when they ask" in _VOICE_SYSTEM_PROMPT


async def test_she_never_reads_her_own_planning_aloud() -> None:
    """Replayed 2026-12-22 with the live model, before it reached a caller."""
    plan = ("The caller asks how exactly we help get leads. Walk through one example, in 2 or 3 "
            "short sentences, at most 45 words. ")
    answer = "A homeowner sees your ad. Your team gets their details."
    reply, _ = await _answer_with(plan + answer, handoff=True)
    assert reply == answer
    for thought in ("This question asks how the service works, so I'll walk through an example. ",
                    "This is a how-it-works question, so I'll walk through an example. ",
                    "This is a request for an overview, so I'll give a short one. ",
                    "Wait, I need to follow the rules: I must never ask for a day. ",
                    "So I should just say the booking is coming up. "):
        assert (await _answer_with(thought + answer, handoff=True))[0] == answer
    whole = "I'll walk you through an example: a homeowner clicks your ad and books."
    assert (await _answer_with(whole, handoff=True))[0] == whole  # the answer itself is kept
    refused = "I can't confirm a specific date from here, but I can help you book a call."
    assert (await _answer_with(refused, handoff=True))[0] == "BOOK_A_TIME"
    reply, spoken, _ = await _streamed([plan, answer], handoff=True)
    assert reply == answer and spoken == ["<bridge>", "A homeowner sees your ad."]
