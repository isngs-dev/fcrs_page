/**
 * The Leads search box, plus a tag naming what a report opened the list with. A plain GET
 * `<form>`, no client JS; submitting drops `page`, so it lands on page 1. No stage dropdown
 * (owner, 2026-12-25): a stage only arrives from Reports, and the tag shows and clears it.
 */
import Link from "next/link";
import { leadStageLabel, sourceLabel } from "@/lib/outreach-format";

/**
 * `basePath` (S13.7): the per-client leads screen passes
 * `/clients/{tenantId}/leads` so the filter form and "Clear filter" link
 * stay on that same tenant-scoped route instead of the implicit `/leads`.
 * Defaults to `/leads`, preserving the existing CLIENT_ADMIN/AGENT behavior.
 */
export function LeadsFilter({
  currentQ,
  currentParams,
  basePath = "/leads",
}: {
  currentQ?: string;
  currentParams?: URLSearchParams;
  basePath?: string;
}) {
  const preservedParams = Array.from(currentParams ?? new URLSearchParams()).filter(
    ([key]) => !["page", "q", "lead", "tab"].includes(key)
  );
  const clearParams = new URLSearchParams(currentParams);
  clearParams.delete("page");
  clearParams.delete("q");
  clearParams.delete("lead");
  clearParams.delete("tab");
  const clearQuery = clearParams.toString();
  const clearHref = clearQuery ? `${basePath}?${clearQuery}` : basePath;

  const source = currentParams?.get("source");
  const stage = currentParams?.get("stage");
  // Stage, source and dates all come from Reports together, so they go together.
  const fromReport = Boolean(stage || source || currentParams?.get("from") || currentParams?.get("to"));
  const reportLabel =
    [stage && `${leadStageLabel(stage)} leads`, source && `Captured from: ${sourceLabel(source)}`]
      .filter(Boolean)
      .join(" · ") || "Report dates only";
  const withoutReport = new URLSearchParams(currentParams);
  for (const key of ["stage", "source", "from", "to", "page", "lead", "tab"]) withoutReport.delete(key);

  return (
    <form
      action={basePath}
      method="get"
      className="flex flex-wrap items-center gap-2.5"
    >
      {preservedParams.map(([key, value]) => (
        <input key={`${key}-${value}`} type="hidden" name={key} value={value} />
      ))}
      {fromReport ? (
        <Link
          href={withoutReport.size ? `${basePath}?${withoutReport}` : basePath}
          title="Show all leads"
          className="inline-flex h-[38px] items-center gap-2 rounded-[10px] border border-border bg-secondary px-3 text-[13px] font-semibold text-[var(--ink-2)] hover:bg-accent"
        >
          {reportLabel}
          <span aria-hidden="true">×</span>
          <span className="sr-only">(remove)</span>
        </Link>
      ) : null}
      <label htmlFor="lead-search" className="sr-only">
        Search name or email
      </label>
      <input
        id="lead-search"
        name="q"
        type="search"
        minLength={2}
        maxLength={200}
        defaultValue={currentQ ?? ""}
        placeholder="Search name or email"
        className="h-[38px] w-48 rounded-[10px] border border-border bg-card px-3 text-[13.5px] text-[var(--ink-2)] outline-none placeholder:text-muted-foreground focus-visible:border-ring"
      />
      <button
        type="submit"
        className="inline-flex h-[38px] items-center gap-2 rounded-[10px] border border-border bg-card px-4 text-[13.5px] font-semibold text-[var(--ink-2)] hover:bg-accent"
      >
        <svg
          aria-hidden="true"
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M4 6h16M7 12h10M10 18h4" />
        </svg>
        Filter
      </button>
      {currentQ ? (
        <Link href={clearHref} className="text-[12.5px] text-muted-foreground underline underline-offset-2">
          Clear filter
        </Link>
      ) : null}
    </form>
  );
}
