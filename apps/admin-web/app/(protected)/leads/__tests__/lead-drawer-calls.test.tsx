import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

const { LeadDrawer } = await import("@/app/(protected)/leads/lead-drawer");

const baseLead = {
  leadId: "lead-1",
  name: "Ada Lovelace",
  email: "ada@example.com",
  phone: "(555) 123-4567",
  status: "open",
  stage: "qualified",
  qualificationScore: 80,
  assignedAgentId: null,
  source: "widget",
};

type Props = Parameters<typeof LeadDrawer>[0];

const noActivity: Props["agentActivityResult"] = {
  status: "ok",
  activity: { contactId: "contact-1", plan: null, consents: [], emails: [], calls: [] },
};

function render(
  voiceCallsResult: Props["voiceCallsResult"],
  agentActivityResult: Props["agentActivityResult"] = noActivity,
  tenantId?: string
): string {
  return renderToStaticMarkup(
    <LeadDrawer
      leadId="lead-1"
      tab="calls"
      detailResult={{ status: "ok", lead: baseLead }}
      activitiesResult={null}
      timelineResult={null}
      voiceCallsResult={voiceCallsResult}
      agentActivityResult={agentActivityResult}
      basePath="/leads"
      tenantId={tenantId}
    />
  );
}

const rebeccaCall = {
  callId: "c-42",
  direction: "outbound",
  contactId: "contact-1",
  fromE164: "+15550000000",
  toE164: "+15551234567",
  status: "completed",
  outcome: "meeting_booked",
  hasRecording: true,
  recordingConsent: true,
  transferReason: null,
  summary: "Asked about pricing; booked a call for Tuesday.",
  sentiment: "positive",
  createdAt: "2026-12-10T15:56:25Z",
  durationS: 184,
};

describe("LeadDrawer -- AI call tab", () => {
  it("shows each question with the visitor's yes/no answer and what was heard", () => {
    const html = render({
      status: "ok",
      calls: [
        {
          callId: "call-1",
          status: "completed",
          toNumber: "+15551234567",
          createdAt: "2026-10-01T15:00:00Z",
          lastError: null,
          transcript: [
            { question: "Can you make it on Monday?", heard: "yes I can", answer: "yes" },
            { question: "Is it leaking?", heard: "pressed 2", answer: "no" },
          ],
        },
      ],
    });

    expect(html).toMatch(/id="lead-tab-calls"[^>]*aria-selected="true"/);
    expect(html).toContain("Completed");
    expect(html).toContain("Can you make it on Monday?");
    expect(html).toContain("Is it leaking?");
    expect(html).toMatch(/>Yes</);
    expect(html).toMatch(/>No</);
    expect(html).toContain("heard: &quot;yes I can&quot;");
  });

  it("shows why a call failed (e.g. Twilio not set up yet)", () => {
    const html = render({
      status: "ok",
      calls: [
        {
          callId: "call-2",
          status: "failed",
          toNumber: "+15551234567",
          createdAt: "2026-10-01T15:00:00Z",
          lastError: "TWILIO_NOT_CONFIGURED",
          transcript: [],
        },
      ],
    });

    expect(html).toContain("Failed");
    expect(html).toContain("TWILIO_NOT_CONFIGURED");
  });

  it("shows Rebecca's calls: outcome, length, summary, and a link to the transcript", () => {
    const html = render(
      { status: "ok", calls: [] },
      { status: "ok", activity: { contactId: "contact-1", plan: null, consents: [], emails: [], calls: [rebeccaCall] } }
    );
    expect(html).toContain("Meeting booked");
    expect(html).toContain("3m 04s");
    expect(html).toContain("Asked about pricing; booked a call for Tuesday.");
    expect(html).toContain('href="/outreach/calls?call=c-42"');
    expect(html).toContain("Recording");
    // The unused confirmation-call feature doesn't add an empty-state line.
    expect(html).not.toContain("No AI confirmation call");
  });

  it("says plainly when Rebecca hasn't called the lead", () => {
    expect(render({ status: "ok", calls: [] })).toContain("Rebecca hasn&#x27;t called this lead yet.");
  });

  it("shows a platform admin the same calls, with the transcript on the client's call page", () => {
    const html = render(
      { status: "ok", calls: [] },
      { status: "ok", activity: { contactId: "contact-1", plan: null, consents: [], emails: [], calls: [rebeccaCall] } },
      "tenant-1"
    );
    expect(html).toContain("Asked about pricing; booked a call for Tuesday.");
    expect(html).not.toContain("Switch to this chatbot");
    expect(html).not.toContain("/outreach/calls");
    expect(html).toContain('href="/clients/tenant-1/calls/c-42?lead=lead-1"');
  });
});
