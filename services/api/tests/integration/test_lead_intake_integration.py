"""A10 lead intake on a REAL migrated Postgres, over HTTP: landing-page forms, Meta
notification e-mails forwarded from Gmail, the Meta Lead Ads webhook (Graph API
faked). Leads, contacts, consents, plans, the outbox and the queue are real."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from common.auth import AuthClaims, Role
from common.cache import InMemoryCache
from common.db import Database
from httpx import ASGITransport, AsyncClient

from api.agents import dispatch, memory
from api.agents.executors import TransientExecutorError
from api.agents.repository import AgentSettings, upsert_agent_settings
from api.auth.tokens import create_access_token
from api.config import get_api_settings
from api.intake import meta
from api.intake.routes import sign_intake

pytestmark = pytest.mark.integration

_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")
_DEV_DB_URL = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_URL_DIRECT")
if not _TEST_DB_URL:
    pytest.skip("TEST_DATABASE_URL not set — skipping integration tests", allow_module_level=True)
if _DEV_DB_URL and _TEST_DB_URL == _DEV_DB_URL:
    pytest.skip("TEST_DATABASE_URL equals the dev database — refusing.", allow_module_level=True)

_JWT = "x" * 48
_APP_SECRET = uuid4().hex  # per-run Meta app value for signing the fake webhooks
_VERIFY = uuid4().hex
_ENV = {
    "DEPLOYMENT_MODE": "saas", "DATABASE_URL": "postgres://stub-host:5432/appdb",
    "REDIS_URL": "redis://stub-host:6379", "JWT_SECRET": _JWT,
    "SECRET_ENCRYPTION_KEY": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    "SERVICE_NAME": "api", "LOG_LEVEL": "WARNING", "COOKIE_SECURE": "false",
    "EMAIL_LINK_SECRET": "l" * 40, "PUBLIC_API_BASE_URL": "https://api.example.com",
    "META_APP_SECRET": _APP_SECRET, "META_VERIFY_TOKEN": _VERIFY,
}
_CALL_WORDING = ("I agree that Acme Roofing may call me at this number, including with an AI "
                 "assistant and automated technology. Not a condition of purchase.")


class _Redis:
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        return None

    async def incr(self, key: str) -> int:
        return 1

    async def expire(self, key: str, seconds: int) -> bool:
        return True

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class _Graph:
    def __init__(self) -> None:
        self.fail_next = 0
        self.fields = {"full_name": "Meta Person", "email": "meta@example.com",
                       "phone_number": "+14155550100"}

    async def fetch_lead(self, leadgen_id: str, page_token: str) -> dict[str, str]:
        if self.fail_next:
            self.fail_next -= 1
            raise TransientExecutorError("Meta HTTP 503")
        return {**self.fields, "form": "form-77"}


@pytest.fixture
async def env(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict[str, Any]]:
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    from common.settings import get_settings

    get_settings.cache_clear()
    get_api_settings.cache_clear()
    assert _TEST_DB_URL is not None
    db = await Database.connect(_TEST_DB_URL, min_size=1, max_size=5, statement_cache_size=0)
    await db.execute(
        "TRUNCATE lead_intake_events, tenant_lead_intake_configs, meta_page_routes, agent_events, "
        "outreach_tasks, outreach_plans, outreach_campaigns, agent_tool_calls, agent_runs, "
        "contact_consents, suppression_list, agent_settings, audit_chain_heads, audit_events")
    await db.execute("UPDATE platform_flags SET value = 'false' WHERE key = 'outreach_paused'")
    monkeypatch.setattr("api.leads.routes.sync_lead", MagicMock())
    monkeypatch.setattr("api.leads.routes.classify_lead_email", MagicMock())
    graph = _Graph()
    monkeypatch.setattr(meta, "graph_client", graph)
    tenants = []
    for _ in range(2):
        tid = f"t-{uuid4().hex[:10]}"
        await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", tid)
        await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                         "VALUES ($1, $1, $1, true, $1)", tid)
        await upsert_agent_settings(db, _claims(tid), AgentSettings(
            enabled_channels=("call", "email"), inbound_auto_enabled=True,
            physical_address="1 Main St"))
        tenants.append(tid)
    from api.app import create_app

    app = create_app()
    app.state.db, app.state.redis, app.state.cache = db, _Redis(), InMemoryCache()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield {"db": db, "client": client, "graph": graph, "a": tenants[0], "b": tenants[1]}
    await db.close()
    get_settings.cache_clear()
    get_api_settings.cache_clear()


def _claims(tenant: str) -> AuthClaims:
    return AuthClaims(subject="admin", role=Role.CLIENT_ADMIN, tenant_id=tenant)


def _cookie(tenant: str, role: Role = Role.CLIENT_ADMIN) -> dict[str, str]:
    token, _ = create_access_token(AuthClaims(subject="u", role=role, tenant_id=tenant),
                                   secret=_JWT, ttl_seconds=300)
    return {"access_token": token}


async def _form(env: dict[str, Any], tenant: str, **fields: str) -> Any:
    return await env["client"].post(f"/public/intake/forms/{sign_intake(tenant, 'form')}",
                                    json=fields)


async def _config(env: dict[str, Any], tenant: str, **body: Any) -> Any:
    return await env["client"].put("/admin/intake/config", cookies=_cookie(tenant), json=body)


def _notification(*, sender: str = "notification@facebookmail.com",
                  msg_id: str | None = None, subject: str = "New lead: Spring check-ups",
                  body: str | None = None) -> str:
    text = body or ("You have a new lead!\n\nFull name: Jane Doe\nEmail: jane@example.com\n"
                    "Phone number: (202) 555-0123\nWhat service do you need?: Flat roof\n")
    return "\r\n".join([
        f"From: Facebook <{sender}>", "To: rebecca@acme.com", f"Subject: {subject}",
        f"Message-ID: {msg_id or f'<{uuid4().hex}@facebookmail.com>'}",
        "Content-Type: text/plain; charset=utf-8", "", text, ""])


async def _parse(env: dict[str, Any], tenant: str, raw: str, *, dkim: str) -> Any:
    return await env["client"].post(f"/public/intake/email/{sign_intake(tenant, 'email')}",
                                    data={"email": raw, "SPF": "pass", "dkim": dkim})


async def test_form_lead_gets_email_consent_a_plan_and_the_usual_lead_steps(
    env: dict[str, Any],
) -> None:
    db, a = env["db"], env["a"]
    r = await _form(env, a, name="Jane Doe", email="Jane@Example.com", phone="(202) 555-0123",
                    call_consent="yes", submission_id="s-1", form="Roof quote",
                    **{"What service do you need?": "Flat roof repair"})
    assert r.status_code == 200 and r.json() == {"status": "accepted"}
    await dispatch.dispatch_events(db, limit=10)

    lead = await db.fetchrow("SELECT lead_id, source, email FROM leads WHERE tenant_id = $1", a)
    assert lead is not None and (lead["source"], lead["email"]) == ("web_form", "jane@example.com")
    contact = await db.fetchrow("SELECT contact_id, timezone FROM contacts WHERE lead_id = $1",
                                lead["lead_id"])
    assert contact is not None and contact["timezone"] == "America/New_York"  # from 202
    consents = await db.fetch("SELECT channel, basis, source FROM contact_consents "
                              "WHERE contact_id = $1", contact["contact_id"])
    # A phone + "yes" without the client's saved call wording is NOT call consent (I3).
    assert [tuple(c) for c in consents] == [("email", "express_consent", "form")]
    channels = [r["channel"] for r in await db.fetch(
        "SELECT channel FROM outreach_tasks WHERE tenant_id = $1 ORDER BY step_index", a)]
    assert channels and set(channels) == {"email"}
    answers = await db.fetchval("SELECT payload FROM lead_activities WHERE lead_id = $1 "
                                "AND type = 'intake_form_answers'", lead["lead_id"])
    assert answers["answers"] == {"What service do you need?": "Flat roof repair"}
    remembered = await memory.items(db, _claims(a), contact["contact_id"])  # A11 M4
    assert [i["text"] for i in remembered] == ["What service do you need?: Flat roof repair"]
    assert await db.fetchval("SELECT count(*) FROM notification_events WHERE tenant_id = $1 "
                             "AND kind = 'lead_captured'", a) == 1


async def test_call_consent_needs_the_clients_saved_wording(env: dict[str, Any]) -> None:
    db, a = env["db"], env["a"]
    assert (await _config(env, a, call_consent_wording=_CALL_WORDING)).status_code == 200
    await _form(env, a, name="Ana Ruiz", email="ana@example.com", phone="(415) 555-0100",
                consent_to_call="on", submission_id="s-2")
    await dispatch.dispatch_events(db, limit=10)
    call = await db.fetchrow("SELECT basis, source, wording FROM contact_consents "
                             "WHERE tenant_id = $1 AND channel = 'call'", a)
    assert call is not None and tuple(call) == ("express_written_consent", "form", _CALL_WORDING)
    channels = {r["channel"] for r in await db.fetch(
        "SELECT channel FROM outreach_tasks WHERE tenant_id = $1", a)}
    assert channels == {"email", "call"}


async def test_a_form_that_asks_for_a_call_is_rung_right_away(env: dict[str, Any]) -> None:
    db, a = env["db"], env["a"]
    await upsert_agent_settings(db, _claims(a), AgentSettings(  # any hour: the test is about speed
        enabled_channels=("call", "email"), inbound_auto_enabled=True,
        physical_address="1 Main St", call_window_start=time(0, 0), call_window_end=time(23, 59)))
    assert (await _config(env, a, call_consent_wording=_CALL_WORDING)).status_code == 200
    await _form(env, a, name="Ana Ruiz", email="ana@example.com", phone="(415) 555-0100",
                consent_to_call="on", submission_id="s-9", form="Roof quote")
    await dispatch.dispatch_events(db, limit=10)
    tasks = await db.fetch("SELECT channel, scheduled_at, intent FROM outreach_tasks "
                           "WHERE tenant_id = $1 ORDER BY step_index", a)
    assert [t["channel"] for t in tasks] == ["call", "email", "email", "call", "email"]  # plan 1.4
    assert tasks[0]["scheduled_at"] <= datetime.now(UTC)  # due now: the next dispatch dials
    assert "just filled in" in tasks[0]["intent"]
    assert await db.fetchval("SELECT count(*) FROM outreach_tasks WHERE tenant_id = $1",
                             env["b"]) == 0  # only the form's own tenant


async def test_duplicates_never_make_a_second_lead_or_plan(env: dict[str, Any]) -> None:
    db, a = env["db"], env["a"]
    first = await _form(env, a, name="Jane Doe", email="jane@example.com", submission_id="s-3")
    again = await _form(env, a, name="Jane Doe", email="jane@example.com", submission_id="s-3")
    assert (first.json()["status"], again.json()["status"]) == ("accepted", "duplicate")
    await dispatch.dispatch_events(db, limit=10)
    other_form = await _form(env, a, email="JANE@example.com", submission_id="s-4",
                             form="Gutter quote")
    assert other_form.json()["status"] == "accepted"
    await dispatch.dispatch_events(db, limit=10)
    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1", a) == 1
    assert await db.fetchval("SELECT count(*) FROM outreach_plans WHERE tenant_id = $1 "
                             "AND status = 'active'", a) == 1
    assert await db.fetchval("SELECT count(*) FROM lead_activities WHERE tenant_id = $1 "
                             "AND type = 'intake_form_answers'", a) == 2
    assert await db.fetchval("SELECT reason FROM lead_intake_events WHERE tenant_id = $1 "
                             "AND external_id = 's-4'", a) == "EXISTING_LEAD"


async def test_a_known_person_filling_the_form_again_keeps_the_name_they_typed(
        env: dict[str, Any]) -> None:
    """Live 2026-11-19: the form matched their earlier lead, and the name they typed was
    dropped -- Rebecca could neither use nor confirm it. The newest name wins (as _adopt)."""
    db, a = env["db"], env["a"]
    await _form(env, a, name="J", email="jane@example.com", submission_id="s-5")
    await dispatch.dispatch_events(db, limit=10)
    again = await _form(env, a, name="Jane Doe", email="jane@example.com", submission_id="s-6")
    assert again.json()["status"] == "accepted"
    await dispatch.dispatch_events(db, limit=10)
    assert [r["name"] for r in await db.fetch(
        "SELECT name FROM contacts WHERE tenant_id = $1", a)] == ["Jane Doe"]
    nameless = await _form(env, a, email="jane@example.com", submission_id="s-7")
    assert nameless.json()["status"] == "accepted"  # no name on the form: the name stays
    assert await db.fetchval("SELECT name FROM contacts WHERE tenant_id = $1", a) == "Jane Doe"
    assert await db.fetchval("SELECT count(*) FROM contacts WHERE tenant_id = $1",
                             env["b"]) == 0  # only the form's own tenant


async def test_unusable_leads_go_to_the_queue_for_a_person(env: dict[str, Any]) -> None:
    db, client, a = env["db"], env["client"], env["a"]
    r = await _form(env, a, name="No Contact", form="Roof quote")
    assert r.json() == {"status": "rejected"}
    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1", a) == 0
    queue = (await client.get("/admin/intake/events", cookies=_cookie(a))).json()
    assert [(e["status"], e["reason"]) for e in queue] == [("rejected", "NO_CONTACT_DETAILS")]
    assert queue[0]["fields"]["values"] == {"name": "No Contact"}
    assert (await client.get("/admin/intake/events",
                             cookies=_cookie(a, Role.CLIENT_AGENT))).status_code == 403
    intake_id = queue[0]["intake_id"]
    assert (await client.post(f"/admin/intake/events/{intake_id}:resolve",
                              cookies=_cookie(a))).status_code == 200
    assert (await client.get("/admin/intake/events", cookies=_cookie(a))).json() == []


async def test_meta_notification_emails_forwarded_from_gmail(env: dict[str, Any]) -> None:
    db, client, a = env["db"], env["client"], env["a"]
    msg_id = f"<{uuid4().hex}@facebookmail.com>"
    raw = _notification(msg_id=msg_id)
    ok = await _parse(env, a, raw, dkim="{@facebookmail.com : pass}")
    again = await _parse(env, a, raw, dkim="{@facebookmail.com : pass}")
    assert (ok.json()["status"], again.json()["status"]) == ("accepted", "duplicate")
    lead = await db.fetchrow("SELECT source, name, phone FROM leads WHERE tenant_id = $1", a)
    assert lead is not None and lead["source"] == "meta_email" and lead["name"] == "Jane Doe"

    forged = await _parse(env, a, _notification(), dkim="{@facebookmail.com : fail}")
    spoofed = await _parse(env, a, _notification(sender="leads@attacker.io"),
                           dkim="{@attacker.io : pass}")
    assert forged.json()["status"] == spoofed.json()["status"] == "rejected"
    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1", a) == 1

    gmail = await _parse(env, a, _notification(
        sender="forwarding-noreply@google.com",
        subject="(#987654321) Gmail Forwarding Confirmation - Receive Mail from rebecca@acme.com",
        body="Please confirm."), dkim="{@google.com : pass}")
    assert gmail.json()["status"] == "notice"
    queue = (await client.get("/admin/intake/events", cookies=_cookie(a))).json()
    notice = next(e for e in queue if e["status"] == "notice")
    assert notice["fields"]["code"] == "987654321"
    assert {e["reason"] for e in queue} >= {"UNTRUSTED_SENDER", "GMAIL_FORWARDING_CONFIRMATION"}


def _signed(body: dict[str, Any]) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body).encode()
    digest = hmac.new(_APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return raw, {"X-Hub-Signature-256": f"sha256={digest}", "Content-Type": "application/json"}


def _leadgen(page: str, leadgen: str) -> dict[str, Any]:
    return {"object": "page", "entry": [{"id": page, "changes": [{"field": "leadgen", "value": {
        "leadgen_id": leadgen, "page_id": page, "form_id": "form-77"}}]}]}


async def test_meta_lead_ads_webhook_fetches_with_retry(env: dict[str, Any]) -> None:
    db, client, graph, a, b = env["db"], env["client"], env["graph"], env["a"], env["b"]
    challenge = await client.get("/public/intake/meta", params={
        "hub.mode": "subscribe", "hub.verify_token": _VERIFY, "hub.challenge": "c-123"})
    assert challenge.status_code == 200 and challenge.text == "c-123"
    assert (await client.get("/public/intake/meta", params={
        "hub.mode": "subscribe", "hub.verify_token": "wrong",
        "hub.challenge": "x"})).status_code == 403

    assert (await _config(env, a, meta_page_id="111", meta_page_token=uuid4().hex)
            ).status_code == 200
    taken = await _config(env, b, meta_page_id="111")
    assert taken.status_code == 409 and taken.json()["error_code"] == "PAGE_IN_USE"

    raw, headers = _signed(_leadgen("111", "lg-1"))
    bad = await client.post("/public/intake/meta", content=raw, headers={
        **headers, "X-Hub-Signature-256": "sha256=" + "0" * 64})
    assert bad.status_code == 401
    unknown_raw, unknown_headers = _signed(_leadgen("999", "lg-x"))
    assert (await client.post("/public/intake/meta", content=unknown_raw,
                              headers=unknown_headers)).json() == {"queued": 0}

    graph.fail_next = 1
    assert (await client.post("/public/intake/meta", content=raw, headers=headers)
            ).json() == {"queued": 1}
    assert (await client.post("/public/intake/meta", content=raw, headers=headers)
            ).json() == {"queued": 0}  # Meta redelivers: once
    assert (await dispatch.dispatch_events(db, limit=10))["retried"] == 1
    await db.execute("UPDATE agent_events SET available_at = now() WHERE status = 'pending'")
    await dispatch.dispatch_events(db, limit=10)
    lead = await db.fetchrow("SELECT source, email FROM leads WHERE tenant_id = $1", a)
    assert lead is not None and tuple(lead) == ("meta_api", "meta@example.com")
    assert await db.fetchval("SELECT status FROM lead_intake_events WHERE tenant_id = $1 "
                             "AND source = 'meta_api'", a) == "accepted"


async def test_tokens_are_tenant_bound(env: dict[str, Any]) -> None:
    db, client, a, b = env["db"], env["client"], env["a"], env["b"]
    await _form(env, b, email="bee@example.com", submission_id="s-b")
    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1", a) == 0
    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1", b) == 1
    form_as_email = sign_intake(a, "email")  # a token for another purpose is not a form token
    assert (await client.post(f"/public/intake/forms/{form_as_email}",
                              json={"email": "x@y.com"})).status_code == 404
    assert (await client.post("/public/intake/forms/forged.token",
                              json={"email": "x@y.com"})).status_code == 404
    config = (await client.get("/admin/intake/config", cookies=_cookie(a))).json()
    assert config["form_url"].startswith("https://api.example.com/public/intake/forms/")
    assert config["meta_webhook_url"] == "https://api.example.com/public/intake/meta"
    assert "meta_page_token" not in config


# -- A call booked on the client's own form (roofengine, 2026-11-06) ------------------------


def _site_email(*, when: str, zone: str = "America/New_York", consent: str = "Yes") -> str:
    """The site's own "new contact form" email to its inbox, forwarded by Gmail."""
    return _notification(
        sender="noreply@isngs.com", subject="New contact form submission",
        body=("New contact form submission\n\nName: Sam Lee\nCompany Name: Lee Roofing\n"
              "Email: sam@leeroofing.com\nPhone Number: (415) 555-0100\n"
              "Required Service: Google Ads (PPC)\nMessage: Need more inspection leads\n"
              f"Call consent: {consent}\nBooking Date: {when[:10]}\n"
              f"Booking Time: {when[11:]}\nTime zone: {zone}\n"))


