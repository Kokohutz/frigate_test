import { SavedObject } from "@/lib/browser-detection/identify";

/** A place in a picture, as shares of its width and height. */
export type Place = readonly [x: number, y: number];

/**
 * The way that an object took through the picture, as a smooth line. It consists of
 * short straight pieces, so whatever is drawn, counted or found under the pointer is
 * always the same line.
 */
export type Way = {
  object: Omit<SavedObject, "path">;
  /** For each point the seconds since the start, x and y. */
  points: Float32Array;
  /** How long it is. The width and the height of the picture both count as 1. */
  length: number;
  left: number;
  top: number;
  right: number;
  bottom: number;
};

/** Where an object was, and when, in seconds since 1970. */
export type Stops = SavedObject["path"];

/** The numbers of a point. */
export const STRIDE = 3;

/** Whether it's still in the picture. */
export function isThere({ end_time }: Pick<SavedObject, "end_time">): boolean {
  return end_time === Infinity;
}

/** How long a piece is at most, as a share of the picture, unless there'd be too many. */
const PIECE = 0.02;
const MAX_PIECES = 8;

/** It has stood still before a step that took this many times longer than usual. */
const LONG_STEP = 3;

/**
 * Older paths only have a place where an object had gone on this far, so they don't
 * tell when it stood still. Newer ones have a place for that as well.
 */
const OLD_STEP = 0.05;

/** Get the way of a saved object. */
export function wayOf({ path, ...object }: SavedObject): Way {
  const points = lineThrough(path, object.start_time);
  return { object, points: new Float32Array(points), ...measure(points) };
}

/**
 * Make a smooth line of the places where the server has seen an object. It only notes
 * a place where the object turned, changed its pace, or had gone on for some way.
 *
 * @returns For each point the seconds since the start, x and y
 */
export function lineThrough(path: Stops, startTime: number): number[] {
  const points: number[] = [];
  const pace = usualPace(path);

  for (let i = 0; i < path.length; i++) {
    const [time, x, y] = path[i];
    const seconds = time - startTime;

    if (i === 0) {
      points.push(seconds, x, y);
      continue;
    }

    const last = path[i - 1];
    const start = last[0] - startTime;
    const leaving =
      seconds - start > LONG_STEP * pace ? seconds - pace : undefined;

    if (leaving !== undefined) {
      points.push(leaving, last[1], last[2]);
    }

    const curve = curveBetween(path[i - 2], last, path[i], path[i + 1]);
    const pieces = Math.min(
      MAX_PIECES,
      Math.max(1, Math.ceil(Math.hypot(x - last[1], y - last[2]) / PIECE)),
    );

    for (let piece = 1; piece <= pieces; piece++) {
      const share = piece / pieces;
      const from = leaving ?? start;
      points.push(from + (seconds - from) * share, ...curve(share));
    }
  }

  return points;
}

/**
 * Tell how long it usually takes from one place to the next, in seconds, if a path
 * doesn't tell where an object stood still.
 */
function usualPace(path: Stops): number {
  // the first two are there even if it hadn't moved yet
  const isExact = path
    .slice(2)
    .some(
      ([, x, y], i) =>
        Math.hypot(x - path[i + 1][1], y - path[i + 1][2]) < OLD_STEP,
    );

  if (isExact) {
    return Infinity;
  }

  const steps = path
    .slice(2)
    .map(([time], i) => time - path[i + 1][0])
    .sort((a, b) => a - b);

  return steps.length > 0 ? steps[(steps.length - 1) >> 1] : Infinity;
}

/**
 * Get a curve from b to c, which comes from a and goes on to d, but can't leave the
 * picture. It's a centripetal Catmull-Rom curve: others swing out far, or even make
 * loops, where a short step follows a long one.
 */
function curveBetween(
  a: Stops[0] | undefined,
  b: Stops[0],
  c: Stops[0],
  d: Stops[0] | undefined,
) {
  const before = a ? gapBetween(a, b) : 0;
  const here = gapBetween(b, c);
  const after = d ? gapBetween(c, d) : 0;

  const coordinate = (axis: 1 | 2) => {
    const from = b[axis];
    const to = c[axis];
    const straight = to - from;
    // how it's going at both ends
    const leaving =
      a && before && here
        ? straight +
          here * ((from - a[axis]) / before - (to - a[axis]) / (before + here))
        : straight;
    const arriving =
      d && after && here
        ? straight +
          here * ((d[axis] - to) / after - (d[axis] - from) / (here + after))
        : straight;

    return (share: number) => {
      const rest = 1 - share;
      const value =
        rest * rest * (from * (1 + 2 * share) + leaving * share) +
        share * share * (to * (1 + 2 * rest) - arriving * rest);
      return Math.min(1, Math.max(0, value));
    };
  };

  const x = coordinate(1);
  const y = coordinate(2);
  return (share: number): Place => [x(share), y(share)];
}

function gapBetween(a: Stops[0], b: Stops[0]) {
  return Math.sqrt(Math.hypot(b[1] - a[1], b[2] - a[2]));
}

function measure(points: number[]) {
  const size = { length: 0, left: 1, top: 1, right: 0, bottom: 0 };

  for (let i = 0; i < points.length; i += STRIDE) {
    const x = points[i + 1];
    const y = points[i + 2];
    size.left = Math.min(size.left, x);
    size.right = Math.max(size.right, x);
    size.top = Math.min(size.top, y);
    size.bottom = Math.max(size.bottom, y);

    if (i > 0) {
      size.length += Math.hypot(
        x - points[i + 1 - STRIDE],
        y - points[i + 2 - STRIDE],
      );
    }
  }

  return size;
}

/** Tell where it was at a time, in seconds since 1970. */
export function placeAt(
  way: Pick<Way, "object" | "points">,
  time: number,
): Place {
  const { points } = way;
  const [next, share] = stepAt(way, time);
  const last = Math.max(0, next - STRIDE);

  return [
    points[last + 1] + (points[next + 1] - points[last + 1]) * share,
    points[last + 2] + (points[next + 2] - points[last + 2]) * share,
  ];
}

/**
 * Find the step that it took at a time.
 *
 * @returns The point where the step ended, and how much of it was done by then
 */
export function stepAt(
  { object, points }: Pick<Way, "object" | "points">,
  time: number,
) {
  const seconds = time - object.start_time;
  let low = 0;
  let high = points.length / STRIDE - 1;

  while (low < high) {
    const middle = (low + high) >> 1;

    if (points[middle * STRIDE] < seconds) {
      low = middle + 1;
    } else {
      high = middle;
    }
  }

  const next = low * STRIDE;
  const last = Math.max(0, next - STRIDE);
  const length = points[next] - points[last];
  const share =
    length > 0
      ? Math.min(1, Math.max(0, (seconds - points[last]) / length))
      : 1;

  return [next, share] as const;
}
