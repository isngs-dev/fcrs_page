/** Owner 2026-12-15: the client's team is CC'd on every email Rebecca sends a lead. */
import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));
vi.mock("@/lib/outreach", () => ({
  addSuppression: vi.fn(),
  removeSuppression: vi.fn(),
  saveAgentSettings: vi.fn(),
  saveCallAgentConfig: vi.fn(),
  saveEmailConfig: vi.fn(),
  saveQualification: vi.fn(),
}));

import { EmailConfigForm, ccList } from "../settings-forms";

describe("Email sender form -- CC", () => {
  it("shows the saved CC list", () => {
    const html = renderToStaticMarkup(
      <EmailConfigForm
        config={{ configured: true, provider: "sendgrid", ccAddresses: ["dinesh@acme.com", "shreyas@acme.com"] }}
      />
    );
    expect(html).toContain("CC on every email");
    expect(html).toContain('value="dinesh@acme.com, shreyas@acme.com"');
  });

  it("reads a typed list split by commas, spaces or new lines; blank clears it", () => {
    expect(ccList(" dinesh@acme.com,shreyas@acme.com\nkaustubh@acme.com ")).toEqual([
      "dinesh@acme.com", "shreyas@acme.com", "kaustubh@acme.com",
    ]);
    expect(ccList("")).toEqual([]);
  });
});
