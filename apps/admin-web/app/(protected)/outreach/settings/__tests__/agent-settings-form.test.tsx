/** Owner 2026-12-15: texts are a channel a client switches on, like email and calls. */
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

import type { AgentSettings } from "@/lib/outreach";
import { AgentSettingsForm } from "../settings-forms";

const settings: AgentSettings = {
  enabledChannels: ["call", "sms"], emailMode: "auto_send", outreachPaused: false,
  regionProfile: "US", callWindowStart: "09:00", callWindowEnd: "20:00",
  maxTouchesPerContact: 3, maxCallAttempts: 2, minHoursBetweenTouches: 48,
  firstInboundEmailDelayMinutes: 5, monthlyCostCapMicros: null, physicalAddress: null,
  inboundAutoEnabled: true, identityGateEnabled: true, emailWindowStart: "08:00",
  emailWindowEnd: "18:00",
};

describe("Agent settings -- texts", () => {
  it("offers texts as a channel and shows it on when saved on", () => {
    const html = renderToStaticMarkup(<AgentSettingsForm settings={settings} />);
    expect(html).toContain("Texts (SMS)");
    expect(html).toMatch(/name="channel_sms"[^>]*checked|checked[^>]*name="channel_sms"/);
    expect(html).not.toMatch(/name="channel_email"[^>]*checked|checked[^>]*name="channel_email"/);
  });
});
