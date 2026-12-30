import { describe, expect, it } from "vitest";
import { connectionAddress } from "../src/lib/connect";

const ID = "7d9f3c1e-52a4-4a55-9a39-0d6f1f4f0c11";

describe("connectionAddress()", () => {
  it("shares nothing, and identifies nobody, unless asked to", () => {
    expect(connectionAddress("https://example.org", "none", ID)).toBe(
      "https://example.org/mcp/sse",
    );
  });

  it("carries the choice and the id", () => {
    expect(connectionAddress("https://example.org", "full", ID)).toBe(
      `https://example.org/mcp/sse?share=full&id=${ID}`,
    );
    expect(connectionAddress("https://example.org", "minimal", ID)).toContain("share=minimal");
  });
});
