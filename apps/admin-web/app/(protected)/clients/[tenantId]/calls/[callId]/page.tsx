/**
 * A platform admin's view of one of a client's calls: the same panel as the
 * client's Calls page (summary, recording, transcript), read through the
 * PLATFORM_ADMIN tenant route `/admin/tenants/{tenantId}/outreach/calls/{id}`.
 * Reached from a lead's "AI call" / "Agents" tab; Close returns to that lead.
 */
import Link from "next/link";
import { requireRole } from "@/lib/auth";
import { getCall } from "@/lib/outreach";
import { CallPanel } from "@/app/(protected)/outreach/calls/call-panel";

type SearchParams = Promise<{ [key: string]: string | string[] | undefined }>;

export default async function ClientCallPage({
  params,
  searchParams,
}: {
  params: Promise<{ tenantId: string; callId: string }>;
  searchParams: SearchParams;
}) {
  await requireRole("PLATFORM_ADMIN");
  const { tenantId, callId } = await params;
  const lead = (await searchParams).lead;
  const leadId = Array.isArray(lead) ? lead[0] : lead;
  const leads = `/clients/${encodeURIComponent(tenantId)}/leads`;
  const closeHref = leadId ? `${leads}?lead=${encodeURIComponent(leadId)}&tab=calls` : leads;

  const result = await getCall(callId, tenantId);

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 py-6 lg:px-8">
      <Link href={closeHref} className="text-sm text-muted-foreground hover:underline">
        ← Back to leads
      </Link>
      {result.status === "ok" ? (
        <div className="max-w-3xl">
          <CallPanel
            call={result.call}
            closeHref={closeHref}
            recordingSrc={`/clients/${encodeURIComponent(tenantId)}/calls/${encodeURIComponent(callId)}/recording`}
          />
        </div>
      ) : (
        <p role="alert" className="text-sm text-destructive">
          {result.message}
        </p>
      )}
    </div>
  );
}
