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
const ClientLeadsPage = (await import("@/app/(protected)/clients/[tenantId]/leads/page")).default;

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
      status: "new", stage: "captured", assigned_agent_id: null,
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

describe("LeadsPage -- Rebecca's follow-up status (was the separate Lead status page)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  const lead = (id: string, name: string, journey: string | null) => ({
    lead_id: id, name, email: `${id}@example.com`, phone: null,
    status: "open", stage: "qualified", assigned_agent_id: null,
    source: "web_form", created_at: "2026-12-09T00:00:00Z", journey,
  });
  const counts = { new: 0, contacted: 0, engaged: 0, qualified: 7, nurture: 0, meeting_booked: 2,
    no_show: 0, attended: 0, opportunity: 0, won: 0, lost: 0, disqualified: 0, human_handoff: 0,
    invalid_contact: 0, not_interested: 0, opted_out: 0 };

  function respond() {
    return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/admin/users")) return new Response("[]", { status: 200 });
      return new Response(
        JSON.stringify({
          items: [lead("lead-1", "Sanvith", "meeting_booked"), lead("lead-2", "Pat", null)],
          total: 2, limit: 25, offset: 0, journey_counts: counts,
        }),
        { status: 200 }
      );
    });
  }

  it("shows each lead's follow-up status in its own column", async () => {
    getMock.mockReturnValue({ value: signToken("CLIENT_ADMIN") });
    respond();
    const html = renderToStaticMarkup(await LeadsPage({ searchParams: Promise.resolve({}) }));
    expect(html).toMatch(/>Follow-up</);
    expect(html).toContain("Meeting booked");
  });

  it("lists only the leads from the source picked in Reports, and the pills keep it", async () => {
    getMock.mockReturnValue({ value: signToken("CLIENT_ADMIN") });
    const fetchSpy = respond();
    const html = renderToStaticMarkup(
      await LeadsPage({ searchParams: Promise.resolve({ source: "web_form" }) })
    );
    expect(String(fetchSpy.mock.calls[0][0])).toContain("source=web_form");
    expect(html).toContain("Captured from: Contact form");
    expect(html).toContain('href="/leads?source=web_form&amp;journey=qualified"');
  });

  it("offers status pills with counts that keep the other filters", async () => {
    getMock.mockReturnValue({ value: signToken("CLIENT_ADMIN") });
    respond();
    const html = renderToStaticMarkup(
      await LeadsPage({ searchParams: Promise.resolve({ stage: "qualified", page: "2" }) })
    );
    expect(html).toContain("All (9)");
    expect(html).toContain("Qualified (7)");
    expect(html).toContain("Meeting booked (2)");
    // Picking a pill keeps the stage filter and starts again at page 1.
    expect(html).toContain('href="/leads?stage=qualified&amp;journey=meeting_booked"');
  });

  it("shows only the statuses the team filters by, in plain words", async () => {
    getMock.mockReturnValue({ value: signToken("CLIENT_ADMIN") });
    respond();
    const html = renderToStaticMarkup(await LeadsPage({ searchParams: Promise.resolve({}) }));
    for (const shown of ["New (", "In conversation (", "Qualified (", "Meeting booked (", "No-show (",
      "Attended (", "Invalid (", "Not interested ("]) {
      expect(html).toContain(shown);
    }
    for (const hidden of ["Contacted (", "Engaged (", "Nurture (", "Opportunity (", "Disqualified (",
      "With your team (", "Invalid contact (", "Opted out (",
      // Owner, 2026-12-25: no Won or Lost, in the buttons or in the Status column's menu.
      "Won", "Lost", "status=won", "status=lost"]) {
      expect(html).not.toContain(hidden);
    }
  });

  it("filters the list by the picked status", async () => {
    getMock.mockReturnValue({ value: signToken("CLIENT_ADMIN") });
    const fetchSpy = respond();
    await LeadsPage({ searchParams: Promise.resolve({ journey: "meeting_booked" }) });
    const urls = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("/admin/leads?") && u.includes("journey=meeting_booked"))).toBe(true);
  });

  it("opens the leads with no follow-up from the report's chart, on both Leads pages", async () => {
    const picked = Promise.resolve({ journey: "no_follow_up" });
    getMock.mockReturnValue({ value: signToken("CLIENT_ADMIN") });
    const fetchSpy = respond();
    const own = renderToStaticMarkup(await LeadsPage({ searchParams: picked }));
    getMock.mockReturnValue({ value: signToken("PLATFORM_ADMIN") });
    const client = renderToStaticMarkup(
      await ClientLeadsPage({ params: Promise.resolve({ tenantId: "t-9" }), searchParams: picked })
    );
    const urls = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("/admin/leads?") && u.includes("journey=no_follow_up"))).toBe(true);
    expect(urls.some((u) => u.includes("/admin/tenants/t-9/leads?") && u.includes("journey=no_follow_up"))).toBe(true);
    // The picked status shows as the selected button, though it has none otherwise.
    for (const html of [own, client]) expect(html).toMatch(/aria-current="true"[^>]*>No follow-up yet</);
  });

  it("ignores an unknown status instead of sending it", async () => {
    getMock.mockReturnValue({ value: signToken("CLIENT_ADMIN") });
    const fetchSpy = respond();
    await LeadsPage({ searchParams: Promise.resolve({ journey: "bogus" }) });
    expect(fetchSpy.mock.calls.map((c) => String(c[0])).some((u) => u.includes("journey="))).toBe(false);
  });
});
