// Display helper for charts titled by indicator key. Pure, unit-tested.

export function prettyKey(key: string): string {
  const [head, ...rest] = key.split(".");
  const headPretty = head ? head[0]!.toUpperCase() + head.slice(1) : key;
  const tail = rest.join(" · ").replaceAll("_", " ");
  return tail ? `${headPretty}: ${tail}` : headPretty;
}