async def test_a_call_booked_on_the_form_is_recorded_and_the_lead_is_rung(
        env: dict[str, Any]) -> None:
    db, a, b = env["db"], env["a"], env["b"]
    await upsert_agent_settings(db, _claims(a), AgentSettings(
        enabled_channels=("call", "email"), inbound_auto_enabled=True,
        physical_address="1 Main St", call_window_start=time(0, 0), call_window_end=time(23, 59)))
    assert (await _config(env, a, trusted_senders=["isngs.com"],
                          call_consent_wording=_CALL_WORDING)).status_code == 200
    day = (datetime.now(UTC) + timedelta(days=3)).date()
    r = await _parse(env, a, _site_email(when=f"{day:%Y-%m-%d} 15:30"), dkim="{@isngs.com : pass}")
    assert r.json() == {"status": "accepted"}
    await dispatch.dispatch_events(db, limit=10)

    lead_id = await db.fetchval("SELECT lead_id FROM leads WHERE tenant_id = $1", a)
    event = await db.fetchrow("SELECT lead_id, email, starts_at, ends_at, timezone, status, "
                              "source, calendar_ref FROM schedule_events WHERE tenant_id = $1", a)
    starts = datetime.combine(day, time(15, 30), tzinfo=ZoneInfo("America/New_York"))
    assert event is not None and event["starts_at"] == starts
    assert (event["lead_id"], event["email"]) == (lead_id, "sam@leeroofing.com")
    assert (event["timezone"], event["status"], event["source"]) == (
        "America/New_York", "booked", "form")
    assert event["calendar_ref"].startswith("form:")
    assert event["ends_at"] - event["starts_at"] == timedelta(minutes=30)
    # The form's zone is the person's zone (not the 415 area code's) -> calling hours.
    assert await db.fetchval("SELECT timezone FROM contacts WHERE lead_id = $1",
                             lead_id) == "America/New_York"
    channels = [t["channel"] for t in await db.fetch(
        "SELECT channel FROM outreach_tasks WHERE tenant_id = $1 ORDER BY step_index", a)]
    assert channels == ["call", "email", "email", "call", "email"]  # rung right away, as any call-consent form
    assert await db.fetchval("SELECT count(*) FROM schedule_events WHERE tenant_id = $1",
                             b) == 0
    # 2026-11-16: Rebecca sends this call's reminders too (the site's own were broken).
    reminders = {r["offset"]: (r["status"], r["run_at"]) for r in await db.fetch(
        'SELECT "offset", status, run_at FROM reminder_jobs WHERE tenant_id = $1', a)}
    assert set(reminders) == {"3d", "24h", "1h", "followup"}
    # 12-01: and a follow-up an hour after the 30-minute call
    assert reminders["followup"] == ("pending", starts + timedelta(minutes=90))
    assert reminders["24h"] == ("pending", starts - timedelta(hours=24))
    assert reminders["1h"] == ("pending", starts - timedelta(hours=1))
    assert await db.fetchval("SELECT count(*) FROM reminder_jobs WHERE tenant_id = $1", b) == 0


