// How a figure is put into words on a place page. Pure functions, unit-tested.

import type {
  PeerComparison,
  PlaceProfile,
  ProfileIndicator,
  TemporalExtent,
  TrendPoint,
} from "./types";

/** Topics in the order people meet them, by the first part of the indicator key. */
export const TOPICS: Record<string, string> = {
  population: "People",
  deprivation: "Deprivation",
  economy: "Work and money",
  health: "Health",
  housing: "Housing",
  crime: "Crime",
  education: "Education",
  food: "Access to food",
  sport: "Physical activity",
  environment: "Environment",
  infrastructure: "Local services",
  civil_society: "Local organisations and funding",
};

const PLURALS: Record<string, string> = {
  ltla24: "councils",
  utla24: "upper-tier councils",
  region: "regions",
  country: "countries",
  westminster_constituency_24: "constituencies",
  ward24: "wards",
  msoa21: "neighbourhoods",
  lsoa21: "small neighbourhoods",
  dz22: "small neighbourhoods",
  iz22: "neighbourhoods",
};

export const SINGULARS: Record<string, string> = {
  ltla24: "council",
  utla24: "upper-tier council",
  region: "region",
  country: "country",
  westminster_constituency_24: "constituency",
  ward24: "ward",
};

/** Totals mostly say how big a place is, so they never "stand out". */
export const TOTALS = [
  "people",
  "people per km²",
  "households",
  "companies",
  "charities",
  "grants",
  "GBP",
  "count",
];

/** The figure to read first in its topic; the rest follow by key. */
const LEADS = [
  "population.total",
  "deprivation.imd.score",
  "deprivation.imd.decile",
  "deprivation.wimd2025.decile",
  "food.ppfi.overall_decile",
];

export const topicOf = (indicator: string): string => indicator.split(".")[0] ?? indicator;

function number(value: number, decimals = 1): string {
  return value.toLocaleString("en-GB", { maximumFractionDigits: decimals });
}

/** The figure, and any words that go after it. */
export function describeFigure(value: number, unit: string): { figure: string; after: string } {
  if (unit === "proportion") {
    return { figure: `${(value * 100).toLocaleString("en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`, after: "" };
  }
  if (unit.startsWith("GBP")) {
    return { figure: `£${number(value, 0)}`, after: unit.slice(3).trim() };
  }
  if (unit.startsWith("decile")) return { figure: number(value, 0), after: "out of 10" };
  if (unit === "count" || unit === "rank") return { figure: number(value, 0), after: "" };
  if (unit === "score") return { figure: number(value), after: "" };
  return { figure: number(value, TOTALS.includes(unit) ? 0 : 1), after: unit };
}

/** Without the unit, for use beside a figure that already gives it. */
const inWords = (value: number, unit: string): string => describeFigure(value, unit).figure;

const month = (iso: string): string =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });

/** When a figure is for, e.g. "July 2025 to June 2026". */
export function describePeriod(period: string, temporal?: TemporalExtent | null): string {
  const start = temporal?.reference_start;
  const end = temporal?.reference_end;
  if (!start || !end) return period;
  switch (temporal?.granularity) {
    case "day":
      return new Date(`${start}T00:00:00Z`).toLocaleDateString("en-GB", {
        day: "numeric",
        month: "long",
        year: "numeric",
        timeZone: "UTC",
      });
    case "month":
      return month(start);
    case "quarter":
      return `${month(start)} to ${month(end)}`;
    case "range":
      // Leave "2021/22" as the publisher wrote it.
      return /[a-z]/i.test(period) ? `${month(start)} to ${month(end)}` : period;
    default:
      return period;
  }
}

function ordinal(n: number): string {
  const suffix = { one: "st", two: "nd", few: "rd" } as Record<string, string>;
  const rule = new Intl.PluralRules("en-GB", { type: "ordinal" }).select(n);
  return `${n}${suffix[rule] ?? "th"}`;
}

/** Deciles and ranks already say how a place compares. */
export const isRelative = (unit: string): boolean => unit.startsWith("decile") || unit === "rank";

const share = (part: number, whole: number): number => Math.floor((part / whole) * 100);

/** Too few places for "higher than 60% of regions" to mean much. */
const ENOUGH_FOR_A_SHARE = 20;

