import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

describe("reader-core", () => {
  it("has no react imports", () => {
    for (const f of readdirSync(__dirname).filter((n) => /\.tsx?$/.test(n) && n !== "reactFree.test.ts")) {
      expect(readFileSync(`${__dirname}/${f}`, "utf8"), f).not.toMatch(/from\s+["']react/);
    }
  });
});
