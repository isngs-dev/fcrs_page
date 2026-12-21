/**
 * Conversations console (design id 4a), a new read-only
 * screen alongside `/leads`. `async` server component reading all state
 * (`?status=`, `?conversation=`, `?page=`) from `searchParams` and fetching
 * once per navigation -- no client state beyond the URL, mirroring
 * `leads/page.tsx`'s server-first pattern exactly.
 *
 * Layout: `admin-shell.tsx` (read-only, not modified -- see task scope) has
 * no separate "rail" concept for inner screens, only its one full 248px
 * sidebar used for every route. Per the task's explicit instruction, this
 * page therefore renders the 4a mock's list+transcript layout inside the
 * shell's normal content area rather than adding a second competing nav
 * rail -- i.e. a 2-pane (340px list + transcript) layout, not the mock's
 * literal 3-pane (icon rail + list + transcript), since the icon rail's job
 * (primary navigation) is already the shell's sidebar.
 *
 * Data shape and the mandated honest-UI deviations from the 4a mock are
 * documented in `lib/conversations.ts`, `presentation.ts`,
 * `conversation-list.tsx`, and `transcript-pane.tsx` -- summary:
 *  - LIVE/LEAD badges -> real ACTIVE/ENDED only (no live signal, no lead
 *    linkage field).
 *  - Filter pills -> real `status` values (active/ended), not LIVE/LEAD/
 *    ENDED.
 *  - "Source-attribution" line -> honest `intent`/`confidence` meta line,
 *    never labelled "source".
 *  - "Lead captured" chip -> omitted entirely (no lead-linkage field).
 *  - Takeover composer -> renders, permanently `disabled`, honest hint.
 *
 * SR-27 slice 2: geometry-only restyle to `Console.dc.html:374-429` --
 * `display:flex;gap:18px;padding:24px` shell, list AND transcript are two
 * independent `.tbl-card`s side by side (previously one bordered wrapper
 * with the transcript pane erroneously nested inside the list card's own
 * markup -- a structural bug fixed in this pass, not just a style tweak).
 * Left pane fixed at 340px, filter pills swapped to the shared `.seg`
 * `SegmentedControl`. Evidence gathered per the handoff's §11.2/D13
 * instruction, BEFORE touching the reply bar: the admin console's own
 * `services/api/src/api/conversation_store/admin_routes.py` (module
 * docstring line 1: "Admin/agent conversation review routes -- GET
 * /admin/conversations(/{id})") exposes only GET list/detail/sources routes
 * -- no POST/PATCH. A separate `POST /{conversation_id}/messages` exists in
 * `conversation_store/routes.py:83` (CLIENT_ADMIN-gated) but is part of the
 * base conversation-creation API, not called by this console's
 * `lib/conversations.ts` and not reachable from the admin review UI. The
 * reply bar therefore stays rendered and visibly `disabled` with an honest
 * reason (unchanged from the line above) -- never wired to any endpoint,
 * never omitted.
 */
import { requireAnyRole } from "@/lib/auth";
import { ConversationsConsole } from "@/app/(protected)/conversations/conversations-console";

interface ConversationsPageProps {
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

export default async function ConversationsPage({ searchParams }: ConversationsPageProps) {
  await requireAnyRole("CLIENT_ADMIN", "CLIENT_AGENT");
  return ConversationsConsole({ params: await searchParams, basePath: "/conversations" });
}
