/**
 * Server-only composition layer for the dashboard chatbot hub (SR-8).
 * It uses only two existing tenant-scoped read APIs: analytics overview for
 * historical facts and the active-conversations list's total for the live
 * count. Errors remain errors; this layer never supplies substitute metrics.
 */
import "server-only";

import { AdminApiError, adminApiFetch } from "@/lib/api";
import type { AnalyticsOverview } from "@/lib/analytics";

export const HUB_PERIODS = ["week", "month", "year"] as const;
export type HubPeriod = (typeof HUB_PERIODS)[number];
export const HUB_BUCKETS = ["day", "week"] as const;
export type HubBucket = (typeof HUB_BUCKETS)[number];

export interface HubQuery {
  period?: string;
  bucket?: string;
  /** A chosen date range (`YYYY-MM-DD`, UTC days, both inclusive) -- wins
   * over `period` when it is real, forwards and within the API's limit. */
  from?: string;
  to?: string;
}

/** The days the hub's numbers cover, as `YYYY-MM-DD` (UTC). `custom` when
 * they came from the date-range picker rather than Week/Month/Year. */
export interface HubRange {
  from: string;
  to: string;
  custom: boolean;
}

export interface HubActiveConversation {
  conversationId: string;
  status: string;
  channel: string;
  startedAt: string;
  messageCount: number;
  summary: string | null;
}

export interface ChatbotHub {
  analytics: AnalyticsOverview;
  activeConversations: { total: number; items: HubActiveConversation[] };
  closedConversations: { total: number };
  period: HubPeriod;
  bucket: HubBucket;
  range: HubRange;
}

export type HubResult =
  | { status: "ok"; data: ChatbotHub }
  | { status: "error"; message: string; correlationId: string };

interface AnalyticsOverviewResponseBody {
  window: { from: string; to: string; bucket: string };
  totals: { conversations: number; user_turns: number; bot_turns: number; decided_bot_turns: number };
  intent_distribution: Record<string, number>;
  decision_distribution: Record<string, number>;
  fallback_rate: number | null;
  deflection_rate: number | null;
  grounded_rate: number | null;
  schedule: { cta_conversations: number; conversions: number; conversion_rate: number | null };
  series: {
    bucket_start: string;
    conversations: number;
    answers: number;
    escalations: number;
    bookings: number;
  }[];
}

interface ActiveConversationsResponseBody {
  items: {
    conversation_id: string;
    status: string;
    channel: string;
    started_at: string;
    message_count: number;
    summary: string | null;
  }[];
  total: number;
}

/** Only `total` is consulted for the Closed-Conversations count (D3) --
 * `limit=1` keeps the read cheap and we never parse/render its `items`. */
interface ConversationsCountResponseBody {
  total: number;
}

function resolvePeriod(value: string | undefined): HubPeriod {
  return HUB_PERIODS.includes(value as HubPeriod) ? (value as HubPeriod) : "week";
}

function resolveBucket(value: string | undefined): HubBucket {
  return HUB_BUCKETS.includes(value as HubBucket) ? (value as HubBucket) : "day";
}

const DAY_MS = 24 * 60 * 60 * 1000;
/** `analytics_max_window_days` on the API. */
const MAX_RANGE_DAYS = 366;

function isoDay(time: number): string {
  return new Date(time).toISOString().slice(0, 10);
}

/** `YYYY-MM-DD` -> its UTC midnight, or null for anything that isn't a real
 * calendar day (`2026-02-31` doesn't round-trip, so it's rejected). */
function parseDay(value: string | undefined): number | null {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const time = Date.parse(`${value}T00:00:00Z`);
  return Number.isNaN(time) || isoDay(time) !== value ? null : time;
}

/** The days to report on: the chosen range when it's usable, else the
 * period's last N days with today as the last one. Days are UTC, matching
 * the API's `date_trunc` buckets. */
export function resolveHubRange(params: HubQuery, now = new Date()): HubRange {
  const from = parseDay(params.from);
  const to = parseDay(params.to);
  if (from !== null && to !== null && from <= to && (to - from) / DAY_MS < MAX_RANGE_DAYS - 1) {
    return { from: isoDay(from), to: isoDay(to), custom: true };
  }
  const period = resolvePeriod(params.period);
  const days = period === "week" ? 7 : period === "year" ? 365 : 30;
  const today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  return { from: isoDay(today - (days - 1) * DAY_MS), to: isoDay(today), custom: false };
}

/** Build the only analytics request this hub needs. The browser supplies a
 * small named selector or a date range; the server computes the actual ISO
 * window boundaries (whole UTC days). */
export function resolveHubQuery(params: HubQuery, now = new Date()): string {
  const range = resolveHubRange(params, now);
  const query = new URLSearchParams({
    from: `${range.from}T00:00:00.000Z`,
    to: `${range.to}T23:59:59.999Z`,
    bucket: resolveBucket(params.bucket),
  });
  return query.toString();
}

