/**
 * Renders a `Record<string, number>` distribution (currently: intent only,
 * SR-27 slice 9 -- decision distribution moved to `DecisionMixDonut`) as a
 * descending-count progress list, styled to the current reference's
 * (`Console.dc.html`) "top intents" thin-bar-list visual language -- track +
 * fill bar, count at right, label at left, top item's fill in solid black.
 *
 * Honesty note: the reference literally shows question text ("Pricing &
 * plans", "Integrations", ...). This backend does not track per-question
 * text/frequency -- `intent_distribution` is a closed-set of *intent
 * categories* (repository.py `_fetch_message_facts`, e.g. "pricing",
 * "unclassified"), not verbatim visitor questions. Labeling this list
 * "Top questions" would misrepresent what's real, so the caller titles it
 * "Top intents" instead.
 */
import Link from "next/link";
import { intentLabel } from "@/lib/outreach-format";

export function DistributionBars({
  title,
  data,
  href,
}: {
  title: string;
  data: Record<string, number>;
  /** The chats with this kind of reply (owner, 2026-12-31). */
  href: (intent: string) => string;
}) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const max = entries.length > 0 ? Math.max(...entries.map(([, count]) => count)) : 0;

  return (
    <div className="flex flex-col gap-3 rounded-[14px] border border-[var(--border)] p-[18px]">
      <span className="text-sm font-bold text-[var(--foreground)]">{title}</span>
      {entries.length === 0 ? (
        <p role="status" className="text-sm text-[var(--muted-foreground)]">
          No data for this window.
        </p>
      ) : (
        <ul className="flex flex-col gap-0.5 text-[12.5px] text-[var(--ink-2)]">
          {entries.map(([intent, count], i) => {
            const label = intentLabel(intent);
            const widthPct = max > 0 ? (count / max) * 100 : 0;
            const isTop = i === 0;
            return (
              <li key={intent}>
                <Link
                  href={href(intent)}
                  className="group -mx-2 flex flex-col gap-1.5 rounded-[8px] px-2 py-1 no-underline transition-colors hover:bg-accent/70 focus-visible:outline-2 focus-visible:outline-ring"
                >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate group-hover:text-foreground group-hover:underline">{label}</span>
                  <span className="font-bold text-[var(--foreground)] tabular-nums">{count}</span>
                </div>
                <div className="h-[7px] overflow-hidden rounded-full bg-[var(--secondary)]">
                  <div
                    role="img"
                    aria-label={`${label}: ${count} of ${max} (top value)`}
                    className="h-full rounded-full"
                    style={{
                      width: `${Math.max(widthPct, count > 0 ? 4 : 0)}%`,
                      // SR-15 D1: the top-value citron fill is deleted and
                      // re-decided to full black vs. the others' -- the top
                      // bar is already distinguished by being the longest.
                      backgroundColor: isTop ? "var(--brand-clay)" : "var(--primary)",
                    }}
                  />
                </div>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
