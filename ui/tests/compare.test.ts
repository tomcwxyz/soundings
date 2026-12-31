import { describe, expect, it } from "vitest";
import {
  barWidth,
  biggestDifferences,
  comparedPlace,
  compareTopics,
  listParam,
  liveRequest,
  perResident,
} from "../src/lib/compare";
import type { PlaceProfile, ProfileIndicator } from "../src/lib/types";

function row(indicator: string, value: number | null, over: Partial<ProfileIndicator> = {}) {
  return {
    indicator,
    value,
    unit: "proportion",
    period: "2024",
    source: {},
    caveats: [],
    notes: [],
    label: `${indicator} label`,
    description: null,
    peer_comparison: { peers: 100, below: 50, above: 50, median: 0.2 },
    ...over,
  } as unknown as ProfileIndicator;
}

function profile(name: string, indicators: ProfileIndicator[], over: Partial<PlaceProfile> = {}) {
  return {
    place: { id: `ltla24:${name}`, name, type: "ltla24", within: null },
    indicators,
    missing: [],
    failed: [],
    not_requested: [],
    observations_summary: null,
    ...over,
  } as PlaceProfile;
}

const compare = (...profiles: PlaceProfile[]) =>
  compareTopics(profiles.map(comparedPlace), profiles);

const at = (below: number) => ({ peers: 100, below, above: 100 - below, median: 0.2 });

describe("listParam()", () => {
  it("reads repeated and comma-separated values once each", () => {
    const params = new URLSearchParams("places=a,b&places=c&places=a&places=%20");
    expect(listParam(params, "places")).toEqual(["a", "b", "c"]);
  });
});

describe("liveRequest()", () => {
  it("asks only for the figures picked in its own topic", () => {
    const picked = ["economy.employment_rate", "infrastructure.libraries_count"];
    expect(liveRequest("infrastructure", picked)).toEqual(["infrastructure.libraries_count"]);
    expect(liveRequest("economy", picked)).toEqual(["economy.employment_rate"]);
  });

  it("asks for the whole topic if none were picked", () => {
    expect(liveRequest("economy", [])).toEqual(["economy"]);
  });
});

describe("perResident()", () => {
  it.each([
    ["population.under_18", "people", 200, "20.0%", "of residents"],
    ["civil_society.grants", "GBP", 12345, "£12.35", "per resident"],
    ["infrastructure.food_banks", "count", 2, "200", "per 100,000 residents"],
  ])("%s", (indicator, unit, value, figure, after) => {
    expect(perResident({ indicator, unit, value }, 1000)).toMatchObject({ figure, after });
  });

  it("leaves alone rates, the population itself, and places without one", () => {
    expect(perResident({ indicator: "a.b", unit: "proportion", value: 0.1 }, 1000)).toBeNull();
    expect(perResident({ indicator: "population.total", unit: "people", value: 9 }, 9)).toBeNull();
    expect(perResident({ indicator: "a.b", unit: "count", value: 9 }, null)).toBeNull();
  });
});

