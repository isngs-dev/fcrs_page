"""Rebecca's follow-up status on the Leads list (GET /admin/leads), against a REAL
migrated Postgres: each lead carries its status, `journey=` filters by it, and the
counts behind the status pills -- tenant-isolated, and reachable by a platform admin
only through /admin/tenants/{id}/leads.
"""
from __future__ import annotations

import os
from typing import Any
from uuid import uuid4

import pytest
from common.auth import AuthClaims, Role
from common.cache import InMemoryCache
from common.db import Database
from httpx import ASGITransport, AsyncClient

from api.agents.outreach_repository import create_campaign, create_plan_with_tasks
from api.auth.tokens import create_access_token
from api.contacts.repository import create_contact
from api.leads.repository import create_lead

pytestmark = pytest.mark.integration

_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL")
_DEV_DB_URL = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_URL_DIRECT")

if not _TEST_DB_URL:
    pytest.skip("TEST_DATABASE_URL not set -- skipping integration tests", allow_module_level=True)
if _DEV_DB_URL and _TEST_DB_URL == _DEV_DB_URL:
    pytest.skip("TEST_DATABASE_URL equals the dev database -- refusing.", allow_module_level=True)

_JWT = "x" * 48
_ENV = {
    "DEPLOYMENT_MODE": "saas", "DATABASE_URL": "postgres://stub-host:5432/appdb",
    "REDIS_URL": "redis://stub-host:6379", "JWT_SECRET": _JWT,
    "SECRET_ENCRYPTION_KEY": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    "SERVICE_NAME": "api", "LOG_LEVEL": "WARNING", "COOKIE_SECURE": "false",
}


class _Redis:
    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        return None

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


async def _lead(db: Database, claims: AuthClaims, name: str, *, stage: str = "captured",
                planned: bool = True) -> str:
    """A lead; with `planned`, a contact for it that Rebecca has a follow-up plan for."""
    lead_id = await create_lead(db, claims, visitor_id=uuid4().hex, name=name,
                                email=f"{name.lower()}@x.com", phone=None, consent={},
                                source="web_form")
    await db.execute("UPDATE leads SET stage = $3 WHERE tenant_id = $1 AND lead_id = $2",
                     claims.tenant_id, lead_id, stage)
    if planned:
        contact_id = await create_contact(db, claims, account_id=None, lead_id=lead_id, name=name,
                                          email=f"{name.lower()}@x.com", phone=None, consent={})
        campaign_id = await create_campaign(db, claims, name="Follow-up", kind="inbound_auto",
                                            goal=None)
        await create_plan_with_tasks(db, claims, campaign_id=campaign_id, contact_id=contact_id,
                                     plan={}, policy_notes=[], tasks=[])
    return lead_id


@pytest.fixture
async def env() -> Any:
    from common.settings import get_settings

    from api.config import get_api_settings

    assert _TEST_DB_URL is not None
    db = await Database.connect(_TEST_DB_URL, min_size=1, max_size=5, statement_cache_size=0)
    tenant_a, tenant_b = f"t-{uuid4().hex[:10]}", f"t-{uuid4().hex[:10]}"
    for tid in (tenant_a, tenant_b):
        await db.execute("INSERT INTO client_accounts (id, name) VALUES ($1, $1)", tid)
        await db.execute("INSERT INTO tenants (id, name, slug, enabled, client_account_id) "
                         "VALUES ($1, $1, $1, true, $1)", tid)
    admin_a = AuthClaims(subject="admin-a", role=Role.CLIENT_ADMIN, tenant_id=tenant_a)
    leads = {
        "qualified": await _lead(db, admin_a, "Quinn", stage="qualified"),
        "new": await _lead(db, admin_a, "Nia"),
        "none": await _lead(db, admin_a, "Pat", planned=False),
    }

    get_settings.cache_clear()
    get_api_settings.cache_clear()
    old = {k: os.environ.get(k) for k in _ENV}
    os.environ.update(_ENV)
    try:
        from api.app import create_app

        app = create_app()
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    app.state.db, app.state.redis, app.state.cache = db, _Redis(), InMemoryCache()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield {"client": client, "a": tenant_a, "b": tenant_b, "leads": leads}
    await db.close()


def _cookie(role: Role, tenant_id: str | None) -> dict[str, str]:
    token, _ = create_access_token(AuthClaims(subject="u-1", role=role, tenant_id=tenant_id),
                                   secret=_JWT, ttl_seconds=300)
    return {"access_token": token}


