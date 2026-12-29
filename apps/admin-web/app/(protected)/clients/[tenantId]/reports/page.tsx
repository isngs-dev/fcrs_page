/**
 * One client's reports, for the platform admin: the same page the client sees
 * (`reports/reports-view.tsx`). No page-level `requireRole` --
 * `clients/[tenantId]/layout.tsx` gates PLATFORM_ADMIN for the whole subtree.
 */
import { renderReports } from "@/app/(protected)/reports/reports-view";

interface PageProps {
  params: Promise<{ tenantId: string }>;
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

export default async function ClientReportsIndexPage({ params, searchParams }: PageProps) {
  const { tenantId } = await params;
  return renderReports(await searchParams, tenantId);
}
