/**
 * A8 page rendering per role, using the repo's `renderToStaticMarkup` +
 * mocked `next/headers`/`fetch` pattern (no DOM).
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import jwt from "jsonwebtoken";

const getMock = vi.fn();
const redirectMock = vi.fn((url: string) => {
  throw new Error(`REDIRECT:${url}`);
});
vi.mock("next/headers", () => ({ cookies: vi.fn(async () => ({ get: getMock })) }));
vi.mock("next/navigation", () => ({
  redirect: redirectMock,
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

const EmailsPage = (await import("@/app/(protected)/outreach/emails/page")).default;
const CallsPage = (await import("@/app/(protected)/outreach/calls/page")).default;
const CampaignsPage = (await import("@/app/(protected)/outreach/campaigns/page")).default;
const SettingsPage = (await import("@/app/(protected)/outreach/settings/page")).default;
const OverviewPage = (await import("@/app/(protected)/outreach/page")).default;
const IntakePage = (await import("@/app/(protected)/outreach/intake/page")).default;
const StatusPage = (await import("@/app/(protected)/outreach/status/page")).default;
const PerformancePage = (await import("@/app/(protected)/outreach/performance/page")).default;
const ExceptionsPage = (await import("@/app/(protected)/outreach/exceptions/page")).default;
const { AgentsTab } = await import("@/app/(protected)/leads/lead-agents-tab");
const ContactPage = (await import("@/app/(protected)/outreach/contacts/[contactId]/page")).default;

function as(role: string) {
  const token = jwt.sign({ sub: "u1", role, tenant_id: "t1", project_ids: [] }, process.env.JWT_SECRET as string, {
    algorithm: "HS256",
    expiresIn: "1h",
  });
  getMock.mockReturnValue({ value: token });
}

/** Route fetches by path suffix -> JSON body. */
function backend(routes: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = new URL(String(input)).pathname;
    const key = Object.keys(routes).find((k) => path.endsWith(k));
    return key ? new Response(JSON.stringify(routes[key]), { status: 200 }) : new Response("{}", { status: 404 });
  });
}

const draft = {
  message_id: "m1", thread_id: "th", contact_id: "c1", status: "draft", band: "answer", direction: "outbound",
  from: "team@acme.com", to: "jane@example.com", subject: "Your roof quote", classification: null,
  handled_action: null, task_id: "t", last_error: null, approved_by: null,
  created_at: "2026-10-19T10:00:00Z", sent_at: null, body_text: "Hi Jane", sources: [],
};

const params = (p: Record<string, string>) => ({ searchParams: Promise.resolve(p) });

