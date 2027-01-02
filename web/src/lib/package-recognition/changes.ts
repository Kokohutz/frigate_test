/**
 * Finds places that have changed between two times, whatever moves there, and whatever the
 * light does.
 *
 * Modal does the same with the same limits, see frigate/modal_gpu/parcels.py. Why they are
 * as they are is written there. The same pictures are used to test both.
 */
import type { Box } from "@/lib/browser-detection/boxes";

/** So wide are the pictures that are compared. All other sizes are for that. */
export const WIDTH = 640;
export const MIN_PICTURES = 3;

const MAX_UNREST = 14;

const LIGHT_AREA = 61;
const LIGHT_OFFSET = 8;
const STRUCTURE_AREA = 9;
const STRUCTURE_OFFSET = 60;
const MAX_STRUCTURE = 0.5;
const COLOR_AREA = 5;
const MIN_COLOR = 12;
const MIN_COLOR_ALONE = 36;
/** How far a little blur reaches, and how strong it is. */
const BLUR = 4;
const BLUR_WIDTH = 1;

const GAP = 7;
const MIN_THICKNESS = 3;
const MIN_PIXELS = 60;
const MIN_SIZE = 0.12;
const MAX_SIZE = 0.65;
const RING = 0.35;
const MIN_RING = 6;
const MIN_CALM = 0.75;
const MIN_KNOWN = 0.8;

const GROW = 1.5;
const MIN_CROP = 48;
const GRAY = 127;

const MAX_PLACES = 12;

const COLORS = 3;

/** All red values, then all green ones, and all blue ones, from 0 to 255. */
export type Planes = { width: number; height: number; data: ArrayLike<number> };

/** What a place looks like without what moves there, and where that's known for sure. */
export type Steady = Planes & { data: Float32Array; known: Uint8Array };

/** A part of a picture, in pixels. The right and the lower ones don't belong to it. */
export type Place = [left: number, top: number, right: number, bottom: number];

/** Sorts the first ones right there, which is the fastest for only a few. */
function sort(values: Float32Array, count: number): void {
  for (let i = 1; i < count; i++) {
    const value = values[i];
    let k = i;

    for (; k > 0 && values[k - 1] > value; k--) {
      values[k] = values[k - 1];
    }

    values[k] = value;
  }
}

function median(values: Float32Array, count: number): number {
  sort(values, count);
  const half = count >> 1;
  return count % 2 === 1 ? values[half] : (values[half - 1] + values[half]) / 2;
}

/** @param pictures Several ones, all of the same size */
export function steady(pictures: Planes[]): Steady {
  const [{ width, height }] = pictures;
  const size = width * height;
  const count = pictures.length;
  const data = new Float32Array(COLORS * size);
  const known = new Uint8Array(size);
  const values = new Float32Array(count);
  const unrest = new Float32Array(count);

  for (let i = 0; i < size; i++) {
    unrest.fill(0);

    for (let at = i; at < COLORS * size; at += size) {
      for (let k = 0; k < count; k++) {
        values[k] = pictures[k].data[at];
      }

      const middle = median(values, count);
      data[at] = middle;

      for (let k = 0; k < count; k++) {
        const difference = Math.abs(pictures[k].data[at] - middle);
        unrest[k] = Math.max(unrest[k], difference);
      }
    }

    known[i] = median(unrest, count) <= MAX_UNREST ? 1 : 0;
  }

  return { width, height, data, known };
}

/** Beyond the edge, pictures go on like in a mirror. */
function mirrored(at: number, count: number): number {
  const last = count - 1;

  if (last === 0) {
    return 0;
  }

  const place = Math.abs(at) % (2 * last);
  return place > last ? 2 * last - place : place;
}

/** Goes over rows, and then over columns. Each pass turns the picture on its side. */
function twice(
  values: ArrayLike<number>,
  width: number,
  height: number,
  pass: (from: Float64Array, to: Float64Array, count: number) => void,
): Float32Array {
  const turned = new Float64Array(width * height);
  const row = new Float64Array(width);
  const doneRow = new Float64Array(width);

  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      row[x] = values[y * width + x];
    }

    pass(row, doneRow, width);

    for (let x = 0; x < width; x++) {
      turned[x * height + y] = doneRow[x];
    }
  }

  const done = new Float32Array(width * height);
  const doneColumn = new Float64Array(height);

  for (let x = 0; x < width; x++) {
    pass(turned.subarray(x * height, (x + 1) * height), doneColumn, height);

    for (let y = 0; y < height; y++) {
      done[y * width + x] = doneColumn[y];
    }
  }

  return done;
}

/** Get the mean of a square around each pixel. */
function average(
  values: ArrayLike<number>,
  width: number,
  height: number,
  side: number,
): Float32Array {
  const reach = (side - 1) / 2;

  return twice(values, width, height, (from, to, count) => {
    let sum = 0;

    for (let k = -reach; k <= reach; k++) {
      sum += from[mirrored(k, count)];
    }

    for (let i = 0; i < count; i++) {
      to[i] = sum / side;
      sum +=
        from[mirrored(i + reach + 1, count)] - from[mirrored(i - reach, count)];
    }
  });
}