async def test_a_past_or_clashing_form_booking_is_not_recorded_but_the_lead_still_is(
        env: dict[str, Any]) -> None:
    from api.scheduling.repository import create_event

    db, a = env["db"], env["a"]
    assert (await _config(env, a, trusted_senders=["isngs.com"])).status_code == 200
    past = await _parse(env, a, _site_email(when="2020-01-06 10:00"), dkim="{@isngs.com : pass}")
    assert past.json() == {"status": "accepted"}
    assert await db.fetchval("SELECT count(*) FROM schedule_events WHERE tenant_id = $1", a) == 0

    day = (datetime.now(UTC) + timedelta(days=4)).date()
    taken = datetime.combine(day, time(11, 0), tzinfo=ZoneInfo("America/New_York"))
    await create_event(db, _claims(a), starts_at=taken, ends_at=taken + timedelta(minutes=30),
                       timezone="America/New_York", visitor_id=None, lead_id=None,
                       consent={"granted": True})
    raw = _site_email(when=f"{day:%Y-%m-%d} 11:00").replace("sam@leeroofing.com", "kim@x.com")
    clash = await _parse(env, a, raw, dkim="{@isngs.com : pass}")
    assert clash.json() == {"status": "accepted"}
    assert await db.fetchval("SELECT count(*) FROM schedule_events WHERE tenant_id = $1 "
                             "AND source = 'form'", a) == 0
    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1", a) == 2
    # nothing recorded -> no reminders for it (the clashing slot's own booking has none either)
    assert await db.fetchval("SELECT count(*) FROM reminder_jobs WHERE tenant_id = $1", a) == 0