describe("Outreach pages (A8)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
    redirectMock.mockClear();
  });

  it("overview shows the running state and hides spend from agents", async () => {
    as("CLIENT_AGENT");
    backend({
      "/overview": {
        outreach_paused: false, platform_paused: false, enabled_channels: ["email"], email_mode: "draft_for_review",
        active_plans: 3, tasks_due_24h: 1, drafts_awaiting: 2, emails_sent_7d: 4, calls_7d: 0, calls_booked_7d: 0,
        costs: null,
      },
    });
    const html = renderToStaticMarkup(await OverviewPage());
    expect(html).toContain("Running");
    expect(html).toContain("Drafts awaiting review");
    expect(html).not.toContain("This month");
  });

  it("every overview box opens the page behind its number, and the monthly cost is gone (owner, 2026-12-21)", async () => {
    as("CLIENT_ADMIN");
    backend({
      "/overview": {
        outreach_paused: false, platform_paused: false, enabled_channels: ["email", "call"], email_mode: "auto_send",
        active_plans: 2, tasks_due_24h: 0, drafts_awaiting: 0, emails_sent_7d: 8, calls_7d: 4, calls_booked_7d: 0,
        costs: { month_micros: 0, cap_micros: null, by_kind: { email: 0 } },
      },
    });
    const html = renderToStaticMarkup(await OverviewPage());
    expect(html).not.toContain("This month");
    expect(html).not.toContain("no monthly cap");
    for (const href of ["/outreach/emails?status=draft", "/leads", "/outreach/emails?status=sent", "/outreach/calls",
      "/leads?journey=meeting_booked"]) {
      expect(html).toContain(`href="${href}"`);
    }
    expect(html).not.toContain("Steps due"); // removed (owner, 2026-12-29)
    // Five linked boxes plus the status bar's
    // Notifications link.
    expect(html.match(/<a /g)?.length).toBe(6);
    expect(html.match(/href="\/outreach\/emails\?status=draft"/g)?.length).toBe(1);
  });

  it("a draft opens with edit, approve and discard", async () => {
    as("CLIENT_AGENT");
    backend({ "/emails": [draft], "/emails/m1": draft });
    const html = renderToStaticMarkup(await EmailsPage(params({ email: "m1" })));
    expect(html).toContain("Approve &amp; send");
    expect(html).toContain("Discard");
    expect(html).toContain('value="Your roof quote"');
  });

  it("a sent email is read-only", async () => {
    as("CLIENT_ADMIN");
    const sent = { ...draft, status: "sent", sent_at: "2026-10-19T11:00:00Z" };
    backend({ "/emails": [sent], "/emails/m1": sent });
    const html = renderToStaticMarkup(await EmailsPage(params({ status: "sent", email: "m1" })));
    expect(html).not.toContain("Approve");
    expect(html).toContain("Hi Jane");
  });

  // Owner 2026-12-16: every lead's scheduled emails sit under Drafts, editable before they go.
  const upcoming = [
    { task_id: "k1", contact_id: "c1", contact_name: "Jane Doe", to: "jane@example.com", goal: "follow_up",
      scheduled_at: "2026-12-18T15:00:00Z", draft: null },
    { task_id: "k2", contact_id: "c2", contact_name: "Raj Patel", to: "raj@example.com", goal: "re_engage",
      scheduled_at: "2026-12-21T15:00:00Z",
      draft: { subject: "Checking in on your roof", body_text: "Hi Raj,\n\nOur edit.", saved: true,
               saved_by: "u1", saved_at: "2026-12-16T10:00:00Z" } },
  ];

  it("the Drafts tab lists every lead's scheduled emails", async () => {
    as("CLIENT_AGENT");
    backend({ "/emails": [], "/scheduled-emails": upcoming });
    const html = renderToStaticMarkup(await EmailsPage(params({})));
    expect(html).toContain("Scheduled emails");
    expect(html).toContain("Jane Doe");
    expect(html).toContain("Helpful follow-up");
    expect(html).toContain("Not opened yet");
    expect(html).toContain("Saved by your team");
    expect(html).toContain("/outreach/emails?status=draft&amp;scheduled=k2");
  });

  it("a saved scheduled email opens with its text; an unopened one is being written", async () => {
    as("CLIENT_ADMIN");
    backend({ "/emails": [], "/scheduled-emails": upcoming });
    const saved = renderToStaticMarkup(await EmailsPage(params({ scheduled: "k2" })));
    expect(saved).toContain('value="Checking in on your roof"');
    expect(saved).toContain("this exact text is sent");
    expect(saved).toContain("Let Rebecca write it");
    const fresh = renderToStaticMarkup(await EmailsPage(params({ scheduled: "k1" })));
    expect(fresh).toContain("Rebecca is writing this email");
  });

  it("other tabs don't show scheduled emails", async () => {
    as("CLIENT_ADMIN");
    const fetchSpy = backend({ "/emails": [], "/scheduled-emails": upcoming });
    const html = renderToStaticMarkup(await EmailsPage(params({ status: "sent" })));
    expect(html).not.toContain("Scheduled emails");
    expect(fetchSpy.mock.calls.some(([u]) => String(u).includes("/scheduled-emails"))).toBe(false);
  });

  it("a call shows its transcript and plays the recording through our proxy (U6)", async () => {
    as("CLIENT_ADMIN");
    const call = {
      call_id: "c1", direction: "outbound", contact_id: "x", from_e164: "+17865550000", to_e164: "+12025550123",
      status: "completed", outcome: "booked", has_recording: true, recording_consent: true, transfer_reason: null,
      summary: "Booked a roof inspection.", sentiment: null, created_at: "2026-10-19T10:00:00Z", duration_s: 95,
    };
    backend({
      "/calls": [call],
      "/calls/c1": { ...call, transcript: [{ turn_index: 1, speaker: "rebecca", text: "Hi Jane, this is Rebecca", created_at: "x" }] },
    });
    const html = renderToStaticMarkup(await CallsPage(params({ call: "c1" })));
    expect(html).toContain('src="/outreach/calls/c1/recording"');
    expect(html).toContain("Hi Jane, this is Rebecca");
    expect(html).toContain("Booked a roof inspection.");
    expect(html).not.toContain("plivo.com");
  });

  it("a call shows its detailed summary and the team's guidance for Rebecca (owner 2026-12-18)", async () => {
    as("CLIENT_ADMIN");
    const call = {
      call_id: "c1", direction: "outbound", contact_id: "x", from_e164: "+17865550000", to_e164: "+12025550123",
      status: "completed", outcome: "interested", has_recording: false, recording_consent: true, transfer_reason: null,
      summary: "Asked about repairs.", sentiment: null, created_at: "2026-12-18T10:00:00Z", duration_s: 95,
    };
    const note = {
      note_id: "n1", call_id: "c1", note: "Mention the free inspection earlier.", created_by: "u1",
      created_at: "2026-12-18T11:00:00Z",
    };
    backend({
      "/calls": [call],
      "/calls/c1": {
        ...call,
        transcript: [{ turn_index: 1, speaker: "caller", text: "How much is a repair?", created_at: "x" }],
        review: "What they wanted:\n- More roof repair jobs.\nWhat to improve next time:\n- Offer the inspection sooner.",
        coaching: [note],
      },
      "/call-coaching": [note],
    });
    const html = renderToStaticMarkup(await CallsPage(params({ call: "c1" })));
    expect(html).toContain("Detailed summary");
    expect(html).toContain("What to improve next time:");
    expect(html).not.toContain("Asked about repairs."); // the short one gives way to the detailed one
    expect(html).toContain("Guidance for Rebecca");
    expect(html).toContain("Save guidance");
    expect(html).toContain("Rebecca&#x27;s coaching"); // every note she uses, with Delete
    expect(html).toContain("Delete");
    expect(html.split("Mention the free inspection earlier.").length - 1).toBe(2);
  });

  it("agents read a call's summary and its guidance but can't write or delete guidance", async () => {
    as("CLIENT_AGENT");
    const call = {
      call_id: "c1", direction: "outbound", contact_id: "x", from_e164: "+17865550000", to_e164: "+12025550123",
      status: "completed", outcome: "interested", has_recording: false, recording_consent: true, transfer_reason: null,
      summary: null, sentiment: null, created_at: "2026-12-18T10:00:00Z", duration_s: 95,
    };
    const fetchSpy = backend({
      "/calls": [call],
      "/calls/c1": {
        ...call,
        transcript: [{ turn_index: 1, speaker: "caller", text: "How much is a repair?", created_at: "x" }],
        review: null,
        coaching: [{ note_id: "n1", call_id: "c1", note: "Mention the free inspection earlier.", created_by: "u1", created_at: "x" }],
      },
    });
    const html = renderToStaticMarkup(await CallsPage(params({ call: "c1" })));
    expect(html).toContain("Rebecca is writing the detailed summary"); // an older call, opened
    expect(html).toContain("Mention the free inspection earlier.");
    expect(html).not.toContain("Save guidance");
    expect(html).not.toContain("Rebecca&#x27;s coaching");
    expect(fetchSpy.mock.calls.some(([u]) => String(u).includes("/call-coaching"))).toBe(false);
  });

  it("a failed call says why on its row (live 2026-11-28: just 'Failed')", async () => {
    as("CLIENT_ADMIN");
    const failed = {
      call_id: "c2", direction: "outbound", contact_id: "x", from_e164: "+17865550000", to_e164: "+15551234567",
      status: "failed", outcome: "failed", has_recording: false, recording_consent: true, transfer_reason: null,
      summary: "Not placed: the phone provider refused this number. It may not be a real number, or it may be missing its country code.",
      sentiment: null, created_at: "2026-11-28T16:23:00Z", duration_s: null,
    };
    const answered = { ...failed, call_id: "c3", status: "completed", outcome: "booked", summary: "Booked a roof inspection." };
    backend({ "/calls": [failed, answered] });
    const html = renderToStaticMarkup(await CallsPage(params({})));
    expect(html).toContain("may be missing its country code");
    expect(html).not.toContain("Booked a roof inspection."); // other summaries stay in the call panel
  });

  it("each call row says whose call it is", async () => {
    as("CLIENT_ADMIN");
    const base = {
      direction: "outbound", from_e164: "+17865550000", to_e164: "+15551234567", status: "completed",
      outcome: "booked", has_recording: false, recording_consent: true, transfer_reason: null, summary: null,
      sentiment: null, created_at: "2026-12-13T08:00:00Z", duration_s: 93,
    };
    backend({ "/calls": [
      { ...base, call_id: "c1", contact_id: "x", contact_name: "Sanvith Rao" },
      { ...base, call_id: "c2", contact_id: null, contact_name: null, direction: "inbound", from_e164: "+17868233553" },
    ] });
    const html = renderToStaticMarkup(await CallsPage(params({})));
    expect(html).toMatch(/>Name</);
    expect(html).toContain("Sanvith Rao");
    expect(html).toContain("+17868233553"); // the number stays alongside
    expect(html).toContain("Unknown caller"); // an unmatched inbound call
  });

  it("agents can start outreach but don't get the campaign list", async () => {
    as("CLIENT_AGENT");
    const spy = backend({});
    const html = renderToStaticMarkup(await CampaignsPage());
    expect(html).toContain("Import a contact list");
    expect(html).toContain("Talk to Rebecca");
    expect(spy.mock.calls.some(([u]) => String(u).includes("/campaigns"))).toBe(false);
  });

  it("admins see campaigns with a Stop button", async () => {
    as("CLIENT_ADMIN");
    backend({
      "/campaigns": [{ campaign_id: "k1", name: "Spring", kind: "outbound_csv", goal: null, status: "active",
        created_at: "2026-10-19T10:00:00Z", plans_active: 4, plans_stopped: 0, plans_completed: 1,
        ends_at: null }],
    });
    const html = renderToStaticMarkup(await CampaignsPage());
    expect(html).toContain("Spring");
    expect(html).toContain(">Stop<");
    expect(html).toContain('type="date"'); // A12 F5: the end date control
  });

  it("outreach settings are admin-only", async () => {
    as("CLIENT_AGENT");
    await expect(SettingsPage()).rejects.toThrow("REDIRECT:/");
  });

  it("settings never echo stored secrets", async () => {
    as("CLIENT_ADMIN");
    backend({
      "/settings": { enabled_channels: [], email_mode: "draft_for_review", outreach_paused: true, region_profile: "US",
        call_window_start: "09:00", call_window_end: "20:00", max_touches_per_contact: 3, max_call_attempts: 2,
        min_hours_between_touches: 48, first_inbound_email_delay_minutes: 5, monthly_cost_cap_micros: 150000000,
        physical_address: null, inbound_auto_enabled: false, identity_gate_enabled: true,
        email_window_start: "08:00", email_window_end: "18:00" },
      "/email-config": { configured: true, provider: "sendgrid", from_address: "a@b.com", has_api_key: true },
      "/call-config": { configured: true, plivo_auth_id: "MA1", from_number: "+18884810711", has_auth_token: true,
        recording_retention_days: 30, missed_call_alert_emails: ["kaustubh@example.com", "sales@example.com"] },
      "/suppressions": [],
    });
    const html = renderToStaticMarkup(await SettingsPage());
    expect(html).toContain("Resume outreach");
    expect(html).toContain('value="150.00"');
    expect(html).toMatch(/name="email_window_start"[^>]*value="08:00"/); // A12 F4
    expect(html).toMatch(/name="ask_details"[^>]*checked/); // moved from Settings, 2026-10-30
    expect(html).toContain("leave blank to keep");
    expect(html).toMatch(/name="retention_days"[^>]*value="30"/); // A9 H8: shown, so a save keeps it
    // 2026-11-16: who is emailed to call a lead back -- shown, so a save keeps them
    expect(html).toMatch(/name="missed_call_alert_emails"[^>]*value="kaustubh@example.com, sales@example.com"/);
    expect(html).not.toMatch(/name="auth_token"[^>]*value=/);
    expect(html).toContain("Your calling number"); // 2026-11-16: no network name on the card
    expect(html).not.toContain("AI calling (Plivo)");
    expect(html).toContain("Plivo Auth ID"); // a client on Plivo still sets its Plivo login
  });

  it("a client on Telnyx sees no Plivo fields, only the Telnyx callback URL", async () => {
    as("CLIENT_ADMIN");
    backend({
      "/settings": { enabled_channels: [], email_mode: "draft_for_review", outreach_paused: false, region_profile: "US",
        call_window_start: "09:00", call_window_end: "20:00", max_touches_per_contact: 3, max_call_attempts: 2,
        min_hours_between_touches: 48, first_inbound_email_delay_minutes: 5, monthly_cost_cap_micros: 150000000,
        physical_address: null, inbound_auto_enabled: false, identity_gate_enabled: true,
        email_window_start: "08:00", email_window_end: "18:00" },
      "/email-config": { configured: false },
      "/call-config": { configured: true, plivo_auth_id: "MA1", from_number: "+13055550188", has_auth_token: true,
        phone_provider: "telnyx", telnyx_callback_url: "https://api.example.com/public/call-agent/telnyx/callbacks",
        inbound_answer_url: "https://api.example.com/public/call-agent/inbound/answer" },
      "/suppressions": [],
    });
    const html = renderToStaticMarkup(await SettingsPage());
    expect(html).not.toContain("Plivo");
    expect(html).not.toMatch(/name="auth_token"/);
    expect(html).toMatch(/name="from_number"[^>]*value="\+13055550188"/);
    expect(html).toContain("https://api.example.com/public/call-agent/telnyx/callbacks");
  });
});

