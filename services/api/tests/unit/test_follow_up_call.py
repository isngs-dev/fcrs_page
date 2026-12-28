"""What the second call opens with (live 2026-12-28): a decision is only followed up when an
earlier call was a real conversation; and "I don't remember" is met with a reminder."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from common.auth import AuthClaims, Role

from api.agents.planner import SECOND_CALL_INTENT
from api.call_agent import repository as repo
from api.call_agent import script, service

CLAIMS = AuthClaims(subject="system", role=Role.CLIENT_ADMIN, tenant_id="a")
FORM = [{"kind": "need", "text": "service: Residential Roofing"}]


def _returns(value: Any) -> Any:
    async def fake(*_a: Any, **_k: Any) -> Any:
        return value
    return fake


@pytest.mark.parametrize("spoke", [True, False])
async def test_the_second_call_follows_up_only_on_a_real_conversation(
        monkeypatch: pytest.MonkeyPatch, spoke: bool) -> None:
    written: dict[str, Any] = {}

    async def dial(*args: Any) -> str:
        written.update(args[-1])
        return "dialled"

    config = SimpleNamespace(from_number="+12025550100", max_concurrent_calls=1, voice_model=None,
                             ask_company=False, expert_title="expert")
    contact = SimpleNamespace(name="Jay Doe", lead_id="l", email="j@example.com")
    monkeypatch.setattr(service, "require_ready", _returns(config))
    monkeypatch.setattr(service, "_contact_phone", _returns("+12025550123"))
    monkeypatch.setattr(service, "get_contact", _returns(contact))
    monkeypatch.setattr(service, "get_upcoming_for_contact", _returns(None))
    monkeypatch.setattr(service, "india_route", lambda *_a: False)
    monkeypatch.setattr(service.telnyx, "enabled_for", lambda *_a: True)
    monkeypatch.setattr(service.repo, "create_session", _returns("call-1"))
    monkeypatch.setattr(service.repo, "spoke_before", _returns(spoke))
    monkeypatch.setattr(service, "_opening_lines", _returns(
        ("Thanks for reaching out about your roof.", "What's going on with it?")))
    monkeypatch.setattr(service.memory, "items", _returns(FORM))
    monkeypatch.setattr(service.script, "form_details",
                        lambda _items: {"service": "Residential Roofing"})
    monkeypatch.setattr(service.qualification, "get_config",
                        _returns(SimpleNamespace(questions=[])))
    monkeypatch.setattr(service.qualification, "get_record",
                        _returns(SimpleNamespace(answers={})))
    monkeypatch.setattr(service, "_dial", dial)
    task = SimpleNamespace(contact_id="c", task_id="t", plan_id="p", goal="book_meeting",
                           intent=SECOND_CALL_INTENT)
    await service.place_call(None, CLAIMS, task, "run")  # type: ignore[arg-type]
    if spoke:
        assert written["question"] == script.FOLLOW_UP_QUESTION
        assert "Residential Roofing" in written["hook"]
    else:  # nothing was discussed: opened like a first call
        assert written["question"].endswith("What's going on with it?")
        assert written["hook"] == "Thanks for reaching out about your roof."


class _Db:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def fetchval(self, sql: str, *args: Any) -> Any:
        self.calls.append((sql, args))
        return None


async def test_an_earlier_conversation_is_looked_up_for_this_tenant_only() -> None:
    db = _Db()
    assert await repo.spoke_before(db, CLAIMS, "c") is False  # type: ignore[arg-type]
    sql, args = db.calls[0]
    assert "tenant_id = $1" in sql and args == ("a", "c")


async def test_i_dont_remember_gets_a_reminder_not_thanks(
        monkeypatch: pytest.MonkeyPatch) -> None:
    saved: dict[str, Any] = {}

    async def update(*_a: Any, **fields: Any) -> None:
        saved.update(fields)

    config = SimpleNamespace(voice="v", company_name="iSN Roofing", recording_enabled=False,
                             max_call_seconds=600, expert_title="expert", transfer_number=None)
    monkeypatch.setattr(service.repo, "get_call_config", _returns(config))
    monkeypatch.setattr(service.repo, "update_session", update)
    monkeypatch.setattr(service, "get_contact_timezone", _returns("America/New_York"))
    monkeypatch.setattr(service.memory, "items", _returns(FORM))
    monkeypatch.setattr(service.script, "form_details",
                        lambda _items: {"service": "Residential Roofing"})
    monkeypatch.setattr(service, "call_url", lambda *_a: "https://x.test/turn")
    state = script.CallState(stage="discovery", first_name="Jay",
                             qual_todo=[["urgency", "Is anything leaking right now?"]],
                             history=[["user", "Yeah. Go ahead."],
                                      ["assistant", f"Great. {script.FOLLOW_UP_QUESTION}"]])
    session = SimpleNamespace(call_id="k", session=state.to_json(), amd_result="human",
                              contact_id="c", outcome=None, direction="outbound", task_id=None,
                              recording_consent=False, provider_call_uuid=None,
                              recording_id=None, answered_at=datetime.now(UTC),
                              to_e164="+12025550123", from_e164="+12025550100")
    result = await service.handle_turn(
        None, CLAIMS, session,  # type: ignore[arg-type]
        "I don't remember what you're talking about.")
    said = service.spoken_text(result.xml)
    assert "iSN Roofing" in said and "Residential Roofing" in said and "helpful" not in said
    assert saved["session"]["stage"] == "discovery"  # what they say next is their need
    assert saved["session"]["qual_todo"]  # the question she still needs is kept
