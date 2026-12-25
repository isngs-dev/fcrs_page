/**
 * The dashboard's date range: the Responses card offers From/To dates for
 * the window it shows, and "New conversations" labels its bars by date.
 */
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ResponsesOverTimeCard } from "@/app/(protected)/dashboard-responses-card";
import { DashboardHero } from "@/app/(protected)/dashboard-hero";
import type { ChatbotHub } from "@/lib/hub";

const days = ["08", "09", "10", "11", "12", "13", "14"];

const hub: ChatbotHub = {
  analytics: {
    window: { from: "2026-12-08T00:00:00.000Z", to: "2026-12-14T23:59:59.999Z", bucket: "day" },
    totals: { conversations: 3, userTurns: 3, botTurns: 3, decidedBotTurns: 3 },
    intentDistribution: {},
    decisionDistribution: {},
    fallbackRate: null,
    deflectionRate: null,
    groundedRate: null,
    schedule: { ctaConversations: 0, conversions: 0, conversionRate: null },
    series: days.map((day) => ({
      bucketStart: `2026-12-${day}T00:00:00.000Z`,
      conversations: day === "09" ? 2 : 0,
      answers: day === "09" ? 2 : 0,
      escalations: 0,
      bookings: 0,
    })),
  },
  activeConversations: { total: 0, items: [] },
  closedConversations: { total: 3 },
  period: "week",
  bucket: "day",
  range: { from: "2026-12-08", to: "2026-12-14", custom: true },
};

describe("Responses over time -- date range", () => {
  const html = renderToStaticMarkup(<ResponsesOverTimeCard hub={hub} />);

  it("offers From/To dates prefilled with the window being shown", () => {
    expect(html).toMatch(/<input type="date"[^>]*name="from" value="2026-12-08"/);
    expect(html).toMatch(/<input type="date"[^>]*name="to" value="2026-12-14"/);
  });

  it("has no Day/Week switch (owner, 2026-12-25)", () => {
    expect(html).not.toMatch(/name="bucket"|type="radio"/);
  });

  it("draws one bar per day of the week, empty days included, labelled in UTC", () => {
    expect(html.match(/answered, \d+ escalated/g)).toHaveLength(7);
    expect(html).toContain("Dec 8");
    expect(html).toContain("Dec 14");
  });
});

describe("New conversations -- dates, not weekdays", () => {
  const html = renderToStaticMarkup(<DashboardHero hub={hub} />);

  it("labels each bar with its date", () => {
    expect(html).toContain(">Dec 9<");
    expect(html).not.toContain(">Wed<");
  });
});
