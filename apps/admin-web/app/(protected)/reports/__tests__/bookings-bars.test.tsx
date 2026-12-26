/** Owner, 2026-12-26: wider booking bars, centred over their date. */
import { expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { BookingsReport } from "@/lib/reports";
import { BookingsBars } from "@/app/(protected)/reports/bookings/bookings-bars";

it("draws a bar only for the statuses a date has, so empty ones leave no gap", () => {
  const day = (d: string, booked: number, cancelled: number) => ({
    bucketStart: `2026-12-${d}T00:00:00Z`, booked, completed: 0, noShow: 0, cancelled, totalExcludingCancelled: booked,
  });
  const html = renderToStaticMarkup(
    <BookingsBars
      data={{ window: { from: "", to: "", bucket: "day" }, series: [day("02", 1, 0), day("09", 2, 1)] } as unknown as BookingsReport}
    />
  );
  expect([...html.matchAll(/style="height:(\d+)%/g)].map((m) => m[1])).toEqual(["50", "100", "50"]);
});
