/**
 * Rebecca's follow-up status as a pill row over the Leads table -- the former
 * stand-alone "Lead status" page, folded in. Each pill keeps the table's other
 * filters and sort, and starts again at page 1.
 */
import { OUTREACH_STATUSES } from "@/lib/outreach-format";
import { FilterPills } from "@/app/(protected)/outreach/outreach-ui";

/** Owner, 2026-12-18: statuses with no pill of their own. Their leads still count in
 * "All" and still show their status in the table; only the filter button is gone. */
const NO_PILL = new Set(["engaged", "nurture", "opportunity", "disqualified", "human_handoff", "opted_out"]);

export function JourneyPills({
  counts,
  active,
  basePath,
  currentParams,
}: {
  counts: Record<string, number>;
  active: string | undefined;
  basePath: string;
  currentParams: URLSearchParams;
}) {
  const href = (journey?: string) => {
    const params = new URLSearchParams(currentParams);
    for (const key of ["page", "lead", "tab", "journey"]) params.delete(key);
    if (journey) params.set("journey", journey);
    const qs = params.toString();
    return qs ? `${basePath}?${qs}` : basePath;
  };
  const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
  return (
    <FilterPills
      active={active}
      pills={[
        { label: `All (${total})`, href: href() },
        ...OUTREACH_STATUSES.filter((s) => !NO_PILL.has(s.value)).map((s) => ({
          label: `${s.label} (${counts[s.value] ?? 0})`,
          value: s.value,
          href: href(s.value),
        })),
      ]}
    />
  );
}
