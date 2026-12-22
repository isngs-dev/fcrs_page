"""Plan 1.2/1.3 on a REAL migrated Postgres: per-client qualification questions, answers
mapped to a configured choice. No score and no hot-lead alert (owner, 2026-12-22). Tenant
isolation throughout."""
from __future__ import annotations

import os
from typing import Any
from uuid import uuid4

import pytest
from common.auth import AuthClaims, Role
from common.db import Database

from api.call_agent import repository as call_repo
from api.contacts.repository import create_contact
from api.qualification import repository as qrepo
from api.qualification import service
from api.qualification.questions import DEFAULT_CONFIG, QualConfig

pytestmark = pytest.mark.integration

_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")
_DEV_DB_URL = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_URL_DIRECT")
if not _TEST_DB_URL:
    pytest.skip("TEST_DATABASE_URL not set — skipping integration tests", allow_module_level=True)
if _DEV_DB_URL and _TEST_DB_URL == _DEV_DB_URL:
    pytest.skip("TEST_DATABASE_URL equals the dev database — refusing.", allow_module_level=True)

@pytest.fixture
async def env() -> Any:
    assert _TEST_DB_URL is not None
    db = await Database.connect(_TEST_DB_URL, min_size=1, max_size=3, statement_cache_size=0)
    tenants = []
    for _ in range(2):
        tid = f"t-{uuid4().hex[:10]}"
        await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", tid)
        await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                         "VALUES ($1, $1, $1, true, $1)", tid)
        tenants.append(tid)
    claims = [AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=t) for t in tenants]
    contacts = [await create_contact(db, c, account_id=None, lead_id=None, name="Mike Ross",
                                     email=f"mike{i}@example.com", phone="+17865550123",
                                     consent={}) for i, c in enumerate(claims)]
    yield {"db": db, "a": claims[0], "b": claims[1], "ca": contacts[0], "cb": contacts[1]}
    await db.close()


def _picks(choice: str) -> Any:
    """A stand-in for the model: always picks ``choice``, and remembers what it was shown."""
    seen: list[tuple[str, list[str]]] = []

    async def classify(text: str, labels: list[str]) -> str:
        seen.append((text, labels))
        return choice
    classify.seen = seen  # type: ignore[attr-defined]
    return classify


async def _alert_to(db: Database, claims: AuthClaims, emails: list[str]) -> None:
    await call_repo.upsert_call_config(db, claims, auth_token=uuid4().hex, values={
        "enabled": True, "plivo_auth_id": "MAXXXXXXXXXXXXXXXXXX", "from_number": "+17865550000",
        "transfer_number": None, "company_name": "Acme Roofing Marketing",
        "voice": "Polly.Joanna-Neural", "voice_model": None, "voicemail_policy": "hangup",
        "voicemail_message": None, "max_call_seconds": 300, "max_concurrent_calls": 2,
        "recording_enabled": True, "missed_call_alert_emails": emails})


async def test_a_client_without_settings_gets_the_roofing_set_and_saves_its_own(
    env: dict[str, Any],
) -> None:
    db, a, b = env["db"], env["a"], env["b"]
    assert await qrepo.get_config(db, a) == DEFAULT_CONFIG
    mine = QualConfig.model_validate({
        **DEFAULT_CONFIG.model_dump(),
        "questions": [{"key": "area", "ask": "Do you work in Florida?", "category": "fit",
                       "choices": [{"label": "yes", "points": 100},
                                   {"label": "no", "points": 0}]}]})
    await qrepo.save_config(db, a, mine)
    assert await qrepo.get_config(db, a) == mine
    assert await qrepo.get_config(db, b) == DEFAULT_CONFIG  # another client's is untouched


async def test_an_answer_is_mapped_to_a_choice_and_saved(env: dict[str, Any]) -> None:
    db, a, ca = env["db"], env["a"], env["ca"]
    classify = _picks("in 1 to 3 months")
    picked = await service.record_answer(db, a, ca, "start", "probably after the holidays",
                                         channel="call", classify=classify)
    assert picked == "in 1 to 3 months"
    text, labels = classify.seen[0]
    assert text == ("Question: When would you like to get started?\n"
                    "Answer: probably after the holidays")
    assert labels == ["this month", "in 1 to 3 months", "later", "unclear"]
    record = await qrepo.get_record(db, a, ca)
    assert record.answers["start"]["choice"] == "in 1 to 3 months"
    assert record.answers["start"]["heard"] == "probably after the holidays"
    assert record.answers["start"]["channel"] == "call"


async def test_the_best_answers_never_score_a_lead_or_alert_the_team(env: dict[str, Any]) -> None:
    """Owner, 2026-12-22: every lead counts the same -- no score, no "hot lead" email."""
    db, a, b, ca, cb = env["db"], env["a"], env["b"], env["ca"], env["cb"]
    await _alert_to(db, a, ["sales@example.com"])
    best = {q.key: max(q.choices, key=lambda c: c.points).label for q in DEFAULT_CONFIG.questions}
    for key, choice in best.items():
        await service.record_answer(db, a, ca, key, choice, channel="call",
                                    classify=_picks(choice))
    assert (await qrepo.get_record(db, a, ca)).chosen == best
    assert await db.fetchval("SELECT score FROM contact_qualifications WHERE tenant_id = $1 "
                             "AND contact_id = $2", a.tenant_id, ca) is None
    assert await db.fetchval("SELECT count(*) FROM notification_jobs WHERE tenant_id = $1",
                             a.tenant_id) == 0
    assert (await qrepo.get_record(db, b, cb)).answers == {}  # another client's is untouched


async def test_an_unclear_answer_or_an_unknown_question_is_not_saved(env: dict[str, Any]) -> None:
    db, a, ca = env["db"], env["a"], env["ca"]
    assert await service.record_answer(db, a, ca, "start", "hmm", channel="call",
                                       classify=_picks("unclear")) is None
    assert await service.record_answer(db, a, ca, "no_such_key", "yes", channel="call",
                                       classify=_picks("yes")) is None
    assert (await qrepo.get_record(db, a, ca)).answers == {}


async def test_erasing_a_contacts_agent_data_erases_their_answers(env: dict[str, Any]) -> None:
    from api.agents.data_rights import erase_agent_data, export_agent_data

    db, a, ca = env["db"], env["a"], env["ca"]
    await service.record_answer(db, a, ca, "start", "this month", channel="call",
                                classify=_picks("this month"))
    exported = await export_agent_data(db, a, ca)
    assert exported["qualification"]["answers"]["start"]["choice"] == "this month"
    await erase_agent_data(db, a, ca)
    assert (await qrepo.get_record(db, a, ca)).answers == {}