@pytest.mark.parametrize("role", [Role.CLIENT_ADMIN, Role.CLIENT_AGENT])
async def test_each_lead_carries_rebeccas_status_and_the_counts(
    env: dict[str, Any], role: Role
) -> None:
    r = await env["client"].get("/admin/leads", cookies=_cookie(role, env["a"]))
    assert r.status_code == 200
    body = r.json()
    by_id = {item["lead_id"]: item["journey"] for item in body["items"]}
    leads = env["leads"]
    assert by_id == {leads["qualified"]: "qualified", leads["new"]: "new", leads["none"]: None}
    assert body["journey_counts"]["qualified"] == 1
    assert body["journey_counts"]["new"] == 1
    assert sum(body["journey_counts"].values()) == 2


async def test_journey_filters_the_list_and_its_total(env: dict[str, Any]) -> None:
    r = await env["client"].get("/admin/leads", params={"journey": "qualified"},
                                cookies=_cookie(Role.CLIENT_ADMIN, env["a"]))
    body = r.json()
    assert [item["lead_id"] for item in body["items"]] == [env["leads"]["qualified"]]
    assert body["total"] == 1
    # The pills keep counting every lead, whichever one is picked.
    assert body["journey_counts"]["new"] == 1

    empty = await env["client"].get("/admin/leads", params={"journey": "won"},
                                    cookies=_cookie(Role.CLIENT_ADMIN, env["a"]))
    assert empty.json()["items"] == [] and empty.json()["total"] == 0


async def test_an_unknown_journey_is_a_422(env: dict[str, Any]) -> None:
    r = await env["client"].get("/admin/leads", params={"journey": "bogus"},
                                cookies=_cookie(Role.CLIENT_ADMIN, env["a"]))
    assert r.status_code == 422
    assert r.json()["error_code"] == "INVALID_LEAD_FILTER"


async def test_another_tenant_sees_none_of_it(env: dict[str, Any]) -> None:
    r = await env["client"].get("/admin/leads", params={"journey": "qualified"},
                                cookies=_cookie(Role.CLIENT_ADMIN, env["b"]))
    body = r.json()
    assert body["items"] == [] and body["total"] == 0
    assert sum(body["journey_counts"].values()) == 0


async def test_a_platform_admin_gets_it_only_through_the_tenant_route(env: dict[str, Any]) -> None:
    platform = _cookie(Role.PLATFORM_ADMIN, None)
    r = await env["client"].get(f"/admin/tenants/{env['a']}/leads", params={"journey": "qualified"},
                                cookies=platform)
    assert r.status_code == 200
    assert [item["lead_id"] for item in r.json()["items"]] == [env["leads"]["qualified"]]
    assert (await env["client"].get("/admin/leads", cookies=platform)).status_code == 403


async def test_source_filter_matches_the_reports_lead_sources_count(env: dict[str, Any]) -> None:
    """Reports > Lead sources links to /leads?source=...: the list must hold exactly the leads
    the chart counted, a converted one included, and never another tenant's."""
    db: Database = env["client"]._transport.app.state.db
    admin_a, admin_b = (AuthClaims(subject="s", role=Role.CLIENT_ADMIN, tenant_id=env[t])
                        for t in ("a", "b"))

    async def called(claims: AuthClaims) -> str:
        return await create_lead(db, claims, visitor_id=uuid4().hex, name="Cal", phone=None,
                                 email=None, consent={}, source="inbound_call")

    mine, converted, _theirs = await called(admin_a), await called(admin_a), await called(admin_b)
    contact_id = await create_contact(db, admin_a, account_id=None, lead_id=converted, name="Cal",
                                      email=None, phone=None, consent={})
    await db.execute("UPDATE leads SET converted_to_contact_id = $3 "
                     "WHERE tenant_id = $1 AND lead_id = $2", env["a"], converted, contact_id)

    for path, role, tenant in (
        ("/admin/leads", Role.CLIENT_ADMIN, env["a"]),
        ("/admin/leads", Role.CLIENT_AGENT, env["a"]),
        (f"/admin/tenants/{env['a']}/leads", Role.PLATFORM_ADMIN, None),
    ):
        r = await env["client"].get(path, cookies=_cookie(role, tenant),
                                    params={"source": "inbound_call", "include_converted": "true"})
        assert r.status_code == 200
        assert {i["lead_id"] for i in r.json()["items"]} == {mine, converted}
        assert r.json()["total"] == 2
        report = await env["client"].get(
            path.replace("/leads", "/analytics/reports/lead-sources"),
            cookies=_cookie(role, tenant))
        assert {s["source"]: s["count"] for s in report.json()["sources"]} == {
            "web_form": 3, "inbound_call": 2}

    none = await env["client"].get("/admin/leads", params={"source": "no-such-source"},
                                   cookies=_cookie(Role.CLIENT_ADMIN, env["a"]))
    assert none.json()["total"] == 0
    denied = await env["client"].get("/admin/leads", params={"source": "inbound_call"},
                                     cookies=_cookie(Role.VISITOR, env["a"]))
    assert denied.status_code == 403


