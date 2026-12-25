import { afterEach, describe, expect, it, vi } from "vitest";

const getMock = vi.fn();

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({ get: getMock })),
}));

const { fillSeries, getChatbotHub, resolveHubQuery, resolveHubRange } = await import("@/lib/hub");

const overview = {
  window: { from: "2026-07-01T00:00:00.000Z", to: "2026-07-21T00:00:00.000Z", bucket: "day" },
  totals: { conversations: 4, user_turns: 8, bot_turns: 8, decided_bot_turns: 6 },
  intent_distribution: { pricing: 2 },
  decision_distribution: { answer: 3, escalate: 1, clarify: 0, blocked: 0 },
  fallback_rate: null,
  deflection_rate: null,
  grounded_rate: 1,
  schedule: { cta_conversations: 1, conversions: 0, conversion_rate: null },
  series: [
    {
      bucket_start: "2026-07-20T00:00:00.000Z",
      conversations: 4,
      answers: 3,
      escalations: 1,
      bookings: 0,
    },
  ],
};

describe("getChatbotHub", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("composes only the existing analytics overview, active-conversation, and closed-conversation facts", async () => {
    getMock.mockReturnValue(undefined);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify(overview), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            items: [
              {
                conversation_id: "conversation-1",
                status: "active",
                channel: "widget",
                visitor_id: null,
                started_at: "2026-07-20T10:00:00.000Z",
                ended_at: null,
                message_count: 4,
                summary: "Asked about pricing",
              },
            ],
            total: 2,
            limit: 1,
            offset: 0,
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], total: 26, limit: 1, offset: 0 }), { status: 200 })
      );

    const result = await getChatbotHub({ period: "year" });

    expect(result.status).toBe("ok");
    if (result.status === "ok") {
      expect(result.data.analytics.deflectionRate).toBeNull();
      expect(result.data.analytics.decisionDistribution.answer).toBe(3);
      expect(result.data.activeConversations.total).toBe(2);
      expect(result.data.activeConversations.items[0]?.summary).toBe("Asked about pricing");
      expect(result.data.closedConversations.total).toBe(26);
    }
    expect(fetchSpy).toHaveBeenCalledTimes(3);
    const firstUrl = new URL(fetchSpy.mock.calls[0]?.[0] as string);
    const secondUrl = new URL(fetchSpy.mock.calls[1]?.[0] as string);
    const thirdUrl = new URL(fetchSpy.mock.calls[2]?.[0] as string);
    expect(firstUrl.pathname).toBe("/admin/analytics/overview");
    expect(firstUrl.searchParams.get("bucket")).toBe("week");
    expect(secondUrl.pathname).toBe("/admin/conversations");
    expect(secondUrl.searchParams.get("status")).toBe("active");
    // SR-12 D3: the active-conversations read now fetches up to 3 items so the
    // "Answered by chatbot" card can render an honest multi-row activity list.
    expect(secondUrl.searchParams.get("limit")).toBe("3");
    expect(thirdUrl.pathname).toBe("/admin/conversations");
    expect(thirdUrl.searchParams.get("status")).toBe("ended");
    expect(thirdUrl.searchParams.get("limit")).toBe("1");
  });

  it("maps all 3 active-conversation items through unchanged (no padding, no fabrication) when the endpoint returns 3", async () => {
    getMock.mockReturnValue(undefined);
    const threeItems = [0, 1, 2].map((n) => ({
      conversation_id: `conversation-${n}`,
      status: "active",
      channel: "widget",
      visitor_id: null,
      started_at: `2026-07-20T1${n}:00:00.000Z`,
      ended_at: null,
      message_count: n + 1,
      summary: n === 1 ? null : `Summary ${n}`,
    }));
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify(overview), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: threeItems, total: 3, limit: 3, offset: 0 }), { status: 200 })
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), { status: 200 })
      );

    const result = await getChatbotHub({ period: "month" });

    expect(result.status).toBe("ok");
    if (result.status === "ok") {
      const items = result.data.activeConversations.items;
      expect(items).toHaveLength(3);
      expect(items[0]?.conversationId).toBe("conversation-0");
      expect(items[1]?.summary).toBeNull();
      expect(items[2]?.messageCount).toBe(3);
    }
  });

  it("returns exactly the real number of active items (1) without padding to 3", async () => {
    getMock.mockReturnValue(undefined);
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify(overview), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            items: [
              {
                conversation_id: "conversation-solo",
                status: "active",
                channel: "widget",
                visitor_id: null,
                started_at: "2026-07-20T10:00:00.000Z",
                ended_at: null,
                message_count: 2,
                summary: null,
              },
            ],
            total: 1,
            limit: 3,
            offset: 0,
          }),
          { status: 200 }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), { status: 200 })
      );

    const result = await getChatbotHub({ period: "month" });

    expect(result.status).toBe("ok");
    if (result.status === "ok") {
      expect(result.data.activeConversations.items).toHaveLength(1);
    }
  });

  it("returns 0 (not fabricated) closed conversations for a zero tenant", async () => {
    getMock.mockReturnValue(undefined);
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ...overview, totals: { ...overview.totals, conversations: 0 }, series: [] }), {
          status: 200,
        })
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), { status: 200 })
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), { status: 200 })
      );

    const result = await getChatbotHub({ period: "month" });

    expect(result.status).toBe("ok");
    if (result.status === "ok") {
      expect(result.data.closedConversations.total).toBe(0);
    }
  });

  it("returns an explicit error with correlation id rather than fabricated hub values", async () => {
    getMock.mockReturnValue(undefined);
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({ error_code: "INTERNAL_SERVER_ERROR", message: "unavailable", correlation_id: "corr-hub" }),
        { status: 500 }
      )
    );

    const result = await getChatbotHub({ period: "month" });

    expect(result).toEqual({
      status: "error",
      message: expect.stringMatching(/could not be loaded/i),
      correlationId: "corr-hub",
    });
    expect("data" in result).toBe(false);
  });

  it("returns the error hub (no partial/fabricated data) when only the closed-conversations read fails", async () => {
    getMock.mockReturnValue(undefined);
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify(overview), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], total: 2, limit: 1, offset: 0 }), { status: 200 })
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ error_code: "INTERNAL_SERVER_ERROR", message: "unavailable", correlation_id: "corr-closed" }),
          { status: 500 }
        )
      );

    const result = await getChatbotHub({ period: "month" });

    expect(result.status).toBe("error");
    expect("data" in result).toBe(false);
  });

  it("keeps the URL window server-owned and rejects unsupported periods", () => {
    const query = new URLSearchParams(resolveHubQuery({ period: "year" }));
    expect(query.get("bucket")).toBe("week");
    expect(query.get("from")).toBeTruthy();
    expect(query.get("to")).toBeTruthy();

    const fallbackQuery = new URLSearchParams(resolveHubQuery({ period: "unknown" }));
    expect(fallbackQuery.get("bucket")).toBe("day");
  });

  it("a chosen date range becomes whole UTC days, and wins over the period", () => {
    const query = new URLSearchParams(
      resolveHubQuery({ period: "year", from: "2026-12-07", to: "2026-12-13" })
    );
    expect(query.get("from")).toBe("2026-12-07T00:00:00.000Z");
    expect(query.get("to")).toBe("2026-12-13T23:59:59.999Z");
  });

  // Owner, 2026-12-25: no Day/Week switch -- the length of the dates decides.
  it.each([
    ["2026-10-01", "2026-10-31", "day"],
    ["2026-10-01", "2026-11-01", "week"],
  ])("groups %s to %s by %s", (from, to, bucket) => {
    expect(new URLSearchParams(resolveHubQuery({ from, to })).get("bucket")).toBe(bucket);
  });

  it("defaults to the last 7 days, today included", () => {
    const now = new Date("2026-12-14T15:30:00Z");
    expect(resolveHubRange({}, now)).toEqual({ from: "2026-12-08", to: "2026-12-14", custom: false });
  });

  it.each([
    [{ from: "2026-12-13", to: "2026-12-07" }],
    [{ from: "2026-02-31", to: "2026-03-02" }],
    [{ from: "yesterday", to: "2026-12-14" }],
    [{ from: "2025-01-01", to: "2026-12-14" }],
  ])("ignores a range that is backwards, unreal, malformed or longer than the API allows: %o", (range) => {
    const now = new Date("2026-12-14T15:30:00Z");
    expect(resolveHubRange({ period: "week", ...range }, now).custom).toBe(false);
  });
});

