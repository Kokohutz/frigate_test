/** What an area would have done in the last 24 hours. */
import { type Area, isInside, visitsOf } from "@/lib/paths/hits";
import { placeArea } from "@/lib/paths/placement";
import { type Place, STRIDE, type Way } from "@/lib/paths/way";
import type { AreaKind } from "./blocks";

/** The server adds up movement in a grid of so many cells, row by row. */
const GRID = 16;

/** An area is compared with this many places within each cell, in both directions. */
const SAMPLES = 3;

/** The size of an area right after it was dropped, as shares of the picture. */
const NEW_SIZE: Record<AreaKind, Place> = {
  zone: [0.25, 0.27],
  ignore: [0.18, 0.3],
};

/** An ignored area that would hide more than this share of all people is a mistake. */
const MOST_HIDDEN = 0.1;

export type Movement = Record<string, number>;

export type Verdict = {
  /** Whether the area does what it's for. */
  isGood: boolean;
  /** How many there were at all, and how many of them this is about. */
  count: number;
  total: number;
  /** For ignored areas, how much of all movement is in there. */
  share?: number;
  /** There's nothing to compare it with yet. */
  isUnknown?: boolean;
  /** What `count` and `total` are about. */
  who: "people" | "objects";
};

/** If there are people, they are what matters. */
function pickWays(ways: Way[]): Pick<Verdict, "who"> & { ways: Way[] } {
  const people = ways.filter(({ object }) => object.label === "person");
  return people.length > 0
    ? { who: "people", ways: people }
    : { who: "objects", ways };
}

export function judgeZone(area: Area, all: Way[]): Verdict {
  const { who, ways } = pickWays(all);
  const count = ways.filter((way) => visitsOf(way, area).length > 0).length;
  return {
    who,
    count,
    total: ways.length,
    isGood: count > 0 || ways.length === 0,
    isUnknown: ways.length === 0,
  };
}

/**
 * Who is only ever within an ignored area isn't found anymore, all others still are.
 */
export function judgeIgnored(
  area: Area,
  all: Way[],
  movement: Movement,
): Verdict {
  const { who, ways } = pickWays(all);
  const count = ways.filter((way) => isWithin(way, area)).length;
  const cells = Object.entries(movement);
  const total = cells.reduce((sum, [, value]) => sum + value, 0);
  const inside = cells.reduce(
    (sum, [cell, value]) => sum + value * coverage(Number(cell), area),
    0,
  );
  const share = total > 0 ? inside / total : 0;

  return {
    who,
    count,
    total: ways.length,
    share,
    isGood: count <= ways.length * MOST_HIDDEN && (share > 0 || total === 0),
    isUnknown: total === 0,
  };
}

function isWithin({ points }: Way, area: Area): boolean {
  if (points.length === 0) {
    return false;
  }

  for (let i = 0; i < points.length; i += STRIDE) {
    if (!isInside([points[i + 1], points[i + 2]], area)) {
      return false;
    }
  }

  return true;
}

/** How much of a cell is within an area. */
function coverage(cell: number, area: Area): number {
  const row = Math.floor(cell / GRID);
  const column = cell % GRID;
  let inside = 0;

  for (let i = 0; i < SAMPLES; i++) {
    for (let j = 0; j < SAMPLES; j++) {
      const place: Place = [
        (column + (j + 0.5) / SAMPLES) / GRID,
        (row + (i + 0.5) / SAMPLES) / GRID,
      ];
      inside += Number(isInside(place, area));
    }
  }

  return inside / SAMPLES ** 2;
}

/** The area that somebody gets who drops a block at this place. */
export function areaAt(kind: AreaKind, [x, y]: Place): Area {
  const [width, height] = NEW_SIZE[kind];
  const keep = (value: number, size: number) =>
    Math.min(0.99 - size / 2, Math.max(0.01 + size / 2, value));
  const left = keep(x, width) - width / 2;
  const top = keep(y, height) - height / 2;

  return [
    [left, top],
    [left + width, top],
    [left + width, top + height],
    [left, top + height],
  ];
}

/** Find a place for an area if somebody has only pressed the block. */
export function findPlace(
  kind: AreaKind,
  ways: Way[],
  movement: Movement,
  aspect: number,
): Area {
  if (kind === "zone") {
    return ways.length > 0 ? placeArea(ways, aspect) : areaAt(kind, [0.5, 0.6]);
  }

  // where most moves that isn't anybody
  let best = { score: 0, area: areaAt(kind, [0.5, 0.2]) };

  for (let row = 0; row < GRID; row += 2) {
    for (let column = 0; column < GRID; column += 2) {
      const area = areaAt(kind, [(column + 0.5) / GRID, (row + 0.5) / GRID]);
      const { count, share = 0 } = judgeIgnored(area, ways, movement);
      const score = share * (count === 0 ? 1 : 0.1);

      if (score > best.score) {
        best = { score, area };
      }
    }
  }

  return best.area;
}
