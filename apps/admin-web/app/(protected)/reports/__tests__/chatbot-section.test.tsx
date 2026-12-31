/**
 * The client's chatbot numbers live on Reports (owner, 2026-12-29: no separate Analytics
 * page). The From/To dates are the window, and the Conversations card opens /conversations.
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

const ReportsPage = (await import("../page")).default;
const AnalyticsPage = (await import("@/app/(protected)/analytics/page")).default;

const SECRET = process.env.JWT_SECRET as string;

const overview = {
  window: { from: "2026-11-21T00:00:00Z", to: "2026-12-21T00:00:00Z", bucket: "day" },
  totals: { conversations: 3, user_turns: 17, bot_turns: 17, decided_bot_turns: 16 },
  intent_distribution: { ask_name: 4 }, decision_distribution: { answer: 13, escalate: 3 },
  fallback_rate: 0.33, deflection_rate: 0.67, grounded_rate: 0.62,
  schedule: { cta_conversations: 1, conversions: 1, conversion_rate: 1 },
  series: [{ bucket_start: "2026-12-01T00:00:00Z", conversations: 3, answers: 13,
    escalations: 3, bookings: 1 }],
};

const twoBooked = () =>
  new Response(
    JSON.stringify({ items: [], total: 11, limit: 25, offset: 0, journey_counts: { qualified: 8, meeting_booked: 2 } }),
    { status: 200 }
  );

function respond(leads: () => Response = twoBooked, chat: object = overview) {
  getMock.mockReturnValue({
    value: jwt.sign({ sub: "u-1", role: "CLIENT_ADMIN", tenant_id: "t-1", project_ids: [] }, SECRET, {
      algorithm: "HS256", expiresIn: "1h",
    }),
  });
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    String(input).includes("/admin/leads")
      ? leads()
      : String(input).includes("/admin/analytics/overview")
        ? new Response(JSON.stringify(chat), { status: 200 })
        : new Response(JSON.stringify({ error_code: "X" }), { status: 500 })
  );
}

const render = async (p: Record<string, string> = {}) =>
  renderToStaticMarkup(await ReportsPage({ searchParams: Promise.resolve(p) }));

describe("the chatbot numbers on Reports", () => {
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

  // Owner, 2026-12-31: each row opens the chats with that kind of reply, same dates.
  it("Top intents and Decision mix open the conversations they count", async () => {
    respond();
    const html = await render();
    const dates = "from=2026-11-21T00%3A00%3A00Z&amp;to=2026-12-21T00%3A00%3A00Z";
    for (const reply of ["intent=ask_name", "decision=answer", "decision=escalate"]) {
      expect(html).toContain(`href="/conversations?${reply}&amp;${dates}"`);
    }
  });

  it("shows everything the Analytics page had", async () => {
    respond();
    const html = await render();
    for (const text of ["Chatbot conversations", "2 of 3 deflected", "User turns", "Decided bot turns",
      "Schedule CTAs shown", "Conversation volume", "Top intents", "Asked for name", "Time series"]) {
      expect(html).toContain(text);
    }
    expect(html).not.toMatch(/Top questions|Peak hours/); // never had any data
  });

  it("says there was no chat activity instead of drawing empty charts", async () => {
    respond(twoBooked, { ...overview, totals: { conversations: 0, user_turns: 0, bot_turns: 0, decided_bot_turns: 0 } });
    const html = await render();
    expect(html).toContain("No conversation activity in this window yet.");
    expect(html).not.toContain("Conversation volume");
  });

  it("keeps the rest of Reports when the chatbot numbers can't be loaded", async () => {
    respond();
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ error_code: "X" }), { status: 500 }));
    const html = await render();
    expect(html).toContain('role="alert"');
    expect(html).toContain("Lead pipeline");
  });

  it("old /analytics links land on Reports", () => {
    expect(() => AnalyticsPage()).toThrow("REDIRECT:/reports");
  });

  it("prints at most six dates under the volume chart, so a month of them stays readable", async () => {
    const series = Array.from({ length: 30 }, (_, i) => ({
      bucket_start: new Date(Date.UTC(2026, 11, 1 + i, 12)).toISOString(), conversations: 1, answers: 1, escalations: 0, bookings: 0,
    }));
    respond(twoBooked, { ...overview, series });
    const labels = (await render()).match(/<div class="flex justify-between text-\[10.5px\][^>]*>(.*?)<\/div>/)![1];
    expect(labels.match(/<span/g)).toHaveLength(6);
  });

  it("has the same cards as the platform admin's page, and no win/loss, agent or conversion numbers", async () => {
    const fetchSpy = respond();
    const html = await render();
    for (const title of ["Lead pipeline", "Lead sources", "Leads by follow-up status", "Leads &amp; bookings over time", "Bookings"]) {
      expect(html).toContain(`>${title}</h2>`);
    }
    // Owner, 2026-12-29: removed here as they were for the platform admin.
    expect(html).not.toMatch(/>Won<|Win rate|Avg deal|Agent performance|Recent conversions|Full reports/);
    expect(html).not.toMatch(/href="\/reports\/(?!csv\/)/);
    const paths = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(paths.join()).not.toMatch(/win-loss|agent-performance|recent-conversions|\/users/);
    // A client only ever asks for its own data; the backend picks the tenant from the session.
    expect(paths.join() + html).not.toMatch(/\/admin\/tenants\/|tenant_id|\/clients\//);
  });

  it("names every topic and action in plain words, a new one included", async () => {
    // Everything the chatbot records today (services/api orchestrator).
    const intents = ["question", "chitchat", "scheduling_request", "off_topic", "other", "ask_name", "ask_phone",
      "ask_email", "email_captured", "phone_captured", "wrap_up", "wrap_up_phone", "chat_goodbye", "email_only",
      "booking_offer", "booking_offer_number", "booking_offer_declined", "call_now", "voice_call", "qual_answer",
      "reschedule_offer", "reschedule_declined", "unclassified", "brand_new_topic"];
    const count = (keys: string[]) => Object.fromEntries(keys.map((k) => [k, 1]));
    respond(twoBooked, { ...overview, intent_distribution: count(intents),
      decision_distribution: count(["answer", "clarify", "escalate", "blocked", "identity_gate"]) });
    const html = (await render()).replace(/href="[^"]*"/g, ""); // what people read, not the links
    for (const raw of [...intents, "identity_gate"].filter((k) => k.includes("_"))) expect(html).not.toContain(raw);
    expect(html).toContain("Brand new topic");
    const names = [...html.matchAll(/<span class="truncate[^"]*">([^<]*)</g)].map((m) => m[1]);
    expect(names).toHaveLength(intents.length);
    expect(new Set(names).size).toBe(intents.length); // no two topics share a name
  });
});
