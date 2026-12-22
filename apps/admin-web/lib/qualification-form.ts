/**
 * Pure helpers for the lead-questions settings card (plan 1.2): answer choices are edited
 * one per line; a new question gets a stable key from its wording. `points` say how soon
 * Rebecca checks back after a timing answer: a saved answer keeps its own, a new one gets
 * the middle (about a month).
 */
export type Choice = { label: string; points: number };
export type Parsed = { ok: true; choices: Choice[] } | { ok: false; error: string };

const NEW_CHOICE_POINTS = 50;

export function parseChoices(text: string, saved: Choice[]): Parsed {
  const choices: Choice[] = [];
  for (const raw of text.split("\n")) {
    const label = raw.trim();
    if (!label) continue;
    const same = (c: Choice) => c.label.toLowerCase() === label.toLowerCase();
    if (choices.some(same)) return { ok: false, error: `The choice "${label}" is listed twice.` };
    choices.push({ label, points: saved.find(same)?.points ?? NEW_CHOICE_POINTS });
  }
  if (choices.length < 2) return { ok: false, error: "Give at least 2 answer choices." };
  return { ok: true, choices };
}

export function choicesToText(choices: Choice[]): string {
  return choices.map((c) => c.label).join("\n");
}

/** Matches the backend's key rule: ^[a-z][a-z0-9_]{0,39}$, unique among ``taken``. */
export function newKey(ask: string, taken: string[]): string {
  let base = ask
    .toLowerCase()
    .replace(/['’]/g, "")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  if (!base) base = "question";
  if (/^\d/.test(base)) base = `q_${base}`;
  base = base.slice(0, 36).replace(/_+$/, "");
  let key = base;
  for (let n = 2; taken.includes(key); n += 1) key = `${base}_${n}`;
  return key;
}
