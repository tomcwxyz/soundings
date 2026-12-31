import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  askedBy,
  excerpt,
  parseView,
  placesLabel,
  supportLabel,
  topicSummary,
  unansweredLabel,
} from "../src/lib/question_bank";

describe("question bank wording", () => {
  it("falls back to the common view", () => {
    expect(parseView("important")).toBe("important");
    expect(parseView("nonsense")).toBe("common");
    expect(parseView(null)).toBe("common");
  });

  it("counts people in plain words", () => {
    expect(askedBy({ people: 1 })).toBe("Asked by 1 person");
    expect(askedBy({ people: 1200 })).toBe("Asked by 1,200 people");
  });

  it("lists places and says how many more there are", () => {
    expect(placesLabel({ places: [], place_count: 0 })).toBeNull();
    expect(placesLabel({ places: ["Leeds"], place_count: 1 })).toBe("Leeds");
    expect(placesLabel({ places: ["Leeds", "York"], place_count: 5 })).toBe(
      "Leeds, York and 3 more",
    );
  });

  it("sums up a topic, leaving out places when none were named", () => {
    expect(topicSummary({ people: 1, places: 1 })).toBe("1 person, asking about 1 place");
    expect(topicSummary({ people: 1200, places: 3 })).toBe(
      "1,200 people, asking about 3 places",
    );
    expect(topicSummary({ people: 2, places: 0 })).toBe("2 people");
  });

  it("shortens long text to whole words", () => {
    expect(excerpt("Short enough.")).toBe("Short enough.");
    expect(excerpt("Damp homes, and more of them", 13)).toBe("Damp homes…");
    expect(excerpt("a".repeat(20), 5)).toBe("aaaaa…");
  });

  it("says how many people were left without an answer", () => {
    expect(unansweredLabel({ people: 3, people_unanswered: 0 })).toBeNull();
    expect(unansweredLabel({ people: 3, people_unanswered: 1 })).toBe(
      "Not fully answered for 1 person",
    );
    expect(unansweredLabel({ people: 3, people_unanswered: 3 })).toBe("Not fully answered yet");
  });
});

describe("support button", () => {
  beforeEach(() => {
    vi.resetModules();
    document.body.innerHTML =
      '<button data-support="q1" data-count="1" aria-pressed="false">x</button>' +
      "<p data-support-status></p>";
  });
  afterEach(() => vi.unstubAllGlobals());

  async function click(): Promise<HTMLButtonElement> {
    const button = document.querySelector("button")!;
    button.click();
    await vi.waitFor(() => expect(button.disabled).toBe(false));
    return button;
  }

  it("adds and then withdraws support", async () => {
    const spy = vi.fn().mockImplementation(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", spy);
    await import("../src/scripts/question_bank_page");

    let button = await click();
    expect(button.textContent).toBe(supportLabel(2));
    expect(button.getAttribute("aria-pressed")).toBe("true");
    button = await click();
    expect(button.textContent).toBe(supportLabel(1));
    expect(spy.mock.calls.map((c) => [c[0], c[1].method])).toEqual([
      ["/v1/question-bank/q1/support", "POST"],
      ["/v1/question-bank/q1/support", "DELETE"],
    ]);
  });

  it("says so when support was not saved", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 500 })));
    await import("../src/scripts/question_bank_page");
    const button = await click();
    expect(button.getAttribute("aria-pressed")).toBe("false");
    expect(document.querySelector("[data-support-status]")?.textContent).toMatch(/wasn't saved/);
  });
});
