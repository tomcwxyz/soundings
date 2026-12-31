// Setting places side by side on the Compare page. Pure functions, unit-tested.

import {
  describeFigure,
  describePeriod,
  describeRank,
  isRelative,
  SINGULARS,
  topicOf,
  topics,
  TOTALS,
} from "./figures";
import type { IndicatorName, PlaceProfile, ProfileIndicator } from "./types";

export const MAX_PLACES = 5;

export interface ComparedPlace {
  id: string;
  name: string;
  type: string;
  population: number | null;
}

export interface ComparedRow {
  place: ComparedPlace;
  /** What the bar shows; null when there is no figure for this place. */
  value: number | null;
  figure: string;
  after: string;
  /** The published total, when the figure has been worked out per resident. */
  total: string | null;
  rank: string | null;
  period: string;
}

export interface ComparedFigure {
  indicator: string;
  label: string;
  description: string | null;
  notes: string[];
  source: ProfileIndicator["source"];
  rows: ComparedRow[];
  /** The middle value for similar places, when they are all the same type. */
  typical: { value: number; figure: string; label: string } | null;
  /** Set when every figure is for the same period. */
  period: string | null;
}

export interface ComparedTopic {
  key: string;
  title: string;
  figures: ComparedFigure[];
  missing: string[];
  failed: string[];
  live: boolean;
}

/** Values from repeated parameters, comma-separated lists, or both. */
export function listParam(params: URLSearchParams, name: string): string[] {
  const values = params
    .getAll(name)
    .flatMap((value) => value.split(","))
    .map((value) => value.trim())
    .filter(Boolean);
  return [...new Set(values)];
}

export function comparedPlace(profile: PlaceProfile): ComparedPlace {
  const { id, name, type } = profile.place;
  const population = profile.indicators.find((row) => row.indicator === "population.total");
  return { id, name, type, population: population?.value || null };
}

/** A total as a rate, since a bigger place has more of nearly everything. */
export function perResident(
  row: Pick<ProfileIndicator, "indicator" | "unit" | "value">,
  population: number | null,
): { value: number; figure: string; after: string } | null {
  if (row.value === null || !population || row.indicator === "population.total") return null;
  const share = row.value / population;
  if (row.unit === "people") {
    return { value: share, figure: describeFigure(share, "proportion").figure, after: "of residents" };
  }
  if (row.unit === "GBP") {
    const figure = share.toLocaleString("en-GB", { style: "currency", currency: "GBP" });
    return { value: share, figure, after: "per resident" };
  }
  if (row.unit === "count" || row.unit === "grants") {
    const value = share * 100_000;
    const figure = value.toLocaleString("en-GB", { maximumFractionDigits: 1 });
    return { value, figure, after: "per 100,000 residents" };
  }
  return null;
}

function compareFigure(
  indicator: string,
  places: ComparedPlace[],
  profiles: PlaceProfile[],
): ComparedFigure {
  const cells = profiles.map(
    (p) => p.indicators.find((row) => row.indicator === indicator && row.value !== null) ?? null,
  );
  const found = cells.filter((cell) => cell !== null);
  const first = found[0]!;
  // One place as a total beside another as a rate would mislead, so it's all or none.
  const rates = cells.map((cell, i) => cell && perResident(cell, places[i]!.population));
  const useRates = cells.every((cell, i) => cell === null || rates[i] !== null);

  const rows = cells.map((cell, i): ComparedRow => {
    const place = places[i]!;
    if (!cell) {
      const failed = profiles[i]!.failed.some((other) => other.indicator === indicator);
      const figure = failed ? "Couldn't be fetched just now" : "Not available";
      return { place, value: null, figure, after: "", total: null, rank: null, period: "" };
    }
    const period = describePeriod(cell.period, cell.temporal);
    const whole = describeFigure(cell.value!, cell.unit);
    const rate = useRates ? rates[i] : null;
    if (rate) {
      const total = `${whole.figure} ${whole.after || (cell.unit === "GBP" ? "" : "in total")}`.trim();
      // The published ranking is of totals, so it says nothing about the rate.
      return { place, ...rate, total, rank: null, period };
    }
    const rank = describeRank(cell.peer_comparison, cell.unit, place.type);
    return { place, value: cell.value, ...whole, total: null, rank, period };
  });

  const sameType = places.every((p) => p.type === places[0]!.type);
  const comparison = first.peer_comparison;
  const typical =
    sameType && !useRates && comparison && comparison.peers > 1 && !isRelative(first.unit)
      ? {
          value: comparison.median,
          figure: describeFigure(comparison.median, first.unit).figure,
          label: `Typical ${SINGULARS[places[0]!.type] ?? "similar place"}`,
        }
      : null;
  const periods = new Set(rows.filter((row) => row.value !== null).map((row) => row.period));
  return {
    indicator,
    label: first.label,
    description: first.description,
    notes: [...new Set(found.flatMap((cell) => [...cell.caveats, ...cell.notes]))],
    source: first.source,
    rows,
    typical,
    period: periods.size === 1 ? rows.find((row) => row.value !== null)!.period : null,
  };
}

