/**
 * 4b leads table (HANDOFF-SPEC.md §2 Tables + §2 Badges). Restyled from the
 * original shadcn `<Table>` to the exact design recipe: header row var(--secondary)
 * 11.5px/600 uppercase muted, rows 13px with `border-faint` dividers, initials
 * avatar for the assigned agent. Still a pure presentation component fed rows the server component
 * already fetched -- columns are the same leak-free `LeadListItem` fields,
 * just restyled (Name, Email, Status, Assigned, Created).
 * No Stage column (owner, 2026-12-25): the drawer shows it.
 *
 * Each row is a link to `{basePath}?...&lead={id}` (opens the 4b drawer,
 * HANDOFF-SPEC.md §4 "Drawer opens from table row or 'View lead'") --
 * `<Link>`, not a client onClick, so it's keyboard/middle-click/right-click
 * navigable like any other link in this server-first codebase, and works
 * with JS disabled (progressive enhancement).
 *
 * SR-25 replaces the former decorative header state with real, server-only
 * sort Links and <details> filter funnels. Name/Email share the toolbar's
 * combined q search (no redundant per-column funnel). Every affordance preserves URL state.
 */
import Link from "next/link";
import type { ReactNode } from "react";
import type { Role } from "@/lib/auth";
import type { LeadListItem, LeadSortDirection, LeadSortKey } from "@/lib/leads";
import { initialsFromName } from "@/lib/leads";
import { TableCard, TableHeadCell, TableCell, TableRow } from "@/components/admin/table-card";
import { OUTREACH_STATUSES, sourceLabel } from "@/lib/outreach-format";
import { ColumnFilterMenu, type ColumnFilterOption } from "@/components/admin/column-filter-menu";
import { ColumnSortLink } from "@/components/admin/column-sort-link";
import { defaultLeadSortDirection } from "@/lib/leads";

const MUTED = <span className="text-muted-foreground">—</span>;

function formatDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function leadHref(basePath: string, currentParams: URLSearchParams, leadId: string): string {
  const params = new URLSearchParams(currentParams);
  params.set("lead", leadId);
  params.delete("tab");
  return `${basePath}?${params.toString()}`;
}

type FilterKey = "status" | "assigned" | "created";

interface HeaderDescriptor {
  key: string;
  label: string;
  /** Absent for a column the API can't sort by (Rebecca's follow-up status). */
  sortKey?: LeadSortKey;
  filter?: FilterKey;
}

interface LeadAgentOption {
  id: string;
  label: string;
}

const HEADERS: HeaderDescriptor[] = [
  { key: "name", label: "Name", sortKey: "name" },
  { key: "email", label: "Email", sortKey: "email" },
  // Owner, 2026-12-22: how the lead reached us (contact form, chatbot, ...).
  { key: "source", label: "Captured from" },
  { key: "status", label: "Status", sortKey: "status", filter: "status" },
  // Rebecca's follow-up status (was the separate Lead status page); filtered by the pills above.
  { key: "journey", label: "Follow-up" },
  { key: "assigned", label: "Assigned", sortKey: "assigned", filter: "assigned" },
  { key: "created", label: "Created", sortKey: "created", filter: "created" },
];

// Decorative, `aria-hidden` leading icons for the header labels only
// (person/envelope) -- purely presentational, no sort/filter
// affordance implied.
const ICON_PROPS = {
  width: 12,
  height: 12,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.8,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
};

const HEADER_ICONS: Record<string, ReactNode> = {
  Name: (
    <svg {...ICON_PROPS}>
      <circle cx="12" cy="8" r="3.2" />
      <path d="M5 20c0-3.5 3-6 7-6s7 2.5 7 6" />
    </svg>
  ),
  Email: (
    <svg {...ICON_PROPS}>
      <rect x="3.5" y="5.5" width="17" height="13" rx="2" />
      <path d="M4 7l8 6 8-6" />
    </svg>
  ),
};

// Roughly matches the reference's `150px 1.5fr 140px 90px 80px 1.5fr 90px`
// grid template (without the checkbox column we deliberately don't build),
// adapted to `<colgroup>` proportions for a real `<table>` layout.
const JOURNEY_LABELS: Record<string, string> = Object.fromEntries(
  OUTREACH_STATUSES.map((s) => [s.value, s.label])
);

const COLUMN_WIDTHS = ["17%", "24%", "13%", "11%", "13%", "13%", "9%"];

