/**
 * Outreach overview (A8 U3): is Rebecca running, what needs a person and what
 * happened this week. Items that need a human already land in Notifications
 * (`agent_*_needs_human`) -- linked here, not duplicated. Owner, 2026-12-21: every
 * box opens the page behind its number; the monthly cost isn't shown here.
 */
import Link from "next/link";
import { requireAnyRole } from "@/lib/auth";
import { getOverview } from "@/lib/outreach";
import { humanize } from "@/lib/outreach-format";
import { SoftCard } from "@/components/admin/soft-card";
import { Chip } from "@/components/admin/chip";
import { ErrorCard, OutreachHeader, StatCard } from "@/app/(protected)/outreach/outreach-ui";

export default async function OutreachOverviewPage() {
  await requireAnyRole("CLIENT_ADMIN", "CLIENT_AGENT");
  const result = await getOverview();

  return (
    <div className="flex flex-col gap-5">
      <OutreachHeader title="Outreach" subtitle="What Rebecca's email and calling agents are doing." />
      {result.status === "error" ? (
        <ErrorCard message={result.message} correlationId={result.correlationId} />
      ) : (
        <>
          <SoftCard className="flex flex-wrap items-center gap-3 px-5 py-4">
            {result.overview.platformPaused ? (
              <Chip className="bg-[var(--danger-bg)] text-[var(--danger-fg)]">Paused by the platform</Chip>
            ) : result.overview.outreachPaused ? (
              <Chip className="bg-[var(--danger-bg)] text-[var(--danger-fg)]">Paused</Chip>
            ) : (
              <Chip tone="success" dot>
                Running
              </Chip>
            )}
            <span className="text-[13px] text-muted-foreground">
              Channels:{" "}
              {result.overview.enabledChannels.length
                ? result.overview.enabledChannels.map(humanize).join(", ")
                : "none enabled"}
              {" · "}Email mode: {humanize(result.overview.emailMode)}
            </span>
            <Link href="/notifications?category=leads" className="ml-auto text-[13px] font-semibold">
              Needs a person → Notifications
            </Link>
          </SoftCard>

          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <StatCard label="Drafts awaiting review" value={result.overview.draftsAwaiting} href="/outreach/emails?status=draft" />
            <StatCard label="Active follow-up plans" value={result.overview.activePlans} href="/leads" />
            {/* The Drafts view lists every lead's upcoming emails, with their times. */}
            <StatCard label="Steps due in 24 hours" value={result.overview.tasksDue24h} href="/outreach/emails?status=draft" />
            <StatCard label="Emails sent (7 days)" value={result.overview.emailsSent7d} href="/outreach/emails?status=sent" />
            <StatCard label="Calls (7 days)" value={result.overview.calls7d} href="/outreach/calls" />
            <StatCard label="Booked on a call (7 days)" value={result.overview.callsBooked7d} href="/leads?journey=meeting_booked" />
          </div>

        </>
      )}
    </div>
  );
}
