import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

vi.mock("@/lib/outreach", () => ({ takeOver: vi.fn() }));

const { AnswersSection } = await import("@/app/(protected)/leads/lead-agents-tab");

describe("What a lead told us (plan 1.2)", () => {
  it("shows the answers and what's still unknown", () => {
    const html = renderToStaticMarkup(
      <AnswersSection
        q={{
          answers: [
            {
              key: "start",
              question: "When would you like to get started?",
              choice: "this month",
              heard: "right away",
              channel: "call",
              at: "2026-11-17T10:00:00Z",
            },
          ],
          unanswered: ["Do you make the marketing decisions?"],
        }}
      />
    );
    expect(html).not.toMatch(/score/i);
    expect(html).toContain("When would you like to get started?");
    expect(html).toContain("this month");
    expect(html).toContain("right away");
    expect(html).toContain("Still to learn: Do you make the marketing decisions?");
  });

  it("says when there are no answers yet", () => {
    const html = renderToStaticMarkup(<AnswersSection q={{ answers: [], unanswered: [] }} />);
    expect(html).toContain("No answers yet.");
  });
});
