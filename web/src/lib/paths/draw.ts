import { Kind, kindOf } from "./kinds";
import { Place, STRIDE, Way } from "./way";

/** Colors for lines on a darkened picture. */
export const LINE_COLORS: Record<Kind, string> = {
  people: "#338ced",
  vehicles: "#e76624",
  animals: "#00a888",
  others: "#a8adb5",
};

/** The lines grow wider, which tells where they lead. */
const RIBBON_START = 0.75;
const RIBBON_END = 3.5;
const MEAN_WIDTH = (RIBBON_START + RIBBON_END) / 2;

/** Lines get fainter once they cover more than this share of the picture. */
const FULL_INK = 0.25;
const MAX_ALPHA = 0.85;

/** The one that somebody points at. */
const MARKED_WIDTH = 4;
const RIM = 1.5;

/** Somebody who has only stood there is a dot. */
const DOT_RADIUS = 3;
const HEAD_RADIUS = 4.5;
const SHORT_WAY = 0.01;

export type Size = { width: number; height: number };

/** Draw some ways, up to a few hundred. */
export function drawWays(
  context: CanvasRenderingContext2D,
  ways: Way[],
  size: Size,
  alpha: number,
): void {
  context.globalAlpha = alpha;

  for (const way of ways) {
    context.fillStyle = LINE_COLORS[kindOf(way.object.label)];
    context.beginPath();

    if (isStanding(way)) {
      traceDot(context, [way.points[1], way.points[2]], size);
    } else {
      traceRibbon(context, way, size);
    }

    context.fill();
  }
}

/** Draw the ways of those who are still there, up to where they are now. */
export function drawHeads(
  context: CanvasRenderingContext2D,
  ways: Way[],
  size: Size,
): void {
  for (const way of ways) {
    context.fillStyle = LINE_COLORS[kindOf(way.object.label)];

    if (!isStanding(way)) {
      context.globalAlpha = MAX_ALPHA;
      context.beginPath();
      traceRibbon(context, way, size);
      context.fill();
    }

    const last = way.points.length - STRIDE;
    context.globalAlpha = 1;
    context.lineWidth = RIM;
    context.strokeStyle = "white";
    context.beginPath();
    traceDot(
      context,
      [way.points[last + 1], way.points[last + 2]],
      size,
      HEAD_RADIUS,
    );
    context.fill();
    context.stroke();
  }
}

/** Draw one way on top of all the others. */
export function drawWay(
  context: CanvasRenderingContext2D,
  way: Way,
  size: Size,
): void {
  const color = LINE_COLORS[kindOf(way.object.label)];
  const last = way.points.length - STRIDE;
  context.lineCap = "round";
  context.lineJoin = "round";

  // a dark rim sets it apart from lines of the same color
  for (const [style, width] of [
    ["rgba(0, 0, 0, 0.7)", MARKED_WIDTH + 2 * RIM],
    [color, MARKED_WIDTH],
  ] as const) {
    context.strokeStyle = style;
    context.lineWidth = width;
    context.beginPath();
    traceLine(context, way, size);
    context.stroke();
  }

  // a ring where it came from, and a dot where it was last
  context.lineWidth = RIM;
  context.strokeStyle = "white";
  context.fillStyle = color;

  for (const [point, radius] of [
    [0, DOT_RADIUS + 1],
    [last, DOT_RADIUS + 3],
  ]) {
    context.beginPath();
    traceDot(
      context,
      [way.points[point + 1], way.points[point + 2]],
      size,
      radius,
    );
    context.fill();
    context.stroke();
  }
}

function traceDot(
  context: CanvasRenderingContext2D,
  [x, y]: Place,
  { width, height }: Size,
  radius = DOT_RADIUS,
): void {
  context.arc(x * width, y * height, radius, 0, 2 * Math.PI);
}

export function isStanding({ left, right, top, bottom }: Way): boolean {
  return right - left < SHORT_WAY && bottom - top < SHORT_WAY;
}

/** The more ink there is, the thinner it has to be to tell anything. */
export function alphaFor(ways: Way[], { width, height }: Size): number {
  const length = ways.reduce((sum, way) => sum + way.length, 0);
  const ink = (length * MEAN_WIDTH) / Math.sqrt(width * height);
  return MAX_ALPHA / Math.max(1, ink / FULL_INK);
}

function traceLine(
  context: CanvasRenderingContext2D,
  { points }: Way,
  { width, height }: Size,
): void {
  for (let i = 0; i < points.length; i += STRIDE) {
    const x = points[i + 1] * width;
    const y = points[i + 2] * height;

    if (i === 0) {
      context.moveTo(x, y);
    } else {
      context.lineTo(x, y);
    }
  }
}

/** A line that grows wider from the start to the end. */
function traceRibbon(
  context: CanvasRenderingContext2D,
  { points }: Way,
  { width, height }: Size,
): void {
  const count = points.length / STRIDE;
  const back: [number, number][] = [];
  let normal = [0, 0];

  for (let i = 0; i < count; i++) {
    const x = points[i * STRIDE + 1] * width;
    const y = points[i * STRIDE + 2] * height;
    const last = Math.max(0, i - 1) * STRIDE;
    const next = Math.min(count - 1, i + 1) * STRIDE;
    const dx = (points[next + 1] - points[last + 1]) * width;
    const dy = (points[next + 2] - points[last + 2]) * height;
    const length = Math.hypot(dx, dy);

    if (length > 0) {
      normal = [-dy / length, dx / length];
    }

    const radius =
      (RIBBON_START + ((RIBBON_END - RIBBON_START) * i) / (count - 1)) / 2;
    context.lineTo(x + normal[0] * radius, y + normal[1] * radius);
    back.push([x - normal[0] * radius, y - normal[1] * radius]);
  }

  for (const [x, y] of back.reverse()) {
    context.lineTo(x, y);
  }

  context.closePath();
}

/**
 * Find the way at a place in the picture, for example under the pointer.
 *
 * @param reach How far away it may be, in pixels
 */
export function wayNear(
  ways: Way[],
  [x, y]: Place,
  { width, height }: Size,
  reach: number,
): Way | null {
  let nearest: Way | null = null;
  let distance = reach;

  for (const way of ways) {
    const reachX = distance / width;
    const reachY = distance / height;

    if (
      x < way.left - reachX ||
      x > way.right + reachX ||
      y < way.top - reachY ||
      y > way.bottom + reachY
    ) {
      continue;
    }

    const { points } = way;
    // both ends of a piece, seen from the place
    let x1 = (points[1] - x) * width;
    let y1 = (points[2] - y) * height;

    for (let i = 0; i < points.length; i += STRIDE) {
      const x2 = (points[i + 1] - x) * width;
      const y2 = (points[i + 2] - y) * height;

      // hardly any piece is close enough, and there are a lot of them
      if (
        (x1 < distance || x2 < distance) &&
        (x1 > -distance || x2 > -distance) &&
        (y1 < distance || y2 < distance) &&
        (y1 > -distance || y2 > -distance)
      ) {
        const between = distanceOf(x1, y1, x2, y2);

        if (between < distance) {
          distance = between;
          nearest = way;
        }
      }

      x1 = x2;
      y1 = y2;
    }
  }

  return nearest;
}

/** How far a piece of a line is away from where its ends are seen from. */
function distanceOf(x1: number, y1: number, x2: number, y2: number): number {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const square = dx * dx + dy * dy;
  const share =
    square > 0 ? Math.min(1, Math.max(0, -(x1 * dx + y1 * dy) / square)) : 0;
  return Math.hypot(x1 + dx * share, y1 + dy * share);
}
