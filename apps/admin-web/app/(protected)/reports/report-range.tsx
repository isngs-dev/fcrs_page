/**
 * From/To dates for every report page (UTC days, both included): a plain GET `<form>`,
 * URL-driven, no client state. Owner, 2026-12-25: no 7/30/90-day pills and no Bucket.
 * With `keep`, it is one chart's own dates (`trend_from`/`trend_to`) and carries the page's along.
 */
import Form from "next/form";
import type { ReportDates } from "@/lib/reports";

export function ReportRange({
  basePath,
  dates,
  keep,
}: {
  basePath: string;
  dates: ReportDates;
  /** The page's dates, when this form is for the trend chart only. */
  keep?: ReportDates;
}) {
  const prefix = keep ? "trend_" : "";
  const fields = (
    <>
      {keep ? (
        <>
          <input type="hidden" name="from" value={keep.from} />
          <input type="hidden" name="to" value={keep.to} />
        </>
      ) : null}
      {[
        { name: "from", label: "From", value: dates.from },
        { name: "to", label: "To", value: dates.to },
      ].map((field) => (
        <label key={field.name} className="flex flex-col gap-1 text-xs font-medium text-muted-foreground">
          {field.label}
          <input
            type="date"
            name={`${prefix}${field.name}`}
            defaultValue={field.value}
            required
            className="h-8 rounded-[9px] border border-border bg-white px-2.5 py-1 text-sm text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
          />
        </label>
      ))}
      <button
        type="submit"
        className="h-8 rounded-[9px] bg-foreground px-3.5 text-sm font-semibold text-white transition-colors hover:bg-[var(--ink-2)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
      >
        Apply
      </button>
    </>
  );
  const formClass = "flex flex-wrap items-end gap-3";
  return (
    <div className="flex flex-col gap-1.5">
      {keep ? (
        // Next's form updates the page in place, so applying the dates stays at the chart.
        <Form action={basePath} scroll={false} className={formClass} aria-label="Chart dates">
          {fields}
        </Form>
      ) : (
        <form action={basePath} method="get" className={formClass} aria-label="Report dates">
          {fields}
        </form>
      )}
      {dates.unusable ? (
        <p role="alert" className="max-w-[380px] text-xs text-[var(--danger-fg)]">
          Those dates can&apos;t be used, so this is showing the last 30 days. Pick a From date on or before the To date,
          up to one year apart.
        </p>
      ) : null}
    </div>
  );
}
