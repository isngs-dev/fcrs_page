/**
 * The old stand-alone Lead status page now lives on the Leads page (the status pills and
 * the Follow-up column). Old links and bookmarks land there, keeping a picked status.
 */
import { redirect } from "next/navigation";
import { OUTREACH_STATUSES } from "@/lib/outreach-format";

type SearchParams = Promise<{ [key: string]: string | string[] | undefined }>;

export default async function LeadStatusPage({ searchParams }: { searchParams: SearchParams }) {
  const raw = (await searchParams).status;
  const picked = Array.isArray(raw) ? raw[0] : raw;
  redirect(OUTREACH_STATUSES.some((s) => s.value === picked) ? `/leads?journey=${picked}` : "/leads");
}
