import type { ConsentLevel } from "./types";

/**
 * The address for an AI tool, which carries the choice of what to share. The
 * plain address shares nothing. `person` lets one person count once in the
 * question bank. The server reads this in server/soundings/mcp/sharing.py.
 */
export function connectionAddress(origin: string, level: ConsentLevel, person: string): string {
  const address = new URL("/mcp/sse", origin);
  if (level !== "none") {
    address.searchParams.set("share", level);
    address.searchParams.set("id", person);
  }
  return address.toString();
}
