/**
 * The client's own Conversations page, now built on the console it shares with the
 * platform admin's view (owner, 2026-12-21): still its own routes and its own links.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import jwt from "jsonwebtoken";

const getMock = vi.fn();

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({ get: getMock })),
}));

vi.mock("next/navigation", () => ({
  redirect: vi.fn((url: string) => {
    throw new Error(`REDIRECT:${url}`);
  }),
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/conversations",
  useSearchParams: () => new URLSearchParams(),
}));

const ConversationsPage = (await import("../page")).default;

const SECRET = process.env.JWT_SECRET as string;

function token(role: string, tenantId: string | null): string {
  return jwt.sign({ sub: "u-1", role, tenant_id: tenantId, project_ids: [] }, SECRET, {
    algorithm: "HS256",
    expiresIn: "1h",
  });
}

const list = {
  items: [
    { conversation_id: "conv-1", status: "ended", channel: "widget", visitor_id: "v-1", visitor_name: "Jane Doe",
      started_at: "2026-12-20T15:00:00Z", ended_at: "2026-12-20T15:10:00Z", message_count: 4, summary: null },
  ],
  total: 1, limit: 25, offset: 0,
};

const detail = {
  conversation_id: "conv-1", status: "ended", channel: "widget", visitor_id: "v-1", visitor_name: "Jane Doe",
  started_at: "2026-12-20T15:00:00Z", ended_at: "2026-12-20T15:10:00Z", summary: null,
  messages: [
    { message_id: "m-1", role: "user", content: "Do you do roof repairs?", intent: null, confidence: null,
      tokens: null, created_at: "2026-12-20T15:00:05Z", source_count: 0 },
  ],
};

function respond() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    const body = url.includes("/conversations/conv-1") ? detail : list;
    return new Response(JSON.stringify(body), { status: 200 });
  });
}

describe("ConversationsPage (client)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("reads its own tenant's conversations and links within /conversations", async () => {
    getMock.mockReturnValue({ value: token("CLIENT_AGENT", "tenant-1") });
    const fetchSpy = respond();

    const html = renderToStaticMarkup(
      await ConversationsPage({ searchParams: Promise.resolve({ conversation: "conv-1" }) })
    );

    const urls = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("/admin/conversations"))).toBe(true);
    expect(urls.some((u) => u.includes("/admin/tenants/"))).toBe(false);
    expect(html).toContain('href="/conversations?conversation=conv-1"');
    expect(html).toContain("Do you do roof repairs?");
  });

  // Owner, 2026-12-31: Reports' "Top intents" and "Decision mix" rows open their chats here.
  it("lists the chats a report row counted, and keeps the filter on every link", async () => {
    getMock.mockReturnValue({ value: token("CLIENT_AGENT", "tenant-1") });
    const fetchSpy = respond();
    const from = "2026-12-01T00:00:00Z";
    const to = "2026-12-31T00:00:00Z";
    const html = renderToStaticMarkup(
      await ConversationsPage({ searchParams: Promise.resolve({ intent: "other", from, to }) })
    );

    const sent = new URL(String(fetchSpy.mock.calls[0]![0]), "http://x").searchParams;
    expect([sent.get("intent"), sent.get("reply_from"), sent.get("reply_to")]).toEqual(["other", from, to]);
    const kept = "intent=other&amp;from=2026-12-01T00%3A00%3A00Z&amp;to=2026-12-31T00%3A00%3A00Z";
    expect(html).toContain(`href="/conversations?${kept}&amp;conversation=conv-1"`);
    expect(html).toContain(`href="/conversations?${kept}&amp;status=ended"`);
    expect(html).toContain("Has a reply marked: Uncategorised");
    expect(html).toMatch(/title="Show all conversations"[^>]*href="\/conversations"/);
  });

  it("says nothing matched, instead of that there are no chats at all", async () => {
    getMock.mockReturnValue({ value: token("CLIENT_AGENT", "tenant-1") });
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [], total: 0, limit: 25, offset: 0 }), { status: 200 }));
    const html = renderToStaticMarkup(
      await ConversationsPage({ searchParams: Promise.resolve({ decision: "blocked" }) })
    );
    expect(html).toContain("No conversations match this filter.");
    expect(html).not.toContain("No conversations yet");
  });

  it("is not open to a platform admin without a client chosen", async () => {
    getMock.mockReturnValue({ value: token("PLATFORM_ADMIN", null) });
    await expect(ConversationsPage({ searchParams: Promise.resolve({}) })).rejects.toThrow(/REDIRECT/);
  });
});
