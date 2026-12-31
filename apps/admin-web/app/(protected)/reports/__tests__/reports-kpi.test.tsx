/**
 * The steps the funnel shows,
 * verified per this repo's established `environment: "node"`
 * `renderToStaticMarkup` pattern (see
 * `analytics/__tests__/analytics-charts-geometry.test.tsx`) -- no jsdom.
 */
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { FunnelSteps } from "@/app/(protected)/reports/funnel/funnel-steps";
import type { FunnelReport } from "@/lib/reports";

function makeFunnelReport(steps: { stage: string; count: number; dropOffRate: number | null }[]): FunnelReport {
  return {
    window: { from: "2026-07-01", to: "2026-07-08" },
    steps,
    disqualifiedCount: 0,
    overallConversionRate: 0.5,
  };
}

describe("FunnelSteps", () => {
  it("shows only Captured and Qualified, and no rates", () => {
    const html = renderToStaticMarkup(
      <FunnelSteps
        leadsPath="/leads"
        data={makeFunnelReport([
          { stage: "captured", count: 5, dropOffRate: null },
          { stage: "qualified", count: 9, dropOffRate: 0 },
          { stage: "contacted", count: 2, dropOffRate: 0.5 },
          { stage: "converted", count: 1, dropOffRate: 0.5 },
        ])}
      />
    );
    for (const kept of ["Captured", "Qualified"]) expect(html).toContain(kept);
    expect(html).not.toMatch(/in conversation|contacted|converted|overall|disqualified/i);
    // Each lead counts once, in its current stage, so a rate between two steps means nothing.
    expect(html).not.toMatch(/→|drop-off|\d% conversion/i);
  });

  // Owner, 2026-12-31: a bar opens the leads it counts, same client and dates.
  it.each(["/leads", "/clients/tenant-42/leads"])("opens the counted leads on %s", (leadsPath) => {
    const html = renderToStaticMarkup(
      <FunnelSteps
        leadsPath={leadsPath}
        data={makeFunnelReport([
          { stage: "captured", count: 5, dropOffRate: null },
          { stage: "qualified", count: 11, dropOffRate: 0 },
        ])}
      />
    );
    for (const stage of ["captured", "qualified"]) {
      expect(html).toContain(`href="${leadsPath}?stage=${stage}&amp;from=2026-07-01&amp;to=2026-07-08"`);
    }
    // role="img" would hide the links from screen readers.
    expect(html).not.toContain('role="img"');
  });
});
