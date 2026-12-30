/** Cuts parts out of pictures and scales them, the same on every device. */

/** Four bytes for each pixel: red, green, blue, and one that doesn't matter. */
export type Pixels = {
  width: number;
  height: number;
  data: Uint8Array | Uint8ClampedArray;
};

/** A part of a picture, in pixels. */
export type Rectangle = {
  left: number;
  top: number;
  width: number;
  height: number;
};

/** Which pixels of a row or a column are in one of the new ones, and how much. */
type Share = { first: number; weights: number[] };

/**
 * Smaller ones are the average of all pixels that they cover, so nothing gets lost.
 * Larger ones are in between the two that are next to them.
 *
 * @param end The first pixel that doesn't belong to the part any more
 */
function findShares(start: number, end: number, count: number): Share[] {
  const step = (end - start) / count;

  return Array.from({ length: count }, (_, i) => {
    if (step <= 1) {
      const at = Math.max(
        start,
        Math.min(end - 1, start + (i + 0.5) * step - 0.5),
      );
      const first = Math.floor(at);
      const part = at - first;
      return { first, weights: part > 0 ? [1 - part, part] : [1] };
    }

    const from = start + i * step;
    const to = from + step;
    const first = Math.floor(from);
    const last = Math.min(end, Math.ceil(to)) - 1;
    const weights = Array.from(
      { length: last - first + 1 },
      (_, k) =>
        (Math.min(to, first + k + 1) - Math.max(from, first + k)) / step,
    );
    return { first, weights };
  });
}

/** Where a part starts and ends, in whole pixels that are in the picture. */
function findEnds(
  start: number,
  length: number,
  available: number,
): [start: number, end: number] {
  const first = Math.max(0, Math.min(available - 1, Math.round(start)));
  const end = Math.min(available, Math.round(start + length));
  return [first, Math.max(first + 1, end)];
}

/**
 * Scale a part of a picture for a model.
 *
 * @returns All red values from 0 to 255, then all green ones, and all blue ones
 */
export function scale(
  { width: rowLength, height: rowCount, data }: Pixels,
  { left, top, width, height }: Rectangle,
  newWidth: number,
  newHeight: number,
): Float32Array {
  const columns = findShares(...findEnds(left, width, rowLength), newWidth);
  const rows = findShares(...findEnds(top, height, rowCount), newHeight);
  const size = newWidth * newHeight;
  const scaled = new Float32Array(3 * size);
  const firstRow = rows[0].first;
  const lastRow = rows.reduce(
    (last, { first, weights }) => Math.max(last, first + weights.length),
    0,
  );
  // each row is made narrower once, although several of the new ones may need it
  const narrow = new Float32Array((lastRow - firstRow) * newWidth * 3);
  let at = 0;

  for (let y = firstRow; y < lastRow; y++) {
    const start = y * rowLength;

    for (const { first, weights } of columns) {
      let red = 0;
      let green = 0;
      let blue = 0;

      for (let k = 0; k < weights.length; k++) {
        const pixel = (start + first + k) * 4;
        red += weights[k] * data[pixel];
        green += weights[k] * data[pixel + 1];
        blue += weights[k] * data[pixel + 2];
      }

      narrow[at++] = red;
      narrow[at++] = green;
      narrow[at++] = blue;
    }
  }

  rows.forEach(({ first, weights }, y) => {
    for (let k = 0; k < weights.length; k++) {
      let from = (first - firstRow + k) * newWidth * 3;

      for (let to = y * newWidth; to < (y + 1) * newWidth; to++) {
        scaled[to] += weights[k] * narrow[from++];
        scaled[to + size] += weights[k] * narrow[from++];
        scaled[to + 2 * size] += weights[k] * narrow[from++];
      }
    }
  });

  return scaled;
}
