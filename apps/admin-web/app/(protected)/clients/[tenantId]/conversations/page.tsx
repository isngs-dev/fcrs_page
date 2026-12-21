/**
 * A platform admin's view of one client's chatbot conversations (owner,
 * 2026-12-21): the same list + transcript console as the client's own
 * Conversations page, read through the PLATFORM_ADMIN tenant routes
 * `/admin/tenants/{tenantId}/conversations(...)`. Read-only, like the client's.
 */
import { requireRole } from "@/lib/auth";
import { ConversationsConsole } from "@/app/(protected)/conversations/conversations-console";

export default async function ClientConversationsPage({
  params,
  searchParams,
}: {
  params: Promise<{ tenantId: string }>;
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}) {
  await requireRole("PLATFORM_ADMIN");
  const { tenantId } = await params;
  return ConversationsConsole({
    params: await searchParams,
    basePath: `/clients/${encodeURIComponent(tenantId)}/conversations`,
    tenantId,
  });
}
