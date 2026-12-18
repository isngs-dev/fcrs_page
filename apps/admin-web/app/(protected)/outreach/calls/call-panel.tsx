/**
 * A call's detail panel (A8 U5), shared by the client's Calls page and a
 * platform admin's per-client call page; each passes its own close link and
 * recording proxy.
 */
import Link from "next/link";
import type { ReactNode } from "react";
import type { CallDetail } from "@/lib/outreach";
import { formatDuration, formatWhen, humanize } from "@/lib/outreach-format";
import { SoftCard } from "@/components/admin/soft-card";
import { Chip } from "@/components/admin/chip";

const SPEAKER: Record<string, string> = { rebecca: "Rebecca", caller: "Caller", system: "System" };

/** The customer's number: the one we dialled (outbound) or the caller (inbound). */
export function customer(call: { direction: string; fromE164: string; toE164: string }): string {
  return call.direction === "inbound" ? call.fromE164 : call.toE164;
}

/** One call: who, when, how long, Rebecca's summary (the detailed one once written,
 * 2026-12-18), the recording (through our own proxy at `recordingSrc`) and the transcript
 * turn by turn. `children`: what the page adds under the summary (writing it, guidance). */
export function CallPanel({
  call,
  closeHref,
  recordingSrc,
  children,
}: {
  call: CallDetail;
  closeHref: string;
  recordingSrc: string;
  children?: ReactNode;
}) {
  return (
    <SoftCard className="flex flex-col gap-4 px-5 py-5">
      <div className="flex flex-wrap items-center gap-2">
        <Chip>{call.direction === "inbound" ? "Inbound" : "Outbound"}</Chip>
        <Chip>{humanize(call.status)}</Chip>
        {call.outcome ? <Chip tone={call.outcome === "booked" ? "success" : "default"}>{humanize(call.outcome)}</Chip> : null}
        <Link href={closeHref} className="ml-auto text-[12.5px]">
          Close
        </Link>
      </div>
      <dl className="grid grid-cols-[110px_1fr] gap-y-1 text-[13px]">
        <dt className="text-muted-foreground">Number</dt>
        <dd>{customer(call)}</dd>
        <dt className="text-muted-foreground">When</dt>
        <dd>{formatWhen(call.createdAt)}</dd>
        <dt className="text-muted-foreground">Duration</dt>
        <dd>{formatDuration(call.durationS)}</dd>
        {call.transferReason ? (
          <>
            <dt className="text-muted-foreground">Handed over</dt>
            <dd>{humanize(call.transferReason)}</dd>
          </>
        ) : null}
      </dl>
      {call.review ? (
        <div className="rounded-[10px] bg-secondary px-4 py-3 text-[13px]">
          <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Detailed summary</p>
          <p className="whitespace-pre-line">{call.review}</p>
        </div>
      ) : call.summary ? (
        <div className="rounded-[10px] bg-secondary px-4 py-3 text-[13px]">
          <p className="mb-1 text-[12px] font-semibold text-muted-foreground">Summary</p>
          {call.summary}
        </div>
      ) : null}
      {children}

      <div className="flex flex-col gap-1.5">
        <p className="text-[12px] font-semibold text-muted-foreground">Recording</p>
        {call.hasRecording ? (
          <audio controls preload="none" src={recordingSrc} className="w-full">
            <track kind="captions" />
          </audio>
        ) : (
          <p className="text-[12.5px] text-muted-foreground">
            {call.recordingConsent ? "No recording for this call." : "Not recorded — the caller asked us not to."}
          </p>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <p className="text-[12px] font-semibold text-muted-foreground">Transcript</p>
        {call.transcript.length === 0 ? (
          <p className="text-[12.5px] text-muted-foreground">Nothing was said on this call.</p>
        ) : (
          <ol className="flex flex-col gap-2">
            {call.transcript.map((t) => (
              <li
                key={t.turnIndex}
                className={
                  "max-w-[85%] rounded-[10px] px-3 py-2 text-[13px] " +
                  (t.speaker === "caller" ? "self-end bg-secondary" : "self-start border border-[var(--line)]")
                }
              >
                <span className="block text-[11px] font-semibold text-muted-foreground">{SPEAKER[t.speaker] ?? t.speaker}</span>
                {t.text}
              </li>
            ))}
          </ol>
        )}
      </div>
    </SoftCard>
  );
}
