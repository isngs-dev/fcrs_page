/**
 * Lead pipeline: how many leads are Captured and Qualified now (SR-9.5 D6).
 *
 * Owner, 2026-12-26: only these two show -- no "In conversation", "Converted" or
 * "Disqualified" (the API still returns them) -- and no rates between them: each lead counts
 * once, in its current stage, so 5 captured and 9 qualified is not "100% conversion".
 * In a flex-column card the bars grow to fill it, so a taller card beside it leaves no gap.
 *
 * Owner, 2026-12-31: a bar opens the leads it counts, on the Leads page.
 */
import Link from "next/link";
import type { FunnelReport } from "@/lib/reports";

const STAGE_LABELS: Record<string, string> = {
  captured: "Captured",
  qualified: "Qualified",
};

const STAGE_COLORS = ["var(--chart-5)", "var(--chart-3)"] as const;

export function FunnelSteps({
  data,
  leadsPath,
}: {
  data: FunnelReport;
  /** The leads list each bar links to: `/leads`, or a client's own for a platform admin. */
  leadsPath: string;
}) {
  const allZero = data.steps.every((s) => s.count === 0) && data.disqualifiedCount === 0;
  if (allZero) {
    return (
      <p role="status" className="text-sm text-[var(--muted-foreground)]">
        No data in this window.
      </p>
    );
  }

  const steps = data.steps.filter((s) => s.stage in STAGE_LABELS);
  const max = Math.max(...steps.map((s) => s.count), 1);

  return (
    <div className="flex flex-1 flex-col">
      <div
        role="group"
        aria-label={`Conversion funnel: ${steps
          .map((s) => `${STAGE_LABELS[s.stage]} -- ${s.count}`)
          .join("; ")}.`}
        className="flex flex-1 flex-col gap-3"
      >
        {steps.map((step, i) => {
          const pct = Math.max((step.count / max) * 100, step.count > 0 ? 6 : 2);
          return (
            <Link
              key={step.stage}
              href={`${leadsPath}?${new URLSearchParams({ stage: step.stage, ...data.window })}`}
              className="group -mx-2 flex min-h-12 flex-1 items-center gap-3 rounded-[10px] px-2 text-sm no-underline transition-colors hover:bg-accent/70 focus-visible:outline-2 focus-visible:outline-ring"
            >
              <span className="flex flex-1 self-stretch">
                <span
                  aria-hidden
                  className="rounded-[8px]"
                  style={{ width: `${pct}%`, backgroundColor: STAGE_COLORS[i] }}
                />
              </span>
              <span className="w-28 shrink-0">
                <span className="font-bold text-[var(--foreground)] tabular-nums">
                  {step.count.toLocaleString()}
                </span>{" "}
                <span className="text-[var(--ink-2)] group-hover:text-foreground group-hover:underline">{STAGE_LABELS[step.stage]}</span>
              </span>
            </Link>
          );
        })}
      </div>

      <div className="sr-only">
        <table>
          <caption>Conversion funnel -- exact counts</caption>
          <thead>
            <tr>
              <th scope="col">Stage</th>
              <th scope="col">Count</th>
            </tr>
          </thead>
          <tbody>
            {steps.map((step) => (
              <tr key={step.stage}>
                <td>{STAGE_LABELS[step.stage]}</td>
                <td>{step.count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