describe("Lead intake page (A10)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  it("shows the URLs to connect and the queue, incl. Gmail's confirmation code", async () => {
    as("CLIENT_ADMIN");
    backend({
      "/admin/intake/config": {
        enabled: true, trusted_senders: ["facebookmail.com"], form_consent_wording: null,
        call_consent_wording: null, sms_consent_wording: "Text me. Reply STOP.", meta_page_id: null, has_meta_page_token: false,
        form_url: "https://api.example.com/public/intake/forms/tok", email_parse_url: "https://api.example.com/public/intake/email/tok2",
        meta_webhook_url: null,
      },
      "/admin/intake/events": [
        { intake_id: "i1", source: "meta_email", status: "notice", reason: "GMAIL_FORWARDING_CONFIRMATION", lead_id: null,
          fields: { code: "987654321" }, received_at: "2026-10-19T10:00:00Z", resolved_by: null },
        { intake_id: "i2", source: "web_form", status: "rejected", reason: "NO_CONTACT_DETAILS", lead_id: null,
          fields: { values: { name: "No Contact" } }, received_at: "2026-10-19T10:00:00Z", resolved_by: null },
      ],
    });
    const html = renderToStaticMarkup(await IntakePage());
    expect(html).toContain("https://api.example.com/public/intake/forms/tok");
    expect(html).toContain("Confirmation code 987654321");
    expect(html).toContain("Text me. Reply STOP.");
    expect(html).toContain("No email or phone number");
    expect(html).not.toContain("Meta Lead Ads (direct)"); // platform app not configured
  });

  it("is admin-only", async () => {
    as("CLIENT_AGENT");
    await expect(IntakePage()).rejects.toThrow("REDIRECT:/");
  });
});

