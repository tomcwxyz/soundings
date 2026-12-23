import { describe, expect, it } from "vitest";
import { placeKind } from "../src/lib/place";

describe("placeKind()", () => {
  it("says what a place is and where", () => {
    expect(placeKind({ type: "ward24", within: "Darlington" })).toBe(
      "ward in Darlington",
    );
    expect(placeKind({ type: "ltla24" })).toBe("council area");
  });

  it("never shows an internal code", () => {
    expect(placeKind({ type: "gss_e07", within: null })).toBe("area");
  });
});