/** How a figure compares with similar places, e.g. "Higher than 84% of councils". */
export function describeRank(
  comparison: PeerComparison | null,
  unit: string,
  placeType: string,
): string | null {
  if (!comparison || comparison.peers === 0 || isRelative(unit)) return null;
  const { peers, below, above } = comparison;
  const places = PLURALS[placeType] ?? "similar places";
  const tied = peers - below - above;
  if (tied > peers / 2) return `The same as most ${places}`;
  if (peers < ENOUGH_FOR_A_SHARE) {
    if (peers === 1) return null;
    if (above === 0) return `Highest of ${peers + 1} ${places}`;
    if (below === 0) return `Lowest of ${peers + 1} ${places}`;
    return `${ordinal(above + 1)} highest of ${peers + 1} ${places}`;
  }
  if (above === 0) return `Highest of ${number(peers + 1)} ${places}`;
  if (below === 0) return `Lowest of ${number(peers + 1)} ${places}`;
  return below >= above
    ? `Higher than ${share(below, peers)}% of ${places}`
    : `Lower than ${share(above, peers)}% of ${places}`;
}

/** The middle value for similar places, e.g. "Typical council: 21.3%". */
export function describeTypical(
  comparison: PeerComparison | null,
  unit: string,
  placeType: string,
): string | null {
  if (!comparison || comparison.peers < 2 || isRelative(unit)) return null;
  return `Typical ${SINGULARS[placeType] ?? "for similar places"}: ${inWords(comparison.median, unit)}`;
}

/** The earliest figure to set the current one against, e.g. "Was 19.2% in 2019". */
export function describeChange(
  points: TrendPoint[],
  unit: string,
  breaks: string[] = [],
): string | null {
  const known = points.filter((p) => p.value !== null);
  const first = known[0];
  // After a change in method the difference may not be a real one.
  if (!first || known.length < 2 || breaks.length > 0) return null;
  const when = describePeriod(first.period, first.temporal);
  const on = first.temporal?.granularity === "day" ? "on" : "in";
  return `Was ${inWords(first.value as number, unit)} ${on} ${when}`;
}

const STANDS_OUT = 80;

/** The figures furthest from those of similar places, at most two from any topic. */
export function standouts(indicators: ProfileIndicator[], limit = 5): ProfileIndicator[] {
  const extremeness = (row: ProfileIndicator): number => {
    const c = row.peer_comparison;
    if (!c || c.peers < ENOUGH_FOR_A_SHARE || TOTALS.includes(row.unit) || isRelative(row.unit)) {
      return 0;
    }
    return (Math.max(c.below, c.above) / c.peers) * 100;
  };
  const perTopic = new Map<string, number>();
  return indicators
    .filter((row) => row.value !== null && extremeness(row) >= STANDS_OUT)
    .sort((a, b) => extremeness(b) - extremeness(a))
    .filter((row) => {
      const seen = perTopic.get(topicOf(row.indicator)) ?? 0;
      perTopic.set(topicOf(row.indicator), seen + 1);
      return seen < 2;
    })
    .slice(0, limit);
}

export interface Topic {
  key: string;
  title: string;
  indicators: ProfileIndicator[];
  /** Names of figures that exist for this type of place, but not this one. */
  missing: string[];
  /** Names of figures that couldn't be fetched this time. */
  failed: string[];
  /** Some figures still have to be fetched from their publisher. */
  live: boolean;
}

export function topics(
  profile: Pick<PlaceProfile, "indicators" | "missing" | "failed" | "not_requested">,
): Topic[] {
  const found = new Map<string, Topic>();
  const topic = (indicator: string): Topic => {
    const key = topicOf(indicator);
    let entry = found.get(key);
    if (!entry) {
      const title = TOPICS[key] ?? key.replaceAll("_", " ");
      entry = { key, title, indicators: [], missing: [], failed: [], live: false };
      found.set(key, entry);
    }
    return entry;
  };
  for (const row of profile.indicators) {
    // Each rank sits beside a decile that says the same thing more plainly.
    if (row.value !== null && row.unit !== "rank") topic(row.indicator).indicators.push(row);
  }
  for (const row of profile.missing) topic(row.indicator).missing.push(row.label);
  for (const row of profile.failed) topic(row.indicator).failed.push(row.label);
  for (const row of profile.not_requested) topic(row.indicator).live = true;
  const isLead = (row: ProfileIndicator) => Number(LEADS.includes(row.indicator));
  for (const entry of found.values()) {
    entry.indicators.sort((a, b) => isLead(b) - isLead(a));
  }
  const order = Object.keys(TOPICS);
  const position = (key: string) => (order.includes(key) ? order.indexOf(key) : order.length);
  return [...found.values()].sort((a, b) => position(a.key) - position(b.key));
}