async def test_the_same_email_with_a_new_number_rings_the_new_number(
        env: dict[str, Any]) -> None:
    """Owner, 2026-11-25: form 1 with email A + number A, form 2 with email A + number B.
    It is the same person (matched by email), and the number they just agreed to be called
    on is the one Rebecca rings; number A stays on them, so a call in from it still finds them."""
    db, a, b = env["db"], env["a"], env["b"]
    await upsert_agent_settings(db, _claims(a), AgentSettings(
        enabled_channels=("call", "email"), inbound_auto_enabled=True,
        physical_address="1 Main St", call_window_start=time(0, 0), call_window_end=time(23, 59)))
    assert (await _config(env, a, call_consent_wording=_CALL_WORDING)).status_code == 200
    await _form(env, a, name="Ana Ruiz", email="ana@example.com", phone="(415) 555-0100",
                consent_to_call="on", submission_id="s-n1")
    await dispatch.dispatch_events(db, limit=10)
    # Tenant B has its own person on the new number: never touched by tenant A's form.
    await _form(env, b, name="Other", email="other@example.com", phone="(415) 555-0199",
                submission_id="s-n0")
    await dispatch.dispatch_events(db, limit=10)

    again = await _form(env, a, name="Ana Ruiz", email="ana@example.com", phone="(415) 555-0199",
                        consent_to_call="on", submission_id="s-n2")
    assert again.json()["status"] == "accepted"
    await dispatch.dispatch_events(db, limit=10)

    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1", a) == 1
    assert await db.fetchval("SELECT phone FROM leads WHERE tenant_id = $1", a) == "+14155550199"
    contact = await db.fetchrow("SELECT contact_id, phone FROM contacts WHERE tenant_id = $1", a)
    assert contact["phone"] == "+14155550199"
    numbers = {r["identity_value"] for r in await db.fetch(
        "SELECT identity_value FROM contact_identities WHERE tenant_id = $1 AND contact_id = $2 "
        "AND identity_type = 'phone'", a, contact["contact_id"])}
    assert numbers == {"+14155550100", "+14155550199"}
    assert await db.fetchval("SELECT phone FROM leads WHERE tenant_id = $1", b) == "+14155550199"
    assert await db.fetchval("SELECT count(*) FROM contacts WHERE tenant_id = $1 AND "
                             "email = 'ana@example.com'", b) == 0