describe("fillSeries", () => {
  const real = (bucketStart: string, answers: number) => ({
    bucketStart,
    conversations: answers,
    answers,
    escalations: 0,
    bookings: 0,
  });

  it("gives every day of the window a bucket, zero when nothing happened", () => {
    const filled = fillSeries(
      [real("2026-12-09T00:00:00+00:00", 2), real("2026-12-10T00:00:00+00:00", 1)],
      "2026-12-08T00:00:00.000Z",
      "2026-12-14T23:59:59.999Z",
      "day"
    );
    expect(filled.map((e) => e.bucketStart.slice(0, 10))).toEqual([
      "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14",
    ]);
    expect(filled.map((e) => e.answers)).toEqual([0, 2, 1, 0, 0, 0, 0]);
  });

  it("week buckets start on Monday, like the API's date_trunc", () => {
    const filled = fillSeries([], "2026-12-02T00:00:00.000Z", "2026-12-14T23:59:59.999Z", "week");
    expect(filled.map((e) => e.bucketStart.slice(0, 10))).toEqual(["2026-11-30", "2026-12-07", "2026-12-14"]);
  });

  it("never drops a real bucket that doesn't land on the grid", () => {
    const filled = fillSeries(
      [real("2026-12-09T05:30:00+00:00", 3)],
      "2026-12-09T00:00:00.000Z",
      "2026-12-10T23:59:59.999Z",
      "day"
    );
    expect(filled.reduce((sum, e) => sum + e.answers, 0)).toBe(3);
  });
});
