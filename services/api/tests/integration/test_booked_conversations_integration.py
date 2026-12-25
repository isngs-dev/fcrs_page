"""Owner, 2026-12-25: the "Calls booked" box opens the conversations it counts, so the list's
``booked`` filter must return exactly as many as the box says (real SQL, both sides)."""
from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from common.auth import AuthClaims, Role
from common.db import Database

from api.analytics.repository import get_analytics_overview
from api.conversation_store.repository import list_conversations

pytestmark = pytest.mark.integration

_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")
_DEV_DB_URL = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_URL_DIRECT")
if not _TEST_DB_URL:
    pytest.skip("TEST_DATABASE_URL not set — skipping integration tests", allow_module_level=True)
if _DEV_DB_URL and _TEST_DB_URL == _DEV_DB_URL:
    pytest.skip("TEST_DATABASE_URL equals the dev database — refusing.", allow_module_level=True)

_T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
async def env() -> Any:
    assert _TEST_DB_URL is not None
    db = await Database.connect(_TEST_DB_URL, min_size=1, max_size=2, statement_cache_size=0)
    a, b = f"t-{uuid4().hex[:10]}", f"t-{uuid4().hex[:10]}"
    for tid in (a, b):
        await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", tid)
        await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                         "VALUES ($1, $1, $1, true, $1)", tid)
    yield {"db": db, "a": a, "b": b}
    for table in ("schedule_events", "messages", "conversations"):
        await db.execute(f"DELETE FROM {table} WHERE tenant_id = ANY($1::text[])", [a, b])  # noqa: S608
    await db.execute("DELETE FROM tenants WHERE id = ANY($1::text[])", [a, b])
    await db.execute("DELETE FROM client_accounts WHERE id = ANY($1::text[])", [a, b])
    await db.close()


async def _chat(db: Database, tenant: str, visitor: str, *, offered: bool = True, days: int = 0) -> str:
    cid, at = uuid4().hex, _T0 + timedelta(days=days)
    await db.execute("INSERT INTO conversations (tenant_id, conversation_id, visitor_id, "
                     "started_at) VALUES ($1, $2, $3, $4)", tenant, cid, visitor, at)
    await db.execute("INSERT INTO messages (message_id, tenant_id, conversation_id, role, content, "
                     "action, created_at) VALUES ($1, $2, $3, 'bot', 'hi', $4, $5)",
                     uuid4().hex, tenant, cid, "schedule_cta" if offered else None, at)
    return cid


async def _booking(db: Database, tenant: str, visitor: str, hour: int, status: str = "booked") -> None:
    at = _T0 + timedelta(hours=hour)
    await db.execute("INSERT INTO schedule_events (tenant_id, event_id, visitor_id, email, name, "
                     "starts_at, ends_at, timezone, status, consent) "
                     "VALUES ($1, $2, $3, 'x@example.com', 'X', $4, $5, 'UTC', $6, '{}'::jsonb)",
                     tenant, uuid4().hex, visitor, at, at + timedelta(minutes=30), status)


async def test_booked_filter_lists_exactly_the_calls_booked_count(env: dict[str, Any]) -> None:
    db, a, b = env["db"], env["a"], env["b"]
    booked = await _chat(db, a, "v-booked")
    await _booking(db, a, "v-booked", 1)
    await _chat(db, a, "v-booked", days=-60)  # same visitor, outside the window
    await _chat(db, a, "v-not-offered", offered=False)
    await _booking(db, a, "v-not-offered", 2)
    await _chat(db, a, "v-cancelled")
    await _booking(db, a, "v-cancelled", 3, status="cancelled")
    await _chat(db, a, "v-elsewhere")  # booked with another client only
    await _booking(db, b, "v-elsewhere", 4)
    theirs = await _chat(db, b, "v-elsewhere")

    window = (_T0 - timedelta(days=1), _T0 + timedelta(days=1))
    for tenant, expected in ((a, booked), (b, theirs)):
        claims = AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)
        rows, total = await list_conversations(
            db, claims, booked=True, started_from=window[0], started_to=window[1])
        overview = await get_analytics_overview(
            db, claims, window_from=window[0], window_to=window[1])
        assert [r.conversation_id for r in rows] == [expected]
        assert total == overview.schedule_conversions == 1
