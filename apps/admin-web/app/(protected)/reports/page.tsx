/** The client's own Reports page; its content is in `reports-view.tsx`. */
import { requireAnyRole } from "@/lib/auth";
import { renderReports } from "@/app/(protected)/reports/reports-view";

interface PageProps {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

export default async function ReportsIndexPage({ searchParams }: PageProps) {
  await requireAnyRole("CLIENT_ADMIN", "CLIENT_AGENT");
  return renderReports(await searchParams);
}
