import { Line, Side } from "./hits";

/** Where an arrow points to, clockwise from the right. */
export const COMPASS = [
  "right",
  "downRight",
  "down",
  "downLeft",
  "left",
  "upLeft",
  "up",
  "upRight",
] as const;

export type CompassPoint = (typeof COMPASS)[number];

/**
 * Tell which way leads straight across the line, to one of its sides.
 *
 * @param aspect The width of the picture by its height
 * @returns The angle in radians, clockwise from the right
 */
export function angleTo(side: Side, [from, to]: Line, aspect: number): number {
  const dx = (to[0] - from[0]) * aspect;
  const dy = to[1] - from[1];
  return side === "left" ? Math.atan2(-dx, dy) : Math.atan2(dx, -dy);
}

export function compassPoint(angle: number): CompassPoint {
  const index = Math.round(angle / (Math.PI / 4));
  return COMPASS[(index + COMPASS.length) % COMPASS.length];
}
