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

import { EmailConfigForm, ccList, videoList } from "../settings-forms";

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

describe("Email sender form -- videos (owner 2026-12-17)", () => {
  it("shows the saved videos, one per line as title | link", () => {
    const html = renderToStaticMarkup(
      <EmailConfigForm
        config={{
          configured: true,
          provider: "sendgrid",
          videoLinks: [
            { label: "Watch the 20-second tour", url: "https://vimeo.com/1" },
            { label: "See it on a real job", url: "https://vimeo.com/2" },
          ],
        }}
      />
    );
    expect(html).toContain("Videos in every follow-up email");
    expect(html).toContain("Watch the 20-second tour | https://vimeo.com/1\nSee it on a real job | https://vimeo.com/2");
  });

  it("reads title | link lines; a bare link gets a plain title; blank clears", () => {
    expect(videoList(" Watch the tour | https://vimeo.com/1 \n\nhttps://vimeo.com/2\n")).toEqual([
      { label: "Watch the tour", url: "https://vimeo.com/1" },
      { label: "Watch the video", url: "https://vimeo.com/2" },
    ]);
    expect(videoList("")).toEqual([]);
  });
});
