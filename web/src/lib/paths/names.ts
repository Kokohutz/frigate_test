import type { Hit } from "./hits";
import { kindOf } from "./kinds";
import type { Way } from "./way";

/** Stands for people whose name nobody has told yet. */
export const NOBODY = "";

/** What a filter by names looks at. Only people are missing a name. */
export function nameKeyOf({
  label,
  name,
}: Pick<Way["object"], "label" | "name">): string | null {
  return name ?? (kindOf(label) === "people" ? NOBODY : null);
}

/** How often everybody was there, those without a name at the end. */
export function countNames(hits: Hit[]): [name: string, count: number][] {
  const counts = new Map<string, number>();

  for (const { way } of hits) {
    const name = nameKeyOf(way.object);

    if (name !== null) {
      counts.set(name, (counts.get(name) ?? 0) + 1);
    }
  }

  return [...counts].sort(
    ([a, countA], [b, countB]) =>
      Number(a === NOBODY) - Number(b === NOBODY) ||
      countB - countA ||
      a.localeCompare(b),
  );
}
