/**
 * Window + bucket control (S13.5.md decision 5): a plain GET `<form>` that navigates to
 * `{basePath}?range=custom&from=...&to=...&bucket=...`, re-running the server component.
 * Owner, 2026-12-21: no 7/30/90-day pills -- the From/To dates are the window (both
 * needed; with either missing, `resolveAnalyticsQuery` falls back to the default 30 days).
 * The bucket auto-submits on change; Apply submits the dates (auto-submitting after one
 * date would fetch a half-finished range).
 */
"use client";

import type { ChangeEvent } from "react";
import {
  ANALYTICS_BUCKETS,
  CUSTOM_RANGE_KEY,
  type AnalyticsBucket,
} from "@/lib/analytics-constants";

const BUCKET_LABELS: Record<AnalyticsBucket, string> = {
  day: "Day",
  week: "Week",
  month: "Month",
};

/**
 * `basePath` (S13.7): the per-client analytics screen passes
 * `/clients/{tenantId}/analytics` so the range/bucket form stays on that
 * same tenant-scoped route instead of the implicit `/analytics`. Defaults to
 * `/analytics`, preserving the existing CLIENT_ADMIN/AGENT behavior.
 */
export function AnalyticsRange({
  currentBucket,
  currentFrom,
  currentTo,
  basePath = "/analytics",
  dates = true,
}: {
  currentBucket: AnalyticsBucket;
  currentFrom?: string;
  currentTo?: string;
  basePath?: string;
  /** Owner, 2026-12-22: the platform admin's page has no dates -- always the last 30 days.
   * The bucket submits itself, so Apply goes too. */
  dates?: boolean;
}) {
  function submitOnChange(event: ChangeEvent<HTMLInputElement | HTMLSelectElement>): void {
    event.currentTarget.form?.requestSubmit();
  }

  return (
    <form
      action={basePath}
      method="get"
      className="flex flex-wrap items-end gap-3"
      aria-label="Analytics date range and bucket"
    >
      {dates ? (
        <>
          <input type="hidden" name="range" value={CUSTOM_RANGE_KEY} />

          <div className="flex flex-col gap-1">
            <label htmlFor="from" className="text-xs font-medium text-muted-foreground">
              From
            </label>
            <input
              type="date"
              id="from"
              name="from"
              defaultValue={currentFrom}
              className="h-8 rounded-[9px] border border-border bg-white px-2.5 py-1 text-sm text-foreground outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="to" className="text-xs font-medium text-muted-foreground">
              To
            </label>
            <input
              type="date"
              id="to"
              name="to"
              defaultValue={currentTo}
              className="h-8 rounded-[9px] border border-border bg-white px-2.5 py-1 text-sm text-foreground outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
            />
          </div>
        </>
      ) : null}

      <div className="flex flex-col gap-1">
        <label htmlFor="bucket" className="text-xs font-medium text-muted-foreground">
          Bucket
        </label>
        <select
          id="bucket"
          name="bucket"
          defaultValue={currentBucket}
          onChange={submitOnChange}
          className="h-8 rounded-[9px] border border-border bg-white px-2.5 py-1 text-sm text-foreground outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
        >
          {ANALYTICS_BUCKETS.map((bucket) => (
            <option key={bucket} value={bucket}>
              {BUCKET_LABELS[bucket]}
            </option>
          ))}
        </select>
      </div>
      {/* SR-15 D1: the ink-filled Apply button's citron text is deleted and
          re-decided to white -- matches the shell's identical re-decision
          for dark-filled buttons/pills. */}
      {dates ? (
        <button
          type="submit"
          className="h-8 rounded-[9px] bg-foreground px-3.5 text-sm font-semibold text-white transition-colors hover:bg-[var(--ink-2)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground"
        >
          Apply
        </button>
      ) : null}
    </form>
  );
}
