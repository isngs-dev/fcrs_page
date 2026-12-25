/**
 * Lead sources report page (SR-19 D4/D10). Server-first: range state lives
 * in the URL, the server component fetches once per navigation. Mirrors
 * `leads-by-stage/page.tsx`'s shape exactly.
 */
import Link from "next/link";
import { requireAnyRole } from "@/lib/auth";
import { getLeadSourcesReport, resolveReportDates, resolveReportQuery } from "@/lib/reports";
import { ReportRange } from "@/app/(protected)/reports/report-range";
import { DownloadCsvLink } from "@/app/(protected)/reports/download-csv-link";
import { LeadSourcesDonut } from "@/app/(protected)/reports/lead-sources/lead-sources-donut";

interface PageProps {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

export default async function LeadSourcesPage({ searchParams }: PageProps) {
  await requireAnyRole("CLIENT_ADMIN", "CLIENT_AGENT");

  const dates = resolveReportDates(await searchParams);

  const result = await getLeadSourcesReport(dates.window);
  const csvQuery = resolveReportQuery(dates.window);

  return (
    <div className="flex flex-1 flex-col gap-[18px] p-[22px] sm:p-[28px]">
      <Link href="/reports" className="text-sm text-[var(--muted-foreground)] hover:underline">
        ← Back to reports
      </Link>

      <div className="flex flex-wrap items-center gap-3.5">
        <h1 className="text-xl font-bold text-[var(--foreground)]">Lead sources</h1>
        <div className="ml-auto flex flex-wrap items-end gap-3">
          <DownloadCsvLink report="lead-sources" query={csvQuery} />
          <ReportRange basePath="/reports/lead-sources" dates={dates} />
        </div>
      </div>

      <p className="text-[13px] text-[var(--muted-foreground)]">
        Where leads in this window came from. Shows whatever real sources exist -- never padded to
        match a fixed set of categories.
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
          <LeadSourcesDonut data={result.data} leadsPath="/leads" />
        </div>
      )}
    </div>
  );
}
