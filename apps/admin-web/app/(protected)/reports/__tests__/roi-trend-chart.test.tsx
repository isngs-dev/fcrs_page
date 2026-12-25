/** Owner, 2026-12-25: the trend chart has labelled axes and shows its numbers on hover. */
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { BookingsReport, LeadsOverTimeReport } from "@/lib/reports";
import { RoiTrendChart } from "@/app/(protected)/reports/roi/roi-trend-chart";

function render(bucket: string, leads: [string, number][], bookings: [string, number][] = []): string {
  const window = { from: "", to: "", bucket };
  return renderToStaticMarkup(
    <RoiTrendChart
      leads={{ window, series: leads.map(([bucketStart, count]) => ({ bucketStart, count })) } as unknown as LeadsOverTimeReport}
      bookings={
        {
          window,
          series: bookings.map(([bucketStart, n]) => ({ bucketStart, totalExcludingCancelled: n })),
        } as unknown as BookingsReport
      }
    />
  );
}

/** The numbers down the left side. */
const yLabels = (html: string) => [...html.matchAll(/text-anchor="end">(\d+)</g)].map((m) => Number(m[1]));

describe("RoiTrendChart", () => {
  it("names both axes and puts every point's date and numbers in its hover box", () => {
    const html = render("day", [["2026-12-02T00:00:00Z", 4]], [["2026-12-02T00:00:00+00:00", 1]]);
    expect(html).toContain(">Date</text>");
    expect(html).toContain(">Leads / appointments</text>");
    expect(yLabels(html)).toEqual([0, 1, 2, 3, 4]);
    expect(html).toContain("group-hover:opacity-100");
    expect(html).toContain(">Leads generated: 4<");
    expect(html).toContain(">Appointments booked: 1<");
  });

  it.each([
    ["day", "2026-12-02", "2026-12-05", ["Dec 2", "Dec 3", "Dec 4", "Dec 5"]],
    ["week", "2026-11-30", "2026-12-14", ["Nov 30", "Dec 7", "Dec 14"]],
    ["month", "2026-10-01", "2026-12-01", ["Oct 26", "Nov 26", "Dec 26"]],
  ])("shows a %s with nothing in it as 0 instead of skipping it", (bucket, first, last, labels) => {
    const html = render(bucket, [[`${first}T00:00:00Z`, 3], [`${last}T00:00:00Z`, 2]]);
    expect([...html.matchAll(/<td>([A-Z][^<]*)<\/td>/g)].map((m) => m[1])).toEqual(labels);
    expect(html).toContain(">Leads generated: 0<");
  });

  it.each([1, 5, 6, 23, 99, 100, 1234])("keeps the left side to a few whole numbers that cover %i", (max) => {
    const labels = yLabels(render("day", [["2026-12-02T00:00:00Z", max]]));
    expect(labels.length).toBeLessThanOrEqual(6);
    expect(labels.at(-1)).toBeGreaterThanOrEqual(max);
    expect(labels.every(Number.isInteger)).toBe(true);
  });
});
