/**
 * A client's reports, all on one page (platform-admin console). Owner,
 * 2026-12-23: no links out to separate report pages, no win/loss numbers, no
 * agent performance and no recent conversions; clients keep those in their
 * own `app/(protected)/reports/**`, whose charts and fetchers this reuses.
 *
 * Every fetch passes the route's `{tenantId}`, so it targets the
 * PLATFORM_ADMIN surface `/admin/tenants/{tenantId}/analytics/reports/*`. No
 * page-level `requireRole` -- `clients/[tenantId]/layout.tsx` gates
 * PLATFORM_ADMIN for the whole subtree.
 */
import type { ReactNode } from "react";
import Link from "next/link";
import { countMeetingsBooked } from "@/lib/leads";
import {
  ANALYTICS_RANGES,
  DEFAULT_BUCKET,
  DEFAULT_RANGE_KEY,
  getAnalyticsOverview,
  type AnalyticsRangeKey,
} from "@/lib/analytics";
import {
  getLeadsByStageReport,
  getFunnelReport,
  getLeadSourcesReport,
  getBookingsReport,
  getLeadsOverTimeReport,
  resolveBookingsQuery,
  resolveReportQuery,
  DEFAULT_REPORT_BUCKET,
  REPORT_BUCKETS,
  type ReportBucket,
  type ReportName,
} from "@/lib/reports";
import { SoftCard } from "@/components/admin/soft-card";
import { ReportRange } from "@/app/(protected)/reports/report-range";
import { DownloadCsvLink } from "@/app/(protected)/reports/download-csv-link";
import { FunnelSteps } from "@/app/(protected)/reports/funnel/funnel-steps";
import { LeadSourcesDonut } from "@/app/(protected)/reports/lead-sources/lead-sources-donut";
import { StageBars } from "@/app/(protected)/reports/leads-by-stage/stage-bars";
import { BookingsBars } from "@/app/(protected)/reports/bookings/bookings-bars";
import { RoiTrendChart } from "@/app/(protected)/reports/roi/roi-trend-chart";
import { AnalyticsCards } from "@/app/(protected)/analytics/analytics-cards";

