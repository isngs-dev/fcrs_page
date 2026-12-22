import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ColumnSortLink } from "@/components/admin/column-sort-link";
import { LeadsTable } from "../leads-table";

describe("SR-25 lead table controls", () => {
  it("cycles an inactive column to its useful explicit default direction", () => {
    const markup = renderToStaticMarkup(
      <ColumnSortLink
        label="Score"
        sortKey="score"
        basePath="/leads"
        currentParams={new URLSearchParams("page=3&stage=qualified")}
        defaultDirection="desc"
        dropParams={["lead", "tab"]}
      />
    );

    expect(markup).toContain('href="/leads?stage=qualified&amp;sort=score&amp;dir=desc"');
    expect(markup).not.toContain("page=3");
  });

  it("cycles every sort through default, the opposite direction, then no sort", () => {
    const descendingScore = renderToStaticMarkup(
      <ColumnSortLink
        label="Score"
        sortKey="score"
        basePath="/leads"
        currentParams={new URLSearchParams("sort=score&dir=desc")}
        currentSort="score"
        currentDirection="desc"
        defaultDirection="desc"
        dropParams={["lead", "tab"]}
      />
    );
    const ascendingScore = renderToStaticMarkup(
      <ColumnSortLink
        label="Score"
        sortKey="score"
        basePath="/leads"
        currentParams={new URLSearchParams("sort=score&dir=asc")}
        currentSort="score"
        currentDirection="asc"
        defaultDirection="desc"
        dropParams={["lead", "tab"]}
      />
    );

    expect(descendingScore).toContain('href="/leads?sort=score&amp;dir=asc"');
    expect(ascendingScore).toContain('href="/leads"');
    expect(ascendingScore).not.toContain("sort=score");
  });

  it.each([
    ["web_form", "Contact form"],
    ["chat_identity", "Chatbot"],
    ["widget", "Chatbot"],
    ["booking", "Chatbot booking"],
    ["meta_api", "Facebook"],
    ["inbound_call", "Phone call"],
  ])("says how a lead was captured in plain words: %s -> %s", (source, label) => {
    const markup = renderToStaticMarkup(
      <LeadsTable
        items={[
          {
            leadId: "lead-1", name: "Jane", email: "jane@example.com", phone: null, status: "new",
            stage: "captured", qualificationScore: null, assignedAgentId: null, source,
            createdAt: "2026-01-01T00:00:00Z",
          },
        ]}
        currentRole="CLIENT_AGENT"
      />
    );
    expect(markup).toContain("Captured from");
    expect(markup).toContain(`>${label}</td>`);
    // One <col> per header, so the widths stay lined up.
    expect(markup.match(/<col /g)?.length).toBe(markup.match(/<th /g)?.length);
  });

  it("renders all seven sortable headers and only the four real filter funnels", () => {
    const markup = renderToStaticMarkup(
      <LeadsTable
        items={[
          {
            leadId: "lead-1",
            name: null,
            email: null,
            phone: null,
            status: "new",
            stage: "captured",
            qualificationScore: null,
            assignedAgentId: null,
            source: "widget",
            createdAt: "2026-01-01T00:00:00Z",
          },
        ]}
        currentParams={new URLSearchParams("sort=score&dir=desc")}
        sort="score"
        direction="desc"
        currentRole="CLIENT_AGENT"
        currentUserId="agent-1"
      />
    );

    expect(markup.match(/aria-sort=/g) ?? []).toHaveLength(7);
    expect(markup.match(/aria-label="Filter /g) ?? []).toHaveLength(4);
    expect(markup).toContain('aria-sort="descending"');
    expect(markup).toContain("Assigned to me");
    expect(markup).not.toContain("Unassigned");
    // Owner, 2026-12-21: a wide table scrolls inside its card (never the page), and the
    // filter menus sit on a fixed layer anchored to their button, so the scroll box can't
    // clip them.
    expect(markup).toContain('<div class="overflow-x-auto"><table');
    expect(markup).toContain('style="anchor-name:--column-filter-Stage"');
    expect(markup).toMatch(/style="position-anchor:--column-filter-Stage" class="fixed /);
  });

  it("does not offer a dead Assigned-to-me filter to client admins", () => {
    const markup = renderToStaticMarkup(
      <LeadsTable
        items={[]}
        currentParams={new URLSearchParams()}
        currentRole="CLIENT_ADMIN"
        currentUserId="admin-1"
        agents={[{ id: "agent-1", label: "Active Agent" }]}
      />
    );

    expect(markup).not.toContain("Assigned to me");
    expect(markup).toContain("Active Agent");
  });
});
