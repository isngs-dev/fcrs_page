/**
 * A platform admin's view of one client's chatbot conversations (owner, 2026-12-21):
 * read through the tenant routes, with every link staying on the client's page.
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
  usePathname: () => "/clients/tenant-1/conversations",
  useSearchParams: () => new URLSearchParams(),
}));

const ClientConversationsPage = (await import("../page")).default;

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

async function render(searchParams: Record<string, string> = {}): Promise<string> {
  const element = await ClientConversationsPage({
    params: Promise.resolve({ tenantId: "tenant-1" }),
    searchParams: Promise.resolve(searchParams),
  });
  return renderToStaticMarkup(element);
}

describe("ClientConversationsPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("lists the client's conversations through the tenant route, linking within the client's page", async () => {
    getMock.mockReturnValue({ value: token("PLATFORM_ADMIN", null) });
    const fetchSpy = respond();

    const html = await render();

    const urls = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("/admin/tenants/tenant-1/conversations"))).toBe(true);
    expect(urls.some((u) => u.includes("/admin/conversations"))).toBe(false);
    expect(html).toContain("Jane Doe");
    expect(html).toContain('href="/clients/tenant-1/conversations?conversation=conv-1"');
    expect(html).not.toContain('href="/conversations');
  });

  it("opens a conversation's transcript through the tenant route", async () => {
    getMock.mockReturnValue({ value: token("PLATFORM_ADMIN", null) });
    const fetchSpy = respond();

    const html = await render({ conversation: "conv-1" });

    const urls = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("/admin/tenants/tenant-1/conversations/conv-1"))).toBe(true);
    expect(html).toContain("Do you do roof repairs?");
  });

  it("is a platform-admin page only", async () => {
    getMock.mockReturnValue({ value: token("CLIENT_ADMIN", "tenant-1") });
    await expect(render()).rejects.toThrow(/REDIRECT/);
  });
});
