/**
 * A platform admin's view of one of a client's emails, read through the tenant route.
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

const ClientEmailPage = (await import("../page")).default;

const SECRET = process.env.JWT_SECRET as string;

function token(role: string, tenantId: string | null): string {
  return jwt.sign({ sub: "u-1", role, tenant_id: tenantId, project_ids: [] }, SECRET, {
    algorithm: "HS256",
    expiresIn: "1h",
  });
}

const email = {
  message_id: "m-5",
  thread_id: "th-1",
  contact_id: "contact-1",
  status: "sent",
  band: null,
  direction: "outbound",
  from: "rebecca@client.example",
  to: "lead@example.com",
  subject: "Re: Your Google Ads enquiry",
  classification: null,
  handled_action: null,
  last_error: null,
  approved_by: null,
  created_at: "2026-12-13T04:53:00Z",
  sent_at: "2026-12-13T04:54:00Z",
  body_text: "Hi Gavriel, following up on your enquiry.",
  sources: [],
};

async function render(searchParams: Record<string, string> = {}): Promise<string> {
  const element = await ClientEmailPage({
    params: Promise.resolve({ tenantId: "tenant-1", messageId: "m-5" }),
    searchParams: Promise.resolve(searchParams),
  });
  return renderToStaticMarkup(element);
}

describe("ClientEmailPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("reads the email through the tenant route and shows it, with a way back to the lead", async () => {
    getMock.mockReturnValue({ value: token("PLATFORM_ADMIN", null) });
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response(JSON.stringify(email), { status: 200 }));

    const html = await render({ lead: "lead-7" });

    expect(String(fetchSpy.mock.calls[0][0])).toContain("/admin/tenants/tenant-1/outreach/emails/m-5");
    expect(html).toContain("Re: Your Google Ads enquiry");
    expect(html).toContain("Hi Gavriel, following up on your enquiry.");
    expect(html).toContain("lead@example.com");
    expect(html).toContain('href="/clients/tenant-1/leads?lead=lead-7&amp;tab=agents"');
    // Read-only: no draft editing or sending from here.
    expect(html).not.toContain("Approve");
  });

  it("shows the backend's error instead of a blank page", async () => {
    getMock.mockReturnValue({ value: token("PLATFORM_ADMIN", null) });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ error_code: "EMAIL_NOT_FOUND", message: "Email not found.", correlation_id: "c" }), {
        status: 404,
      })
    );

    const html = await render();

    expect(html).toContain('role="alert"');
    expect(html).toContain('href="/clients/tenant-1/leads"');
  });

  it("is a platform-admin page only", async () => {
    getMock.mockReturnValue({ value: token("CLIENT_ADMIN", "tenant-1") });
    await expect(render()).rejects.toThrow(/REDIRECT/);
  });
});
