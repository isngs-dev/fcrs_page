/**
 * Rebecca's follow-up status as a pill row over the Leads table -- the former
 * stand-alone "Lead status" page, folded in. Each pill keeps the table's other
 * filters and sort, and starts again at page 1.
 */
import { MINOR_OUTREACH_STATUSES, OUTREACH_STATUSES } from "@/lib/outreach-format";
import { FilterPills } from "@/app/(protected)/outreach/outreach-ui";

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
        ...OUTREACH_STATUSES.filter((s) => !MINOR_OUTREACH_STATUSES.has(s.value)).map((s) => ({
          label: `${s.label} (${counts[s.value] ?? 0})`,
          value: s.value,
          href: href(s.value),
        })),
      ]}
    />
  );
}