async def test_a_new_number_from_another_country_brings_its_own_hours(
        env: dict[str, Any]) -> None:
    """Owner, 2026-11-25: a US number first, then an Indian one on the same email -- calls
    to the Indian number must keep India hours, not the first number's US ones. Another US
    number keeps the zone they already have."""
    db, a, b = env["db"], env["a"], env["b"]
    assert (await _config(env, a, call_consent_wording=_CALL_WORDING)).status_code == 200
    assert (await _config(env, b, call_consent_wording=_CALL_WORDING)).status_code == 200
    for tenant in (a, b):
        await _form(env, tenant, name="Ana Ruiz", email="ana@example.com", phone="(415) 555-0100",
                    consent_to_call="on", submission_id=f"s-z1-{tenant}")
    await dispatch.dispatch_events(db, limit=20)

    await _form(env, a, name="Ana Ruiz", email="ana@example.com", phone="(212) 555-0100",
                consent_to_call="on", submission_id="s-z2")
    await dispatch.dispatch_events(db, limit=10)
    assert tuple(await db.fetchrow("SELECT phone, timezone FROM contacts WHERE tenant_id = $1",
                                   a)) == ("+12125550100", "America/Los_Angeles")

    await _form(env, a, name="Ana Ruiz", email="ana@example.com", phone="98765 43210",
                **{"Country code": "+91"}, consent_to_call="on", submission_id="s-z3")
    await dispatch.dispatch_events(db, limit=10)
    assert tuple(await db.fetchrow("SELECT phone, timezone FROM contacts WHERE tenant_id = $1",
                                   a)) == ("+919876543210", "Asia/Kolkata")
    assert tuple(await db.fetchrow("SELECT phone, timezone FROM contacts WHERE tenant_id = $1",
                                   b)) == ("+14155550100", "America/Los_Angeles")


