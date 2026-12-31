// Plain-language wording for the question bank, shared by the pages that show it.

import type { ObservationRecord } from "./types";

export const VIEWS = ["common", "important", "unanswered"] as const;
export type QuestionView = (typeof VIEWS)[number];

export const VIEW_LABELS: Record<QuestionView, string> = {
  common: "Most common",
  important: "Most important",
  unanswered: "Unanswered",
};

// Each explanation must match the ordering in question_bank/grouping.py.
export const VIEW_EXPLANATIONS: Record<QuestionView, string> = {
  common: "Ordered by how many different people asked.",
  important:
    "Ordered by how many people said a question matters to them, then by how many places it was asked about.",
  unanswered:
    "Questions the open data could not fully answer, by topic. Topics that left the most people without an answer come first, and so do the questions in them.",
};

export interface RankedQuestion {
  id: string;
  question: string;
  people: number;
  people_unanswered: number;
  supporters: number;
  supported_by_you: boolean;
  places: string[];
  place_count: number;
  indicators: string[];
  last_asked: string;
  similar: string[];
}

/** Unanswered questions on one topic. From question_bank/topics.py. */
export interface UnansweredTopic {
  key: string;
  label: string;
  people: number;
  /** 0 if nobody said where. */
  places: number;
  /** How many questions there are; `questions` may hold only the first few. */
  total: number;
  questions: RankedQuestion[];
  /** Whether organisations can choose this topic when they share an observation. */
  accepts_observations: boolean;
  /** The first few. Places people asked about come first, then the newest. */
  observations: ObservationRecord[];
  observations_total: number;
}

export function parseView(value: string | null): QuestionView {
  return VIEWS.find((view) => view === value) ?? "common";
}

function people(count: number): string {
  return count === 1 ? "1 person" : `${count.toLocaleString("en-GB")} people`;
}

export function askedBy(q: Pick<RankedQuestion, "people">): string {
  return `Asked by ${people(q.people)}`;
}

export function topicSummary(t: Pick<UnansweredTopic, "people" | "places">): string {
  const places = t.places === 1 ? "1 place" : `${t.places.toLocaleString("en-GB")} places`;
  return people(t.people) + (t.places > 0 ? `, asking about ${places}` : "");
}

/** Shorten to whole words. The full text is on /observations. */
export function excerpt(text: string, max = 280): string {
  if (text.length <= max) return text;
  const cut = text.slice(0, max);
  const space = cut.lastIndexOf(" ");
  return `${cut.slice(0, space > 0 ? space : max).replace(/[\s.,;:–-]+$/, "")}…`;
}

export function placesLabel(
  q: Pick<RankedQuestion, "places" | "place_count">,
): string | null {
  if (q.places.length === 0) return null;
  const more = q.place_count - q.places.length;
  return q.places.join(", ") + (more > 0 ? ` and ${more} more` : "");
}

export function unansweredLabel(
  q: Pick<RankedQuestion, "people" | "people_unanswered">,
): string | null {
  if (q.people_unanswered === 0) return null;
  if (q.people_unanswered === q.people) return "Not fully answered yet";
  return `Not fully answered for ${people(q.people_unanswered)}`;
}

export function supportLabel(supporters: number): string {
  return supporters === 0
    ? "This matters to me too"
    : `This matters to me too (${supporters.toLocaleString("en-GB")})`;
}
