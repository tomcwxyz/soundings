import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { THEMES, themeLabel } from "../src/lib/themes";

describe("observation themes", () => {
  it("match the server's", () => {
    const source = readFileSync("../server/soundings/seed/themes.py", "utf8");
    const list = source.slice(source.indexOf("THEMES:"), source.indexOf("_INSERT_SQL"));
    const server = [...list.matchAll(/\(\s*"(\w+)",\s*"([^"]+)"/g)].map((m) => [m[1], m[2]]);
    expect(server.length).toBeGreaterThan(0);
    expect(Object.fromEntries(server)).toEqual(THEMES);
  });

  it("are listed alphabetically", () => {
    const labels = Object.values(THEMES);
    expect(labels).toEqual([...labels].sort((a, b) => a.localeCompare(b, "en-GB")));
  });

  it("have a readable name even if unknown", () => {
    expect(themeLabel("money")).toBe("Income & Poverty");
    expect(themeLabel("something_new")).toBe("something new");
  });
});