describe("compareTopics()", () => {
  it("lines up each figure in the order the places were chosen", () => {
    const [topic] = compare(
      profile("Leeds", [row("health.a", 0.3)]),
      profile("Hull", [row("health.a", 0.4)]),
    );
    const figure = topic!.figures[0]!;
    expect(figure.rows.map((r) => [r.place.name, r.figure])).toEqual([
      ["Leeds", "30.0%"],
      ["Hull", "40.0%"],
    ]);
    expect(figure.typical?.figure).toBe("20.0%");
    expect(figure.period).toBe("2024");
    expect(figure.rows.map((r) => barWidth(r.value, figure))).toEqual([75, 100]);
  });

  it("says when one place has no figure, and names what none of them has", () => {
    const gone = { indicator: "health.a", label: "A" };
    const nowhere = { indicator: "health.b", label: "B" };
    const [topic] = compare(
      profile("Leeds", [row("health.a", 0.3)], { missing: [nowhere] }),
      profile("Perth", [], { missing: [gone, nowhere] }),
    );
    expect(topic!.figures[0]!.rows[1]).toMatchObject({ value: null, figure: "Not available" });
    expect(topic!.missing).toEqual(["B"]);
  });

  it("doesn't say a figure is missing when it only failed to load", () => {
    const pay = { indicator: "economy.pay", label: "Pay" };
    const jobs = { indicator: "economy.jobs", label: "Jobs" };
    const [topic] = compare(
      profile("Leeds", [], { failed: [pay, jobs] }),
      profile("Hull", [row("economy.pay", 0.4)], { missing: [jobs] }),
    );
    expect(topic!.figures[0]!.rows[0]!.figure).toBe("Couldn't be fetched just now");
    expect(topic!.failed).toEqual(["Jobs"]);
    expect(topic!.missing).toEqual([]);
  });

  it("compares totals by population, without a ranking of the totals", () => {
    const people = (n: number) => row("population.total", n, { unit: "people" });
    const banks = (n: number) => row("infrastructure.banks", n, { unit: "count" });
    const services = compare(
      profile("Big", [people(800_000), banks(40)]),
      profile("Small", [people(100_000), banks(10)]),
    ).find((t) => t.key === "infrastructure")!;
    expect(services.figures[0]!.rows).toMatchObject([
      { figure: "5", after: "per 100,000 residents", total: "40 in total", rank: null },
      { figure: "10", total: "10 in total", rank: null },
    ]);
    expect(services.figures[0]!.typical).toBeNull();
  });

  it("keeps every place as a total if one has no population", () => {
    const banks = (n: number) => row("infrastructure.banks", n, { unit: "count" });
    const [, services] = compare(
      profile("Big", [row("population.total", 800_000, { unit: "people" }), banks(40)]),
      profile("Unknown", [banks(10)]),
    );
    expect(services!.figures[0]!.rows.map((r) => r.figure)).toEqual(["40", "10"]);
  });

  it("points out different periods, and drops 'typical' for mixed kinds of place", () => {
    const region = profile("Wales", [row("health.a", 0.4, { period: "2023" })]);
    region.place.type = "country";
    const [topic] = compare(profile("Leeds", [row("health.a", 0.3)]), region);
    expect(topic!.figures[0]!.period).toBeNull();
    expect(topic!.figures[0]!.rows.map((r) => r.period)).toEqual(["2024", "2023"]);
    expect(topic!.figures[0]!.typical).toBeNull();
  });
});

describe("biggestDifferences()", () => {
  it("ranks by how far apart the places sit among all places", () => {
    const a = profile("A", [
      row("crime.a", 0.9, { peer_comparison: at(95) }),
      row("health.a", 0.2, { peer_comparison: at(20) }),
      row("housing.a", 0.31, { peer_comparison: at(52) }),
    ]);
    const b = profile("B", [
      row("crime.a", 0.1, { peer_comparison: at(5) }),
      row("health.a", 0.5, { peer_comparison: at(70) }),
      row("housing.a", 0.3, { peer_comparison: at(50) }),
    ]);
    expect(biggestDifferences([a, b])).toEqual([
      {
        indicator: "crime.a",
        label: "crime.a label",
        highest: { name: "A", figure: "90.0%" },
        lowest: { name: "B", figure: "10.0%" },
      },
      {
        indicator: "health.a",
        label: "health.a label",
        highest: { name: "B", figure: "50.0%" },
        lowest: { name: "A", figure: "20.0%" },
      },
    ]);
  });

  it("leaves out totals and figures for different periods", () => {
    const a = profile("A", [
      row("x.a", 9, { unit: "count", peer_comparison: at(95) }),
      row("y.a", 0.9, { peer_comparison: at(95) }),
    ]);
    const b = profile("B", [
      row("x.a", 1, { unit: "count", peer_comparison: at(5) }),
      row("y.a", 0.1, { period: "2020", peer_comparison: at(5) }),
    ]);
    expect(biggestDifferences([a, b])).toEqual([]);
  });
});
