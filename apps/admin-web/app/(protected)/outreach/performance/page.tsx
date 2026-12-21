/**
 * Performance (A13 R2/R3): how outreach is doing over a period, and the past meetings
 * still waiting for "did it happen?". Owner, 2026-12-21: every box opens the page behind
 * its number, and the cost boxes are gone.
 */
import { requireAnyRole } from "@/lib/auth";
import { getPerformance, setMeetingOutcome } from "@/lib/outreach";
import { formatWhen, percent, sourceLabel } from "@/lib/outreach-format";
import { SoftCard } from "@/components/admin/soft-card";
import { SegmentTable } from "@/app/(protected)/outreach/performance/segment-table";
import { ErrorCard, FilterPills, OutreachHeader, StatCard } from "@/app/(protected)/outreach/outreach-ui";
import { ActionButton } from "@/app/(protected)/outreach/action-button";

type SearchParams = Promise<{ [key: string]: string | string[] | undefined }>;
const PERIODS = [7, 30, 90];

export default async function PerformancePage({ searchParams }: { searchParams: SearchParams }) {
  await requireAnyRole("CLIENT_ADMIN", "CLIENT_AGENT");
  const raw = (await searchParams).days;
  const asked = Number(Array.isArray(raw) ? raw[0] : raw);
  const days = PERIODS.includes(asked) ? asked : 30;
  const result = await getPerformance(days);

  return (
    <div className="flex flex-col gap-5">
      <OutreachHeader title="Performance" subtitle="How Rebecca's follow-up is doing." />
      <FilterPills
        active={String(days)}
        pills={PERIODS.map((d) => ({ label: `Last ${d} days`, value: String(d), href: `/outreach/performance?days=${d}` }))}
      />
      {result.status === "error" ? (
        <ErrorCard message={result.message} correlationId={result.correlationId} />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <StatCard label="New leads" value={result.performance.leads} hint={`${result.performance.contacted} contacted`} href="/leads" />
            <StatCard
              label="Time to first contact"
              value={result.performance.medianResponseMinutes === null ? "—" : `${result.performance.medianResponseMinutes} min`}
              hint="median"
              href="/outreach/calls"
            />
            <StatCard label="Reply rate" value={percent(result.performance.replyRate)} hint={`${result.performance.emailsSent} sent`} href="/outreach/emails?status=received" />
            <StatCard label="Lead → meeting" value={percent(result.performance.leadToMeeting)} hint={`${result.performance.meetings} meetings`} href="/leads?journey=meeting_booked" />
            <StatCard
              label="Show rate"
              value={percent(result.performance.showRate)}
              hint={`${result.performance.attended} attended · ${result.performance.noShow} no-show`}
              href="/leads?journey=attended"
            />
            <StatCard label="Call connection" value={percent(result.performance.callConnectionRate)} hint={`${result.performance.callsPlaced} calls`} href="/outreach/calls" />
            <StatCard label="Bounce rate" value={percent(result.performance.bounceRate)} href="/outreach/emails?status=failed" />
            <StatCard
              label="Opt-out rate"
              value={percent(result.performance.optOutRate)}
              hint={`complaints ${percent(result.performance.complaintRate)}`}
              href="/leads?journey=opted_out"
            />
            <StatCard
              label="Qualified"
              value={percent(result.performance.qualificationRate)}
              hint={`${result.performance.qualified} scored 45+ · ${result.performance.hotLeads} hot`}
              href="/leads?journey=qualified"
            />
            <StatCard
              label="Handed to your team"
              value={percent(result.performance.handoffRate)}
              hint={`${result.performance.handedOff} leads`}
              href="/notifications?category=leads"
            />
            <StatCard
              label="Meeting → opportunity"
              value={percent(result.performance.meetingToOpportunity)}
              hint={`${result.performance.opportunities} opportunities`}
              href="/deals"
            />
          </div>
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <SegmentTable title="By source" rows={result.performance.bySource} label={sourceLabel} />
            <SegmentTable title="By campaign" rows={result.performance.byCampaign} />
          </div>
          <SoftCard className="px-5 py-4">
            <h2 className="pb-1 text-[16px] font-semibold">Did these meetings happen?</h2>
            <p className="pb-2 text-[12.5px] text-muted-foreground">Marking them keeps the show rate honest.</p>
            {result.performance.meetingsToMark.length === 0 ? (
              <p className="text-[12.5px] text-muted-foreground">Nothing to mark.</p>
            ) : (
              <ul>
                {result.performance.meetingsToMark.map((m) => (
                  <li key={m.eventId} className="flex flex-wrap items-center gap-3 border-b border-[var(--row-line)] py-2 last:border-b-0">
                    <span className="min-w-0 flex-1 text-[13px]">
                      <span className="font-semibold">{m.name ?? m.email ?? "Meeting"}</span>
                      <span className="text-muted-foreground"> · {formatWhen(m.startsAt)}</span>
                    </span>
                    <ActionButton action={setMeetingOutcome.bind(null, m.eventId, "attended")} label="Attended" variant="outline" />
                    <ActionButton action={setMeetingOutcome.bind(null, m.eventId, "no_show")} label="No-show" variant="ghost" />
                  </li>
                ))}
              </ul>
            )}
          </SoftCard>
        </>
      )}
    </div>
  );
}
