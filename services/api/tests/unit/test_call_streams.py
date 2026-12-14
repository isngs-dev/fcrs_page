"""Live 2026-12-14: Telnyx opened a second audio stream mid-call, it started the call over
(a second opening, the caller's words taken as a hello) and nothing they said was answered.
Which stream is a call's live one, and whether the opening was said, is shared (Redis)."""
from __future__ import annotations

from typing import Any

import pytest

from api.call_agent import streams


class _Redis:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    async def incr(self, key: str) -> int:
        self.data[key] = int(self.data.get(key, 0)) + 1
        return int(self.data[key])

    async def expire(self, key: str, seconds: int) -> None:
        return None

    async def get(self, key: str) -> Any:
        value = self.data.get(key)
        return None if value is None else str(value).encode()

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.data[key] = value


class _Down:
    async def incr(self, key: str) -> int:
        raise ConnectionError("redis down")

    expire = get = set = incr  # type: ignore[assignment]


@pytest.mark.parametrize("redis", [_Redis(), None, _Down()], ids=["redis", "none", "down"])
async def test_the_newest_stream_is_the_live_one_and_knows_the_opening_was_said(
        redis: Any) -> None:
    call = f"call-{id(redis)}"
    first = await streams.claim(redis, "t-a", call)
    assert await streams.is_live(redis, "t-a", call, first)
    assert not await streams.opening_said(redis, "t-a", call)
    await streams.mark_opening_said(redis, "t-a", call)

    second = await streams.claim(redis, "t-a", call)
    assert second == first + 1
    assert await streams.is_live(redis, "t-a", call, second)
    assert not await streams.is_live(redis, "t-a", call, first)  # replaced: no hang-up
    assert await streams.opening_said(redis, "t-a", call)

    # Another tenant's call with the same id is its own: keys carry the tenant.
    assert await streams.claim(redis, "t-b", call) == 1
    assert not await streams.opening_said(redis, "t-b", call)
