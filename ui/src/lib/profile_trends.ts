import { getTrend } from "./api";
import type { ProfileIndicator, Trend } from "./types";

/** Past values for each figure, leaving out any that can't be fetched. */
export async function loadTrends(
  placeId: string,
  rows: ProfileIndicator[],
  opts: { cookieHeader?: string } = {},
): Promise<Map<string, Trend>> {
  const settled = await Promise.allSettled(
    rows.map((row) => getTrend(placeId, row.indicator, opts)),
  );
  const out = new Map<string, Trend>();
  settled.forEach((result, i) => {
    if (result.status === "fulfilled" && result.value.trend) {
      out.set(rows[i]!.indicator, result.value.trend);
    }
  });
  return out;
}
