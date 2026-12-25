/**
 * Structural test for the per-client reports rollup (platform-admin
 * console). Every underlying report fetch is made to fail deliberately --
 * the point here isn't re-testing `lib/reports.ts`'s own data mapping
 * (already covered where that lives), it's proving the PLUMBING is correct:
 * every fetcher is called against the tenant-scoped backend path, and every
 * CSV download carries the tenant.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

const adminApiFetchMock = vi.fn();

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    adminApiFetch: (path: string, init?: RequestInit) => adminApiFetchMock(path, init),
  };
});

const ClientReportsIndexPage = (
  await import("@/app/(protected)/clients/[tenantId]/reports/page")
).default;

describe("ClientReportsIndexPage (/clients/[tenantId]/reports)", () => {
  afterEach(() => {
    adminApiFetchMock.mockReset();
  });

  it("calls every report fetcher against the tenant-scoped path, and shows every report on this one page", async () => {
    adminApiFetchMock.mockImplementation(() => Promise.reject(new Error("boom")));

    const element = await ClientReportsIndexPage({
      params: Promise.resolve({ tenantId: "tenant-42" }),
      searchParams: Promise.resolve({}),
    });
    const html = renderToStaticMarkup(element);

    const calledPaths = adminApiFetchMock.mock.calls.map((call) => call[0] as string);

    for (const report of [
      "leads-by-stage",
      "funnel",
      "lead-sources",
      "bookings",
      "leads-over-time",
    ]) {
      expect(calledPaths.some((p) => p.includes(`/admin/tenants/tenant-42/analytics/reports/${report}`))).toBe(
        true
      );
      // Never the implicit (own-tenant) path for the same report.
      expect(calledPaths.some((p) => p === `/admin/analytics/reports/${report}`)).toBe(false);
    }

    // Owner, 2026-12-23: a platform admin has no Recent conversions, card or page.
    expect(html).not.toMatch(/recent[- ]conversions/i);
    expect(calledPaths.some((p) => p.includes("recent-conversions"))).toBe(false);
    // Owner, 2026-12-23: a platform admin has no Agent performance, card or page.
    expect(html).not.toMatch(/agent[- ]performance/i);
    expect(calledPaths.some((p) => p.includes("agent-performance") || p.includes("/users"))).toBe(false);

    // Owner, 2026-12-23: no "Full reports" links -- every report is a card here.
    expect(html).not.toContain("Full reports");
    expect(html).not.toContain('href="/clients/tenant-42/reports/');
    for (const title of ["Lead pipeline", "Lead sources", "Leads by follow-up status", "Bookings", "Leads &amp; bookings over time"]) {
      expect(html).toContain(`>${title}</h2>`);
    }

    // Owner, 2026-12-23: a platform admin has no Win / loss page, and none of its numbers.
    expect(html).not.toContain("win-loss");
    expect(calledPaths.some((p) => p.includes("win-loss"))).toBe(false);
    expect(html).toContain(">Total leads<");
    for (const label of ["Won", "Win rate", "Avg deal"]) expect(html).not.toContain(`>${label}<`);

    expect(html).not.toMatch(/score/i); // no lead score (owner, 2026-12-22)

    // Each card's CSV download is tenant-scoped too.
    for (const report of ["funnel", "lead-sources", "leads-by-stage", "bookings", "leads-over-time"]) {
      expect(html).toMatch(new RegExp(`href="/reports/csv/${report}\\?[^"]*tenant_id=tenant-42`));
    }

    // No "Back to console" link on this page -- the layout's own breadcrumb
    // + tab bar already cover that (decision documented in the page itself).
    expect(html).not.toMatch(/Back to console/);
  });

  it("shows the chatbot's headline numbers for this client and the picked range, and nothing else from the old analytics page", async () => {
    adminApiFetchMock.mockImplementation((path: string) =>
      path.startsWith("/admin/tenants/tenant-42/leads?")
        ? Promise.resolve(
            new Response(
              JSON.stringify({ items: [], total: 11, limit: 25, offset: 0, journey_counts: { meeting_booked: 2 } }),
              { status: 200 }
            )
          )
        : path.includes("/analytics/overview")
        ? Promise.resolve(
            new Response(
              JSON.stringify({
                window: { from: "a", to: "b", bucket: "day" },
                totals: { conversations: 4, user_turns: 28, bot_turns: 28, decided_bot_turns: 28 },
                intent_distribution: { ask_name: 4 },
                decision_distribution: { identity_gate: 4 },
                fallback_rate: 0.25,
                deflection_rate: 0.75,
                grounded_rate: 0.61,
                schedule: { cta_conversations: 1, conversions: 1, conversion_rate: 1 },
                series: [],
              }),
              { status: 200 }
            )
          )
        : Promise.reject(new Error("boom"))
    );
    const html = renderToStaticMarkup(
      await ClientReportsIndexPage({
        params: Promise.resolve({ tenantId: "tenant-42" }),
        searchParams: Promise.resolve({ range: "7d" }),
      })
    );

    expect(html).toContain("Chatbot conversations");
    expect(html).toContain('href="/clients/tenant-42/conversations"');
    expect(html).toContain("3 of 4 deflected");
    // Owner, 2026-12-25: no Grounded rate; Calls booked opens the leads with a meeting booked.
    expect(html).not.toMatch(/grounded|61%/i);
    expect(html).toContain('href="/clients/tenant-42/leads?journey=meeting_booked"');
    // The Leads page's own "Meeting booked" number (2), not the chats' count (1).
    expect(html).toMatch(/CALLS BOOKED<\/span><span[^>]*>2</);
    for (const gone of ["ask_name", "identity_gate", "Bot turns"]) {
      expect(html).not.toContain(gone);
    }

    const paths = adminApiFetchMock.mock.calls.map((call) => call[0] as string);
    const overview = new URL(paths.find((p) => p.includes("/analytics/overview"))!, "http://x");
    expect(overview.pathname).toBe("/admin/tenants/tenant-42/analytics/overview");
    const [from, to] = ["from", "to"].map((k) => Date.parse(overview.searchParams.get(k)!));
    expect(Math.round((to - from) / 86_400_000)).toBe(7);
  });

  it("draws bookings and the leads-vs-bookings trend by the picked day, week or month", async () => {
    const window = { from: "2026-07-01", to: "2026-08-01", bucket: "month" };
    const booked = { booked: 2, completed: 0, no_show: 0, cancelled: 1, total_excluding_cancelled: 2 };
    adminApiFetchMock.mockImplementation((path: string) => {
      const body = path.includes("/reports/leads-over-time")
        ? { window, series: [{ bucket_start: "2026-07-01", count: 3 }], totals: 3 }
        : path.includes("/reports/bookings")
          ? { window, series: [{ bucket_start: "2026-07-01", ...booked }], totals: booked }
          : null;
      return body
        ? Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))
        : Promise.reject(new Error("boom"));
    });
    const html = renderToStaticMarkup(
      await ClientReportsIndexPage({
        params: Promise.resolve({ tenantId: "tenant-42" }),
        searchParams: Promise.resolve({ bucket: "month" }),
      })
    );

    expect(html).toContain("2 active bookings");
    expect(html).toContain("1 cancelled");
    expect(html).toContain("3 leads, 2 bookings");
    // The cards whose data failed say so; nothing is made up for them.
    expect(html).toMatch(/role="alert"/);
    const paths = adminApiFetchMock.mock.calls.map((call) => call[0] as string);
    for (const report of ["bookings", "leads-over-time"]) {
      expect(paths.find((p) => p.includes(`/reports/${report}`))).toContain("bucket=month");
    }
  });

  it("opens the counted leads from the Total leads and Qualified boxes", async () => {
    const window = { from: "2026-11-24T00:00:00Z", to: "2026-12-24T00:00:00Z" };
    adminApiFetchMock.mockImplementation((path: string) =>
      path.includes("/reports/leads-by-stage")
        ? Promise.resolve(new Response(JSON.stringify({ window, stages: { qualified: 9 }, statuses: { contacted: 1, qualified: 8, meeting_booked: 2, engaged: 0, no_follow_up: 3 }, total: 14 }), { status: 200 }))
        : Promise.reject(new Error("boom"))
    );
    const html = renderToStaticMarkup(
      await ClientReportsIndexPage({
        params: Promise.resolve({ tenantId: "tenant-42" }),
        searchParams: Promise.resolve({}),
      })
    );
    const dates = "from=2026-11-24T00%3A00%3A00Z&amp;to=2026-12-24T00%3A00%3A00Z";
    expect(html).toContain(`href="/clients/tenant-42/leads?${dates}"`);
    expect(html).toContain(`href="/clients/tenant-42/leads?${dates}&amp;stage=qualified"`);
    // Owner, 2026-12-25: the chart's bars are the Leads page's statuses, so the two agree.
    const chart = html.match(/Leads by follow-up status: ([^"]*)"/)![1];
    expect(chart).toBe(
      "New -- 0; In conversation -- 1; Qualified -- 8; Meeting booked -- 2; No-show -- 0; Attended -- 0; Won -- 0; " +
        "Lost -- 0; Invalid -- 0; Not interested -- 0; No follow-up yet -- 3. Total 14."
    );
  });
});
