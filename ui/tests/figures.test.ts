import { describe, expect, it } from "vitest";
import {
  describeChange,
  describeFigure,
  describePeriod,
  describeRank,
  describeTypical,
  standouts,
  topics,
} from "../src/lib/figures";
import type { PeerComparison, ProfileIndicator, TemporalExtent } from "../src/lib/types";

const compared = (below: number, above: number, peers = below + above): PeerComparison => ({
  peers,
  below,
  above,
  median: 0.213,
});

function row(indicator: string, over: Partial<ProfileIndicator> = {}): ProfileIndicator {
  return {
    place_id: "ltla24:E1",
    indicator,
    value: 0.3,
    unit: "proportion",
    period: "2024",
    source: {} as ProfileIndicator["source"],
    caveats: [],
    confidence: "official",
    label: indicator,
    description: null,
    notes: [],
    peer_comparison: compared(90, 10),
    ...over,
  };
}

describe("describeFigure()", () => {
  it.each([
    [0.2134, "proportion", "21.3%", ""],
    [0.0509, "proportion", "5.1%", ""],
    [0.5, "proportion", "50.0%", ""],
    [612.4, "GBP per week", "£612", "per week"],
    [1234567.8, "GBP", "£1,234,568", ""],
    [206800, "people", "206,800", "people"],
    [148629.5, "people", "148,630", "people"],
    [28.7431, "score", "28.7", ""],
    [3, "decile (1-10)", "3", "out of 10"],
    [12, "count", "12", ""],
    [78.17405, "per 1,000 population", "78.2", "per 1,000 population"],
  ])("%s %s", (value, unit, figure, after) => {
    expect(describeFigure(value, unit)).toEqual({ figure, after });
  });
});

describe("describePeriod()", () => {
  const extent = (granularity: string, start: string, end: string) =>
    ({ label: "", granularity, reference_start: start, reference_end: end }) as TemporalExtent;

  it("spells out months", () => {
    expect(
      describePeriod("2025-07 to 2026-06", extent("range", "2025-07-01", "2026-06-30")),
    ).toBe("July 2025 to June 2026");
    expect(describePeriod("2026-06", extent("month", "2026-06-01", "2026-06-30"))).toBe(
      "June 2026",
    );
  });

  it("leaves years, and periods it can't read, as published", () => {
    expect(describePeriod("2021/22", extent("range", "2021-01-01", "2022-12-31"))).toBe("2021/22");
    expect(describePeriod("2024", extent("year", "2024-01-01", "2024-12-31"))).toBe("2024");
    expect(describePeriod("2023 - 25", null)).toBe("2023 - 25");
  });
});

describe("describeRank()", () => {
  it.each([
    [compared(84, 16), "Higher than 84% of councils"],
    [compared(16, 84), "Lower than 84% of councils"],
    [compared(300, 0), "Highest of 301 councils"],
    [compared(0, 300), "Lowest of 301 councils"],
    // Never rounded up to "100%".
    [compared(299, 1), "Higher than 99% of councils"],
    [compared(2, 6), "7th highest of 9 councils"],
    [compared(1, 0), null],
    [compared(0, 5, 50), "The same as most councils"],
    [null, null],
  ])("%j", (comparison, words) => {
    expect(describeRank(comparison, "proportion", "ltla24")).toBe(words);
  });

  it("says nothing about figures that are already a ranking", () => {
    expect(describeRank(compared(90, 10), "decile", "lsoa21")).toBeNull();
    expect(describeTypical(compared(90, 10), "decile", "lsoa21")).toBeNull();
  });
});

describe("describeTypical()", () => {
  it("gives the middle value", () => {
    expect(describeTypical(compared(5, 5), "proportion", "ltla24")).toBe("Typical council: 21.3%");
  });
});

describe("describeChange()", () => {
  it("says 'on' for a single day", () => {
    const day = (iso: string, value: number) => ({
      period: iso,
      value,
      temporal: { label: iso, granularity: "day" as const, reference_start: iso, reference_end: iso },
    });
    expect(describeChange([day("2023-06-30", 0.6), day("2026-06-30", 2)], "per 1,000 households")).toBe(
      "Was 0.6 on 30 June 2023",
    );
  });

  const points = [
    { period: "2018", value: null },
    { period: "2019", value: 0.19 },
    { period: "2024", value: 0.21 },
  ];

  it("gives the earliest known figure", () => {
    expect(describeChange(points, "proportion")).toBe("Was 19.0% in 2019");
  });

  it("makes no claim after a change in method, or from one figure", () => {
    expect(describeChange(points, "proportion", ["New method"])).toBeNull();
    expect(describeChange(points.slice(0, 2), "proportion")).toBeNull();
  });
});

describe("standouts()", () => {
  it("puts the most unusual first, at most two from a topic", () => {
    const rows = [
      row("health.a", { peer_comparison: compared(85, 15) }),
      row("deprivation.a", { peer_comparison: compared(97, 3) }),
      row("deprivation.b", { peer_comparison: compared(98, 2) }),
      row("deprivation.c", { peer_comparison: compared(96, 4) }),
      row("housing.a", { peer_comparison: compared(1, 99) }),
      row("housing.b", { peer_comparison: compared(55, 45) }),
    ];
    expect(standouts(rows).map((r) => r.indicator)).toEqual([
      "housing.a",
      "deprivation.b",
      "deprivation.a",
      "health.a",
    ]);
  });

  it("leaves out totals, rankings, small groups and missing values", () => {
    expect(
      standouts([
        row("population.total", { unit: "people" }),
        row("food.x", { unit: "decile" }),
        row("a.x", { peer_comparison: compared(8, 0) }),
        row("b.x", { peer_comparison: null }),
        row("c.x", { value: null }),
      ]),
    ).toEqual([]);
  });
});

describe("topics()", () => {
  it("puts the main figure first", () => {
    const [people] = topics({
      indicators: [row("population.age_structure.over_65"), row("population.total")],
      missing: [],
      failed: [],
      not_requested: [],
    });
    expect(people!.indicators[0]!.indicator).toBe("population.total");
  });

  it("groups figures in a set order under plain titles", () => {
    const result = topics({
      indicators: [
        row("crime.a"),
        row("population.a"),
        row("deprivation.w.rank", { unit: "rank" }),
        row("deprivation.w.decile", { unit: "decile" }),
      ],
      missing: [
        { indicator: "crime.b", label: "Burglary" },
        { indicator: "sport.a", label: "Active adults" },
      ],
      failed: [],
      not_requested: [{ indicator: "economy.a", label: "Employment" }],
    });
    expect(result.map((t) => [t.title, t.indicators.length, t.live])).toEqual([
      ["People", 1, false],
      ["Deprivation", 1, false],
      ["Work and money", 0, true],
      ["Crime", 1, false],
      ["Physical activity", 0, false],
    ]);
    expect(result[3]!.missing).toEqual(["Burglary"]);
  });
});
