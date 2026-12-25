import { crossingsOf, Hit, Side, visitsOf } from "./hits";
import { Shape } from "./shape";
import { Way } from "./way";

/** Some time, in seconds since 1970. */
export type TimeSpan = { after: number; before: number };

/**
 * Finds what counts on the way of an object: where it crossed the line, how long it
 * was in the area, or without a shape simply that it was there. On a busy street,
 * thousands of ways are looked at again whenever somebody moves, so it remembers
 * what it has found.
 */
export class HitFinder {
  private readonly known = new WeakMap<Way, Hit[]>();

  /** @param aspect The width of the picture by its height */
  constructor(
    private readonly shape: Shape | null,
    private readonly aspect: number,
  ) {}

  /** Everything that happened during some time. */
  find(ways: Way[], { after, before }: TimeSpan): Hit[] {
    const found: Hit[] = [];

    for (const way of ways) {
      for (const hit of this.hitsOf(way)) {
        const { time, end = time } = hit;

        if (time >= before || end < after) {
          continue;
        }

        // it may have been there before that time
        found.push(time < after ? { ...hit, time: after } : hit);
      }
    }

    return found;
  }

  private hitsOf(way: Way): Hit[] {
    let hits = this.known.get(way);

    if (!hits) {
      hits = this.lookAt(way);
      this.known.set(way, hits);
    }

    return hits;
  }

  private lookAt(way: Way): Hit[] {
    switch (this.shape?.kind) {
      case "line":
        return crossingsOf(way, this.shape.places, this.aspect);
      case "area":
        return visitsOf(way, this.shape.places);
      default: {
        const { start_time, end_time } = way.object;
        return [{ way, time: start_time, end: end_time }];
      }
    }
  }
}

/**
 * Count how often something happened to each kind of object.
 *
 * @param ways All that there could be, so a kind doesn't vanish when nothing happens to it
 * @returns The most frequent kind of all of them first
 */
export function countLabels(
  ways: Way[],
  hits: Hit[],
): [label: string, count: number][] {
  const all = countEach(ways);
  const counts = countEach(hits.map(({ way }) => way));

  return [...all]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([label]) => [label, counts.get(label) ?? 0]);
}

function countEach(ways: Way[]): Map<string, number> {
  const counts = new Map<string, number>();

  for (const { label } of ways.map(({ object }) => object)) {
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }

  return counts;
}

export function countSides(hits: Hit[]): Record<Side, number> {
  const counts = { left: 0, right: 0 };

  for (const { side } of hits) {
    if (side) {
      counts[side]++;
    }
  }

  return counts;
}
