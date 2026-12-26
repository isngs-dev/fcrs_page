/**
 * Leads by follow-up status, mirroring `analytics/funnel-bars.tsx`'s shape
 * (D10): proportional pill width + exact count as text, a
 * full `aria-label`, a visually-hidden table of exact values.
 *
 * Owner, 2026-12-25: the bars are the Leads page's statuses, not the lead's sales stage --
 * "In conversation" meant something else there and the two never agreed.
 *
 * Owner, 2026-12-25: a row opens the leads it counts, on the Leads page.
 */
import Link from "next/link";
import type { LeadsByStageReport } from "@/lib/reports";
import { JOURNEY_FILTERS, MINOR_OUTREACH_STATUSES, NO_FOLLOW_UP } from "@/lib/outreach-format";

const COLORS: Record<string, string> = {
  contacted: "var(--chart-2)",
  engaged: "var(--chart-2)",
  qualified: "var(--chart-3)",
  meeting_booked: "var(--chart-1)",
  attended: "var(--chart-1)",
  opportunity: "var(--chart-1)",
  won: "var(--chart-1)",
  no_show: "var(--danger-fg)",
  lost: "var(--danger-fg)",
  disqualified: "var(--danger-fg)",
  invalid_contact: "var(--danger-fg)",
  not_interested: "var(--danger-fg)",
  opted_out: "var(--danger-fg)",
};

export function StageBars({
  data,
  leadsPath,
}: {
  data: LeadsByStageReport;
  /** The leads list each row links to: `/leads`, or a client's own for a platform admin. */
  leadsPath: string;
}) {
  if (data.total === 0) {
    return (
      <p role="status" className="text-sm text-[var(--muted-foreground)]">
        No data in this window.
      </p>
    );
  }

  const bars = JOURNEY_FILTERS
    .map((s) => ({ ...s, count: data.statuses[s.value] ?? 0 }))
    .filter((s) => s.count > 0 || !(MINOR_OUTREACH_STATUSES.has(s.value) || s.value === NO_FOLLOW_UP.value));
  const max = Math.max(...bars.map((s) => s.count), 1);

  return (
    <div className="flex flex-col gap-3">
      <div
        role="group"
        aria-label={`Leads by follow-up status: ${bars
          .map((s) => `${s.label} -- ${s.count}`)
          .join("; ")}. Total ${data.total}.`}
        className="flex flex-col"
      >
        {bars.map(({ value, label, count }) => {
          const pct = count > 0 ? Math.max((count / max) * 100, 4) : 0;
          return (
            <Link
              key={value}
              href={`${leadsPath}?${new URLSearchParams({ journey: value, ...data.window })}`}
              className="group -mx-2 flex items-center gap-3 rounded-[8px] px-2 py-1 no-underline transition-colors hover:bg-accent/70 focus-visible:outline-2 focus-visible:outline-ring"
            >
              <span className="w-28 shrink-0 text-xs font-semibold text-[var(--muted-foreground)] group-hover:text-foreground group-hover:underline">
                {label}
              </span>
              <div className="h-6 flex-1 overflow-hidden rounded-[6px] bg-[var(--secondary)]">
                <div
                  title={`${label}: ${count}`}
                  className="h-full rounded-[6px]"
                  style={{ width: `${pct}%`, backgroundColor: COLORS[value] ?? "var(--chart-5)" }}
                />
              </div>
              <span className="w-10 shrink-0 text-right text-sm font-bold tabular-nums text-[var(--foreground)]">
                {count}
              </span>
            </Link>
          );
        })}
      </div>

      <div className="sr-only">
        <table>
          <caption>Leads by follow-up status -- exact counts</caption>
          <thead>
            <tr>
              <th scope="col">Status</th>
              <th scope="col">Count</th>
            </tr>
          </thead>
          <tbody>
            {bars.map(({ value, label, count }) => (
              <tr key={value}>
                <td>{label}</td>
                <td>{count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
