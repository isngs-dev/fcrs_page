"""Is the AI answering? (live 2026-12-26: the OpenAI account ran out of credits, so Rebecca
hung up on every caller's first question and nobody knew.)

- ``require_ai``: asked right before a call is dialled. No answer -> the call waits.
- ``check_credits``: every 15 minutes (Beat). Out of credits -> one email a day to
  ``PLATFORM_ALERT_EMAILS`` until it is fixed.

Both ask the AI itself, so nothing has to be switched back on after credits are added.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta

from common.auth import AuthClaims, Role
from common.cache import Cache
from common.db import Database
from common.logging import get_logger

from api.agents.executors import DeferTask
from api.call_agent.realtime import calls_llm
from api.config import get_api_settings
from api.llm.config_repository import LLMConfig, get_llm_config, list_llm_tenants_system
from api.llm.factory import provider_for
from api.llm.provider import ChatMessage, LLMError
from api.notifications.providers import Notification, notification_provider_for
from api.notifications.tasks import platform_email_config

_log = get_logger(__name__)

PROBE_SECONDS = 20
RETRY = timedelta(minutes=10)
_ALERT_KEY = "platform:ai_credits_alert"  # platform-wide: no tenant's data is behind it
_ALERT_TTL = 24 * 3600
# OpenAI's (two wordings + its code), Anthropic's, and 402 Payment Required (Ollama).
# Not every 429: a rate limit passes.
_NO_CREDITS = ("insufficient_quota", "no credits remaining", "exceeded your current quota",
               "credit balance is too low", "error code: 402")


async def _probe(config: LLMConfig) -> None:
    """The smallest answer and knowledge search. Raises ``LLMError``/``TimeoutError``."""
    provider = provider_for(config)
    try:
        async with asyncio.timeout(PROBE_SECONDS):
            await provider.generate([ChatMessage(role="user", content="Reply with OK.")],
                                    model=config.model, max_tokens=16, reasoning_effort="low")
            if config.embedding_model:
                await provider.embed(["ok"], model=config.embedding_model)
    finally:
        await provider.aclose()


async def require_ai(db: Database, claims: AuthClaims) -> None:
    """``DeferTask`` (no try used up) while this tenant's calls have no working AI."""
    config = await calls_llm(db, claims) or await get_llm_config(db, claims)
    if config is None:  # never set up: the call itself reports that
        return
    try:
        await _probe(config)
    except (LLMError, TimeoutError) as exc:
        _log.warning("call held: the AI is not answering", extra={
            "event": "call_held_ai_unavailable", "reason": type(exc).__name__})
        raise DeferTask("AI_UNAVAILABLE", RETRY) from exc


async def _credits_error(config: LLMConfig) -> str | None:
    """The provider's own words when the account is out of credits, else ``None``."""
    try:
        await _probe(config)
    except (LLMError, TimeoutError) as exc:
        said = str(exc.__cause__ or "")
        if any(words in said.lower() for words in _NO_CREDITS):
            return said[:300]
    return None


async def check_credits(db: Database, cache: Cache, *, recipients: str | None) -> list[str]:
    """The clients whose AI account is out of credits, after telling ``recipients``
    (comma-separated) once a day, or sooner when another client is affected."""
    clients: dict[LLMConfig, set[str]] = {}  # clients sharing an account are asked once
    for row in await list_llm_tenants_system(db):
        claims = AuthClaims(subject="system:ai_health", role=Role.CLIENT_ADMIN,
                            tenant_id=str(row["id"]))
        for config in (await get_llm_config(db, claims), await calls_llm(db, claims)):
            if config is not None:
                clients.setdefault(config, set()).add(str(row["name"]))
    said = await asyncio.gather(*(_credits_error(config) for config in clients))
    out = {config: words for config, words in zip(clients, said, strict=True) if words}
    affected = sorted({name for config in out for name in clients[config]})

    told = await cache.get(_ALERT_KEY)
    if not affected:
        if told is not None:
            await cache.delete(_ALERT_KEY)
        return []
    _log.error("AI account out of credits", extra={"event": "ai_out_of_credits"})
    if told is not None and set(affected) <= set(told.split("\n")):
        return affected
    if await _email(recipients, affected, sorted(set(out.values()))):
        await cache.set(_ALERT_KEY, "\n".join(affected), _ALERT_TTL)
    return affected


async def _email(recipients: str | None, affected: list[str], reasons: list[str]) -> bool:
    to = [address.strip() for address in (recipients or "").split(",") if address.strip()]
    sender = platform_email_config()
    if not to or sender is None:
        _log.error("AI credits alert not sent: PLATFORM_ALERT_EMAILS or PLATFORM_SMTP_* not set",
                   extra={"event": "ai_credits_alert_not_configured"})
        return False
    provider = notification_provider_for(
        sender, timeout=get_api_settings().notification_smtp_timeout_seconds)
    body = "\n".join([
        "Hi,", "",
        "The AI account has run out of credits, so the chatbot and Rebecca can't answer.", "",
        "Clients affected:", *(f"- {name}" for name in affected), "",
        "Rebecca's outgoing calls are on hold and start again by themselves within about "
        "10 minutes of credits being added. Chats, incoming calls and AI-written emails keep "
        "failing until then.", "",
        "What the AI provider said:", *reasons, "",
        "You'll get this email once a day until it is fixed."])
    sent = False
    for address in to:
        try:
            await provider.send(
                AuthClaims(subject="system:ai_health", role=Role.PLATFORM_ADMIN, tenant_id=None),
                Notification(channel="email", recipient=address, body=body,
                             subject="Action needed: AI credits have run out"))
            sent = True
        except Exception as exc:  # noqa: BLE001 -- the other addresses still get theirs
            _log.error("AI credits alert not sent", extra={
                "event": "ai_credits_alert_failed", "reason": type(exc).__name__})
    return sent