function unique<T extends { indicator: string }>(rows: T[]): T[] {
  return [...new Map(rows.map((row) => [row.indicator, row])).values()];
}

/**
 * What one topic's section should fetch: the figures picked from that topic, or
 * all of it. Each section fetches its own, so asking for more would repeat work.
 */
export function liveRequest(topic: string, picked: string[]): string[] {
  const own = picked.filter((indicator) => topicOf(indicator) === topic);
  return own.length > 0 ? own : [topic];
}

/** Every figure that at least one place has, by topic. */
export function compareTopics(
  places: ComparedPlace[],
  profiles: PlaceProfile[],
): ComparedTopic[] {
  const indicators = unique(
    profiles.flatMap((p) => p.indicators.filter((row) => row.value !== null)),
  );
  const has = new Set(indicators.map((row) => row.indicator));
  const missing: IndicatorName[] = unique(profiles.flatMap((p) => p.missing)).filter(
    // If it failed for one place, we can't say none of them has it.
    (row) =>
      !has.has(row.indicator) &&
      !profiles.some((p) => p.failed.some((other) => other.indicator === row.indicator)),
  );
  const failed = unique(profiles.flatMap((p) => p.failed)).filter((row) => !has.has(row.indicator));
  const not_requested = unique(profiles.flatMap((p) => p.not_requested));
  return topics({ indicators, missing, failed, not_requested }).map((topic) => ({
    key: topic.key,
    title: topic.title,
    figures: topic.indicators.map((row) => compareFigure(row.indicator, places, profiles)),
    missing: topic.missing,
    failed: topic.failed,
    live: topic.live,
  }));
}

export interface Difference {
  indicator: string;
  label: string;
  highest: { name: string; figure: string };
  lowest: { name: string; figure: string };
}

/** Too small a gap to call the places different. */
const NOTABLE_GAP = 0.3;

/**
 * Where the places sit furthest apart among all places like them. Comparing
 * positions, not values, lets a pay gap be weighed against a crime gap.
 */
export function biggestDifferences(profiles: PlaceProfile[], limit = 4): Difference[] {
  if (new Set(profiles.map((p) => p.place.type)).size !== 1) return [];
  const gaps = unique(profiles.flatMap((p) => p.indicators)).flatMap((row) => {
    if (TOTALS.includes(row.unit) || isRelative(row.unit)) return [];
    const cells = profiles.flatMap((p) => {
      const cell = p.indicators.find((other) => other.indicator === row.indicator);
      const peers = cell?.peer_comparison?.peers ?? 0;
      if (!cell || cell.value === null || peers < 20) return [];
      const position = cell.peer_comparison!.below / peers;
      return [{ name: p.place.name, value: cell.value, position, period: cell.period }];
    });
    if (cells.length < 2 || new Set(cells.map((c) => c.period)).size > 1) return [];
    cells.sort((a, b) => b.value - a.value);
    const [high, low] = [cells[0]!, cells[cells.length - 1]!];
    const describe = (c: (typeof cells)[number]) => ({
      name: c.name,
      figure: describeFigure(c.value, row.unit).figure,
    });
    return [
      {
        indicator: row.indicator,
        label: row.label,
        highest: describe(high),
        lowest: describe(low),
        gap: high.position - low.position,
      },
    ];
  });
  const perTopic = new Map<string, number>();
  return gaps
    .filter((row) => row.gap >= NOTABLE_GAP)
    .sort((a, b) => b.gap - a.gap)
    .filter((row) => {
      const seen = perTopic.get(topicOf(row.indicator)) ?? 0;
      perTopic.set(topicOf(row.indicator), seen + 1);
      return seen < 2;
    })
    .slice(0, limit)
    .map(({ gap: _gap, ...row }) => row);
}

/** Width of a bar, as a share of the longest in the same figure. */
export function barWidth(value: number | null, figure: ComparedFigure): number {
  const values = [...figure.rows.map((row) => row.value ?? 0), figure.typical?.value ?? 0];
  const longest = Math.max(...values);
  return value && longest > 0 ? Math.max(0, Math.round((value / longest) * 1000) / 10) : 0;
}
