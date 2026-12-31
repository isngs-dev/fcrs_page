/**
 * The Reports page, shared by a client (`/reports`) and the platform admin looking at one
 * client (`/clients/{tenantId}/reports`), so the two always match. Owner, 2026-12-23 and
 * 2026-12-29: everything on one page -- no links out to separate reports, no win/loss
 * numbers, no agent performance and no recent conversions.
 *
 * With a `tenantId` every fetch targets the PLATFORM_ADMIN surface
 * `/admin/tenants/{tenantId}/...`; without one, the caller's own chatbot. The role checks
 * belong to the two routes. The client's page also has everything the old Analytics page
 * showed (owner, 2026-12-29).
 */
import type { ReactNode } from "react";
import Link from "next/link";
import { countMeetingsBooked } from "@/lib/leads";
import {
  CUSTOM_RANGE_KEY,
  getAnalyticsOverview,
  type AnalyticsOverview,
} from "@/lib/analytics";
import {
  getLeadsByStageReport,
  getFunnelReport,
  getLeadSourcesReport,
  getBookingsReport,
  getLeadsOverTimeReport,
  resolveBookingsQuery,
  resolveReportDates,
  resolveReportQuery,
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
import { VolumeAreaChart } from "@/app/(protected)/analytics/volume-area-chart";
import { FunnelBars } from "@/app/(protected)/analytics/funnel-bars";
import { DistributionBars } from "@/app/(protected)/analytics/distribution-bars";
import { DecisionMixDonut } from "@/app/(protected)/analytics/decision-mix-donut";
import { SeriesTable } from "@/app/(protected)/analytics/series-table";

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
  tenantId?: string;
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

/** What the old Analytics page showed under its headline boxes. */
function ChatDetails({ data, conversationsHref }: { data: AnalyticsOverview; conversationsHref: string }) {
  const chatsWith = (kind: "intent" | "decision") => (value: string) =>
    `${conversationsHref}?${new URLSearchParams({ [kind]: value, from: data.window.from, to: data.window.to })}`;
  if (data.totals.conversations === 0) {
    return (
      <p role="status" className="rounded-[14px] border border-border bg-secondary p-4 text-sm text-[var(--ink-2)]">
        No conversation activity in this window yet.
      </p>
    );
  }
  return (
    <>
      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[1.5fr_1fr]">
        <div className="flex min-w-0 flex-col gap-4">
          <VolumeAreaChart data={data} />
          <div className="rounded-[14px] border border-border p-5">
            <FunnelBars data={data} />
          </div>
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          <DistributionBars title="Top intents" data={data.intentDistribution} href={chatsWith("intent")} />
          <DecisionMixDonut data={data.decisionDistribution} href={chatsWith("decision")} />
        </div>
      </div>
      <div className="flex min-w-0 flex-col gap-2">
        <h3 className="text-sm font-bold text-foreground">Time series</h3>
        <SeriesTable series={data.series} />
      </div>
    </>
  );
}

/** Called by the two routes, not rendered as a component. */
export async function renderReports(
  searchParams: { [key: string]: string | string[] | undefined },
  tenantId?: string
) {
  const base = tenantId ? `/clients/${tenantId}` : "";

  const dates = resolveReportDates(searchParams);
  const { window } = dates;
  const bucketed = { ...window, bucket: dates.bucket };
  // "Leads & bookings over time" can have its own dates; until it does, it follows the page's.
  const trendDates =
    searchParams.trend_from || searchParams.trend_to
      ? resolveReportDates({ from: searchParams.trend_from, to: searchParams.trend_to })
      : dates;
  const trend = { ...trendDates.window, bucket: trendDates.bucket };
  const bookings = getBookingsReport(bucketed, tenantId);

  const [stageResult, funnelResult, sourcesResult, bookingsResult, trendBookings, leadsResult, chatResult, meetingsBooked] =
    await Promise.all([
      getLeadsByStageReport(window, tenantId),
      getFunnelReport(window, tenantId),
      getLeadSourcesReport(window, tenantId),
      bookings,
      trendDates === dates ? bookings : getBookingsReport(trend, tenantId),
      getLeadsOverTimeReport(trend, tenantId),
      getAnalyticsOverview({ ...window, range: CUSTOM_RANGE_KEY, bucket: dates.bucket }, tenantId),
      countMeetingsBooked(tenantId),
    ]);
  const csv = { tenantId, query: resolveReportQuery(window) };
  const bucketCsv = { tenantId, query: resolveBookingsQuery(bucketed) };

  const totalLeads = stageResult.status === "ok" ? stageResult.data.total : null;
  const qualified = stageResult.status === "ok" ? (stageResult.data.stages["qualified"] ?? 0) : null;
  const leadsHref =
    stageResult.status === "ok"
      ? `${base}/leads?${new URLSearchParams({ from: stageResult.data.window.from, to: stageResult.data.window.to })}`
      : undefined;

  return (
    <div className="flex flex-1 flex-col gap-[18px] p-[22px] sm:p-[28px]">
      <div className="flex flex-wrap items-end justify-between gap-3.5">
        <div>
          {tenantId ? null : (
            <Link href="/" className="mb-2 block text-sm text-muted-foreground hover:underline">
              ← Back to console
            </Link>
          )}
          <h1 className="text-[28px] font-semibold text-foreground">Reports</h1>
          <p className="mt-1 text-[13px] text-muted-foreground">
            Chatbot conversations, leads, and bookings in this window.
          </p>
        </div>
        <ReportRange basePath={`${base}/reports`} dates={dates} />
      </div>

      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
        <KpiTile label="Total leads" value={totalLeads === null ? "—" : totalLeads.toLocaleString()} href={leadsHref} />
        <KpiTile label="Qualified" value={qualified === null ? "—" : qualified.toLocaleString()} href={leadsHref && `${leadsHref}&stage=qualified`} />
      </div>

      <section className="flex flex-col gap-4" aria-labelledby="chatbot-heading">
        <h2 id="chatbot-heading" className="text-[15px] font-bold text-foreground">
          Chatbot conversations
        </h2>
        {chatResult.status === "error" ? (
          <ErrorNote message={chatResult.message} correlationId={chatResult.correlationId} />
        ) : (
          <>
            <AnalyticsCards
              data={chatResult.data}
              conversationsHref={`${base}/conversations`}
              bookedHref={`${base}/leads?journey=meeting_booked`}
              meetingsBooked={meetingsBooked}
              totals={!tenantId}
            />
            {tenantId ? null : <ChatDetails data={chatResult.data} conversationsHref={`${base}/conversations`} />}
          </>
        )}
      </section>

      <div className="flex flex-col gap-4 lg:flex-row lg:items-stretch">
        <ReportCard title="Lead pipeline" report="funnel" {...csv} className="flex flex-1 flex-col">
          {funnelResult.status === "error" ? <ErrorNote {...funnelResult} /> : (
            <FunnelSteps data={funnelResult.data} leadsPath={`${base}/leads`} />
          )}
        </ReportCard>
        <ReportCard title="Lead sources" report="lead-sources" {...csv} className="lg:w-[340px] lg:flex-none">
          {sourcesResult.status === "error" ? (
            <ErrorNote {...sourcesResult} />
          ) : (
            <LeadSourcesDonut data={sourcesResult.data} leadsPath={`${base}/leads`} />
          )}
        </ReportCard>
      </div>

      <ReportCard title="Leads by follow-up status" report="leads-by-stage" {...csv}>
        {stageResult.status === "error" ? <ErrorNote {...stageResult} /> : (
          <StageBars data={stageResult.data} leadsPath={`${base}/leads`} />
        )}
      </ReportCard>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <ReportCard
          title="Leads & bookings over time"
          report="leads-over-time"
          tenantId={tenantId}
          query={resolveBookingsQuery(trend)}
        >
          <div className="mb-4">
            <ReportRange basePath={`${base}/reports`} dates={trendDates} keep={dates} />
          </div>
          {leadsResult.status === "error" ? (
            <ErrorNote {...leadsResult} />
          ) : trendBookings.status === "error" ? (
            <ErrorNote {...trendBookings} />
          ) : (
            <RoiTrendChart leads={leadsResult.data} bookings={trendBookings.data} />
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
