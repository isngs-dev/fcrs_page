/**
 * Lead drawer "Agents" tab (A8 U11): the lead's follow-up plan, consents per
 * channel, Rebecca's emails and calls, and "Take over" (stops the plan via a
 * `human_takeover` event). Rendered inside the client `LeadDrawer`.
 */
import Link from "next/link";
import { takeOver, type LeadActivity, type LeadQualification, type Result } from "@/lib/outreach";
import { callHref, formatDuration, formatWhen, humanize } from "@/lib/outreach-format";
import { ActionButton } from "@/app/(protected)/outreach/action-button";

const MEMORY_LABELS: Record<string, string> = {
  asked: "Asked",
  need: "Told us",
  objection: "Concern",
  we_said: "We said",
  booked: "Booking",
  summary: "Call summary",
};

export type LeadActivityResult = Result<{ activity: LeadActivity }>;

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-2">
      <h3 className="text-[12px] font-semibold tracking-[.04em] text-muted-foreground uppercase">{title}</h3>
      {children}
    </section>
  );
}

const BAND_STYLE: Record<string, string> = {
  high: "bg-[var(--success-bg)] text-[var(--success-fg)]",
  medium: "bg-[var(--warning-bg)] text-[var(--warning-fg)]",
  low: "bg-secondary text-muted-foreground",
};

/** Plan 1.2/1.3: the lead score, its band, what they told us, what's still unknown. */
export function ScoreSection({ q }: { q: LeadQualification }) {
  return (
    <Section title="Lead score">
      {q.score === null ? (
        <p className="text-[12.5px] text-muted-foreground">Not scored yet.</p>
      ) : (
        <p className="flex items-center gap-2 text-[13px]">
          <span className="text-[20px] font-semibold">{q.score}</span>
          <span className="text-muted-foreground">of 100</span>
          {q.band ? (
            <span className={`rounded-full px-2 py-0.5 text-[11.5px] font-semibold ${BAND_STYLE[q.band]}`}>
              {humanize(q.band)}
            </span>
          ) : null}
        </p>
      )}
      {q.answers.length ? (
        <ul className="flex flex-col gap-1 text-[12.5px]">
          {q.answers.map((a) => (
            <li key={a.key}>
              <span className="text-muted-foreground">{a.question}</span> <span className="font-semibold">{a.choice}</span>{" "}
              <span className="text-muted-foreground">
                (“{a.heard}”, {humanize(a.channel)})
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {q.unanswered.length ? (
        <p className="text-[12px] text-muted-foreground">Still to learn: {q.unanswered.join(" · ")}</p>
      ) : null}
    </Section>
  );
}

/** The Emails/Calls pages exist only in a client workspace, so a PLATFORM_ADMIN
 * (`tenantId` set) sees an email as plain text instead of a dead link; calls
 * have a platform page (`callHref`). */
function MaybeLink({ href, tenantId, children }: { href: string; tenantId?: string; children: React.ReactNode }) {
  return tenantId ? <span className="truncate">{children}</span> : <Link href={href} className="truncate">{children}</Link>;
}

export function AgentsTab({
  result,
  tenantId,
  leadId,
}: {
  result: LeadActivityResult | null;
  tenantId?: string;
  /** Where a platform admin's call page closes back to. */
  leadId?: string;
}) {
  const panel = (children: React.ReactNode) => (
    <div id="lead-tabpanel-agents" role="tabpanel" aria-labelledby="lead-tab-agents" className="flex flex-col gap-5 px-[22px] py-[18px]">
      {children}
    </div>
  );
  if (result === null) return panel(<p className="text-sm text-muted-foreground">Loading…</p>);
  if (result.status === "error") {
    return panel(
      <p role="alert" className="text-sm text-destructive">
        {result.message}
      </p>
    );
  }
  const { activity } = result;
  if (!activity.contactId) {
    return panel(<p className="text-sm text-muted-foreground">No agent activity for this lead yet.</p>);
  }
  const contactId = activity.contactId;
  const plan = activity.plan;

  return panel(
    <>
      <Section title="Follow-up plan">
        {plan ? (
          <div className="flex flex-col gap-2 text-[13px]">
            <p>
              <span className="font-semibold">{humanize(plan.status)}</span>
              {plan.stopReason ? <span className="text-muted-foreground"> — {humanize(plan.stopReason)}</span> : null}
            </p>
            <ol className="flex flex-col gap-1">
              {plan.tasks.map((t) => (
                <li key={t.taskId} className="flex justify-between gap-2 text-[12.5px]">
                  <span>
                    {t.stepIndex + 1}. {humanize(t.channel)}
                  </span>
                  <span className="text-muted-foreground">
                    {humanize(t.status)} · {formatWhen(t.scheduledAt)}
                  </span>
                </li>
              ))}
            </ol>
            {plan.status === "active" ? (
              <ActionButton
                action={takeOver.bind(null, contactId, tenantId)}
                label="Take over (stop Rebecca)"
                variant="outline"
                confirmText="Stop Rebecca's follow-up for this lead? You'll handle them yourself."
              />
            ) : null}
          </div>
        ) : (
          <p className="text-[12.5px] text-muted-foreground">No follow-up plan.</p>
        )}
      </Section>

      {activity.qualification ? <ScoreSection q={activity.qualification} /> : null}

      {activity.memory && activity.memory.length ? (
        <Section title="What Rebecca knows">
          <ul className="flex flex-col gap-1 text-[12.5px]">
            {activity.memory.slice(-8).reverse().map((item, i) => (
              <li key={i}>
                <span className="text-muted-foreground">
                  {formatWhen(item.at)} · {MEMORY_LABELS[item.kind] ?? humanize(item.kind)}:
                </span>{" "}
                {item.text}
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      <Section title="Consent">
        {activity.consents.length ? (
          <ul className="flex flex-col gap-1 text-[12.5px]">
            {activity.consents.map((c) => (
              <li key={c.consentId}>
                {humanize(c.channel)}: <span className="font-semibold">{humanize(c.status)}</span>{" "}
                <span className="text-muted-foreground">
                  ({humanize(c.basis)}, via {humanize(c.source)}, {formatWhen(c.recordedAt)})
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[12.5px] text-muted-foreground">No consent recorded — Rebecca won&apos;t call.</p>
        )}
      </Section>

      <Section title="Emails">
        {activity.emails.length ? (
          <ul className="flex flex-col gap-1 text-[12.5px]">
            {activity.emails.map((m) => (
              <li key={m.messageId} className="flex justify-between gap-2">
                <MaybeLink tenantId={tenantId} href={`/outreach/emails?status=all&email=${encodeURIComponent(m.messageId)}`}>
                  {m.direction === "inbound" ? "↩ " : ""}
                  {m.subject || "(no subject)"}
                </MaybeLink>
                <span className="shrink-0 text-muted-foreground">{humanize(m.status)}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[12.5px] text-muted-foreground">No emails.</p>
        )}
      </Section>

      <Section title="Calls">
        {activity.calls.length ? (
          <ul className="flex flex-col gap-1 text-[12.5px]">
            {activity.calls.map((c) => (
              <li key={c.callId} className="flex justify-between gap-2">
                <Link href={callHref(c.callId, tenantId, leadId)}>
                  {formatWhen(c.createdAt)} · {humanize(c.direction)}
                </Link>
                <span className="text-muted-foreground">
                  {humanize(c.outcome ?? c.status)} · {formatDuration(c.durationS)}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[12.5px] text-muted-foreground">No calls.</p>
        )}
      </Section>
    </>
  );
}