async def test_the_forms_country_code_reaches_the_contact_and_india_gets_its_own_hours(
        env: dict[str, Any]) -> None:
    """Owner, 2026-11-24: the form's country-code picker. +91 with a 10-digit number is an
    Indian contact (called on the India route, on India hours); +1 stays American."""
    db, a = env["db"], env["a"]
    await upsert_agent_settings(db, _claims(a), AgentSettings(
        enabled_channels=("call", "email"), inbound_auto_enabled=True,
        physical_address="1 Main St", call_window_start=time(0, 0), call_window_end=time(23, 59)))
    assert (await _config(env, a, call_consent_wording=_CALL_WORDING)).status_code == 200
    await _form(env, a, name="Harshal", email="harshal@example.com", phone="98765 43210",
                **{"Country code": "+91"}, consent_to_call="on", submission_id="s-in")
    await _form(env, a, name="Ana Ruiz", email="ana@example.com", phone="(415) 555-0100",
                **{"Country code": "+1"}, consent_to_call="on", submission_id="s-us")
    await dispatch.dispatch_events(db, limit=20)
    rows = {r["email"]: (r["phone"], r["timezone"]) for r in await db.fetch(
        "SELECT email, phone, timezone FROM contacts WHERE tenant_id = $1", a)}
    assert rows["harshal@example.com"] == ("+919876543210", "Asia/Kolkata")
    assert rows["ana@example.com"] == ("+14155550100", "America/Los_Angeles")
    due = await db.fetch("SELECT c.email FROM outreach_tasks t JOIN outreach_plans p "
                         "USING (tenant_id, plan_id) JOIN contacts c ON c.contact_id = p.contact_id "
                         "WHERE t.tenant_id = $1 AND t.channel = 'call' AND t.step_index = 0 "
                         "AND t.scheduled_at <= now()", a)
    assert {r["email"] for r in due} == {"harshal@example.com", "ana@example.com"}
    assert await db.fetchval("SELECT count(*) FROM contacts WHERE tenant_id = $1",
                             env["b"]) == 0