describe("Lead drawer Agents tab (U11)", () => {
  it("shows the plan with Take over, consents, emails and calls", () => {
    const html = renderToStaticMarkup(
      <AgentsTab
        result={{
          status: "ok",
          activity: {
            contactId: "c1",
            plan: { planId: "p1", status: "active", stopReason: null, createdAt: "2026-10-19T10:00:00Z",
              tasks: [{ taskId: "t1", stepIndex: 0, channel: "call", scheduledAt: "2026-10-19T10:00:00Z", status: "scheduled", lastError: null }] },
            consents: [{ consentId: "k", channel: "call", status: "granted", basis: "express_consent", source: "widget", recordedAt: "2026-10-19T10:00:00Z" }],
            emails: [],
            calls: [],
            memory: [{ at: "2026-10-19T10:00:00Z", channel: "call", kind: "asked", text: "Does the warranty cover storms?" }],
          },
        }}
      />
    );
    expect(html).toContain("What Rebecca knows");
    expect(html).toContain("Does the warranty cover storms?");
    expect(html).toContain("Take over (stop Rebecca)");
    expect(html).toContain("Granted");
    expect(html).toContain("No emails.");
  });

  it("says so when the lead has no agent activity", () => {
    const empty = renderToStaticMarkup(
      <AgentsTab result={{ status: "ok", activity: { contactId: null, plan: null, consents: [], emails: [], calls: [] } }} />
    );
    expect(empty).toContain("No agent activity");
  });

  it("shows a platform admin the same activity, with client-only pages as plain text", () => {
    const html = renderToStaticMarkup(
      <AgentsTab
        tenantId="t-1"
        leadId="lead-1"
        result={{
          status: "ok",
          activity: {
            contactId: "c1",
            plan: { planId: "p1", status: "active", stopReason: null, createdAt: "2026-10-19T10:00:00Z", tasks: [] },
            consents: [],
            emails: [{ messageId: "m-5", threadId: "th", contactId: "c1", status: "sent", band: null, direction: "outbound",
              from: "a@x.com", to: "b@y.com", subject: "Your Google Ads enquiry", classification: null, handledAction: null,
              lastError: null, approvedBy: null, createdAt: "2026-10-19T10:00:00Z", sentAt: "2026-10-19T10:00:00Z" }],
            calls: [{ callId: "call-9", direction: "outbound", contactId: "c1", fromE164: "+15550000000", toE164: "+15551234567",
              status: "completed", outcome: "no_answer", hasRecording: false, recordingConsent: false, transferReason: null,
              summary: null, sentiment: null, createdAt: "2026-10-19T10:00:00Z", durationS: 12 }],
          },
        }}
      />
    );
    expect(html).not.toContain("Switch to this chatbot");
    expect(html).toContain("Take over (stop Rebecca)");
    expect(html).toContain("No answer");
    expect(html).not.toContain("/outreach/calls");
    expect(html).toContain('href="/clients/t-1/calls/call-9?lead=lead-1"');
    // Owner, 2026-12-18: the lead's emails open too, on the platform admin's email page.
    expect(html).not.toContain("/outreach/emails");
    expect(html).toContain('href="/clients/t-1/emails/m-5?lead=lead-1"');
  });
});

