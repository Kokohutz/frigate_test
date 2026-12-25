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
 * Make a smooth line of the places where the server has seen an object. It only notes
 * a place once the object has gone on for some way.
 */
export function wayOf({ path, ...object }: SavedObject): Way {
  const points: number[] = [];
  const pace = usualPace(path);

  for (let i = 0; i < path.length; i++) {
    const [time, x, y] = path[i];
    const seconds = time - object.start_time;

    if (i === 0) {
      points.push(seconds, x, y);
      continue;
    }

    const last = path[i - 1];
    const start = last[0] - object.start_time;
    const leaving =
      seconds - start > LONG_STEP * pace ? seconds - pace : undefined;

    if (leaving !== undefined) {
      points.push(leaving, last[1], last[2]);
    }

    const before = path[i - 2] ?? last;
    const after = path[i + 1] ?? path[i];
    const pieces = Math.min(
      MAX_PIECES,
      Math.max(1, Math.ceil(Math.hypot(x - last[1], y - last[2]) / PIECE)),
    );

    for (let piece = 1; piece <= pieces; piece++) {
      const share = piece / pieces;
      const from = leaving ?? start;
      points.push(
        from + (seconds - from) * share,
        curve(before[1], last[1], x, after[1], share),
        curve(before[2], last[2], y, after[2], share),
      );
    }
  }

  return { object, points: new Float32Array(points), ...measure(points) };
}

/** Tell how long it usually takes from one place to the next, in seconds. */
function usualPace(path: SavedObject["path"]): number {
  // the first two are there even if it hadn't moved yet
  const steps = path
    .slice(2)
    .map(([time], i) => time - path[i + 1][0])
    .sort((a, b) => a - b);

  return steps.length > 0 ? steps[(steps.length - 1) >> 1] : Infinity;
}

/** A Catmull-Rom curve from b to c, which can't leave the picture. */
function curve(a: number, b: number, c: number, d: number, share: number) {
  const value =
    b +
    (share *
      (c -
        a +
        share * (2 * a - 5 * b + 4 * c - d + share * (3 * (b - c) + d - a)))) /
      2;
  return Math.min(1, Math.max(0, value));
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
export function placeAt(way: Way, time: number): Place {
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
export function stepAt({ object, points }: Way, time: number) {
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
