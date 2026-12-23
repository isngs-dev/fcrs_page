/**
 * Structural test for the per-client reports rollup (platform-admin
 * console). Every underlying report fetch is made to fail deliberately --
 * the point here isn't re-testing `lib/reports.ts`'s own data mapping
 * (already covered where that lives), it's proving the PLUMBING is correct:
 * every fetcher is called against the tenant-scoped backend path, agent
 * names come from `listMembersForTenant` (not `listMembers`), and every
 * deep-link/CSV href is prefixed with `/clients/{tenantId}/...` -- exactly
 * the two things this page adds over its client-facing sibling.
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

  it("calls every report fetcher against the tenant-scoped path, resolves agents via listMembersForTenant, and prefixes every deep link/CSV href with /clients/{tenantId}/reports", async () => {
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
      "agent-performance",
      "recent-conversions",
    ]) {
      expect(calledPaths.some((p) => p.includes(`/admin/tenants/tenant-42/analytics/reports/${report}`))).toBe(
        true
      );
      // Never the implicit (own-tenant) path for the same report.
      expect(calledPaths.some((p) => p === `/admin/analytics/reports/${report}`)).toBe(false);
    }

    // Agent names resolved via the tenant-scoped members endpoint.
    expect(calledPaths.some((p) => p.includes("/admin/tenants/tenant-42/users"))).toBe(true);
    expect(calledPaths.some((p) => p === "/admin/users")).toBe(false);

    // Every "Full reports" deep link is tenant-prefixed.
    for (const report of [
      "leads-by-stage",
      "bookings",
      "funnel",
      "lead-sources",
      "agent-performance",
      "recent-conversions",
      "roi",
    ]) {
      expect(html).toContain(`href="/clients/tenant-42/reports/${report}"`);
    }

    // Owner, 2026-12-23: a platform admin has no Win / loss page, and none of its numbers.
    expect(html).not.toContain("win-loss");
    expect(calledPaths.some((p) => p.includes("win-loss"))).toBe(false);
    expect(html).toContain(">Total leads<");
    for (const label of ["Won", "Win rate", "Avg deal"]) expect(html).not.toContain(`>${label}<`);

    expect(html).not.toMatch(/score/i); // no lead score (owner, 2026-12-22)

    // The CSV download link is tenant-scoped too.
    expect(html).toMatch(/href="\/reports\/csv\/leads-by-stage\?[^"]*tenant_id=tenant-42/);

    // No "Back to console" link on this page -- the layout's own breadcrumb
    // + tab bar already cover that (decision documented in the page itself).
    expect(html).not.toMatch(/Back to console/);
  });

  it("shows the chatbot's four headline numbers for this client and the picked range, and nothing else from the old analytics page", async () => {
    adminApiFetchMock.mockImplementation((path: string) =>
      path.includes("/analytics/overview")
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
    expect(html).toContain("61%");
    expect(html).toContain("CALLS BOOKED");
    for (const gone of ["ask_name", "identity_gate", "Bot turns", "Bucket"]) {
      expect(html).not.toContain(gone);
    }

    const paths = adminApiFetchMock.mock.calls.map((call) => call[0] as string);
    const overview = new URL(paths.find((p) => p.includes("/analytics/overview"))!, "http://x");
    expect(overview.pathname).toBe("/admin/tenants/tenant-42/analytics/overview");
    const [from, to] = ["from", "to"].map((k) => Date.parse(overview.searchParams.get(k)!));
    expect(Math.round((to - from) / 86_400_000)).toBe(7);
  });
});
