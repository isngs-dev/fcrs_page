"use client";

/**
 * Reviewing calls and coaching Rebecca (owner, 2026-12-18). An older call's detailed summary
 * is written the first time it's opened; the team's guidance, written on a call, shapes how
 * she answers and opens every later call (the newest ten notes).
 */
import { useEffect, useId, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { SoftCard } from "@/components/admin/soft-card";
import { addCallCoaching, deleteCallCoaching, writeCallReview, type CoachingNote } from "@/lib/outreach";
import { formatWhen } from "@/lib/outreach-format";

/** An older call, opened: Rebecca writes its detailed summary (once), then the page reloads. */
export function WriteCallReview({ callId }: { callId: string }) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const asked = useRef(false);

  useEffect(() => {
    if (asked.current) return;
    asked.current = true; // once per open, also under React's double effects in dev
    void writeCallReview(callId).then((result) => {
      if (result.status === "error") setError(result.message);
      else router.refresh();
    });
  }, [callId, router]);

  return error ? (
    <p role="alert" className="text-[12.5px] text-destructive">
      {error}
    </p>
  ) : (
    <p role="status" className="text-[13px] text-muted-foreground">
      Rebecca is writing the detailed summary…
    </p>
  );
}

/** The guidance written on this call; admins add more. */
export function CallGuidance({ callId, notes, canEdit }: { callId: string; notes: CoachingNote[]; canEdit: boolean }) {
  const router = useRouter();
  const fieldId = useId();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  async function save() {
    setBusy(true);
    setMessage(null);
    const result = await addCallCoaching(callId, text);
    setBusy(false);
    if (result.status === "error") {
      setMessage({ ok: false, text: result.message });
      return;
    }
    setText("");
    setMessage({ ok: true, text: "Saved. Rebecca follows it from her next call." });
    router.refresh();
  }

  if (!canEdit && notes.length === 0) return null;
  return (
    <div className="flex flex-col gap-2">
      <label htmlFor={fieldId} className="text-[12px] font-semibold text-muted-foreground">
        Guidance for Rebecca
      </label>
      {notes.length > 0 ? (
        <ul className="flex flex-col gap-1.5">
          {notes.map((n) => (
            <li key={n.noteId} className="rounded-[10px] border border-[var(--line)] px-3 py-2 text-[13px]">
              {n.note}
              <span className="block text-[11px] text-muted-foreground">{formatWhen(n.createdAt)}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {canEdit ? (
        <>
          <Textarea
            id={fieldId}
            rows={3}
            maxLength={500}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="What should Rebecca do differently on her next calls? e.g. Mention the free inspection before asking about budget."
            className="text-[13px]"
          />
          <div className="flex items-center gap-3">
            <Button type="button" size="sm" disabled={busy || !text.trim()} onClick={() => void save()}>
              Save guidance
            </Button>
            <span className="text-[12px] text-muted-foreground">Rebecca uses the 10 newest notes on every call.</span>
          </div>
        </>
      ) : null}
      {message ? (
        <p role={message.ok ? "status" : "alert"} className={"text-[12.5px] " + (message.ok ? "text-muted-foreground" : "text-destructive")}>
          {message.text}
        </p>
      ) : null}
    </div>
  );
}

/** Every note Rebecca is coached with (admins), newest first, with Delete. */
export function CoachingList({ notes }: { notes: CoachingNote[] }) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);

  async function remove(noteId: string) {
    setError(null);
    const result = await deleteCallCoaching(noteId);
    if (result.status === "error") setError(result.message);
    else router.refresh();
  }

  return (
    <SoftCard className="flex flex-col gap-2 px-5 py-4">
      <p className="text-[14px] font-semibold">Rebecca&apos;s coaching</p>
      <p className="text-[12.5px] text-muted-foreground">
        Guidance your team wrote on calls. The 10 newest shape how Rebecca opens and answers every call; her rules
        (AI disclosure, recording notice, consent, facts only from your knowledge) always come first.
      </p>
      {notes.length === 0 ? (
        <p className="text-[12.5px] text-muted-foreground">No guidance yet — open a call and write what she should do differently.</p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {notes.map((n, i) => (
            <li key={n.noteId} className="flex items-start gap-3 rounded-[10px] border border-[var(--line)] px-3 py-2 text-[13px]">
              <span className="flex-1">
                {n.note}
                <span className="block text-[11px] text-muted-foreground">
                  {formatWhen(n.createdAt)}
                  {i >= 10 ? " · not used (older than the 10 newest)" : ""}
                </span>
              </span>
              <Button type="button" size="sm" variant="ghost" onClick={() => void remove(n.noteId)}>
                Delete
              </Button>
            </li>
          ))}
        </ul>
      )}
      {error ? (
        <p role="alert" className="text-[12.5px] text-destructive">
          {error}
        </p>
      ) : null}
    </SoftCard>
  );
}
