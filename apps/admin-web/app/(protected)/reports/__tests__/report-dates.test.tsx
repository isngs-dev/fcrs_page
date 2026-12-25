/** Owner, 2026-12-25: every client Reports page asks for From/To dates -- no 7/30/90-day
 * pills, no Bucket -- and sends those whole days to its data and its CSV download. */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

const fetchMock = vi.fn((path: string) => Promise.reject(new Error(`boom ${path}`)));
const requireAnyRole = vi.fn();
vi.mock("@/lib/api", async () => ({
  ...(await vi.importActual<typeof import("@/lib/api")>("@/lib/api")),
  adminApiFetch: (path: string) => fetchMock(path),
}));
vi.mock("@/lib/auth", async () => ({
  ...(await vi.importActual<typeof import("@/lib/auth")>("@/lib/auth")),
  requireAnyRole: (...roles: string[]) => requireAnyRole(...roles),
}));

const PAGES = {
  "/reports": (await import("@/app/(protected)/reports/page")).default,
  "/reports/leads-by-stage": (await import("@/app/(protected)/reports/leads-by-stage/page")).default,
  "/reports/bookings": (await import("@/app/(protected)/reports/bookings/page")).default,
  "/reports/funnel": (await import("@/app/(protected)/reports/funnel/page")).default,
  "/reports/win-loss": (await import("@/app/(protected)/reports/win-loss/page")).default,
  "/reports/lead-sources": (await import("@/app/(protected)/reports/lead-sources/page")).default,
  "/reports/agent-performance": (await import("@/app/(protected)/reports/agent-performance/page")).default,
  "/reports/recent-conversions": (await import("@/app/(protected)/reports/recent-conversions/page")).default,
  "/reports/roi": (await import("@/app/(protected)/reports/roi/page")).default,
};

async function open(path: keyof typeof PAGES, searchParams: Record<string, string>) {
  const html = renderToStaticMarkup(await PAGES[path]({ searchParams: Promise.resolve(searchParams) }));
  const queries = fetchMock.mock.calls
    .map(([url]) => new URL(url, "http://x"))
    .filter((u) => u.pathname.startsWith("/admin/analytics/reports/"));
  return { html, queries };
}

beforeEach(() => {
  fetchMock.mockClear();
  requireAnyRole.mockClear();
});

describe.each(Object.keys(PAGES) as (keyof typeof PAGES)[])("%s", (path) => {
  it("reports on the picked From and To days", async () => {
    const { html, queries } = await open(path, { from: "2026-12-01", to: "2026-12-07" });
    expect(requireAnyRole).toHaveBeenCalledWith("CLIENT_ADMIN", "CLIENT_AGENT");
    expect(html).toMatch(new RegExp(`<form[^>]* action="${path}"`));
    expect(html).toMatch(/<input type="date"[^>]*name="from"[^>]*value="2026-12-01"/);
    expect(html).toMatch(/<input type="date"[^>]*name="to"[^>]*value="2026-12-07"/);
    expect(html).not.toMatch(/Bucket|90 days|name="range"|name="bucket"/);
    expect(queries.length).toBeGreaterThan(0);
    for (const { searchParams } of queries) {
      expect(searchParams.get("from")).toBe("2026-12-01T00:00:00.000Z");
      expect(searchParams.get("to")).toBe("2026-12-07T23:59:59.999Z");
    }
    expect(html).toMatch(/href="\/reports\/csv\/[^"]*from=2026-12-01T00%3A00%3A00.000Z&amp;to=2026-12-07T23%3A59%3A59.999Z/);
  });

  it("says so when the dates can't be used, and starts on 30 days without a warning", async () => {
    expect((await open(path, { from: "2026-12-07", to: "2026-12-01" })).html).toContain("showing the last 30 days");
    expect((await open(path, {})).html).not.toContain("showing the last 30 days");
  });
});

it.each(["/reports/bookings", "/reports/roi"] as const)("%s groups longer dates by week", async (path) => {
  const { queries } = await open(path, { from: "2026-10-01", to: "2026-11-30" });
  expect(queries.map((u) => u.searchParams.get("bucket")).filter(Boolean)).toContain("week");
});