const blurWeights = (() => {
  const weights = Array.from({ length: BLUR + 1 }, (_, i) =>
    Math.exp(-(i * i) / (2 * BLUR_WIDTH * BLUR_WIDTH)),
  );
  const sum = weights.reduce((sum, weight, i) => sum + weight * (i ? 2 : 1), 0);
  return weights.map((weight) => weight / sum);
})();

function blur(
  values: ArrayLike<number>,
  width: number,
  height: number,
): Float32Array {
  return twice(values, width, height, (from, to, count) => {
    for (let i = 0; i < count; i++) {
      let sum = blurWeights[0] * from[i];

      for (let k = 1; k <= BLUR; k++) {
        const isInside = i >= k && i + k < count;
        sum +=
          blurWeights[k] *
          (isInside
            ? from[i - k] + from[i + k]
            : from[mirrored(i - k, count)] + from[mirrored(i + k, count)]);
      }

      to[i] = sum;
    }
  });
}

/** How bright each pixel is. */
function findLight(data: ArrayLike<number>, size: number): Float32Array {
  return Float32Array.from(
    { length: size },
    (_, i) => (data[i] + data[i + size] + data[i + 2 * size]) / COLORS,
  );
}

/** Where both of them are known. */
export function knownInBoth(before: Steady, after: Steady): Uint8Array {
  return before.known.map((isKnown, i) => isKnown & after.known[i]);
}

/** Tell where something else is than before, whatever the light does. */
export function findChanged(
  before: Steady,
  after: Steady,
  known: Uint8Array,
): Uint8Array {
  const { width, height } = before;
  const size = width * height;
  const mean = (values: ArrayLike<number>, side: number) =>
    average(values, width, height, side);

  const hidden = ({ data }: Steady) =>
    data.map((value, i) => value * known[i % size]);
  const [old, recent] = [hidden(before), hidden(after)];
  const share = mean(known, LIGHT_AREA);
  const [oldLight, newLight] = [old, recent].map((data) =>
    mean(findLight(data, size), LIGHT_AREA).map(
      (light, i) => light / Math.max(share[i], 1e-3) + LIGHT_OFFSET,
    ),
  );
  const evened = recent.map(
    (value, i) => (value * oldLight[i % size]) / newLight[i % size],
  );

  const difference = new Float32Array(size);
  const one = new Float32Array(size);
  const other = new Float32Array(size);

  for (let color = 0; color < COLORS; color++) {
    const [a, b] = [old, evened].map((data) =>
      blur(data.subarray(color * size, (color + 1) * size), width, height),
    );

    for (let i = 0; i < size; i++) {
      difference[i] = Math.max(difference[i], Math.abs(a[i] - b[i]));
      one[i] += a[i] / COLORS;
      other[i] += b[i] / COLORS;
    }
  }

  const color = mean(difference, COLOR_AREA);
  const oneMean = mean(one, STRUCTURE_AREA);
  const otherMean = mean(other, STRUCTURE_AREA);
  const squares = mean(
    one.map((value, i) => value * value + other[i] * other[i]),
    STRUCTURE_AREA,
  );
  const products = mean(
    one.map((value, i) => value * other[i]),
    STRUCTURE_AREA,
  );

  return known.map((isKnown, i) => {
    const variance = squares[i] - oneMean[i] ** 2 - otherMean[i] ** 2;
    const common = products[i] - oneMean[i] * otherMean[i];
    const structure =
      (2 * common + STRUCTURE_OFFSET) / (variance + STRUCTURE_OFFSET);
    const isOther = structure < MAX_STRUCTURE && color[i] > MIN_COLOR;
    return isKnown && (isOther || color[i] > MIN_COLOR_ALONE) ? 1 : 0;
  });
}

/**
 * Make spots larger or smaller. What's outside of the picture doesn't count.
 *
 * @param value Every pixel becomes this that has one like it in the square around it
 */
function spread(
  spots: ArrayLike<number>,
  width: number,
  height: number,
  side: number,
  value: 0 | 1,
): Float32Array {
  const reach = (side - 1) / 2;

  return twice(spots, width, height, (from, to, count) => {
    let last = -Infinity;

    for (let i = 0; i < Math.min(reach, count); i++) {
      last = from[i] === value ? i : last;
    }

    for (let i = 0; i < count; i++) {
      if (i + reach < count && from[i + reach] === value) {
        last = i + reach;
      }

      to[i] = i - last <= reach ? value : 1 - value;
    }
  });
}

type Spot = { place: Place; pixels: number };

