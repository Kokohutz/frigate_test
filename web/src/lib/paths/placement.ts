import { Area, Line } from "./hits";
import { Place, STRIDE, Way } from "./way";

/** How many cells the picture is split into to find the busiest place. */
const COLUMNS = 24;
const ROWS = 14;

/** The size of a new line or area, as a share of the picture's height. */
const LINE_LENGTH = 0.4;
const AREA_SIZE = 0.3;

/** How close to the edge of the picture a corner may be. */
const EDGE = 0.04;

/** At the edge of the picture, there has to be so much more, as a share. */
const EDGE_PENALTY = 0.3;

/** Where many ways lead through, there's no need to look at each of them. */
const MAX_WAYS = 2000;

/** A way that goes there and back has the same direction. */
type Spot = { place: Place; angle: number };

/**
 * Put a new line where most of them go through, straight across their way.
 *
 * @param aspect The width of the picture by its height
 */
export function placeLine(ways: Way[], aspect: number): Line {
  const { place, angle } = busiestSpot(ways, aspect);
  const x = (Math.cos(angle + Math.PI / 2) * LINE_LENGTH) / 2 / aspect;
  const y = (Math.sin(angle + Math.PI / 2) * LINE_LENGTH) / 2;
  // from left to right, or from top to bottom
  const sign =
    Math.abs(x * aspect) >= Math.abs(y) ? Math.sign(x) : Math.sign(y);

  return [
    keepInside([place[0] - x * sign, place[1] - y * sign]),
    keepInside([place[0] + x * sign, place[1] + y * sign]),
  ];
}

/** Put a new area where most of them go through. */
export function placeArea(ways: Way[], aspect: number): Area {
  const { place } = busiestSpot(ways, aspect);
  const x = AREA_SIZE / 2 / aspect;
  const y = AREA_SIZE / 2;

  return [
    [place[0] - x, place[1] - y],
    [place[0] + x, place[1] - y],
    [place[0] + x, place[1] + y],
    [place[0] - x, place[1] + y],
  ].map(([x, y]) => keepInside([x, y]));
}

function keepInside([x, y]: Place): Place {
  const keep = (value: number) =>
    Math.min(1 - EDGE, Math.max(EDGE, Math.round(value * 1000) / 1000));
  return [keep(x), keep(y)];
}

function busiestSpot(ways: Way[], aspect: number): Spot {
  const step = Math.ceil(ways.length / MAX_WAYS);
  // how much way there is in each cell, and where it leads
  const cells = Array.from({ length: COLUMNS * ROWS }, () => ({
    length: 0,
    cos: 0,
    sin: 0,
  }));

  for (let i = 0; i < ways.length; i += step) {
    const { points } = ways[i];

    for (let j = STRIDE; j < points.length; j += STRIDE) {
      const dx = (points[j + 1] - points[j + 1 - STRIDE]) * aspect;
      const dy = points[j + 2] - points[j + 2 - STRIDE];
      const length = Math.hypot(dx, dy);
      const cell =
        cells[
          Math.min(ROWS - 1, Math.floor(points[j + 2] * ROWS)) * COLUMNS +
            Math.min(COLUMNS - 1, Math.floor(points[j + 1] * COLUMNS))
        ];

      if (length > 0) {
        // with twice the angle, there and back are the same
        const angle = 2 * Math.atan2(dy, dx);
        cell.length += length;
        cell.cos += Math.cos(angle) * length;
        cell.sin += Math.sin(angle) * length;
      }
    }
  }

  let best = { score: 0, cos: 1, sin: 0, x: 0.5, y: 0.5 };

  // a line needs some room
  for (let row = 2; row < ROWS - 2; row++) {
    for (let column = 3; column < COLUMNS - 3; column++) {
      const x = (column + 0.5) / COLUMNS;
      const y = (row + 0.5) / ROWS;
      const sum = { length: 0, cos: 0, sin: 0 };

      // the cells around count as well, but less
      for (let i = -2; i <= 2; i++) {
        for (let j = -2; j <= 2; j++) {
          const cell = cells[(row + i) * COLUMNS + column + j];
          const weight = (3 - Math.abs(i)) * (3 - Math.abs(j));
          sum.length += cell.length * weight;
          sum.cos += cell.cos * weight;
          sum.sin += cell.sin * weight;
        }
      }

      // a single way is the same everywhere, so its middle is better
      const offset = 2 * Math.max(Math.abs(x - 0.5), Math.abs(y - 0.5));
      const score = sum.length * (1 - EDGE_PENALTY * offset);

      if (score > best.score) {
        best = { score, cos: sum.cos, sin: sum.sin, x, y };
      }
    }
  }

  return {
    place: [best.x, best.y],
    angle: Math.atan2(best.sin, best.cos) / 2,
  };
}
