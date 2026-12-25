/**
 * Leads by follow-up status, mirroring `analytics/funnel-bars.tsx`'s shape
 * (D10): proportional pill width + exact count as text, `role="img"` +
 * full `aria-label`, a visually-hidden table of exact values.
 *
 * Owner, 2026-12-25: the bars are the Leads page's statuses, not the lead's sales stage --
 * "In conversation" meant something else there and the two never agreed.
 */
import type { LeadsByStageReport } from "@/lib/reports";
import { MINOR_OUTREACH_STATUSES, OUTREACH_STATUSES } from "@/lib/outreach-format";

const NO_FOLLOW_UP = { value: "no_follow_up", label: "No follow-up yet" };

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

export function StageBars({ data }: { data: LeadsByStageReport }) {
  if (data.total === 0) {
    return (
      <p role="status" className="text-sm text-[var(--muted-foreground)]">
        No data in this window.
      </p>
    );
  }

  const bars = [...OUTREACH_STATUSES, NO_FOLLOW_UP]
    .map((s) => ({ ...s, count: data.statuses[s.value] ?? 0 }))
    .filter((s) => s.count > 0 || !(MINOR_OUTREACH_STATUSES.has(s.value) || s.value === NO_FOLLOW_UP.value));
  const max = Math.max(...bars.map((s) => s.count), 1);

  return (
    <div className="flex flex-col gap-3">
      <div
        role="img"
        aria-label={`Leads by follow-up status: ${bars
          .map((s) => `${s.label} -- ${s.count}`)
          .join("; ")}. Total ${data.total}.`}
        className="flex flex-col gap-2"
      >
        {bars.map(({ value, label, count }) => {
          const pct = count > 0 ? Math.max((count / max) * 100, 4) : 0;
          return (
            <div key={value} className="flex items-center gap-3">
              <span className="w-28 shrink-0 text-xs font-semibold text-[var(--muted-foreground)]">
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
            </div>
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