@pytest.mark.parametrize(("role", "own"), [(Role.CLIENT_ADMIN, True), (Role.CLIENT_AGENT, True),
                                           (Role.PLATFORM_ADMIN, False)])
async def test_the_report_counts_leads_by_the_same_status_as_the_leads_page(
    env: dict[str, Any], role: Role, own: bool
) -> None:
    """Owner, 2026-12-25: "In conversation" was 1 on Leads and 0 on the chart."""
    base = "/admin" if own else f"/admin/tenants/{env['a']}"
    cookies = _cookie(role, env["a"] if own else None)
    pills = (await env["client"].get(f"{base}/leads", cookies=cookies)).json()["journey_counts"]
    r = await env["client"].get(f"{base}/analytics/reports/leads-by-stage", cookies=cookies)
    assert r.status_code == 200
    body = r.json()
    assert body["statuses"] == {**pills, "no_follow_up": 1}  # Pat, who has no plan
    assert sum(body["statuses"].values()) == body["total"] == 3


async def test_the_reports_statuses_are_tenant_isolated_and_windowed(env: dict[str, Any]) -> None:
    path = "/admin/analytics/reports/leads-by-stage"
    other = await env["client"].get(path, cookies=_cookie(Role.CLIENT_ADMIN, env["b"]))
    assert set(other.json()["statuses"].values()) == {0}
    old = await env["client"].get(path, cookies=_cookie(Role.CLIENT_ADMIN, env["a"]), params={
        "from": "2020-01-01T00:00:00Z", "to": "2020-02-01T00:00:00Z"})
    assert set(old.json()["statuses"].values()) == {0}
    denied = await env["client"].get(path, cookies=_cookie(Role.VISITOR, env["a"]))
    assert denied.status_code == 403


async def test_every_bar_of_the_report_opens_exactly_the_leads_it_counts(
    env: dict[str, Any]
) -> None:
    """Owner, 2026-12-25: each status on the chart opens its leads, "No follow-up yet" too."""
    db: Database = env["client"]._transport.app.state.db
    await _lead(db, AuthClaims(subject="s", role=Role.CLIENT_ADMIN, tenant_id=env["b"]), "Theirs",
                planned=False)
    # Pat became a contact nobody follows up with: the chart still counts them, so must the list.
    admin_a = AuthClaims(subject="s", role=Role.CLIENT_ADMIN, tenant_id=env["a"])
    contact_id = await create_contact(db, admin_a, account_id=None, lead_id=env["leads"]["none"],
                                      name="Pat", email=None, phone=None, consent={})
    await db.execute("UPDATE leads SET converted_to_contact_id = $3 "
                     "WHERE tenant_id = $1 AND lead_id = $2",
                     env["a"], env["leads"]["none"], contact_id)

    for base, role, tenant in (("/admin", Role.CLIENT_ADMIN, env["a"]),
                               ("/admin", Role.CLIENT_AGENT, env["a"]),
                               (f"/admin/tenants/{env['a']}", Role.PLATFORM_ADMIN, None)):
        cookies = _cookie(role, tenant)
        report = (await env["client"].get(f"{base}/analytics/reports/leads-by-stage",
                                          cookies=cookies)).json()
        assert report["statuses"]["no_follow_up"] == 1
        for status, count in report["statuses"].items():
            r = await env["client"].get(f"{base}/leads", cookies=cookies, params={
                "journey": status, "include_converted": "true", **report["window"]})
            assert r.status_code == 200, status
            assert r.json()["total"] == count, status
            if status == "no_follow_up":
                assert [i["lead_id"] for i in r.json()["items"]] == [env["leads"]["none"]]

    denied = await env["client"].get("/admin/leads", params={"journey": "no_follow_up"},
                                     cookies=_cookie(Role.VISITOR, env["a"]))
    assert denied.status_code == 403