describe("Status, performance, exceptions (A13)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    getMock.mockReset();
  });

  const perf = {
    days: 30, leads: 4, contacted: 2, median_response_minutes: 7, emails_sent: 2, reply_rate: 0.5,
    meetings: 1, lead_to_meeting: 0.25, attended: 1, no_show: 0, show_rate: 1, bounce_rate: 0.5,
    complaint_rate: 0, opt_out_rate: null, calls_placed: 0, call_connection_rate: null,
    costs: { total_micros: 8000000, per_lead_micros: 2000000, per_meeting_micros: 8000000, per_attended_meeting_micros: 8000000 },
    meetings_to_mark: [{ event_id: "e1", name: "Jane", email: "j@x.com", starts_at: "2026-10-19T10:00:00Z" }],
    // Plan 2.5
    qualified: 2, qualification_rate: 0.5, handed_off: 1, handoff_rate: 0.25,
    opportunities: 1, meeting_to_opportunity: 1,
    by_source: [{ key: "web_form", leads: 4, contacted: 2, meetings: 1, lead_to_meeting: 0.25, qualified: 2,
                  qualification_rate: 0.5, handed_off: 1, handoff_rate: 0.25 }],
    by_campaign: [],
  };

  it("the old Lead status page sends people to the Leads page, keeping the status", async () => {
    await expect(StatusPage(params({ status: "meeting_booked" }))).rejects.toThrow(
      "REDIRECT:/leads?journey=meeting_booked"
    );
    await expect(StatusPage(params({ status: "bogus" }))).rejects.toThrow(/REDIRECT:\/leads$/);
  });

  it("the contact page shows who it is and lets you take over", async () => {
    as("CLIENT_AGENT");
    backend({
      "/contacts/c2/activity": {
        name: "Vinith", email: "v@x.com", contact_id: "c2", consents: [], emails: [], calls: [], memory: [],
        plan: { plan_id: "p1", campaign_id: "k1", status: "active", stop_reason: null,
          created_at: "2026-10-27T06:44:00Z",
          tasks: [{ task_id: "t1", step_index: 0, channel: "call", scheduled_at: "2026-10-27T06:44:00Z",
            status: "scheduled", last_error: null }] },
      },
    });
    const html = renderToStaticMarkup(
      await ContactPage({ params: Promise.resolve({ contactId: "c2" }) }));
    expect(html).toContain("Vinith");
    expect(html).toContain("v@x.com");
    expect(html).toContain("Take over (stop Rebecca)");
    expect(html).not.toContain("Erase Rebecca"); // erasing is admin-only (the API agrees)
  });

  it("admins can erase what Rebecca holds on a contact", async () => {
    as("CLIENT_ADMIN");
    backend({
      "/contacts/c2/activity": {
        name: "Vinith", email: "v@x.com", contact_id: "c2", consents: [], emails: [], calls: [], memory: [], plan: null,
      },
    });
    const html = renderToStaticMarkup(
      await ContactPage({ params: Promise.resolve({ contactId: "c2" }) }));
    expect(html).toContain("Erase Rebecca&#x27;s data");
  });

  it("performance shows rates, each opening its page, and meetings to mark -- no cost boxes", async () => {
    as("CLIENT_ADMIN");
    backend({ "/performance": perf });
    const html = renderToStaticMarkup(await PerformancePage(params({ days: "30" })));
    expect(html).toContain("25%");
    // Owner, 2026-12-21: the cost boxes are gone, for admins too; every box is a link.
    expect(html).not.toContain("Spend");
    expect(html).not.toContain("Cost per");
    for (const href of ["/leads", "/outreach/calls", "/outreach/emails?status=received", "/leads?journey=meeting_booked",
      "/outreach/emails?status=failed", "/leads?journey=opted_out",
      "/leads?journey=qualified", "/notifications?category=leads"]) {
      expect(html).toContain(`href="${href}"`);
    }
    expect(html).toContain("Did these meetings happen?");
    expect(html).toContain(">Attended<");
    // Plan 2.5: the new numbers and the split by source / campaign.
    expect(html).toContain("Qualified");
    expect(html).toContain("2 leads");
    // Owner, 2026-12-21: only Rebecca's own work -- no show rate, no meeting -> opportunity.
    expect(html).not.toContain("Show rate");
    expect(html).not.toContain("Meeting → opportunity");
    expect(html).toContain("Call connection");
    // "Time to first contact" has no link: Call connection already opens Calls.
    expect(html.match(/href="\/outreach\/calls"/g)?.length).toBe(1);
    expect(html).toContain("Handed to your team");
    expect(html).toContain("By source");
    expect(html).toContain("Contact form");
    expect(html).toContain("By campaign");
  });

  it("agents get performance without cost; exceptions stay admin-only", async () => {
    as("CLIENT_AGENT");
    backend({ "/performance": { ...perf, costs: null } });
    const html = renderToStaticMarkup(await PerformancePage(params({})));
    expect(html).not.toContain("Cost per lead");
    expect(html).not.toContain("Cost per attended meeting");
    expect(html).toContain("By source"); // the split is for agents too
    await expect(ExceptionsPage()).rejects.toThrow("REDIRECT:/");
  });

  it("exceptions explain codes in plain words, with retry only for live plans", async () => {
    as("CLIENT_ADMIN");
    backend({
      "/exceptions": {
        tasks: [
          { task_id: "t1", channel: "email", status: "failed", last_error: "LLM_ERROR", attempts: 3,
            scheduled_at: "2026-10-19T10:00:00Z", contact_id: "c1", name: "Jane", plan_status: "active" },
          { task_id: "t2", channel: "call", status: "failed", last_error: "PLIVO_401", attempts: 1,
            scheduled_at: "2026-10-19T10:00:00Z", contact_id: "c2", name: "Ana", plan_status: "stopped" },
        ],
        dead_events: [], blocked_7d: { NO_CONSENT: 3 }, needs_human_7d: 2, intake_queue: 1,
      },
    });
    const html = renderToStaticMarkup(await ExceptionsPage());
    expect(html).toContain("The AI model was unavailable");
    expect(html).toContain("No permission for that channel: 3");
    expect(html.match(/>Retry</g)?.length).toBe(1); // only the live plan's step
    expect(html.match(/>Dismiss</g)?.length).toBe(2);
  });
});
