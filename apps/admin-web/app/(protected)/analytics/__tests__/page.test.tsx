/**
 * The client's own Analytics page (owner, 2026-12-21): no 7/30/90-day pills -- the From/To
 * dates are the window -- and the Conversations card opens /conversations.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import jwt from "jsonwebtoken";

const getMock = vi.fn();

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({ get: getMock })),
}));

vi.mock("next/navigation", () => ({
  redirect: vi.fn((url: string) => {
    throw new Error(`REDIRECT:${url}`);
  }),
}));

const AnalyticsPage = (await import("../page")).default;

const SECRET = process.env.JWT_SECRET as string;

const overview = {
  window: { from: "2026-11-21T00:00:00Z", to: "2026-12-21T00:00:00Z", bucket: "day" },
  totals: { conversations: 3, user_turns: 17, bot_turns: 17, decided_bot_turns: 16 },
  intent_distribution: {}, decision_distribution: {},
  fallback_rate: 0.33, deflection_rate: 0.67, grounded_rate: 0.62,
  schedule: { cta_conversations: 1, conversions: 1, conversion_rate: 1 },
  series: [],
};

function respond() {
  getMock.mockReturnValue({
    value: jwt.sign({ sub: "u-1", role: "CLIENT_ADMIN", tenant_id: "t-1", project_ids: [] }, SECRET, {
      algorithm: "HS256", expiresIn: "1h",
    }),
  });
  return vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(overview), { status: 200 }));
}

const render = async (p: Record<string, string> = {}) =>
  renderToStaticMarkup(await AnalyticsPage({ searchParams: Promise.resolve(p) }));

describe("AnalyticsPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("has no Date range pills; the From/To dates are the window", async () => {
    respond();
    const html = await render();
    expect(html).not.toContain("Date range");
    expect(html).not.toContain("90 days");
    expect(html).toContain(">From<");
    expect(html).toContain(">To<");
    expect(html).toMatch(/type="hidden" name="range" value="custom"/);
  });

  it("asks the backend for the picked dates", async () => {
    const fetchSpy = respond();
    const html = await render({ range: "custom", from: "2026-12-01", to: "2026-12-15" });
    const url = String(fetchSpy.mock.calls[0][0]);
    expect(url).toContain("/admin/analytics/overview");
    expect(url).toContain(`from=${encodeURIComponent(new Date("2026-12-01").toISOString())}`);
    expect(html).toContain('value="2026-12-15"');
  });

  it("the Conversations card opens the conversations", async () => {
    respond();
    expect(await render()).toContain('href="/conversations"');
  });

  it("Calls booked opens the conversations it counts, and Grounded rate is gone", async () => {
    respond();
    const html = await render();
    expect(html).toContain(
      'href="/conversations?booked=true&amp;from=2026-11-21T00%3A00%3A00Z&amp;to=2026-12-21T00%3A00%3A00Z"'
    );
    expect(html).not.toMatch(/grounded/i);
  });
});