type SeriesEntry = AnalyticsOverview["series"][number];

/** The API only returns buckets that had activity; the charts need every
 * day (or Monday-started week) of the window, with zeros where nothing
 * happened. A real bucket that doesn't sit on that grid is kept, never
 * dropped. */
export function fillSeries(
  series: SeriesEntry[],
  from: string,
  to: string,
  bucket: HubBucket
): SeriesEntry[] {
  const real = new Map(series.map((entry) => [Date.parse(entry.bucketStart), entry]));
  const start = Date.parse(from);
  const day = Date.UTC(
    new Date(start).getUTCFullYear(),
    new Date(start).getUTCMonth(),
    new Date(start).getUTCDate()
  );
  const first = bucket === "week" ? day - ((new Date(day).getUTCDay() + 6) % 7) * DAY_MS : day;
  const step = bucket === "week" ? 7 * DAY_MS : DAY_MS;
  const end = Date.parse(to);
  const filled: SeriesEntry[] = [];
  for (let time = first; time <= end; time += step) {
    const entry = real.get(time);
    real.delete(time);
    filled.push(
      entry ?? {
        bucketStart: new Date(time).toISOString(),
        conversations: 0,
        answers: 0,
        escalations: 0,
        bookings: 0,
      }
    );
  }
  return [...filled, ...real.values()].sort(
    (a, b) => Date.parse(a.bucketStart) - Date.parse(b.bucketStart)
  );
}

function toAnalyticsOverview(body: AnalyticsOverviewResponseBody): AnalyticsOverview {
  return {
    window: body.window,
    totals: {
      conversations: body.totals.conversations,
      userTurns: body.totals.user_turns,
      botTurns: body.totals.bot_turns,
      decidedBotTurns: body.totals.decided_bot_turns,
    },
    intentDistribution: body.intent_distribution,
    decisionDistribution: body.decision_distribution,
    fallbackRate: body.fallback_rate,
    deflectionRate: body.deflection_rate,
    groundedRate: body.grounded_rate,
    schedule: {
      ctaConversations: body.schedule.cta_conversations,
      conversions: body.schedule.conversions,
      conversionRate: body.schedule.conversion_rate,
    },
    series: body.series.map((entry) => ({
      bucketStart: entry.bucket_start,
      conversations: entry.conversations,
      answers: entry.answers,
      escalations: entry.escalations,
      bookings: entry.bookings,
    })),
  };
}

function toActiveConversations(body: ActiveConversationsResponseBody): ChatbotHub["activeConversations"] {
  return {
    total: body.total,
    items: body.items.map((item) => ({
      conversationId: item.conversation_id,
      status: item.status,
      channel: item.channel,
      startedAt: item.started_at,
      messageCount: item.message_count,
      summary: item.summary,
    })),
  };
}

export async function getChatbotHub(params: HubQuery): Promise<HubResult> {
  const period = resolvePeriod(params.period);
  const bucket = resolveBucket(params.bucket);
  const range = resolveHubRange(params);
  const analyticsPath = `/admin/analytics/overview?${resolveHubQuery({ ...params, period, bucket })}`;
  // SR-12 D3: read up to 3 active conversations so the "Answered by chatbot"
  // card can render an honest multi-row activity list (still the same
  // tenant-scoped endpoint; only the `limit` value changes, additively).
  const activePath = "/admin/conversations?status=active&limit=3";
  // Closed Conversations (D3): the `total` from the same list endpoint,
  // filtered to `status=ended` -- a real, tenant-scoped fact, not derived
  // by subtraction (avoids a two-read race/skew) and not fabricated.
  const closedPath = "/admin/conversations?status=ended&limit=1";

  try {
    const [analyticsResponse, activeResponse, closedResponse] = await Promise.all([
      adminApiFetch(analyticsPath),
      adminApiFetch(activePath),
      adminApiFetch(closedPath),
    ]);
    const overview = toAnalyticsOverview(
      (await analyticsResponse.json()) as AnalyticsOverviewResponseBody
    );
    const analytics = {
      ...overview,
      series: fillSeries(overview.series, overview.window.from, overview.window.to, bucket),
    };
    const activeConversations = toActiveConversations(
      (await activeResponse.json()) as ActiveConversationsResponseBody
    );
    const closedBody = (await closedResponse.json()) as ConversationsCountResponseBody;
    const closedConversations = { total: closedBody.total };
    return {
      status: "ok",
      data: { analytics, activeConversations, closedConversations, period, bucket, range },
    };
  } catch (error) {
    if (error instanceof AdminApiError) {
      return {
        status: "error",
        message: "Chatbot hub data could not be loaded. Please try again.",
        correlationId: error.correlationId,
      };
    }
    return {
      status: "error",
      message: "Chatbot hub data could not be loaded. Please try again.",
      correlationId: "",
    };
  }
}
