/**
 * From/To dates for every report page and the client's Analytics page (UTC days, both included): a plain GET `<form>`,
 * URL-driven, no client state. Owner, 2026-12-25: no 7/30/90-day pills and no Bucket.
 */
import type { ReportDates } from "@/lib/reports";

export function ReportRange({ basePath, dates }: { basePath: string; dates: ReportDates }) {
  return (
    <div className="flex flex-col gap-1.5">
      <form action={basePath} method="get" className="flex flex-wrap items-end gap-3" aria-label="Report dates">
        {[
          { name: "from", label: "From", value: dates.from },
          { name: "to", label: "To", value: dates.to },
        ].map((field) => (
          <label key={field.name} className="flex flex-col gap-1 text-xs font-medium text-muted-foreground">
            {field.label}
            <input
              type="date"
              name={field.name}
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
      </form>
      {dates.unusable ? (
        <p role="alert" className="max-w-[380px] text-xs text-[var(--danger-fg)]">
          Those dates can&apos;t be used, so this is showing the last 30 days. Pick a From date on or before the To date,
          up to one year apart.
        </p>
      ) : null}
    </div>
  );
}
