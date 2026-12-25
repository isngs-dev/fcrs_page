/** Owner, 2026-12-25: browsers ignore sr-only's 1px size on a <table>, so a chart's
 *  hidden table left a big gap under the page. Hide a <div> around it instead. */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

it("never puts sr-only on a <table> itself", () => {
  const root = join(__dirname, "../../..");
  const files = ["app", "components"].flatMap((dir) =>
    readdirSync(join(root, dir), { recursive: true, encoding: "utf8" })
      .filter((file) => file.endsWith(".tsx"))
      .map((file) => join(root, dir, file))
  );
  expect(files.length).toBeGreaterThan(50);
  expect(files.filter((file) => /<table[^>]*\bsr-only\b/.test(readFileSync(file, "utf8")))).toEqual([]);
});
