/**
 * Bookings report page (SR-9.5 D5/D10).
 */
import Link from "next/link";
import { requireAnyRole } from "@/lib/auth";
import {
  getBookingsReport,
  resolveBookingsQuery,
  resolveReportDates,
} from "@/lib/reports";
import { ReportRange } from "@/app/(protected)/reports/report-range";
import { DownloadCsvLink } from "@/app/(protected)/reports/download-csv-link";
import { BookingsBars } from "@/app/(protected)/reports/bookings/bookings-bars";

interface PageProps {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

export default async function BookingsReportPage({ searchParams }: PageProps) {
  await requireAnyRole("CLIENT_ADMIN", "CLIENT_AGENT");

  const dates = resolveReportDates(await searchParams);
  const bucketed = { ...dates.window, bucket: dates.bucket };

  const result = await getBookingsReport(bucketed);
  const csvQuery = resolveBookingsQuery(bucketed);

  return (
    <div className="flex flex-1 flex-col gap-[18px] p-[22px] sm:p-[28px]">
      <Link href="/reports" className="text-sm text-[var(--muted-foreground)] hover:underline">
        ← Back to reports
      </Link>

      <div className="flex flex-wrap items-center gap-3.5">
        <h1 className="text-xl font-bold text-[var(--foreground)]">Bookings</h1>
        <div className="ml-auto flex flex-wrap items-end gap-3">
          <DownloadCsvLink report="bookings" query={csvQuery} />
          <ReportRange basePath="/reports/bookings" dates={dates} />
        </div>
      </div>

      {result.status === "error" ? (
        <p
          role="alert"
          className="rounded-[14px] border border-[var(--danger-fg)]/40 bg-[var(--danger-bg)]/60 p-4 text-sm text-[var(--danger-fg)]"
        >
          {result.message}
          {result.correlationId ? (
            <span className="block text-xs text-[var(--danger-fg)]/80">
              Correlation ID: {result.correlationId}
            </span>
          ) : null}
        </p>
      ) : (
        <div className="flex flex-col gap-4 rounded-[14px] border border-[var(--border)] p-5">
          <div className="flex flex-wrap items-baseline gap-4 text-sm">
            <span className="font-bold text-[var(--foreground)]">
              {result.data.totals.totalExcludingCancelled.toLocaleString()} active bookings
            </span>
            <span className="text-[var(--muted-foreground)]">
              {result.data.totals.cancelled.toLocaleString()} cancelled
            </span>
          </div>
          <BookingsBars data={result.data} />
        </div>
      )}
    </div>
  );
}
