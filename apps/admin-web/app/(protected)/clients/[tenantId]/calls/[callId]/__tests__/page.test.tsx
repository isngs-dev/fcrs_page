/**
 * A platform admin's view of one of a client's calls: Rebecca's summary, the
 * transcript and the recording, read through the tenant routes.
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
}));

const ClientCallPage = (await import("../page")).default;

const SECRET = process.env.JWT_SECRET as string;

function token(role: string, tenantId: string | null): string {
  return jwt.sign({ sub: "u-1", role, tenant_id: tenantId, project_ids: [] }, SECRET, {
    algorithm: "HS256",
    expiresIn: "1h",
  });
}

const call = {
  call_id: "c-42",
  direction: "outbound",
  contact_id: "contact-1",
  from_e164: "+15550000000",
  to_e164: "+15551234567",
  status: "completed",
  outcome: "meeting_booked",
  has_recording: true,
  recording_consent: true,
  transfer_reason: null,
  summary: "Asked about pricing; booked a call for Tuesday.",
  sentiment: "positive",
  created_at: "2026-12-10T15:56:25Z",
  duration_s: 184,
  transcript: [
    { turn_index: 0, speaker: "rebecca", text: "Hi, this is Rebecca.", created_at: "2026-12-10T15:56:26Z" },
    { turn_index: 1, speaker: "caller", text: "Hello!", created_at: "2026-12-10T15:56:28Z" },
  ],
};

async function render(searchParams: Record<string, string> = {}): Promise<string> {
  const element = await ClientCallPage({
    params: Promise.resolve({ tenantId: "tenant-1", callId: "c-42" }),
    searchParams: Promise.resolve(searchParams),
  });
  return renderToStaticMarkup(element);
}

describe("ClientCallPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("reads the call through the tenant route and shows summary, transcript and recording", async () => {
    getMock.mockReturnValue({ value: token("PLATFORM_ADMIN", null) });
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response(JSON.stringify(call), { status: 200 }));

    const html = await render({ lead: "lead-7" });

    expect(String(fetchSpy.mock.calls[0][0])).toContain("/admin/tenants/tenant-1/outreach/calls/c-42");
    expect(html).toContain("Asked about pricing; booked a call for Tuesday.");
    expect(html).toContain("Hi, this is Rebecca.");
    expect(html).toContain("Hello!");
    expect(html).toContain('src="/clients/tenant-1/calls/c-42/recording"');
    // Close goes back to the lead the admin came from.
    expect(html).toContain('href="/clients/tenant-1/leads?lead=lead-7&amp;tab=calls"');
  });

  it("shows the backend's error instead of a blank page", async () => {
    getMock.mockReturnValue({ value: token("PLATFORM_ADMIN", null) });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ error_code: "CALL_NOT_FOUND", message: "nope", correlation_id: "corr-1" }), {
        status: 404,
      })
    );

    const html = await render();

    expect(html).toContain("role=\"alert\"");
    expect(html).toContain('href="/clients/tenant-1/leads"');
  });

  it("is a platform-admin page only", async () => {
    getMock.mockReturnValue({ value: token("CLIENT_ADMIN", "tenant-1") });
    await expect(render()).rejects.toThrow(/REDIRECT/);
  });
});
