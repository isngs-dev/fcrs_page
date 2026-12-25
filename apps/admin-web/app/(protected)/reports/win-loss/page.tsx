/**
 * Win/loss report page (SR-9.5 D13/D10). Full symmetric read access for
 * CLIENT_ADMIN + CLIENT_AGENT, including revenue (D7).
 */
import Link from "next/link";
import { requireAnyRole } from "@/lib/auth";
import { getWinLossReport, resolveReportDates, resolveReportQuery } from "@/lib/reports";
import { ReportRange } from "@/app/(protected)/reports/report-range";
import { DownloadCsvLink } from "@/app/(protected)/reports/download-csv-link";
import { WinLossCards } from "@/app/(protected)/reports/win-loss/win-loss-cards";

interface PageProps {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

export default async function WinLossReportPage({ searchParams }: PageProps) {
  await requireAnyRole("CLIENT_ADMIN", "CLIENT_AGENT");

  const dates = resolveReportDates(await searchParams);

  const result = await getWinLossReport(dates.window);
  const csvQuery = resolveReportQuery(dates.window);

  return (
    <div className="flex flex-1 flex-col gap-[18px] p-[22px] sm:p-[28px]">
      <Link href="/reports" className="text-sm text-[var(--muted-foreground)] hover:underline">
        ← Back to reports
      </Link>

      <div className="flex flex-wrap items-center gap-3.5">
        <h1 className="text-xl font-bold text-[var(--foreground)]">Win / loss</h1>
        <div className="ml-auto flex flex-wrap items-end gap-3">
          <DownloadCsvLink report="win-loss" query={csvQuery} />
          <ReportRange basePath="/reports/win-loss" dates={dates} />
        </div>
      </div>

      <p className="text-[13px] text-[var(--muted-foreground)]">
        Closed deals only -- outcomes are grouped by when they closed, not when they were
        created or expected to close.
      </p>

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
        <div className="rounded-[14px] border border-[var(--border)] p-5">
          <WinLossCards data={result.data} />
        </div>
      )}
    </div>
  );
}
