/**
 * Owner, 2026-12-29: the Analytics page is gone; all of it is on Reports.
 * Old links and bookmarks land there.
 */
import { redirect } from "next/navigation";

export default function AnalyticsPage() {
  redirect("/reports");
}
