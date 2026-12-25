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

const twoBooked = () =>
  new Response(
    JSON.stringify({ items: [], total: 11, limit: 25, offset: 0, journey_counts: { qualified: 8, meeting_booked: 2 } }),
    { status: 200 }
  );

function respond(leads: () => Response = twoBooked) {
  getMock.mockReturnValue({
    value: jwt.sign({ sub: "u-1", role: "CLIENT_ADMIN", tenant_id: "t-1", project_ids: [] }, SECRET, {
      algorithm: "HS256", expiresIn: "1h",
    }),
  });
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    String(input).includes("/admin/leads")
      ? leads()
      : new Response(JSON.stringify(overview), { status: 200 })
  );
}

const render = async (p: Record<string, string> = {}) =>
  renderToStaticMarkup(await AnalyticsPage({ searchParams: Promise.resolve(p) }));

describe("AnalyticsPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("has no Date range pills or Bucket box; the From/To dates are the window", async () => {
    respond();
    const html = await render();
    expect(html).not.toContain("Date range");
    expect(html).not.toContain("90 days");
    expect(html).toContain(">From<");
    expect(html).toContain(">To<");
    expect(html).not.toMatch(/>Bucket<|name="bucket"/); // owner, 2026-12-25
  });

  it("asks the backend for the picked dates", async () => {
    const fetchSpy = respond();
    const html = await render({ from: "2026-12-01", to: "2026-12-15" });
    const url = fetchSpy.mock.calls.map((c) => String(c[0])).find((u) => u.includes("/admin/analytics/overview"))!;
    expect(Object.fromEntries(new URL(url).searchParams)).toEqual({
      from: "2026-12-01T00:00:00.000Z", to: "2026-12-15T23:59:59.999Z", bucket: "day",
    });
    expect(html).toContain('value="2026-12-15"');
  });

  it("groups longer dates by week, and says so when the dates can't be used", async () => {
    const fetchSpy = respond();
    expect(await render({ from: "2026-10-01", to: "2026-11-30" })).not.toContain("showing the last 30 days");
    expect(fetchSpy.mock.calls.map((c) => String(c[0])).join()).toContain("bucket=week");
    expect(await render({ from: "2026-12-15", to: "2026-12-01" })).toContain("showing the last 30 days");
  });

  it("the Conversations card opens the conversations", async () => {
    respond();
    expect(await render()).toContain('href="/conversations"');
  });

  it("Calls booked opens the leads with a meeting booked, and Grounded rate is gone", async () => {
    respond();
    const html = await render();
    expect(html).toContain('href="/leads?journey=meeting_booked"');
    // The box shows the "Meeting booked" pill's number (2), not the chats' own count (1).
    expect(html).toMatch(/CALLS BOOKED<\/span><span[^>]*>2</);
    expect(html).not.toMatch(/grounded/i);
  });

  it("shows no Calls booked number, rather than a wrong one, when the leads can't be read", async () => {
    respond(() => new Response(JSON.stringify({ error_code: "X" }), { status: 500 }));
    const html = await render();
    expect(html).toMatch(/CALLS BOOKED<\/span><span[^>]*>—</);
    expect(html).toContain("load the leads");
  });
});
