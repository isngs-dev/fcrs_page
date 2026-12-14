"""Which audio stream is a call's live one (live 2026-12-14: Telnyx opened a second stream
mid-call; it started the call over and nothing the caller said was answered). Streams of one
call can land on either API instance, so this is shared in Redis; keys carry the tenant.
Redis down -> this process's own memory, said in the logs (an infrastructure fallback)."""
from __future__ import annotations

from typing import Any

from common.logging import get_logger

_log = get_logger(__name__)
_TTL = 2 * 3600  # longer than any call
_local: dict[str, int] = {}


def _key(tenant_id: str, call_id: str, what: str) -> str:
    return f"tenant:{tenant_id}:call:{call_id}:{what}"


def _fallback(exc: Exception) -> None:
    _log.warning("call stream state kept in memory", extra={
        "event": "call_streams_redis_down", "reason": type(exc).__name__})


async def _incr(redis: Any, key: str) -> int:
    if redis is not None:
        try:
            value = int(await redis.incr(key))
            await redis.expire(key, _TTL)
            return value
        except Exception as exc:  # noqa: BLE001 -- Redis down: this process's memory
            _fallback(exc)
    _local[key] = _local.get(key, 0) + 1
    return _local[key]


async def _get(redis: Any, key: str) -> int:
    if redis is not None:
        try:
            value = await redis.get(key)
            return int(value) if value is not None else 0
        except Exception as exc:  # noqa: BLE001 -- Redis down: this process's memory
            _fallback(exc)
    return _local.get(key, 0)


async def claim(redis: Any, tenant_id: str, call_id: str) -> int:
    """A stream connected: its number (the newest is the live one)."""
    return await _incr(redis, _key(tenant_id, call_id, "stream"))


async def is_live(redis: Any, tenant_id: str, call_id: str, number: int) -> bool:
    """False once a newer stream took the call over: this one ends quietly, no hang-up."""
    return await _get(redis, _key(tenant_id, call_id, "stream")) <= number


async def mark_opening_said(redis: Any, tenant_id: str, call_id: str) -> None:
    await _incr(redis, _key(tenant_id, call_id, "opened"))


async def opening_said(redis: Any, tenant_id: str, call_id: str) -> bool:
    return await _get(redis, _key(tenant_id, call_id, "opened")) > 0
