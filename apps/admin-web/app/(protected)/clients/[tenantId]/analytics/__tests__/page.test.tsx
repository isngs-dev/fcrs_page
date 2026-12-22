import { expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  redirect: vi.fn((url: string) => {
    throw new Error(`REDIRECT:${url}`);
  }),
}));

const ClientAnalyticsPage = (await import("../page")).default;

it("sends an old analytics link to the same client's Reports", async () => {
  await expect(
    ClientAnalyticsPage({ params: Promise.resolve({ tenantId: "tenant-1" }) })
  ).rejects.toThrow("REDIRECT:/clients/tenant-1/reports");
});
