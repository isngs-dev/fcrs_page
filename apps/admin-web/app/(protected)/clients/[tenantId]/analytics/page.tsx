/**
 * Owner, 2026-12-22: a client's analytics page is gone; its headline numbers are on Reports.
 * Old links and bookmarks land there.
 */
import { redirect } from "next/navigation";

export default async function ClientAnalyticsPage({
  params,
}: {
  params: Promise<{ tenantId: string }>;
}) {
  const { tenantId } = await params;
  redirect(`/clients/${tenantId}/reports`);
}