async def test_a_form_number_that_cant_exist_is_sent_back_to_be_fixed(
    env: dict[str, Any],
) -> None:
    """Live 2026-11-28: +1 555-123-4567 and Indian mobiles typed without +91 became leads and
    Rebecca's calls were refused. The form now gets the number back with a field error."""
    db, a = env["db"], env["a"]
    r = await _form(env, a, name="Jane Doe", email="jane@example.com", phone="9920616857",
                    country_code="+1", call_consent="yes", submission_id="s-bad")
    assert r.status_code == 422
    body = r.json()
    assert body["error_code"] == "PHONE_INVALID" and "country code" in body["errors"]["phone"]
    assert await db.fetchval("SELECT count(*) FROM leads WHERE tenant_id = $1", a) == 0
    fixed = await _form(env, a, name="Jane Doe", email="jane@example.com", phone="9920616857",
                        country_code="+91", call_consent="yes", submission_id="s-bad")
    assert fixed.status_code == 200 and fixed.json() == {"status": "accepted"}


async def test_filling_the_form_again_with_the_call_box_ticked_rings_the_waiting_call_now(
        env: dict[str, Any]) -> None:
    """Live 2026-12-10: the form came in at 12:30 AM their time, so the call waited for 9 AM
    and the thank-you email went. The same number filled the form again inside calling hours
    (the box says "a call within seconds of submitting this form") and nothing rang:
    PLAN_ALREADY_ACTIVE. Now the plan's next waiting call is brought to now (the dispatch
    gate still applies); without the box ticked, it stays where it was."""
    db, a, b = env["db"], env["a"], env["b"]
    for tenant in (a, b):
        await upsert_agent_settings(db, _claims(tenant), AgentSettings(
            enabled_channels=("call", "email"), inbound_auto_enabled=True,
            physical_address="1 Main St", call_window_start=time(0, 0),
            call_window_end=time(23, 59)))
        assert (await _config(env, tenant, call_consent_wording=_CALL_WORDING)).status_code == 200
        await _form(env, tenant, name="Ana Ruiz", email="ana@example.com",
                    phone="(415) 555-0100", consent_to_call="on", submission_id="s-w1")
    await dispatch.dispatch_events(db, limit=10)
    later = datetime.now(UTC) + timedelta(hours=8)
    await db.execute("UPDATE outreach_tasks SET scheduled_at = $1 WHERE channel = 'call' AND "
                     "step_index = 0 AND tenant_id = ANY($2::text[])", later, [a, b])
    await db.execute("UPDATE outreach_tasks SET status = 'completed', completed_at = now() "
                     "WHERE channel = 'email' AND step_index = 1 AND tenant_id = ANY($1::text[])",
                     [a, b])

    async def calls(tenant: str) -> list[datetime]:
        return [r["scheduled_at"] for r in await db.fetch(
            "SELECT scheduled_at FROM outreach_tasks WHERE tenant_id = $1 AND channel = 'call' "
            "ORDER BY step_index", tenant)]

    second_call = (await calls(a))[1]
    no_box = await _form(env, a, name="Ana Ruiz", email="ana@example.com",
                         phone="(415) 555-0100", submission_id="s-w2")
    assert no_box.json()["status"] == "accepted"
    await dispatch.dispatch_events(db, limit=10)
    assert (await calls(a))[0] == later  # no call asked for: it waits

    again = await _form(env, a, name="Ana Ruiz", email="ana@example.com",
                        phone="(415) 555-0100", consent_to_call="on", submission_id="s-w3")
    assert again.json()["status"] == "accepted"
    await dispatch.dispatch_events(db, limit=10)
    first, second = await calls(a)
    assert first <= datetime.now(UTC)  # due now: the next dispatch dials
    assert second == second_call  # only the next call, not the later one
    assert await db.fetchval("SELECT count(*) FROM outreach_plans WHERE tenant_id = $1", a) == 1
    assert await db.fetchval(
        "SELECT last_error FROM agent_events WHERE tenant_id = $1 AND kind = "
        "'inbound_lead_created' ORDER BY created_at DESC LIMIT 1", a) == "call_brought_forward"
    assert (await calls(b))[0] == later  # tenant B's waiting call is its own


_SMS_WORDING = ("I agree to receive marketing and appointment text messages from Acme Roofing at the "
                "number above. Reply STOP to opt out. Reply HELP for help.")
_PERSON = {"name": "Ana Ruiz", "email": "ana@example.com", "phone": "(415) 555-0100"}


async def _consented(env: dict[str, Any], tenant: str) -> dict[str, Any]:
    return {r["channel"]: r for r in await env["db"].fetch(
        "SELECT channel, status, basis, source, wording, evidence FROM contact_consents "
        "WHERE tenant_id = $1", tenant)}


