const FALLBACK = "Something went wrong. Please try again.";

/** The message to show for a failed API call, from its JSON body. */
export function errorDetail(body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  // Validation failures arrive as a list of { msg }.
  const first: unknown = Array.isArray(detail) ? detail[0]?.msg : undefined;
  return typeof first === "string"
    ? first.replace(/^Value error, /, "")
    : FALLBACK;
}
