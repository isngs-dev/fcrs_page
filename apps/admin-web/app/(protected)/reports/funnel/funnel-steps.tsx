/**
 * Conversion funnel steps (SR-9.5 D6/D10) -- mirrors
 * `analytics/funnel-bars.tsx`'s pill shape. `disqualified` is rendered as a
 * clearly separate off-ramp card, never as a fifth step.
 *
 * Owner, 2026-12-26: only the steps below show -- no "In conversation" or "Converted" (the
 * API still returns them) -- and no rates between steps: each lead counts once, in its
 * current stage, so 5 captured and 9 qualified is not "100% conversion".
 */
import type { FunnelReport } from "@/lib/reports";

const STAGE_LABELS: Record<string, string> = {
  captured: "Captured",
  qualified: "Qualified",
};

const STAGE_COLORS = ["var(--chart-5)", "var(--chart-3)"] as const;

export function FunnelSteps({ data }: { data: FunnelReport }) {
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
    <div className="flex flex-col gap-4">
      <div
        role="img"
        aria-label={`Conversion funnel: ${steps
          .map((s) => `${STAGE_LABELS[s.stage]} -- ${s.count}`)
          .join("; ")}.`}
        className="flex flex-col gap-2"
      >
        {steps.map((step, i) => {
          const pct = Math.max((step.count / max) * 100, step.count > 0 ? 6 : 2);
          const widthPx = Math.round((pct / 100) * 260);
          return (
            <div key={step.stage} className="flex items-center gap-3 text-sm">
              <span
                aria-hidden
                className="h-3 rounded-full"
                style={{ width: `${Math.max(widthPx, 12)}px`, backgroundColor: STAGE_COLORS[i] }}
              />
              <span className="flex-1">
                <span className="font-bold text-[var(--foreground)] tabular-nums">
                  {step.count.toLocaleString()}
                </span>{" "}
                <span className="text-[var(--ink-2)]">{STAGE_LABELS[step.stage]}</span>
              </span>
            </div>
          );
        })}
      </div>

      <div className="flex items-center justify-between rounded-[10px] border border-dashed border-input bg-[var(--secondary)] px-4 py-2.5 text-sm">
        <span className="text-[var(--muted-foreground)]">Disqualified (off-ramp, not a funnel step)</span>
        <span className="font-bold text-[var(--foreground)] tabular-nums">
          {data.disqualifiedCount.toLocaleString()}
        </span>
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
            <tr>
              <td>Disqualified (off-ramp)</td>
              <td>{data.disqualifiedCount}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}
