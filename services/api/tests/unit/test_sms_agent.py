"""Rebecca's texts (owner, 2026-12-15): the Telnyx sender and the text's fixed parts."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from api.agents.executors import TransientExecutorError
from api.sms_agent import text as sms_text
from api.sms_agent.provider import SmsDeliveryError, SmsOptedOutError, TelnyxSms


def _sms(status: int, body: dict[str, Any]) -> tuple[TelnyxSms, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body)

    return TelnyxSms("KEY-test", transport=httpx.MockTransport(handler)), seen


async def test_telnyx_send_posts_the_message_and_returns_its_id() -> None:
    sms, seen = _sms(200, {"data": {"id": "msg-1"}})
    sent = await sms.send(from_e164="+17865550000", to_e164="+919812345678", text="Hi there")
    assert sent.provider_message_id == "msg-1"
    [request] = seen
    assert str(request.url) == "https://api.telnyx.com/v2/messages"
    assert request.headers["Authorization"] == "Bearer KEY-test"
    assert json.loads(request.content) == {"from": "+17865550000", "to": "+919812345678",
                                           "text": "Hi there"}


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_telnyx_busy_or_down_is_retried(status: int) -> None:
    sms, _ = _sms(status, {"errors": [{"code": "x"}]})
    with pytest.raises(TransientExecutorError):
        await sms.send(from_e164="+1", to_e164="+2", text="t")


async def test_a_number_that_replied_stop_is_never_retried() -> None:
    sms, _ = _sms(400, {"errors": [{"code": "40300", "title": "Blocked due to STOP message"}]})
    with pytest.raises(SmsOptedOutError):
        await sms.send(from_e164="+1", to_e164="+2", text="t")


async def test_any_other_refusal_fails_loudly_with_its_status() -> None:
    sms, _ = _sms(422, {"errors": [{"code": "40310", "title": "Invalid 'to' address"}]})
    with pytest.raises(SmsDeliveryError) as exc:
        await sms.send(from_e164="+1", to_e164="+2", text="t")
    assert exc.value.code == "TELNYX_SMS_422"


async def test_unreachable_telnyx_is_retried() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    sms = TelnyxSms("KEY", transport=httpx.MockTransport(handler))
    with pytest.raises(TransientExecutorError):
        await sms.send(from_e164="+1", to_e164="+2", text="t")


# -- The fixed parts around the AI-written text --------------------------------------------


def test_every_text_names_the_business_and_ends_with_how_to_opt_out() -> None:
    out = sms_text.finish("Hi Jane, thanks for the chat just now!", company="Acme Roofing")
    assert out == "Acme Roofing: Hi Jane, thanks for the chat just now! Reply STOP to opt out."
    named = sms_text.finish("Hi Jane, it's Rebecca from Acme Roofing.", company="Acme Roofing")
    assert named == "Hi Jane, it's Rebecca from Acme Roofing. Reply STOP to opt out."


def test_the_models_own_opt_out_line_and_line_breaks_are_not_doubled() -> None:
    out = sms_text.finish("Hi Jane from Acme,\n\nsee you soon.\nReply STOP to opt out",
                          company="Acme")
    assert out == "Hi Jane from Acme, see you soon. Reply STOP to opt out."


def test_a_long_text_is_cut_at_a_word_and_keeps_the_opt_out() -> None:
    out = sms_text.finish("Acme " + "word " * 200, company="Acme")
    assert len(out) <= sms_text.MAX_CHARS
    assert out.endswith("... Reply STOP to opt out.")
    assert "wor..." not in out


async def test_compose_without_an_ai_provider_fails_loudly(monkeypatch: pytest.MonkeyPatch
                                                           ) -> None:
    from common.auth import AuthClaims, Role
    from common.errors import ValidationError

    async def no_llm(db: Any, claims: Any) -> None:
        return None

    monkeypatch.setattr(sms_text, "get_llm_config", no_llm)
    claims = AuthClaims(subject="s", role=Role.CLIENT_ADMIN, tenant_id="t-1")
    with pytest.raises(ValidationError) as exc:
        await sms_text.compose(None, claims, brief="b", first_name="Jane",  # type: ignore[arg-type]
                               company="Acme", facts={})
    assert exc.value.code == "SMS_NO_LLM"


async def test_compose_gives_the_model_the_facts_and_finishes_its_text(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from common.auth import AuthClaims, Role

    seen: dict[str, Any] = {}

    class _Llm:
        model = "m"

    class _Provider:
        async def generate(self, messages: list[Any], **kw: Any) -> Any:
            seen["messages"] = messages
            seen["kw"] = kw

            class _Done:
                text = "Hi Jane, sorry we missed you! Book here: https://cal.example/acme"
            return _Done()

        async def aclose(self) -> None:
            seen["closed"] = True

    async def llm(db: Any, claims: Any) -> _Llm:
        return _Llm()

    monkeypatch.setattr(sms_text, "get_llm_config", llm)
    monkeypatch.setattr(sms_text, "provider_for", lambda config: _Provider())
    claims = AuthClaims(subject="s", role=Role.CLIENT_ADMIN, tenant_id="t-1")
    out = await sms_text.compose(None, claims, brief="She couldn't reach them.",  # type: ignore[arg-type]
                                 first_name="Jane", company="Acme",
                                 facts={"booking_link": "https://cal.example/acme"})
    assert out == ("Acme: Hi Jane, sorry we missed you! Book here: https://cal.example/acme "
                   "Reply STOP to opt out.")
    system, user = seen["messages"]
    assert "Acme" in system.content and "She couldn't reach them." in system.content
    assert "https://cal.example/acme" in user.content and "Jane" in user.content
    assert seen["closed"]


async def test_an_offer_the_facts_dont_state_is_never_texted(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from common.auth import AuthClaims, Role
    from common.errors import ValidationError

    class _Provider:
        async def generate(self, messages: list[Any], **kw: Any) -> Any:
            return SimpleNamespace(text="Hi Jane, get 20% off your new website!")

        async def aclose(self) -> None:
            return None

    async def llm(db: Any, claims: Any) -> Any:
        return SimpleNamespace(model="m")

    monkeypatch.setattr(sms_text, "get_llm_config", llm)
    monkeypatch.setattr(sms_text, "provider_for", lambda config: _Provider())
    claims = AuthClaims(subject="s", role=Role.CLIENT_ADMIN, tenant_id="t-1")

    async def write(services: str) -> str:
        return await sms_text.compose(None, claims, brief="b", first_name="Jane",  # type: ignore[arg-type]
                                      company="Acme", facts={"our_services": services})

    with pytest.raises(ValidationError) as exc:
        await write("We build websites.")
    assert exc.value.code == "SMS_UNSTATED_OFFER"
    assert "20% off" in await write("New websites are 20% off.")


# -- Plain characters only: one curly quote would make the whole text UCS-2 (70 chars a
# part), so a 306-char text would bill as 5 parts instead of 2 (owner, 2026-12-16).

def test_curly_quotes_dashes_and_emoji_become_plain_characters() -> None:
    out = sms_text.finish("Hi José, it’s Rebecca — “thanks”… "
                          "see you at 3 pm \U0001F44B [link] €5", company="Acme")
    assert out == ("Acme: Hi José, it's Rebecca - \"thanks\"... see you at 3 pm (link) "
                   "EUR5 Reply STOP to opt out.")
    assert all(ch in sms_text.GSM_BASIC for ch in out)


def test_a_business_name_with_fancy_characters_is_made_plain_too() -> None:
    out = sms_text.finish("Thanks for your time.", company="Smith’s Roofing ™")
    assert out.startswith("Smith's Roofing TM: Thanks")
    assert all(ch in sms_text.GSM_BASIC for ch in out)


def test_a_long_fancy_text_still_fits_two_parts() -> None:
    out = sms_text.finish("Acme — “great” " * 60, company="Acme")
    assert len(out) <= sms_text.MAX_CHARS and all(ch in sms_text.GSM_BASIC for ch in out)
