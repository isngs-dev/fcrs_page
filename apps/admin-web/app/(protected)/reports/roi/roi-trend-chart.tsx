/**
 * Outcome/ROI Dashboard v1 trend chart: leads generated vs. appointments
 * booked, both bucketed over the same window. No reusable time-series chart
 * exists in this codebase (`BookingsBars`/`VolumeAreaChart` both hardcode
 * their own field names) so this follows the same house style instead:
 * raw inline SVG, `role="img"` + `aria-label`, `sr-only` table fallback.
 *
 * "Appointments booked" uses `totalExcludingCancelled` -- the same "real
 * bookings" figure already shown as the bookings report's headline KPI --
 * not the raw `booked` status count, which would drop bookings that have
 * since moved to completed/no-show.
 *
 * Owner, 2026-12-25: labelled axes, and the numbers show on hover. The hover is
 * CSS only (`group-hover`), so this stays a server component.
 */
import type { LeadsOverTimeReport, BookingsReport } from "@/lib/reports";

/** Buckets are UTC days/weeks/months, so they are labelled in UTC wherever this runs. */
function formatBucketLabel(iso: string, bucket: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(
    "en-US",
    bucket === "month"
      ? { month: "short", year: "2-digit", timeZone: "UTC" }
      : { month: "short", day: "numeric", timeZone: "UTC" }
  );
}

interface TrendPoint {
  bucketStart: string;
  leads: number;
  bookings: number;
}

/** Both series by date. The API sends only buckets that have rows, so the ones missing in
 * between are real zeros: without them the date axis would skip days. */
function mergeSeries(leads: LeadsOverTimeReport, bookings: BookingsReport): TrendPoint[] {
  const leadsByTime = new Map(leads.series.map((b) => [Date.parse(b.bucketStart), b.count]));
  const bookingsByTime = new Map(
    bookings.series.map((b) => [Date.parse(b.bucketStart), b.totalExcludingCancelled])
  );
  const times = [...leadsByTime.keys(), ...bookingsByTime.keys()].filter((t) => !Number.isNaN(t));
  if (times.length === 0) return [];
  const last = Math.max(...times);
  const points: TrendPoint[] = [];
  for (const date = new Date(Math.min(...times)); date.getTime() <= last; ) {
    const time = date.getTime();
    points.push({
      bucketStart: date.toISOString(),
      leads: leadsByTime.get(time) ?? 0,
      bookings: bookingsByTime.get(time) ?? 0,
    });
    if (leads.window.bucket === "month") date.setUTCMonth(date.getUTCMonth() + 1);
    else date.setUTCDate(date.getUTCDate() + (leads.window.bucket === "week" ? 7 : 1));
  }
  return points;
}

const WIDTH = 640;
const HEIGHT = 280;
const LEFT = 56;
const RIGHT = 16;
const TOP = 12;
const BOTTOM = 52;
const PLOT_W = WIDTH - LEFT - RIGHT;
const PLOT_H = HEIGHT - TOP - BOTTOM;
const TIP_W = 178;
const TIP_H = 66;

/** Whole-number steps (1, 2, 5, 10, 20, ...) giving at most five gridlines above zero. */
function yTicks(maxValue: number): number[] {
  let step = 1;
  for (let i = 0; maxValue / step > 5; i++) step = [1, 2, 5][i % 3]! * 10 ** Math.floor(i / 3);
  return Array.from({ length: Math.ceil(maxValue / step) + 1 }, (_, i) => i * step);
}

const SERIES = [
  { key: "leads" as const, label: "leads generated", color: "var(--chart-1)" },
  { key: "bookings" as const, label: "appointments booked", color: "var(--chart-2)" },
];

const X_TITLE: Record<string, string> = { week: "Week starting", month: "Month" };

