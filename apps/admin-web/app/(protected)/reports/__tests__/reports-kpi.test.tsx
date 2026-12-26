/**
 * SR-30 S5 -- coverage for the Reports "Avg deal" KPI tile's null/currency
 * rules (D30-10) and the steps the funnel shows,
 * verified per this repo's established `environment: "node"`
 * `renderToStaticMarkup` pattern (see
 * `analytics/__tests__/analytics-charts-geometry.test.tsx`) -- no jsdom.
 */
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { formatDealSize } from "@/app/(protected)/reports/reports-kpi-presentation";
import { FunnelSteps } from "@/app/(protected)/reports/funnel/funnel-steps";
import type { FunnelReport } from "@/lib/reports";

describe("formatDealSize (D30-10)", () => {
  it("renders 'No data' for a null avgDealSize, never $0", () => {
    expect(formatDealSize(null, "USD", true)).toBe("No data");
  });

  it("renders a real zero as a numeric zero, not 'No data'", () => {
    expect(formatDealSize("0", "USD", true)).not.toBe("No data");
    expect(formatDealSize("0", "USD", true)).toContain("0");
  });

  it("renders no currency symbol when currencyConfigured is false", () => {
    const value = formatDealSize("4800", "USD", false);
    expect(value).not.toContain("$");
    expect(value).toContain("USD");
  });

  it("renders a $ symbol for USD when currencyConfigured is true", () => {
    expect(formatDealSize("4800", "USD", true)).toContain("$");
  });

  it("abbreviates large amounts with a k suffix", () => {
    expect(formatDealSize("4800", "USD", true)).toMatch(/4\.8k/);
  });
});

function makeFunnelReport(steps: { stage: string; count: number; dropOffRate: number | null }[]): FunnelReport {
  return {
    window: { from: "2026-07-01", to: "2026-07-08" },
    steps,
    disqualifiedCount: 0,
    overallConversionRate: 0.5,
  };
}

describe("FunnelSteps", () => {
  it("shows no In conversation or Converted step, and no rates", () => {
    const html = renderToStaticMarkup(
      <FunnelSteps
        data={makeFunnelReport([
          { stage: "captured", count: 5, dropOffRate: null },
          { stage: "qualified", count: 9, dropOffRate: 0 },
          { stage: "contacted", count: 2, dropOffRate: 0.5 },
          { stage: "converted", count: 1, dropOffRate: 0.5 },
        ])}
      />
    );
    for (const kept of ["Captured", "Qualified", "Disqualified"]) expect(html).toContain(kept);
    expect(html).not.toMatch(/in conversation|contacted|converted|overall/i);
    // Each lead counts once, in its current stage, so a rate between two steps means nothing.
    expect(html).not.toMatch(/→|drop-off|\d% conversion/i);
  });
});
