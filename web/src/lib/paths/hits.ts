import { Place, STRIDE, Way } from "./way";

/** A line across the way that somebody has drawn. */
export type Line = readonly [from: Place, to: Place];
/** The corners of an area that somebody has drawn. */
export type Area = readonly Place[];

/** Something on its way that counts. */
export type Hit = {
  way: Way;
  /** When it was, in seconds since 1970. */
  time: number;
  /** Until when it stayed in the area. */
  end?: number;
  /** Which side of the line it went to. */
  side?: Side;
};

/** Seen from the line's first end to its second one, in a picture with y downwards. */
export type Side = "left" | "right";

/** Tell one hit from all the others. */
export function keyOf({ way, time }: Hit): string {
  return `${way.object.id}@${time.toFixed(1)}`;
}

/**
 * Who walks along the line may touch it again and again. It's only on the other side
 * from this distance on, as a share of the picture's height.
 */
const MARGIN = 0.02;

/** Who leaves an area for less than this, in seconds, has been there all the time. */
const SHORT_ABSENCE = 3;

/**
 * Find out when an object crossed a line, and which way.
 *
 * @param aspect The width of the picture by its height
 */
export function crossingsOf(way: Way, line: Line, aspect: number): Hit[] {
  const { object, points } = way;
  const [[x1, y1], [x2, y2]] = line;

  if (
    way.right < Math.min(x1, x2) ||
    way.left > Math.max(x1, x2) ||
    way.bottom < Math.min(y1, y2) ||
    way.top > Math.max(y1, y2)
  ) {
    return [];
  }

  const dx = (x2 - x1) * aspect;
  const dy = y2 - y1;
  const length = Math.hypot(dx, dy);

  if (length === 0) {
    return [];
  }

  const hits: Hit[] = [];
  let side: Side | null = null;
  // it has touched the line, but isn't far enough on the other side yet
  let touched: number | null = null;
  let last = { time: 0, along: 0, distance: 0 };

  for (let i = 0; i < points.length; i += STRIDE) {
    const x = (points[i + 1] - x1) * aspect;
    const y = points[i + 2] - y1;
    const now = {
      time: points[i],
      along: (x * dx + y * dy) / length,
      distance: (x * dy - y * dx) / length,
    };
    const nowSide = sideOf(now.distance);

    if (side === null) {
      side = nowSide;
    } else if (nowSide !== sideOf(last.distance)) {
      const share = last.distance / (last.distance - now.distance);
      const along = last.along + (now.along - last.along) * share;

      if (along >= 0 && along <= length) {
        touched = last.time + (now.time - last.time) * share;
      }
    }

    const isLast = i + STRIDE >= points.length;

    if (Math.abs(now.distance) >= MARGIN || isLast) {
      if (nowSide !== side && touched !== null) {
        hits.push({
          way,
          time: object.start_time + touched,
          side: nowSide,
        });
      }

      touched = null;
      side = nowSide;
    }

    last = now;
  }

  return hits;
}

function sideOf(distance: number): Side {
  return distance > 0 ? "left" : "right";
}

/** Find out when an object was in an area. */
export function visitsOf(way: Way, area: Area): Hit[] {
  const { object, points } = way;
  const xs = area.map(([x]) => x);
  const ys = area.map(([, y]) => y);

  if (
    points.length === 0 ||
    way.right < Math.min(...xs) ||
    way.left > Math.max(...xs) ||
    way.bottom < Math.min(...ys) ||
    way.top > Math.max(...ys)
  ) {
    return [];
  }

  const visits: { from: number; to: number }[] = [];
  let from = isInside([points[1], points[2]], area) ? 0 : null;

  for (let i = STRIDE; i < points.length; i += STRIDE) {
    const before = i - STRIDE;

    // several sides may be crossed at once, near a corner
    for (const share of edgesCrossed(
      [points[before + 1], points[before + 2]],
      [points[i + 1], points[i + 2]],
      area,
    )) {
      const time = points[before] + (points[i] - points[before]) * share;

      if (from === null) {
        from = time;
      } else {
        visits.push({ from, to: time });
        from = null;
      }
    }
  }

  if (from !== null) {
    visits.push({ from, to: object.end_time - object.start_time });
  }

  const hits: Hit[] = [];

  for (const { from, to } of visits) {
    const time = object.start_time + from;
    // it may have been lost before the last place was noted
    const end = object.start_time + Math.max(from, to);
    const last = hits.at(-1);

    if (last?.end !== undefined && time - last.end < SHORT_ABSENCE) {
      last.end = end;
    } else {
      hits.push({ way, time, end });
    }
  }

  return hits;
}

export function isInside([x, y]: Place, area: Area): boolean {
  let isIn = false;

  for (let i = 0; i < area.length; i++) {
    const [x1, y1] = area[i];
    const [x2, y2] = area[(i + 1) % area.length];

    if (y1 > y !== y2 > y && x < x1 + ((y - y1) / (y2 - y1)) * (x2 - x1)) {
      isIn = !isIn;
    }
  }

  return isIn;
}

/** Find where a piece of a way crosses the sides of an area, as shares of the piece. */
function edgesCrossed(from: Place, to: Place, area: Area): number[] {
  const dx = to[0] - from[0];
  const dy = to[1] - from[1];
  const shares: number[] = [];

  for (let i = 0; i < area.length; i++) {
    const [x1, y1] = area[i];
    const [x2, y2] = area[(i + 1) % area.length];
    // where both ends of the side are, seen from the piece
    const a = dx * (y1 - from[1]) - dy * (x1 - from[0]);
    const b = dx * (y2 - from[1]) - dy * (x2 - from[0]);

    if (a > 0 === b > 0) {
      continue;
    }

    const at = a / (a - b);
    const x = x1 + (x2 - x1) * at - from[0];
    const y = y1 + (y2 - y1) * at - from[1];
    const share = Math.abs(dx) > Math.abs(dy) ? x / dx : dy !== 0 ? y / dy : -1;

    if (share >= 0 && share < 1) {
      shares.push(share);
    }
  }

  return shares.sort((a, b) => a - b);
}
