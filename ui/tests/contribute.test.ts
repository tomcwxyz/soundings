import { afterEach, describe, expect, it, vi } from "vitest";
import { getContributor } from "../src/lib/api";
import { errorDetail } from "../src/lib/contribute";

afterEach(() => vi.unstubAllGlobals());

describe("errorDetail()", () => {
  it("shows the server's message", () => {
    expect(errorDetail({ detail: "This link has expired." })).toBe(
      "This link has expired.",
    );
  });

  it("reads validation failures", () => {
    const body = { detail: [{ msg: "Value error, Please enter a valid email address" }] };
    expect(errorDetail(body)).toBe("Please enter a valid email address");
  });

  it("copes with anything else", () => {
    for (const body of [null, {}, { detail: [] }, "Bad gateway"]) {
      expect(errorDetail(body)).toBe("Something went wrong. Please try again.");
    }
  });
});

describe("getContributor()", () => {
  const cookie = "soundings_contrib_session=ctx.my_org.123.abc";

  it("doesn't call the server without a sign-in cookie", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    expect(await getContributor(null)).toBeNull();
    expect(await getContributor("other=1")).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("returns who the server says is signed in", async () => {
    const who = { organisation_id: "ctx.my_org", organisation_name: "My Org" };
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(who)));
    vi.stubGlobal("fetch", fetch);
    expect(await getContributor(cookie)).toEqual(who);
    expect(fetch.mock.calls[0][1].headers.Cookie).toBe(cookie);
  });

  it("treats a refused cookie or a failed call as signed out", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("", { status: 401 })));
    expect(await getContributor(cookie)).toBeNull();
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("down")));
    expect(await getContributor(cookie)).toBeNull();
  });
});
