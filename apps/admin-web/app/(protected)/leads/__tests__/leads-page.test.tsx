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
}));

const LeadsPage = (await import("@/app/(protected)/leads/page")).default;

function signToken(role: string): string {
  return jwt.sign(
    { sub: "user-1", role, tenant_id: "tenant-1", project_ids: [] },
    process.env.JWT_SECRET as string,
    { algorithm: "HS256", expiresIn: "1h" }
  );
}

describe("LeadsPage -- Board view removed (2026-12-12)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("offers no Table/Board toggle, and a stale ?view=board link still shows the table", async () => {
    getMock.mockReturnValue({ value: signToken("CLIENT_ADMIN") });
    const lead = {
      lead_id: "lead-1", name: "Ada Lovelace", email: "ada@example.com", phone: null,
      status: "new", stage: "captured", qualification_score: 30, assigned_agent_id: null,
      source: "widget", created_at: "2026-07-15T00:00:00Z",
    };
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ items: [lead], total: 1, limit: 25, offset: 0 }), { status: 200 })
    );

    const html = renderToStaticMarkup(
      await LeadsPage({ searchParams: Promise.resolve({ view: "board" }) })
    );

    expect(html).not.toMatch(/>Board</);
    expect(html).not.toContain("view=board");
    expect(html).toMatch(/>Assigned</); // the table's header
    const [url] = fetchSpy.mock.calls[0] as [string];
    expect(url).not.toContain("limit=200"); // the old board-only fetch is gone
  });
});
