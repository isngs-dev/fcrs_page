import { describe, expect, it } from "vitest";
import { choicesToText, newKey, parseChoices } from "@/lib/qualification-form";

describe("qualification form helpers (plan 1.2)", () => {
  const saved = [
    { label: "this month", points: 100 },
    { label: "later", points: 20 },
  ];

  it("reads one answer per line, keeping a saved answer's check-back timing", () => {
    expect(parseChoices("this month\n in 1 to 3 months \n\nLater", saved)).toEqual({
      ok: true,
      choices: [
        { label: "this month", points: 100 },
        { label: "in 1 to 3 months", points: 50 },
        { label: "Later", points: 20 },
      ],
    });
  });

  it("explains what is wrong", () => {
    expect(parseChoices("yes", [])).toEqual({ ok: false, error: "Give at least 2 answer choices." });
    expect(parseChoices("yes\nYes", [])).toEqual({ ok: false, error: 'The choice "Yes" is listed twice.' });
  });

  it("round-trips saved choices unchanged", () => {
    expect(choicesToText(saved)).toBe("this month\nlater");
    expect(parseChoices(choicesToText(saved), saved)).toEqual({ ok: true, choices: saved });
  });

  it("makes a stable key from the question that doesn't clash", () => {
    expect(newKey("What's your service area?", [])).toBe("whats_your_service_area");
    expect(newKey("What's your service area?", ["whats_your_service_area"])).toBe("whats_your_service_area_2");
    expect(newKey("???", [])).toBe("question");
    expect(newKey("1 big question", [])).toBe("q_1_big_question");
  });
});