/** Find pixels that touch each other, also at a corner. */
function findSpots(
  spots: ArrayLike<number>,
  width: number,
  height: number,
): Spot[] {
  const isOpen = Uint8Array.from(spots);
  const found: Spot[] = [];
  const next: number[] = [];

  for (let start = 0; start < isOpen.length; start++) {
    if (!isOpen[start]) {
      continue;
    }

    const place: Place = [width, height, 0, 0];
    let pixels = 0;
    isOpen[start] = 0;
    next.push(start);

    while (next.length > 0) {
      const at = next.pop()!;
      const x = at % width;
      const y = (at - x) / width;
      pixels++;
      place[0] = Math.min(place[0], x);
      place[1] = Math.min(place[1], y);
      place[2] = Math.max(place[2], x + 1);
      place[3] = Math.max(place[3], y + 1);

      for (let v = Math.max(0, y - 1); v <= Math.min(height - 1, y + 1); v++) {
        for (let u = Math.max(0, x - 1); u <= Math.min(width - 1, x + 1); u++) {
          const neighbor = v * width + u;

          if (isOpen[neighbor]) {
            isOpen[neighbor] = 0;
            next.push(neighbor);
          }
        }
      }
    }

    found.push({ place, pixels });
  }

  return found;
}

/**
 * Find what somebody could have left or taken.
 *
 * @param changed Where something else is than before
 * @param known Where both pictures are reliable
 * @param areas Where somebody could reach to
 * @param tall How high somebody is, as a share of the picture's height
 * @returns The largest ones first
 */
export function findPlaces(
  changed: Uint8Array,
  known: Uint8Array,
  [width, height]: [number, number],
  areas: Box[],
  tall: number,
): Place[] {
  const near = new Uint8Array(changed.length);

  for (const [left, top, right, bottom] of areas) {
    const end = Math.min(width, Math.trunc(right * width) + 1);

    for (
      let y = Math.trunc(top * height);
      y < Math.min(height, Math.trunc(bottom * height) + 1);
      y++
    ) {
      near.fill(1, y * width + Math.trunc(left * width), y * width + end);
    }
  }

  let spots: ArrayLike<number> = changed.map((value, i) => value & near[i]);

  for (const [side, value] of [
    [GAP, 1],
    [GAP, 0],
    [MIN_THICKNESS, 0],
    [MIN_THICKNESS, 1],
  ] as const) {
    spots = spread(spots, width, height, side, value);
  }

  const size = tall * height;
  const calm = known.map((isKnown, i) => isKnown & (1 - changed[i]));
  const count = (
    values: Uint8Array,
    [left, top, right, bottom]: Place,
  ): number => {
    let sum = 0;

    for (let y = top; y < bottom; y++) {
      for (let x = left; x < right; x++) {
        sum += values[y * width + x];
      }
    }

    return sum;
  };
  const area = ([left, top, right, bottom]: Place) =>
    (right - left) * (bottom - top);

  /** Whether a place is visible, and almost nothing around it has changed. */
  const isAlone = (place: Place): boolean => {
    const [left, top, right, bottom] = place;
    const ring = Math.max(
      MIN_RING,
      Math.trunc(RING * Math.max(right - left, bottom - top)),
    );
    const wide: Place = [
      Math.max(0, left - ring),
      Math.max(0, top - ring),
      Math.min(width, right + ring),
      Math.min(height, bottom + ring),
    ];
    const pixels = area(wide) - area(place);
    return (
      count(known, place) >= MIN_KNOWN * area(place) &&
      pixels > 0 &&
      count(calm, wide) - count(calm, place) >= MIN_CALM * pixels
    );
  };

  return findSpots(spots, width, height)
    .sort((a, b) => b.pixels - a.pixels)
    .filter(
      ({ place, pixels }) =>
        pixels >= Math.max(MIN_PIXELS, (MIN_SIZE * size) ** 2) &&
        area(place) < MAX_SIZE * size ** 2 &&
        isAlone(place),
    )
    .slice(0, MAX_PLACES)
    .map(({ place }) => place);
}

/** Get the left and upper side of a square around a place, and its size. */
export function findSquare([left, top, right, bottom]: Place): [
  left: number,
  top: number,
  side: number,
] {
  const size = Math.max((right - left) * GROW, (bottom - top) * GROW, MIN_CROP);
  return [
    Math.round((left + right - size) / 2),
    Math.round((top + bottom - size) / 2),
    Math.round(size),
  ];
}

/** Cut a square out around a place. What's outside of the picture is gray. */
export function cutOut(
  { width, height, data }: Planes,
  place: Place,
): Planes & { data: Uint8ClampedArray } {
  const [left, top, side] = findSquare(place);
  const square = new Uint8ClampedArray(COLORS * side * side).fill(GRAY);

  for (let color = 0; color < COLORS; color++) {
    for (let y = Math.max(0, -top); y < Math.min(side, height - top); y++) {
      for (let x = Math.max(0, -left); x < Math.min(side, width - left); x++) {
        square[(color * side + y) * side + x] =
          data[(color * height + top + y) * width + left + x];
      }
    }
  }

  return { width: side, height: side, data: square };
}
