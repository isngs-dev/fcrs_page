"use client";

/**
 * A lead's upcoming email (owner, 2026-12-16). Opening it has Rebecca write it (once); Save locks
 * the team's text, which then goes out at the scheduled time as saved. Unsaved, Rebecca rewrites
 * it when it's due, with everything known by then.
 */
import { useEffect, useId, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { resetScheduledEmail, saveScheduledEmail, writeScheduledEmail, type ScheduledEmail } from "@/lib/outreach";
import { formatWhen } from "@/lib/outreach-format";

export function ScheduledDraft({ email, closeHref }: { email: ScheduledEmail; closeHref: string }) {
  const router = useRouter();
  const subjectId = useId();
  const bodyId = useId();
  const draft = email.draft;
  const [subject, setSubject] = useState(draft?.subject ?? "");
  const [body, setBody] = useState(draft?.bodyText ?? "");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const asked = useRef(false);

  useEffect(() => {
    if (draft || asked.current) return;
    asked.current = true; // once per open, also under React's double effects in dev
    void writeScheduledEmail(email.taskId).then((result) => {
      if (result.status === "error") setNote({ ok: false, text: result.message });
      else router.refresh();
    });
  }, [draft, email.taskId, router]);

  async function run(action: () => ReturnType<typeof saveScheduledEmail>, done: string, close = false) {
    setBusy(true);
    setNote(null);
    const result = await action();
    setBusy(false);
    if (result.status === "error") {
      setNote({ ok: false, text: result.message });
      return;
    }
    if (close) {
      router.push(closeHref); // a fresh draft is written only when someone opens it again
      return;
    }
    setNote({ ok: true, text: done });
    router.refresh();
  }

  if (!draft) {
    return note ? (
      <p role="alert" className="text-[12.5px] text-destructive">
        {note.text}
      </p>
    ) : (
      <p role="status" className="text-[13px] text-muted-foreground">
        Rebecca is writing this email…
      </p>
    );
  }

  const changed = subject !== draft.subject || body !== draft.bodyText;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-[12.5px] text-muted-foreground">
        {draft.saved
          ? `Saved by your team${draft.savedAt ? ` on ${formatWhen(draft.savedAt)}` : ""} — this exact text is sent at ${formatWhen(email.scheduledAt)}.`
          : `Rebecca's draft. Unless you save it, she rewrites it at ${formatWhen(email.scheduledAt)} with anything that has happened since.`}
      </p>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={subjectId} className="text-[12px] font-semibold">
          Subject
        </label>
        <Input id={subjectId} value={subject} maxLength={150} onChange={(e) => setSubject(e.target.value)} />
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={bodyId} className="text-[12px] font-semibold">
          Message
        </label>
        <Textarea id={bodyId} value={body} rows={12} onChange={(e) => setBody(e.target.value)} className="text-[13px]" />
      </div>
      <p className="text-[11.5px] text-muted-foreground">
        Rebecca adds the booking link, her sign-off, your address and the unsubscribe link below your text. A follow-up in
        an ongoing conversation keeps its &quot;Re:&quot; subject.
      </p>
      {note ? (
        <p role={note.ok ? "status" : "alert"} className={note.ok ? "text-[12.5px] text-[var(--success-fg)]" : "text-[12.5px] text-destructive"}>
          {note.text}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          size="sm"
          disabled={busy || !subject.trim() || !body.trim() || (draft.saved && !changed)}
          onClick={() => void run(() => saveScheduledEmail(email.taskId, subject, body), "Saved. This text will be sent as is.")}
        >
          {busy ? "Saving…" : "Save draft"}
        </Button>
        {draft.saved ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => {
              if (window.confirm("Drop your saved text and let Rebecca write this email when it's due?"))
                void run(() => resetScheduledEmail(email.taskId), "", true);
            }}
          >
            Let Rebecca write it
          </Button>
        ) : null}
      </div>
    </div>
  );
}
