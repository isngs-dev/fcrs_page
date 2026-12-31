/**
 * The Conversations console (design id 4a), shared by the client's own page
 * (`/conversations`) and a platform admin's view of one client
 * (`/clients/{tenantId}/conversations`, owner 2026-12-21). Design notes live
 * on `conversations/page.tsx`.
 */
import Link from "next/link";
import {
  CONVERSATION_STATUSES,
  getConversationDetail,
  listConversations,
  type ConversationStatus,
} from "@/lib/conversations";
import { ConversationsFilter } from "@/app/(protected)/conversations/conversations-filter";
import { ConversationList } from "@/app/(protected)/conversations/conversation-list";
import { TranscriptPane } from "@/app/(protected)/conversations/transcript-pane";
import { Chip } from "@/components/admin/chip";
import { decisionLabel, intentLabel } from "@/lib/outreach-format";

function firstValue(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

/** What a row on Reports opened this page with: a kind of reply, and the report's dates. */
function replyFilter(params: { [key: string]: string | string[] | undefined }): Record<string, string> {
  const filter: Record<string, string> = {};
  for (const key of ["intent", "decision"]) {
    const value = firstValue(params[key])?.trim();
    if (value && value.length <= 64) filter[key] = value;
  }
  if (Object.keys(filter).length === 0) return filter;
  for (const key of ["from", "to"]) {
    const value = firstValue(params[key]);
    if (value && !Number.isNaN(Date.parse(value))) filter[key] = value;
  }
  return filter;
}

function pageHref(
  basePath: string,
  page: number,
  status: ConversationStatus | undefined,
  reply: Record<string, string>
): string {
  const query = new URLSearchParams(reply);
  if (page > 1) query.set("page", String(page));
  if (status) query.set("status", status);
  const qs = query.toString();
  return qs ? `${basePath}?${qs}` : basePath;
}

/** The list + transcript console. `tenantId` (a platform admin viewing one client, from the
 * route segment) reads that client's conversations through the tenant routes; `basePath`
 * keeps every link on the page it is shown on. */
export async function ConversationsConsole({
  params,
  basePath,
  tenantId,
}: {
  params: { [key: string]: string | string[] | undefined };
  basePath: string;
  tenantId?: string;
}) {
  const rawStatus = firstValue(params.status);
  const status =
    rawStatus && (CONVERSATION_STATUSES as readonly string[]).includes(rawStatus)
      ? (rawStatus as ConversationStatus)
      : undefined;
  const rawPage = Number.parseInt(firstValue(params.page) ?? "1", 10);
  const page = Number.isFinite(rawPage) && rawPage >= 1 ? rawPage : 1;
  const conversationId = firstValue(params.conversation);

  const reply = replyFilter(params);
  const replyLabel = [reply.intent && intentLabel(reply.intent), reply.decision && decisionLabel(reply.decision)]
    .filter(Boolean)
    .join(" · ");

  const currentParams = new URLSearchParams(reply);
  if (page > 1) currentParams.set("page", String(page));
  if (status) currentParams.set("status", status);

  const listResult = await listConversations({ page, status, ...reply }, tenantId);
  const detailResult = conversationId
    ? await getConversationDetail(conversationId, tenantId)
    : null;

  return (
    // V1: shell is `display:flex;gap:18px;padding:24px`
    // (Console.dc.html:379) -- two independent `.tbl-card`s side by side,
    // not one bordered wrapper. `p-6` = 24px, `gap-[18px]` = 18px.
    <div className="flex flex-1 gap-[18px] p-6 lg:h-screen lg:min-h-0">
      <div
        className="flex min-h-0 w-[340px] flex-none flex-col overflow-hidden rounded-[12px] border border-border bg-card shadow-[var(--shadow-card)]"
        style={{ minHeight: "70vh" }}
      >
        <div className="flex flex-col gap-3 border-b border-[var(--row-line)] px-4 pb-3 pt-4">
          <div className="flex items-center justify-between">
            <h1 className="text-[18px] font-semibold text-foreground">Conversations</h1>
            {listResult.status === "ok" ? (
              // SR-15 D1: the count pill's citron fill is deleted and
              // re-decided to the standard Chip look -- the number itself
              // is the emphasis, it needs no chromatic accent.
              <Chip>{listResult.total}</Chip>
            ) : null}
          </div>
          <ConversationsFilter
            currentStatus={status}
            basePath={basePath}
            statuses={CONVERSATION_STATUSES}
            keep={reply}
          />
          {replyLabel ? (
            <Link
              href={basePath}
              title="Show all conversations"
              className="inline-flex items-center justify-between gap-2 rounded-[10px] border border-border bg-secondary px-3 py-2 text-[12.5px] font-semibold text-[var(--ink-2)] hover:bg-accent"
            >
              Has a reply marked: {replyLabel}
              <span aria-hidden="true">×</span>
              <span className="sr-only">(remove)</span>
            </Link>
          ) : null}
        </div>

        {listResult.status === "error" ? (
          <p role="alert" className="m-4 rounded-[14px] border border-[var(--danger-border)] bg-[var(--danger-bg)] p-3 text-sm text-[var(--danger-fg)]">
            {listResult.message}
            {listResult.correlationId ? (
              <span className="mt-1 block text-xs opacity-80">
                Correlation ID: {listResult.correlationId}
              </span>
            ) : null}
          </p>
        ) : (
          <>
            <ConversationList
              items={listResult.items}
              basePath={basePath}
              currentParams={currentParams}
              selectedConversationId={conversationId}
              filtered={Boolean(replyLabel)}
            />
            {listResult.total > listResult.limit ? (
              <div className="flex items-center justify-between gap-2 border-t border-[var(--row-line)] px-4 py-3 text-[11.5px] text-muted-foreground">
                <a
                  href={pageHref(basePath, page - 1, status, reply)}
                  aria-disabled={listResult.offset === 0}
                  className={
                    listResult.offset === 0
                      ? "pointer-events-none opacity-40"
                      : "underline underline-offset-2"
                  }
                >
                  Previous
                </a>
                <span>
                  {listResult.offset + 1}
                  {"–"}
                  {listResult.offset + listResult.items.length} of {listResult.total}
                </span>
                <a
                  href={pageHref(basePath, page + 1, status, reply)}
                  aria-disabled={listResult.offset + listResult.limit >= listResult.total}
                  className={
                    listResult.offset + listResult.limit >= listResult.total
                      ? "pointer-events-none opacity-40"
                      : "underline underline-offset-2"
                  }
                >
                  Next
                </a>
              </div>
            ) : null}
          </>
        )}
      </div>

      <div
        className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-[12px] border border-border bg-card shadow-[var(--shadow-card)]"
        style={{ minHeight: "70vh" }}
      >
        {!conversationId ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 p-8 text-center">
            <p className="text-sm font-semibold text-[var(--ink-2)]">Select a conversation</p>
            <p className="max-w-sm text-xs text-muted-foreground">
              Choose a conversation from the list to view its full transcript.
            </p>
          </div>
        ) : detailResult === null ? null : detailResult.status === "error" ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 p-8 text-center">
            <p role="alert" className="text-sm font-semibold text-[var(--danger-fg)]">
              {detailResult.message}
            </p>
            {detailResult.correlationId ? (
              <p className="text-xs text-muted-foreground">Correlation ID: {detailResult.correlationId}</p>
            ) : null}
          </div>
        ) : (
          <TranscriptPane conversation={detailResult.conversation} tenantId={tenantId} />
        )}
      </div>
    </div>
  );
}
