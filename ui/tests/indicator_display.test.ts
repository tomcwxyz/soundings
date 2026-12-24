import { describe, expect, it } from "vitest";
import { prettyKey } from "../src/lib/indicator_display";

describe("prettyKey", () => {
  it("renders a flat key with leading capital", () => {
    expect(prettyKey("population")).toBe("Population");
  });

  it("renders dotted keys as head + colon + dotted tail", () => {
    expect(prettyKey("population.total")).toBe("Population: total");
  });

  it("converts underscores to spaces in the tail", () => {
    expect(prettyKey("population.age_structure.over_65")).toBe(
      "Population: age structure · over 65",
    );
  });
});
