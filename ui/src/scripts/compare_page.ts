// Suggests places as you type on /compare. Without this script the same form
// searches when submitted.

import { placeKind } from "../lib/place";
import type { PlaceMatch } from "../lib/types";

const form = document.getElementById("compare-form") as HTMLFormElement | null;
const input = document.getElementById("compare-search") as HTMLInputElement | null;
const results = document.getElementById("compare-results");
const status = document.getElementById("compare-status");

if (form && input && results && status) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let latest = 0;

  const chosen = () => new FormData(form).getAll("places").map(String);

  /** This page with one more place, keeping any topics ticked since it loaded. */
  function linkWith(id: string): string {
    const params = new URLSearchParams();
    for (const [key, value] of new FormData(form!)) {
      if (key !== "add") params.append(key, String(value));
    }
    params.append("places", id);
    return `/compare?${params}`;
  }

  function show(matches: PlaceMatch[], query: string) {
    const already = chosen();
    const items = matches
      .filter((m) => !already.includes(m.id))
      .map((m) => {
        const item = document.createElement("li");
        const link = document.createElement("a");
        const kind = document.createElement("span");
        kind.className = "muted";
        kind.textContent = placeKind(m);
        link.href = linkWith(m.id);
        link.append(`${m.name} `, kind);
        item.append(link);
        if (m.note) {
          const note = document.createElement("span");
          note.className = "muted note";
          note.textContent = m.note;
          item.append(note);
        }
        return item;
      });
    results!.replaceChildren(...items);
    results!.hidden = items.length === 0;
    status!.textContent = items.length === 0 ? `No other place found for “${query}”.` : "";
  }

  input.addEventListener("input", () => {
    clearTimeout(timer);
    const query = input.value.trim();
    const request = ++latest; // so a slow answer can't replace a newer one
    if (query.length < 2) {
      results.replaceChildren();
      results.hidden = true;
      status.textContent = "";
      return;
    }
    timer = setTimeout(async () => {
      try {
        const response = await fetch(`${form.dataset.apiBase ?? ""}/v1/tools/find_place`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ query, limit: 8 }),
          credentials: "include",
        });
        if (!response.ok) throw new Error(String(response.status));
        const { matches } = (await response.json()) as { matches: PlaceMatch[] };
        if (request === latest) show(matches, query);
      } catch {
        if (request === latest) {
          status.textContent = "Search isn't working just now. Try again in a minute.";
        }
      }
    }, 250);
  });
}