async def _text_gate(env: dict[str, Any], tenant: str, contact_id: str) -> str | None:
    """What the send-time check says (hours aside: any code but NO_CONSENT is past consent)."""
    from api.agents.compliance import check
    from api.agents.repository import start_run

    db, claims = env["db"], _claims(tenant)
    await upsert_agent_settings(db, claims, AgentSettings(enabled_channels=("call", "sms")))
    run_id = await start_run(db, claims, agent="orchestrator")
    return (await check(db, claims, contact_id=contact_id, channel="sms", run_id=run_id,
                        now=datetime.now(UTC), purpose="reminder")).code


@pytest.mark.parametrize("person", [_PERSON, {k: _PERSON[k] for k in ("name", "phone")}])
async def test_the_texts_only_box_gives_text_consent_and_nothing_else(
    env: dict[str, Any], person: dict[str, str],
) -> None:
    db, a, b = env["db"], env["a"], env["b"]
    r = await _config(env, a, sms_consent_wording=_SMS_WORDING)
    assert (r.status_code, r.json()["sms_consent_wording"]) == (200, _SMS_WORDING)
    r = await _form(env, a, **person, smsConsent="yes", submission_id="x-1", form="Roof quote")
    assert r.json() == {"status": "accepted"}
    await dispatch.dispatch_events(db, limit=10)
    given = await _consented(env, a)
    assert set(given) == ({"email", "sms"} if "email" in person else {"sms"})  # never calls
    sms = given["sms"]
    assert (sms["status"], sms["basis"], sms["source"], sms["wording"]) == (
        "granted", "express_written_consent", "form", _SMS_WORDING)
    assert (sms["evidence"]["box"], sms["evidence"]["number_ends"]) == ("texts", "0100")
    assert await db.fetchval("SELECT count(*) FROM outreach_tasks WHERE tenant_id = $1 "
                             "AND channel = 'call'", a) == 0
    contact_id = await db.fetchval("SELECT contact_id FROM contacts WHERE tenant_id = $1", a)
    assert await _text_gate(env, a, contact_id) != "NO_CONSENT"
    # Nothing about it exists for another client.
    assert await _text_gate(env, b, contact_id) == "CONTACT_NOT_FOUND"
    assert await _consented(env, b) == {}
    assert (await env["client"].get("/admin/intake/config", cookies=_cookie(b))
            ).json()["sms_consent_wording"] is None


async def test_text_consent_is_only_for_the_number_typed_with_it(env: dict[str, Any]) -> None:
    db, a = env["db"], env["a"]
    await _config(env, a, sms_consent_wording=_SMS_WORDING, call_consent_wording=_CALL_WORDING)
    await _form(env, a, **_PERSON, smsConsent="yes", submission_id="n-1")
    await dispatch.dispatch_events(db, limit=10)
    await _form(env, a, **{**_PERSON, "phone": "(415) 555-0199"}, callConsent="yes",
                submission_id="n-2")  # a new number, for calls only
    await dispatch.dispatch_events(db, limit=10)
    contact_id = await db.fetchval("SELECT contact_id FROM contacts WHERE tenant_id = $1", a)
    assert await _text_gate(env, a, contact_id) == "NO_CONSENT"


@pytest.mark.parametrize(("wording", "fields"), [
    (_SMS_WORDING, {}),  # the box left empty
    (_SMS_WORDING, {"smsConsent": "no"}),
    (_SMS_WORDING, {"textConsent": "yes"}),  # the old box: calls and texts together
    (None, {"smsConsent": "yes"}),  # no saved proof of what the box says
])
async def test_without_every_proof_a_form_lead_gets_no_texts(
    env: dict[str, Any], wording: str | None, fields: dict[str, str],
) -> None:
    a = env["a"]
    await _config(env, a, call_consent_wording=_CALL_WORDING, sms_consent_wording=wording)
    r = await _form(env, a, **_PERSON, callConsent="yes", **fields, submission_id="x-2")
    assert r.json() == {"status": "accepted"}  # the lead itself is never lost over it
    await dispatch.dispatch_events(env["db"], limit=10)
    assert set(await _consented(env, a)) == {"email", "call"}


async def test_a_text_wording_without_texts_and_stop_is_refused(env: dict[str, Any]) -> None:
    a = env["a"]
    for wording in ("Call me about my enquiry. Reply STOP.", "You may text me."):
        r = await _config(env, a, sms_consent_wording=wording)
        assert (r.status_code, r.json()["error_code"]) == (422, "SMS_WORDING_INVALID")
    assert (await env["client"].put(
        "/admin/intake/config", cookies=_cookie(a, Role.CLIENT_AGENT),
        json={"sms_consent_wording": _SMS_WORDING})).status_code == 403


async def test_a_facebook_lead_never_gets_text_consent_from_the_websites_wording(
    env: dict[str, Any],
) -> None:
    a = env["a"]
    await _config(env, a, call_consent_wording=_CALL_WORDING, sms_consent_wording=_SMS_WORDING)
    raw = _notification(body=("Full name: Jane Doe\nEmail: jane@example.com\n"
                              "Phone number: (202) 555-0123\ncall_consent: Yes\n"
                              "sms_consent: Yes\n"))
    r = await _parse(env, a, raw, dkim="{@facebookmail.com : pass}")
    assert r.json() == {"status": "accepted"}
    await dispatch.dispatch_events(env["db"], limit=10)
    assert set(await _consented(env, a)) == {"email", "call"}
