/**
 * Pure helpers for the Outreach area (A8) -- importable from server and client
 * components alike (no directive), and unit-testable without mocks.
 */

/** snake_case keys -> camelCase, recursively (A8 U2's one mapping rule). */
/** snake_case -> camelCase, the same rule `camelize` applies to every response key. */
export function camelKey(key: string): string {
  return key.replace(/_([a-z0-9])/g, (_, c: string) => c.toUpperCase());
}

export function camelize<T>(value: unknown): T {
  if (Array.isArray(value)) return value.map((v) => camelize(v)) as T;
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([k, v]) => [camelKey(k), camelize(v)])
    ) as T;
  }
  return value as T;
}

/** U12: money is stored in micros (1 dollar = 1,000,000). */
export function microsToDollars(micros: number | null | undefined): string {
  if (micros === null || micros === undefined) return "";
  return (micros / 1_000_000).toFixed(2);
}

/** Dollars typed in a form -> micros, `null` for blank, `undefined` for invalid. */
export function dollarsToMicros(text: string): number | null | undefined {
  const trimmed = text.trim().replace(/^\$/, "");
  if (!trimmed) return null;
  if (!/^\d+(\.\d{1,2})?$/.test(trimmed)) return undefined;
  return Math.round(Number(trimmed) * 1_000_000);
}

export function formatMoney(micros: number): string {
  return `$${microsToDollars(micros)}`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (!seconds) return "—";
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m ? `${m}m ${String(s).padStart(2, "0")}s` : `${s}s`;
}

