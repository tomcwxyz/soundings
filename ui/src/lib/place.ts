import type { PlaceMatch } from "./types";

const TYPE_LABELS: Record<string, string> = {
  ltla24: "council area",
  utla24: "county or upper-tier council",
  region: "region",
  country: "country",
  westminster_constituency_24: "parliamentary constituency",
  ward24: "ward",
  msoa21: "neighbourhood",
  lsoa21: "small neighbourhood",
  iz22: "neighbourhood",
  dz22: "small neighbourhood",
};

/** What a place is and where, e.g. "ward in Darlington". */
export function placeKind(place: Pick<PlaceMatch, "type" | "within">): string {
  const label = TYPE_LABELS[place.type] ?? "area";
  return place.within ? `${label} in ${place.within}` : label;
}
