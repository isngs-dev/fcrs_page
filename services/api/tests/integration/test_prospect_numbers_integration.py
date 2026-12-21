"""Owner, 2026-12-21: a visitor who never gave a name is "Prospect-N" in Conversations --
N counts the chatbot's unnamed visitors in the order they first chatted. Checks the real SQL
(the route tests use a stub database)."""
from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from common.auth import AuthClaims, Role
from common.db import Database

from api.conversation_store.repository import prospect_numbers
from api.leads.repository import get_named_visitor_ids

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
    for table in ("leads", "conversations"):
        await db.execute(f"DELETE FROM {table} WHERE tenant_id = ANY($1::text[])", [a, b])  # noqa: S608
    await db.execute("DELETE FROM tenants WHERE id = ANY($1::text[])", [a, b])
    await db.execute("DELETE FROM client_accounts WHERE id = ANY($1::text[])", [a, b])
    await db.close()


async def _chat(db: Database, tenant: str, visitor: str, hours: int) -> None:
    await db.execute("INSERT INTO conversations (tenant_id, conversation_id, visitor_id, "
                     "started_at) VALUES ($1, $2, $3, $4)",
                     tenant, uuid4().hex, visitor, _T0 + timedelta(hours=hours))


async def _lead(db: Database, tenant: str, visitor: str, name: str | None) -> None:
    await db.execute("INSERT INTO leads (tenant_id, lead_id, visitor_id, name, consent) "
                     "VALUES ($1, $2, $3, $4, '{}'::jsonb)", tenant, uuid4().hex, visitor, name)


async def test_unnamed_visitors_are_numbered_by_first_chat_per_chatbot(env: dict[str, Any]) -> None:
    db, a, b = env["db"], env["a"], env["b"]
    await _chat(db, a, "v-first", 0)
    await _chat(db, a, "v-jane", 1)
    await _chat(db, a, "v-second", 2)
    await _chat(db, a, "v-first", 3)  # a later chat keeps the visitor's number
    await _chat(db, a, "v-blank", 4)
    await _lead(db, a, "v-jane", "Jane Doe")
    await _lead(db, a, "v-blank", "  ")  # a blank name is no name
    await _chat(db, b, "v-other", -5)  # another chatbot's earlier visitor never counts here
    await _lead(db, b, "v-second", "Named Elsewhere")  # nor does its lead name ours

    claims = AuthClaims(subject="admin-a", role=Role.CLIENT_ADMIN, tenant_id=a)
    named = await get_named_visitor_ids(db, claims)
    assert named == ["v-jane"]
    numbers = await prospect_numbers(db, claims, ["v-first", "v-second", "v-blank", "v-jane"],
                                     named=named)
    assert numbers == {"v-first": 1, "v-second": 2, "v-blank": 3}

    other = AuthClaims(subject="admin-b", role=Role.CLIENT_ADMIN, tenant_id=b)
    assert await prospect_numbers(db, other, ["v-other", "v-first"],
                                  named=await get_named_visitor_ids(db, other)) == {"v-other": 1}
