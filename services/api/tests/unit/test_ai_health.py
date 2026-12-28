"""Out of AI credits (live 2026-12-26: Rebecca hung up on every question): calls wait until
the AI answers again, and the platform's alert addresses get one email a day per outage."""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from common.auth import AuthClaims, Role
from common.cache import InMemoryCache

from api.agents import ai_health
from api.agents.executors import DeferTask, ExecutorResult
from api.call_agent import executor
from api.llm.config_repository import LLMConfig
from api.llm.provider import LLMError

_NO_CREDITS = "Error code: 429 - You have no credits remaining. Add credits to continue."


def _claims(tenant: str) -> AuthClaims:
    return AuthClaims(subject="system:agents", role=Role.CLIENT_ADMIN, tenant_id=tenant)


def _upstream(message: str) -> LLMError:
    error = LLMError("LLM request failed.")
    error.__cause__ = RuntimeError(message)
    return error


class _Provider:
    def __init__(self, world: _World, config: LLMConfig) -> None:
        self._world, self._config = world, config

    async def _answer(self, op: str) -> None:
        self._world.asked.append((self._config.api_key, op))
        error = self._world.broken.get((self._config.api_key, op))
        if error is not None:
            raise error

    async def generate(self, *_: Any, **__: Any) -> None:
        await self._answer("generate")

    async def embed(self, *_: Any, **__: Any) -> None:
        await self._answer("embed")

    async def aclose(self) -> None:
        self._world.closed += 1


class _World:
    """Tenants a and b share one key; c has its own."""

    def __init__(self) -> None:
        self.keys = {"a": "shared", "b": "shared", "c": "own"}
        self.broken: dict[tuple[str, str], Exception] = {}
        self.asked: list[tuple[str, str]] = []
        self.closed = 0
        self.sent: list[Any] = []
        self.smtp_error: Exception | None = None
        self.dialled: list[str | None] = []

    async def fetch(self, _sql: str, *_: Any) -> list[dict[str, str]]:
        return [{"id": t, "name": f"Client {t.upper()}"} for t in self.keys]

    async def get_llm_config(self, _db: Any, claims: AuthClaims) -> LLMConfig | None:
        key = self.keys.get(str(claims.tenant_id))
        return key and LLMConfig(  # type: ignore[return-value]
            provider="openai", model="m", api_key=key, embedding_model="e")

    async def calls_llm(self, _db: Any, _claims: AuthClaims) -> None:
        return None

    async def send(self, _claims: AuthClaims, message: Any) -> None:
        if self.smtp_error is not None:
            raise self.smtp_error
        self.sent.append(message)

    async def place_call(self, _db: Any, claims: AuthClaims, *_: Any) -> ExecutorResult:
        self.dialled.append(claims.tenant_id)
        return ExecutorResult(status="pending")


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    w = _World()
    monkeypatch.setattr(ai_health, "get_llm_config", w.get_llm_config)
    monkeypatch.setattr(ai_health, "calls_llm", w.calls_llm)
    monkeypatch.setattr(ai_health, "provider_for", lambda config: _Provider(w, config))
    monkeypatch.setattr(ai_health, "platform_email_config", lambda: SimpleNamespace())
    monkeypatch.setattr(ai_health, "notification_provider_for", lambda *_a, **_k: w)
    monkeypatch.setattr(executor, "place_call", w.place_call)
    return w


async def _dial(w: _World, tenant: str) -> Any:
    return await executor.place_call_if_ai_answers(
        w, _claims(tenant), SimpleNamespace(), "run")  # type: ignore[arg-type]


async def _check(w: _World, cache: InMemoryCache, to: str | None = "ops@x.test") -> list[str]:
    return await ai_health.check_credits(w, cache, recipients=to)  # type: ignore[arg-type]


async def test_a_call_is_placed_when_the_ai_answers(world: _World) -> None:
    assert (await _dial(world, "a")).status == "pending"
    assert world.dialled == ["a"] and world.closed == 1


@pytest.mark.parametrize("op", ["generate", "embed"])
async def test_no_call_is_placed_while_the_ai_is_down_and_only_for_that_client(
        world: _World, op: str) -> None:
    world.broken[("shared", op)] = _upstream(_NO_CREDITS)
    with pytest.raises(DeferTask) as defer:  # waits, without using up one of its tries
        await _dial(world, "a")
    assert (defer.value.code, defer.value.delay) == ("AI_UNAVAILABLE", timedelta(minutes=10))
    await _dial(world, "c")
    assert world.dialled == ["c"]
    assert world.closed == 2

    world.broken.clear()  # credits added: the next try dials, nothing to switch back on
    await _dial(world, "a")
    assert world.dialled == ["c", "a"]


async def test_an_ai_that_never_replies_also_holds_the_call(
        world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.broken[("shared", "generate")] = TimeoutError()
    with pytest.raises(DeferTask):
        await _dial(world, "a")


async def test_the_dispatcher_uses_the_guarded_call() -> None:
    from api.agents import executors

    assert executors.get_executor("call") is executor.place_call_if_ai_answers


async def test_one_email_names_every_client_out_of_credits(world: _World) -> None:
    world.broken[("shared", "generate")] = _upstream(_NO_CREDITS)
    cache = InMemoryCache()
    assert await _check(world, cache, "ops@x.test, boss@x.test") == ["Client A", "Client B"]
    assert [m.recipient for m in world.sent] == ["ops@x.test", "boss@x.test"]
    body = world.sent[0].body
    assert "Client A" in body and "Client B" in body and "Client C" not in body
    assert "no credits remaining" in body
    assert world.asked.count(("shared", "generate")) == 1  # a shared key is asked once

    await _check(world, cache)
    assert len(world.sent) == 2  # still out: not emailed again

    world.broken[("own", "embed")] = _upstream("credit balance is too low")
    await _check(world, cache)
    assert "Client C" in world.sent[-1].body  # another client ran out: told

    world.broken.clear()
    assert await _check(world, cache) == []
    world.broken[("own", "generate")] = _upstream("insufficient_quota")
    await _check(world, cache)
    assert len(world.sent) == 4  # fixed, then out again: a new email


async def test_ollama_out_of_credits_is_told_too(world: _World) -> None:
    # Its exact words, live 2026-12-28 (FCRS and Franchise Engine).
    world.broken[("own", "generate")] = _upstream(
        "Error code: 402 - Add usage credits or subscribe and save up to 66%")
    assert await _check(world, InMemoryCache()) == ["Client C"]


async def test_a_passing_error_is_not_a_credits_alert(world: _World) -> None:
    world.broken[("shared", "generate")] = _upstream("Error code: 429 - Rate limit reached")
    world.broken[("own", "generate")] = TimeoutError()
    assert await _check(world, InMemoryCache()) == []
    assert world.sent == []


async def test_an_email_that_failed_is_tried_again_next_time(world: _World) -> None:
    world.broken[("shared", "generate")] = _upstream(_NO_CREDITS)
    cache = InMemoryCache()
    world.smtp_error = OSError("smtp down")
    await _check(world, cache)
    world.smtp_error = None
    await _check(world, cache)
    assert len(world.sent) == 1


async def test_no_alert_address_is_said_out_loud(
        world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    errors: list[str] = []
    monkeypatch.setattr(ai_health._log, "error", lambda msg, **_: errors.append(msg))
    world.broken[("shared", "generate")] = _upstream(_NO_CREDITS)
    assert await _check(world, InMemoryCache(), None) == ["Client A", "Client B"]
    assert errors and world.sent == []