interface PageProps {
  params: Promise<{ tenantId: string }>;
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

function firstValue(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

const ALL_RANGE_KEYS: readonly string[] = ANALYTICS_RANGES.map((r) => r.key);

/** A headline number; with `href` the whole box opens the leads it counts. */
function KpiTile({ label, value, href }: { label: string; value: string; href?: string }) {
  const tile = (
    <SoftCard className="p-4">
      <div className="text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">
        {label}
      </div>
      <div className="mt-2 flex items-baseline gap-2">
        <div className="text-[30px] font-bold text-foreground">{value}</div>
      </div>
    </SoftCard>
  );
  return href ? (
    <Link
      href={href}
      className="block rounded-[12px] no-underline transition-transform hover:-translate-y-0.5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
    >
      {tile}
    </Link>
  ) : (
    tile
  );
}

function ErrorNote({ message, correlationId }: { message: string; correlationId: string }) {
  return (
    <p role="alert" className="rounded-[14px] border border-[var(--danger-fg)]/40 bg-[var(--danger-bg)]/60 p-4 text-sm text-[var(--danger-fg)]">
      {message}
      {correlationId ? (
        <span className="block text-xs text-[var(--danger-fg)]/80">Correlation ID: {correlationId}</span>
      ) : null}
    </p>
  );
}

/** One report: its title, its CSV download, and its chart (or the error). */
function ReportCard({
  title,
  report,
  query,
  tenantId,
  className = "",
  children,
}: {
  title: string;
  report: ReportName;
  query: string;
  tenantId: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <SoftCard className={`min-w-0 p-5 ${className}`}>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[15px] font-bold text-foreground">{title}</h2>
        <DownloadCsvLink report={report} query={query} tenantId={tenantId} />
      </div>
      {children}
    </SoftCard>
  );
}

export default async function ClientReportsIndexPage({ params, searchParams }: PageProps) {
  const { tenantId } = await params;
  const basePath = `/clients/${tenantId}/reports`;

  const resolvedSearchParams = await searchParams;
  const rawRange = firstValue(resolvedSearchParams.range);
  const range = ALL_RANGE_KEYS.includes(rawRange ?? "") ? rawRange! : DEFAULT_RANGE_KEY;

  const rawBucket = firstValue(resolvedSearchParams.bucket);
  const bucket: ReportBucket = (REPORT_BUCKETS as readonly string[]).includes(rawBucket ?? "")
    ? (rawBucket as ReportBucket)
    : DEFAULT_REPORT_BUCKET;

  const [stageResult, funnelResult, sourcesResult, bookingsResult, leadsResult, chatResult, meetingsBooked] =
    await Promise.all([
      getLeadsByStageReport({ range }, tenantId),
      getFunnelReport({ range }, tenantId),
      getLeadSourcesReport({ range }, tenantId),
      getBookingsReport({ range, bucket }, tenantId),
      getLeadsOverTimeReport({ range, bucket }, tenantId),
      getAnalyticsOverview({ range: range as AnalyticsRangeKey, bucket: DEFAULT_BUCKET }, tenantId),
      countMeetingsBooked(tenantId),
    ]);
  const csv = { tenantId, query: resolveReportQuery({ range }) };
  const bucketCsv = { tenantId, query: resolveBookingsQuery({ range, bucket }) };

  const totalLeads = stageResult.status === "ok" ? stageResult.data.total : null;
  const qualified = stageResult.status === "ok" ? (stageResult.data.stages["qualified"] ?? 0) : null;
  const leadsHref =
    stageResult.status === "ok"
      ? `/clients/${tenantId}/leads?${new URLSearchParams({ from: stageResult.data.window.from, to: stageResult.data.window.to })}`
      : undefined;

  return (
    <div className="flex flex-1 flex-col gap-[18px] p-[22px] sm:p-[28px]">
      <div className="flex flex-wrap items-end justify-between gap-3.5">
        <div>
          <h1 className="text-[28px] font-semibold text-foreground">Reports</h1>
          <p className="mt-1 text-[13px] text-muted-foreground">
            Chatbot conversations, leads, and bookings across this client&apos;s CRM in this window.
          </p>
        </div>
        <ReportRange basePath={basePath} currentRange={range} currentBucket={bucket} showBucket />
      </div>

      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
        <KpiTile label="Total leads" value={totalLeads === null ? "—" : totalLeads.toLocaleString()} href={leadsHref} />
        <KpiTile label="Qualified" value={qualified === null ? "—" : qualified.toLocaleString()} href={leadsHref && `${leadsHref}&stage=qualified`} />
      </div>

      <section className="flex flex-col gap-3" aria-labelledby="chatbot-heading">
        <h2 id="chatbot-heading" className="text-[15px] font-bold text-foreground">
          Chatbot conversations
        </h2>
        {chatResult.status === "error" ? (
          <ErrorNote message={chatResult.message} correlationId={chatResult.correlationId} />
        ) : (
          <AnalyticsCards
            data={chatResult.data}
            conversationsHref={`/clients/${tenantId}/conversations`}
            bookedHref={`/clients/${tenantId}/leads?journey=meeting_booked`}
            meetingsBooked={meetingsBooked}
            totals={false}
          />
        )}
      </section>

      <div className="flex flex-col gap-4 lg:flex-row lg:items-stretch">
        <ReportCard title="Lead pipeline" report="funnel" {...csv} className="flex-1">
          {funnelResult.status === "error" ? <ErrorNote {...funnelResult} /> : <FunnelSteps data={funnelResult.data} />}
        </ReportCard>
        <ReportCard title="Lead sources" report="lead-sources" {...csv} className="lg:w-[340px] lg:flex-none">
          {sourcesResult.status === "error" ? (
            <ErrorNote {...sourcesResult} />
          ) : (
            <LeadSourcesDonut data={sourcesResult.data} leadsPath={`/clients/${tenantId}/leads`} />
          )}
        </ReportCard>
      </div>

      <ReportCard title="Leads by follow-up status" report="leads-by-stage" {...csv}>
        {stageResult.status === "error" ? <ErrorNote {...stageResult} /> : <StageBars data={stageResult.data} />}
      </ReportCard>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <ReportCard title="Leads & bookings over time" report="leads-over-time" {...bucketCsv}>
          {leadsResult.status === "error" ? (
            <ErrorNote {...leadsResult} />
          ) : bookingsResult.status === "error" ? (
            <ErrorNote {...bookingsResult} />
          ) : (
            <RoiTrendChart leads={leadsResult.data} bookings={bookingsResult.data} />
          )}
        </ReportCard>
        <ReportCard title="Bookings" report="bookings" {...bucketCsv}>
          {bookingsResult.status === "error" ? (
            <ErrorNote {...bookingsResult} />
          ) : (
            <div className="flex flex-col gap-4">
              <p className="text-sm text-[var(--muted-foreground)]">
                <span className="font-bold text-[var(--foreground)]">
                  {`${bookingsResult.data.totals.totalExcludingCancelled.toLocaleString()} active bookings`}
                </span>
                {` · ${bookingsResult.data.totals.cancelled.toLocaleString()} cancelled`}
              </p>
              <BookingsBars data={bookingsResult.data} />
            </div>
          )}
        </ReportCard>
      </div>
    </div>
  );
}