export function RoiTrendChart({
  leads,
  bookings,
}: {
  leads: LeadsOverTimeReport;
  bookings: BookingsReport;
}) {
  const points = mergeSeries(leads, bookings);

  if (points.length === 0) {
    return (
      <p role="status" className="text-sm text-[var(--muted-foreground)]">
        No data in this window.
      </p>
    );
  }

  const maxValue = Math.max(...points.flatMap((p) => [p.leads, p.bookings]), 1);
  const bucket = leads.window.bucket;
  const ticks = yTicks(maxValue);
  const top = ticks[ticks.length - 1]!;
  const xAt = (i: number) => LEFT + (points.length === 1 ? PLOT_W / 2 : (i / (points.length - 1)) * PLOT_W);
  const yAt = (value: number) => TOP + PLOT_H - (value / top) * PLOT_H;
  const labelEvery = Math.ceil(points.length / 7);
  const bandWidth = PLOT_W / Math.max(points.length - 1, 1);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3 text-[11px] text-[var(--muted-foreground)]">
        {SERIES.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1.5">
            <span aria-hidden className="inline-block h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: s.color }} />
            {s.label}
          </span>
        ))}
      </div>

      <div className="overflow-x-auto">
        <svg
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          className="h-auto w-full min-w-[460px]"
          role="img"
          aria-label={`Leads generated vs. appointments booked per ${bucket}: ${points
            .map((p) => `${formatBucketLabel(p.bucketStart, bucket)} -- ${p.leads} leads, ${p.bookings} bookings`)
            .join("; ")}`}
        >
          <g fontSize={12} fill="var(--muted-foreground)">
            {ticks.map((tick) => (
              <g key={tick}>
                <line
                  x1={LEFT}
                  x2={WIDTH - RIGHT}
                  y1={yAt(tick)}
                  y2={yAt(tick)}
                  stroke={tick === 0 ? "var(--muted-foreground)" : "var(--row-line)"}
                />
                <text x={LEFT - 8} y={yAt(tick) + 4} textAnchor="end">
                  {tick}
                </text>
              </g>
            ))}
            <line x1={LEFT} x2={LEFT} y1={TOP} y2={TOP + PLOT_H} stroke="var(--muted-foreground)" />
            {points.map((p, i) =>
              i % labelEvery === 0 ? (
                <text key={p.bucketStart} x={xAt(i)} y={TOP + PLOT_H + 19} textAnchor="middle">
                  {formatBucketLabel(p.bucketStart, bucket)}
                </text>
              ) : null
            )}
            <text x={LEFT + PLOT_W / 2} y={HEIGHT - 8} textAnchor="middle" fontWeight={600}>
              {X_TITLE[bucket] ?? "Date"}
            </text>
            <text
              transform={`translate(14 ${TOP + PLOT_H / 2}) rotate(-90)`}
              textAnchor="middle"
              fontWeight={600}
            >
              Leads / appointments
            </text>
          </g>

          {SERIES.map((s) => (
            <g key={s.key}>
              <path
                d={points.map((p, i) => `${i ? "L" : "M"}${xAt(i).toFixed(1)},${yAt(p[s.key]).toFixed(1)}`).join(" ")}
                fill="none"
                stroke={s.color}
                strokeWidth={2}
                strokeLinejoin="round"
                strokeLinecap="round"
              />
              {points.length <= 31
                ? points.map((p, i) => (
                    <circle key={p.bucketStart} cx={xAt(i)} cy={yAt(p[s.key])} r={3} fill={s.color} />
                  ))
                : null}
            </g>
          ))}

          {points.map((p, i) => {
            const x = xAt(i);
            const tipX = x + 12 + TIP_W > WIDTH ? x - 12 - TIP_W : x + 12;
            return (
              <g key={p.bucketStart} className="group">
                <rect x={x - bandWidth / 2} y={TOP} width={bandWidth} height={PLOT_H + 24} fill="transparent" />
                <g className="pointer-events-none opacity-0 group-hover:opacity-100">
                  <line x1={x} x2={x} y1={TOP} y2={TOP + PLOT_H} stroke="var(--muted-foreground)" strokeDasharray="3 3" />
                  {SERIES.map((s) => (
                    <circle key={s.key} cx={x} cy={yAt(p[s.key])} r={5} fill={s.color} stroke="var(--card)" strokeWidth={2} />
                  ))}
                  <rect x={tipX} y={TOP} width={TIP_W} height={TIP_H} rx={8} fill="var(--foreground)" />
                  <g fontSize={12.5} fill="var(--card)">
                    <text x={tipX + 12} y={TOP + 19} fontWeight={700}>
                      {`${bucket === "week" ? "Week of " : ""}${formatBucketLabel(p.bucketStart, bucket)}`}
                    </text>
                    <text x={tipX + 12} y={TOP + 38}>{`Leads generated: ${p.leads}`}</text>
                    <text x={tipX + 12} y={TOP + 56}>{`Appointments booked: ${p.bookings}`}</text>
                  </g>
                </g>
              </g>
            );
          })}
        </svg>
      </div>

      <div className="sr-only">
        <table>
          <caption>Leads generated vs. appointments booked per {bucket}</caption>
          <thead>
            <tr>
              <th scope="col">Bucket</th>
              <th scope="col">Leads generated</th>
              <th scope="col">Appointments booked</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.bucketStart}>
                <td>{formatBucketLabel(p.bucketStart, bucket)}</td>
                <td>{p.leads}</td>
                <td>{p.bookings}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
