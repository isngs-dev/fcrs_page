/**
 * A platform admin's analytics for one client (owner, 2026-12-21): no 7/30/90-day pills --
 * the From/To dates are the range -- and the Conversations card opens that client's
 * conversations.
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

const ClientAnalyticsPage = (await import("../page")).default;
const { AnalyticsCards } = await import("@/app/(protected)/analytics/analytics-cards");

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
    value: jwt.sign({ sub: "u-1", role: "PLATFORM_ADMIN", tenant_id: null, project_ids: [] }, SECRET, {
      algorithm: "HS256", expiresIn: "1h",
    }),
  });
  return vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(overview), { status: 200 }));
}

async function render(searchParams: Record<string, string> = {}): Promise<string> {
  return renderToStaticMarkup(
    await ClientAnalyticsPage({
      params: Promise.resolve({ tenantId: "tenant-1" }),
      searchParams: Promise.resolve(searchParams),
    })
  );
}

describe("ClientAnalyticsPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("has no Date range pills; the From/To dates are the range", async () => {
    respond();
    const html = await render();
    expect(html).not.toContain("Date range");
    expect(html).not.toContain("30 days");
    expect(html).toContain(">From<");
    expect(html).toContain(">To<");
    expect(html).toMatch(/type="hidden" name="range" value="custom"/);
  });

  it("asks the backend for the picked dates, through this client's route", async () => {
    const fetchSpy = respond();
    const html = await render({ range: "custom", from: "2026-12-01", to: "2026-12-15", bucket: "week" });
    const url = String(fetchSpy.mock.calls[0][0]);
    expect(url).toContain("/admin/tenants/tenant-1/analytics/overview");
    expect(url).toContain(`from=${encodeURIComponent(new Date("2026-12-01").toISOString())}`);
    expect(url).toContain(`to=${encodeURIComponent(new Date("2026-12-15").toISOString())}`);
    expect(html).toContain('value="2026-12-01"');
  });

  it("without dates it shows the default window", async () => {
    const fetchSpy = respond();
    await render();
    const url = new URL(String(fetchSpy.mock.calls[0][0]), "http://x");
    const days = (Date.parse(url.searchParams.get("to")!) - Date.parse(url.searchParams.get("from")!)) / 86_400_000;
    expect(Math.round(days)).toBe(30);
  });

  it("the Conversations card opens this client's conversations", async () => {
    respond();
    const html = await render();
    expect(html).toContain('href="/clients/tenant-1/conversations"');
  });
});

describe("AnalyticsCards", () => {
  it("links the Conversations card only when given a page", async () => {
    const data = {
      window: { from: "a", to: "b", bucket: "day" as const },
      totals: { conversations: 3, userTurns: 17, botTurns: 17, decidedBotTurns: 16 },
      intentDistribution: {}, decisionDistribution: {},
      fallbackRate: 0.33, deflectionRate: 0.67, groundedRate: 0.62,
      schedule: { ctaConversations: 1, conversions: 1, conversionRate: 1 },
      series: [],
    };
    expect(renderToStaticMarkup(<AnalyticsCards data={data} conversationsHref="/conversations" />)).toContain(
      'href="/conversations"'
    );
    expect(renderToStaticMarkup(<AnalyticsCards data={data} />)).not.toContain("href=");
  });
});
