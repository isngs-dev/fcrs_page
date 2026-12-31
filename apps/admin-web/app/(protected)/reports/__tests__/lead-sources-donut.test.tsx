import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LeadSourcesDonut } from "../lead-sources/lead-sources-donut";
import { LeadsFilter } from "@/app/(protected)/leads/leads-filter";
import { buildLeadsQuery } from "@/lib/leads";

const data = {
  window: { from: "2026-11-22T00:00:00+00:00", to: "2026-12-22T00:00:00+00:00" },
  sources: [
    { source: "web_form", count: 9, percentage: 64.3 },
    { source: "inbound_call", count: 2, percentage: 14.3 },
  ],
  total: 11,
  singleSource: false,
};
const dates = "from=2026-11-22T00%3A00%3A00%2B00%3A00&amp;to=2026-12-22T00%3A00%3A00%2B00%3A00";

describe("Lead sources open the leads that came through them", () => {
  it("links every source to the leads list, over the report's own dates", () => {
    const html = renderToStaticMarkup(<LeadSourcesDonut data={data} leadsPath="/leads" />);
    expect(html).toContain(`href="/leads?source=web_form&amp;${dates}"`);
    expect(html).toContain(`href="/leads?source=inbound_call&amp;${dates}"`);
  });

  it("names the sources as the Leads page does", () => {
    const html = renderToStaticMarkup(<LeadSourcesDonut data={data} leadsPath="/leads" />);
    expect(html).toContain(">Contact form</span>");
    expect(html).toContain(">Phone call</span>");
    expect(html).not.toMatch(/>(web_form|inbound_call)</);
  });

  it("starts each slice where the one before it ends, so the ring closes", () => {
    const three = [...data.sources, { source: "chat_identity", count: 3, percentage: 21.4 }];
    const html = renderToStaticMarkup(
      <LeadSourcesDonut data={{ ...data, sources: three, total: 14 }} leadsPath="/leads" />
    );
    const ring = 2 * Math.PI * 52;
    const starts = [...html.matchAll(/stroke-dashoffset="([^"]+)"/g)].map((m) => -Number(m[1]) / ring);
    [0, 9 / 14, 11 / 14].forEach((start, i) => expect(starts[i]).toBeCloseTo(start));
  });

  it("keeps a platform admin inside the client they are looking at", () => {
    const html = renderToStaticMarkup(<LeadSourcesDonut data={data} leadsPath="/clients/t-1/leads" />);
    expect(html).toContain('href="/clients/t-1/leads?source=web_form&amp;');
  });

  it("asks the API for that source, converted leads included, as the chart counts them", () => {
    const query = new URLSearchParams(buildLeadsQuery({ page: 1, source: "web_form" }));
    expect(query.get("source")).toBe("web_form");
    expect(query.get("include_converted")).toBe("true");
    expect(new URLSearchParams(buildLeadsQuery({ page: 1 })).has("include_converted")).toBe(false);
  });

  it("shows which source is picked on Leads, and one click removes it", () => {
    const html = renderToStaticMarkup(
      <LeadsFilter
        currentParams={new URLSearchParams("source=web_form&from=2026-11-22&to=2026-12-22&sort=name&page=2")}
      />
    );
    expect(html).toContain("Captured from: Contact form");
    expect(html).toContain('href="/leads?sort=name"');
  });
});

describe("Leads opened from a report's dates", () => {
  it("counts converted leads like the report does, and shows a tag that names the stage and clears it with the dates", () => {
    expect(buildLeadsQuery({ page: 1, createdFrom: "2026-11-22" })).toContain("include_converted=true");
    expect(buildLeadsQuery({ page: 1 })).not.toContain("include_converted");

    const html = renderToStaticMarkup(
      <LeadsFilter
        currentParams={new URLSearchParams("stage=qualified&from=2026-11-22&to=2026-12-22")}
      />
    );
    expect(html).toContain("Qualified leads");
    expect(html).toContain('href="/leads"');
    // Searching inside the opened list keeps its stage; there is no dropdown to change it.
    expect(html).toContain('<input type="hidden" name="stage" value="qualified"/>');
    expect(html).not.toMatch(/<select|All stages|<button/);
    expect(
      renderToStaticMarkup(<LeadsFilter currentParams={new URLSearchParams("from=2026-11-22")} />)
    ).toContain("Report dates only");
  });
});
