/**
 * Calls (A8 U5): every call Rebecca placed or answered; `?call=` opens the
 * summary, the transcript turn by turn and the recording (played through our
 * own proxy, U6 -- never a Plivo URL in the browser).
 */
import Link from "next/link";
import { requireAnyRole } from "@/lib/auth";
import { getCall, listCalls } from "@/lib/outreach";
import { CallPanel, customer } from "@/app/(protected)/outreach/calls/call-panel";
import { formatDuration, formatWhen, humanize } from "@/lib/outreach-format";
import { TableCard, TableCell, TableHeadCell, TableRow } from "@/components/admin/table-card";
import { EmptyCard, ErrorCard, OutreachHeader } from "@/app/(protected)/outreach/outreach-ui";

type SearchParams = Promise<{ [key: string]: string | string[] | undefined }>;

export default async function OutreachCallsPage({ searchParams }: { searchParams: SearchParams }) {
  await requireAnyRole("CLIENT_ADMIN", "CLIENT_AGENT");
  const params = await searchParams;
  const selected = Array.isArray(params.call) ? params.call[0] : params.call;
  const [list, detail] = await Promise.all([listCalls(), selected ? getCall(selected) : null]);

  return (
    <div className="flex flex-col gap-5">
      <OutreachHeader title="Calls" subtitle="Calls Rebecca placed and answered, with transcripts and recordings." />
      <div className={selected ? "grid gap-4 lg:grid-cols-[1fr_1.1fr]" : ""}>
        {list.status === "error" ? (
          <ErrorCard message={list.message} correlationId={list.correlationId} />
        ) : list.calls.length === 0 ? (
          <EmptyCard title="No calls yet" body="Calls show up here once the calling agent is switched on." />
        ) : (
          <TableCard className="overflow-x-auto">
            <thead>
              <tr>
                <TableHeadCell>Name</TableHeadCell>
                <TableHeadCell>Number</TableHeadCell>
                <TableHeadCell>Direction</TableHeadCell>
                <TableHeadCell>Outcome</TableHeadCell>
                <TableHeadCell>Duration</TableHeadCell>
                <TableHeadCell>When</TableHeadCell>
              </tr>
            </thead>
            <tbody>
              {list.calls.map((c) => (
                <TableRow key={c.callId} className={c.callId === selected ? "bg-secondary" : undefined}>
                  <TableCell>
                    <Link href={`/outreach/calls?call=${encodeURIComponent(c.callId)}`} className="font-semibold">
                      {c.contactName ?? (c.contactId ? "—" : "Unknown caller")}
                    </Link>
                  </TableCell>
                  <TableCell>{customer(c)}</TableCell>
                  <TableCell>{humanize(c.direction)}</TableCell>
                  <TableCell>
                    {humanize(c.outcome ?? c.status)}
                    {/* Why it was never placed (live 2026-11-28: just "Failed"). */}
                    {c.status === "failed" && c.summary ? (
                      <span className="block max-w-[320px] text-[12px] text-muted-foreground">{c.summary}</span>
                    ) : null}
                  </TableCell>
                  <TableCell>{formatDuration(c.durationS)}</TableCell>
                  <TableCell>{formatWhen(c.createdAt)}</TableCell>
                </TableRow>
              ))}
            </tbody>
          </TableCard>
        )}
        {detail ? (
          detail.status === "error" ? (
            <ErrorCard message={detail.message} correlationId={detail.correlationId} />
          ) : (
            <CallPanel
              call={detail.call}
              closeHref="/outreach/calls"
              recordingSrc={`/outreach/calls/${encodeURIComponent(detail.call.callId)}/recording`}
            />
          )
        ) : null}
      </div>
    </div>
  );
}
