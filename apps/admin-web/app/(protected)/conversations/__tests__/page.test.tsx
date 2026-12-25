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

  it("opened from Calls booked: asks only for booked chats of those dates, says so, and keeps it on every link", async () => {
    getMock.mockReturnValue({ value: token("CLIENT_AGENT", "tenant-1") });
    const fetchSpy = respond();
    const html = renderToStaticMarkup(
      await ConversationsPage({
        searchParams: Promise.resolve({ booked: "true", from: "2026-11-21", to: "nonsense" }),
      })
    );
    const url = String(fetchSpy.mock.calls[0][0]);
    expect(url).toContain("booked=true&from=2026-11-21");
    expect(url).not.toContain("to=");
    expect(html).toContain("Calls booked");
    expect(html).toContain('href="/conversations"'); // the × that clears it
    expect(html).toContain('href="/conversations?booked=true&amp;from=2026-11-21&amp;status=ended"');
    expect(html).toContain("?booked=true&amp;from=2026-11-21&amp;conversation=conv-1");
  });

  it("is not open to a platform admin without a client chosen", async () => {
    getMock.mockReturnValue({ value: token("PLATFORM_ADMIN", null) });
    await expect(ConversationsPage({ searchParams: Promise.resolve({}) })).rejects.toThrow(/REDIRECT/);
  });
});