function titleCase(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function filterOptions(
  filter: FilterKey,
  currentParams: URLSearchParams,
  currentRole: Role | undefined,
  currentUserId: string | undefined,
  agents: LeadAgentOption[] | undefined
): ColumnFilterOption[] {
  if (filter === "status") {
    const current = currentParams.get("status");
    return [
      { label: "All statuses", values: { status: undefined }, active: !current },
      ...["new", "open", "won", "lost"].map((status) => ({
        label: titleCase(status), values: { status }, active: current === status,
      })),
    ];
  }
  if (filter === "assigned") {
    const current = currentParams.get("assigned_agent_id");
    const options: ColumnFilterOption[] = [
      { label: "All", values: { assigned_agent_id: undefined }, active: !current },
    ];
    // Assignment only permits active CLIENT_AGENT targets, so a CLIENT_ADMIN
    // would get a dead empty "Assigned to me" filter. Keep that option to
    // the role for which it is real; admins receive the active-agent list.
    if (currentRole === "CLIENT_AGENT" && currentUserId) {
      options.push({
        label: "Assigned to me",
        values: { assigned_agent_id: currentUserId },
        active: current === currentUserId,
      });
    }
    if (currentRole === "CLIENT_ADMIN") {
      for (const agent of agents ?? []) {
        options.push({
          label: agent.label,
          values: { assigned_agent_id: agent.id },
          active: current === agent.id,
        });
      }
    }
    return options;
  }

  const now = new Date();
  const range = (days: number) => new Date(now.getTime() - days * 86_400_000).toISOString();
  const hasDateFilter = Boolean(currentParams.get("from") || currentParams.get("to"));
  return [
    { label: "All time", values: { from: undefined, to: undefined }, active: !hasDateFilter },
    { label: "Last 7 days", values: { from: range(7), to: now.toISOString() } },
    { label: "Last 30 days", values: { from: range(30), to: now.toISOString() } },
    { label: "Last 90 days", values: { from: range(90), to: now.toISOString() } },
  ];
}

export function LeadsTable({
  items,
  basePath,
  currentParams,
  selectedLeadId,
  sort,
  direction,
  currentRole,
  currentUserId,
  agents,
  agentsUnavailable,
  footer,
}: {
  items: LeadListItem[];
  /** Base list route (`/leads` or `/clients/{tenantId}/leads`) used to build
   * each row's `?lead=` link -- mirrors `leads-filter.tsx`'s `basePath`. */
  basePath?: string;
  /** Existing query params (stage/page/view) to preserve when adding `lead=`
   * to a row's href, so opening the drawer doesn't drop the current filter. */
  currentParams?: URLSearchParams;
  /** The currently open lead (from `?lead=`), highlighted per HANDOFF-SPEC.md
   * §2 "highlighted row #fdfdec". */
  selectedLeadId?: string;
  sort?: string;
  direction?: LeadSortDirection;
  currentRole?: Role;
  currentUserId?: string;
  agents?: LeadAgentOption[];
  agentsUnavailable?: boolean;
  /** SR-24 item 17: `LeadsPagination`, rendered inside the same bordered
   * `TableCard` as a footer row instead of a separate component below it. */
  footer?: ReactNode;
}) {
  const resolvedBasePath = basePath ?? "/leads";
  const resolvedParams = currentParams ?? new URLSearchParams();

  return (
    <TableCard footer={footer}>
      <colgroup>
        {COLUMN_WIDTHS.map((width, index) => (
          <col key={HEADERS[index].key} style={{ width }} />
        ))}
      </colgroup>
      <thead>
        <tr>
          {HEADERS.map((header) => (
            <TableHeadCell
              key={header.key}
              leftIcon={HEADER_ICONS[header.label]}
              aria-sort={
                !header.sortKey
                  ? undefined
                  : sort === header.sortKey
                    ? direction === "asc"
                      ? "ascending"
                      : "descending"
                    : "none"
              }
              rightControls={
                <>
                  {header.sortKey ? (
                    <ColumnSortLink
                      label={header.label}
                      sortKey={header.sortKey}
                      basePath={resolvedBasePath}
                      currentParams={resolvedParams}
                      currentSort={sort}
                      currentDirection={direction}
                      defaultDirection={defaultLeadSortDirection(header.sortKey)}
                      dropParams={["lead", "tab"]}
                    />
                  ) : null}
                  {header.filter ? (
                    <ColumnFilterMenu
                      label={header.label}
                      basePath={resolvedBasePath}
                      currentParams={resolvedParams}
                      dropParams={["lead", "tab"]}
                      options={filterOptions(
                        header.filter,
                        resolvedParams,
                        currentRole,
                        currentUserId,
                        agents
                      )}
                      unavailableMessage={
                        header.filter === "assigned" && currentRole === "CLIENT_ADMIN" && agentsUnavailable
                          ? "Agent list is unavailable."
                          : undefined
                      }
                    />
                  ) : null}
                </>
              }
            >
              {header.label}
            </TableHeadCell>
          ))}
        </tr>
      </thead>
      <tbody>
        {items.map((lead) => {
          const highlighted = lead.leadId === selectedLeadId;
          return (
            <TableRow
              key={lead.leadId}
              className="relative"
              style={highlighted ? { background: "var(--warning-bg)" } : undefined}
            >
              <TableCell className="px-0 py-0">
                {/* Owner, 2026-12-25: the whole row opens the lead. `after:inset-0` stretches
                    this one link over the `relative` row, so it stays a real link. */}
                <Link
                  href={leadHref(resolvedBasePath, resolvedParams, lead.leadId)}
                  scroll={false}
                  className="block min-h-11 px-3.5 py-3 font-bold text-foreground after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-ring"
                >
                  {lead.name ?? MUTED}
                </Link>
              </TableCell>
              <TableCell className="text-[var(--ink-2)]">{lead.email ?? MUTED}</TableCell>
              <TableCell className="text-[var(--ink-2)]">{sourceLabel(lead.source)}</TableCell>
              <TableCell className="text-[var(--ink-2)] capitalize">{lead.status}</TableCell>
              <TableCell className="text-[var(--ink-2)]">
                {lead.journey ? (JOURNEY_LABELS[lead.journey] ?? lead.journey) : MUTED}
              </TableCell>
              <TableCell>
                {lead.assignedAgentId ? (
                  <span className="flex items-center gap-1.5 text-[var(--ink-2)]">
                    <span className="grid size-[26px] shrink-0 place-items-center rounded-full bg-secondary text-[9px] font-bold text-[var(--ink-2)]">
                      {initialsFromName(lead.assignedAgentId)}
                    </span>
                    {lead.assignedAgentId}
                  </span>
                ) : (
                  <span className="text-muted-foreground">— Assign</span>
                )}
              </TableCell>
              <TableCell className="text-muted-foreground">{formatDate(lead.createdAt)}</TableCell>
            </TableRow>
          );
        })}
      </tbody>
    </TableCard>
  );
}