export function formatWhen(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

/** "not_interested" / "INVALID_EMAIL" / "contactCreated" -> "Not interested" / "Invalid email" / "Contact created". */
/** Why the planner dropped steps (A1 policy notes), in plain words for the person adding. */
const PLAN_REASONS: Record<string, string> = {
  CHANNEL_DISABLED: "a channel is switched off in Outreach settings",
  NO_CONSENT: "there's no recorded consent for a channel",
  CONTACT_TIMEZONE_UNKNOWN: "calls need the person's time zone",
  MAX_TOUCHES: "they've already had the most contacts allowed",
};

export function planReasonText(reasons: string[]): string {
  return reasons.map((r) => PLAN_REASONS[r] ?? humanize(r).toLowerCase()).join("; ");
}

export function humanize(value: string | null | undefined): string {
  if (!value) return "—";
  const text = value.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/_/g, " ").toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** A lead's stage in plain words. Owner, 2026-12-18: "contacted" reads "In conversation". */
export function leadStageLabel(stage: string | null | undefined): string {
  return stage === "contacted" ? "In conversation" : humanize(stage);
}

/** The composer's confidence band (A2) in plain words. */
export const BAND_LABELS: Record<string, string> = {
  answer: "Answered from your knowledge",
  clarify: "Asked a clarifying question",
  escalate: "Handed to your team",
  edited: "Edited by your team",
};

/** Plan step goals, as the team calls those emails. */
export const EMAIL_GOAL_LABELS: Record<string, string> = {
  acknowledge: "Thank-you & overview",
  follow_up: "Helpful follow-up",
  re_engage: "Final check-in",
};

/** Email list filter pills (U4), in display order. `undefined` = All. */
export const EMAIL_FILTERS: { label: string; status?: string }[] = [
  { label: "Drafts", status: "draft" },
  { label: "Sent", status: "sent" },
  { label: "Received", status: "received" },
  { label: "Failed", status: "failed" },
  { label: "All" },
];

export function isEmailFilter(value: string | undefined): boolean {
  return value !== undefined && EMAIL_FILTERS.some((f) => f.status === value);
}

/** Plain-English names for the cost kinds in `usage_costs`. */
export const COST_LABELS: Record<string, string> = {
  llm: "AI model",
  telephony: "Phone minutes",
  asr: "Speech-to-text",
  tts: "Voice",
  email: "Email",
};

/** Owner, 2026-12-18 (won and lost: 2026-12-25): statuses with no filter button of their own on Leads, and no bar in the
 * report's chart while they are empty. Their leads always count and always show. */
export const MINOR_OUTREACH_STATUSES = new Set([
  "engaged", "nurture", "opportunity", "won", "lost", "disqualified", "human_handoff", "opted_out",
]);

/** A13 + plan 2.4: every outreach status, in pipeline order, with plain labels (the API's
 * ``reporting.STATUSES``; which one a person shows is decided there). */
export const OUTREACH_STATUSES: { value: string; label: string }[] = [
  { value: "new", label: "New" },
  { value: "contacted", label: "In conversation" },
  { value: "engaged", label: "Engaged" },
  { value: "qualified", label: "Qualified" },
  { value: "nurture", label: "Nurture" },
  { value: "meeting_booked", label: "Meeting booked" },
  { value: "no_show", label: "No-show" },
  { value: "attended", label: "Attended" },
  { value: "opportunity", label: "Opportunity" },
  { value: "won", label: "Won" },
  { value: "lost", label: "Lost" },
  { value: "disqualified", label: "Disqualified" },
  { value: "human_handoff", label: "With your team" },
  { value: "invalid_contact", label: "Invalid" },
  { value: "not_interested", label: "Not interested" },
  { value: "opted_out", label: "Opted out" },
];

/** Leads nobody has a follow-up plan for (the API's ``reporting.NO_FOLLOW_UP``). */
export const NO_FOLLOW_UP = { value: "no_follow_up", label: "No follow-up yet" };

/** The statuses the Leads list can be filtered by. */
export const JOURNEY_FILTERS = [...OUTREACH_STATUSES, NO_FOLLOW_UP];

/** Plan 2.5: lead sources in plain words (an unknown one is made readable, never hidden). */
const SOURCE_LABELS: Record<string, string> = {
  web_form: "Contact form",
  chat_identity: "Chatbot",
  widget: "Chatbot form", // the lead form inside the chat
  booking: "Chatbot booking", // booked in the chat
  inbound_call: "Phone call",
  meta_api: "Facebook",
  meta_email: "Facebook",
  manual: "Added by hand / CSV",
};

export function sourceLabel(key: string): string {
  const known = SOURCE_LABELS[key];
  if (known) return known;
  const words = key.replace(/_/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : key;
}

/** What a chatbot reply was about (the orchestrator's intents). Owner, 2026-12-29: plain words. */
const INTENT_LABELS: Record<string, string> = {
  question: "Questions about the business",
  chitchat: "Greetings and small talk",
  scheduling_request: "Wanted to book",
  off_topic: "Off topic",
  other: "Uncategorised",
  ask_name: "Asked for name",
  ask_phone: "Asked for phone number",
  ask_email: "Asked for email",
  email_captured: "Email received",
  phone_captured: "Phone number received",
  wrap_up: "Closing message",
  wrap_up_phone: "Closing message, asked for phone number",
  chat_goodbye: "Goodbye",
  email_only: "Prefers email",
  booking_offer: "Offered a meeting",
  booking_offer_number: "Offered a meeting after getting the number",
  booking_offer_declined: "Declined a meeting",
  call_now: "Rebecca calling now",
  voice_call: "Voice call",
  qual_answer: "Answered a qualifying question",
  reschedule_offer: "Offered to reschedule",
  reschedule_declined: "Declined to reschedule",
  unclassified: "Not recorded",
};

/** What the chatbot did in a reply (the orchestrator's decisions). */
const DECISION_LABELS: Record<string, string> = {
  answer: "Answered",
  clarify: "Redirected or asked for detail",
  escalate: "Handed over",
  blocked: "Stopped by safety check",
  identity_gate: "Asked for name",
};

/** An unknown one is made readable, never hidden. */
export const intentLabel = (key: string): string => INTENT_LABELS[key] ?? humanize(key);
export const decisionLabel = (key: string): string => DECISION_LABELS[key] ?? humanize(key);

/** 0.4567 -> "45.7%"; null -> "—" (no data to divide by). */
export function percent(rate: number | null | undefined): string {
  return rate === null || rate === undefined ? "—" : `${(rate * 100).toFixed(rate < 0.1 && rate > 0 ? 1 : 0)}%`;
}

/** Where one of Rebecca's emails is read: the Emails page in a client workspace, or a
 * platform admin's per-client email page (which closes back to `leadId`). */
export function emailHref(messageId: string, tenantId?: string, leadId?: string): string {
  const email = encodeURIComponent(messageId);
  if (!tenantId) return `/outreach/emails?status=all&email=${email}`;
  const back = leadId ? `?lead=${encodeURIComponent(leadId)}` : "";
  return `/clients/${encodeURIComponent(tenantId)}/emails/${email}${back}`;
}

/** Where a call's transcript lives: the Calls page in a client workspace, or a
 * platform admin's per-client call page (which closes back to `leadId`). */
export function callHref(callId: string, tenantId?: string, leadId?: string): string {
  const call = encodeURIComponent(callId);
  if (!tenantId) return `/outreach/calls?call=${call}`;
  const back = leadId ? `?lead=${encodeURIComponent(leadId)}` : "";
  return `/clients/${encodeURIComponent(tenantId)}/calls/${call}${back}`;
}
