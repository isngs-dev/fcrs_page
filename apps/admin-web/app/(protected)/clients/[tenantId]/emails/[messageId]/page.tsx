/**
 * A platform admin's view of one of a client's emails (owner, 2026-12-18): what
 * Rebecca sent or received for a lead, read through the PLATFORM_ADMIN tenant route
 * `/admin/tenants/{tenantId}/outreach/emails/{id}`. Read-only -- drafts are edited
 * and approved by the client's own team. Reached from a lead's "Agents" tab; the
 * back link returns to that lead.
 */
import Link from "next/link";
import { requireRole } from "@/lib/auth";
import { getEmail } from "@/lib/outreach";
import { formatWhen, humanize } from "@/lib/outreach-format";
import { SoftCard } from "@/components/admin/soft-card";
import { Chip } from "@/components/admin/chip";

type SearchParams = Promise<{ [key: string]: string | string[] | undefined }>;

export default async function ClientEmailPage({
  params,
  searchParams,
}: {
  params: Promise<{ tenantId: string; messageId: string }>;
  searchParams: SearchParams;
}) {
  await requireRole("PLATFORM_ADMIN");
  const { tenantId, messageId } = await params;
  const lead = (await searchParams).lead;
  const leadId = Array.isArray(lead) ? lead[0] : lead;
  const leads = `/clients/${encodeURIComponent(tenantId)}/leads`;
  const backHref = leadId ? `${leads}?lead=${encodeURIComponent(leadId)}&tab=agents` : leads;

  const result = await getEmail(messageId, tenantId);

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 py-6 lg:px-8">
      <Link href={backHref} className="text-sm text-muted-foreground hover:underline">
        ← Back to leads
      </Link>
      {result.status === "ok" ? (
        <SoftCard className="flex max-w-3xl flex-col gap-4 px-5 py-5">
          <div className="flex flex-wrap items-center gap-2">
            <Chip>{humanize(result.email.status)}</Chip>
            <Chip>{result.email.direction === "inbound" ? "Received" : "Sent by Rebecca"}</Chip>
          </div>
          <dl className="grid grid-cols-[80px_1fr] gap-y-1 text-[13px]">
            <dt className="text-muted-foreground">From</dt>
            <dd>{result.email.from}</dd>
            <dt className="text-muted-foreground">To</dt>
            <dd>{result.email.to}</dd>
            <dt className="text-muted-foreground">{result.email.sentAt ? "Sent" : "Created"}</dt>
            <dd>{formatWhen(result.email.sentAt ?? result.email.createdAt)}</dd>
          </dl>
          {result.email.lastError ? (
            <p role="alert" className="text-[12.5px] text-destructive">
              {result.email.lastError}
            </p>
          ) : null}
          <h2 className="text-[16px] font-semibold">{result.email.subject || "(no subject)"}</h2>
          <pre className="whitespace-pre-wrap font-sans text-[13px] leading-[1.55] text-foreground">
            {result.email.bodyText}
          </pre>
        </SoftCard>
      ) : (
        <p role="alert" className="text-sm text-destructive">
          {result.message}
        </p>
      )}
    </div>
  );
}
