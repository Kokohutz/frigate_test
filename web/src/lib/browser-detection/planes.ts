/**
 * Makes small pictures straight from the memory of a video.
 *
 * It holds the brightness of every pixel, and the colors at half the size. Only what the
 * small picture needs has to be converted to red, green and blue.
 */
import { Box } from "./boxes";
import { Size } from "./sizes";

/** How many pixels per direction are enough for the average that a small one is. */
const MAX_SAMPLES = 4;
/** Colors are less sharp than the brightness, so they need fewer. */
const MAX_COLOR_SAMPLES = 2;

/** Share of red and blue in the brightness, for the ways to store colors in videos. */
const COLOR_SHARES: Partial<Record<VideoMatrixCoefficients, [number, number]>> =
  {
    bt709: [0.2126, 0.0722],
    smpte170m: [0.299, 0.114],
    bt470bg: [0.299, 0.114],
  };
/** Smaller videos that don't tell are in the colors of old television. */
const HD_HEIGHT = 720;

/** Where everything is in the memory of a video. */
export type Planes = {
  data: Uint8Array;
  width: number;
  height: number;
  brightness: PlaneLayout;
  blue: PlaneLayout;
  red: PlaneLayout;
  /** From one color to the next in the same row. */
  colorStep: number;
  convert: Conversion;
};

type Conversion = {
  black: number;
  brightness: number;
  redFromRed: number;
  greenFromBlue: number;
  greenFromRed: number;
  blueFromBlue: number;
};

/** How to get red, green and blue out of the colors of a video. */
export function conversionFor(
  { matrix, fullRange }: Partial<VideoColorSpaceInit>,
  height: number,
): Conversion {
  const known = matrix ?? (height < HD_HEIGHT ? "smpte170m" : "bt709");
  const [red, blue] = COLOR_SHARES[known] ?? COLOR_SHARES.bt709!;
  const green = 1 - red - blue;
  // videos usually leave out the darkest and the brightest values
  const [black, brightness, color] = fullRange
    ? [0, 1, 1]
    : [16, 255 / 219, 255 / 224];

  return {
    black,
    brightness,
    redFromRed: 2 * (1 - red) * color,
    greenFromBlue: (-2 * blue * (1 - blue) * color) / green,
    greenFromRed: (-2 * red * (1 - red) * color) / green,
    blueFromBlue: 2 * (1 - blue) * color,
  };
}

/** Which pixels of a row or a column make up each of the small ones. */
function pick(
  start: number,
  length: number,
  size: number,
  count: number,
  limit: number,
): Int32Array {
  const step = length / (count * size);
  return Int32Array.from({ length: count * size }, (_, i) =>
    Math.min(limit - 1, Math.floor(start + (i + 0.5) * step)),
  );
}

function samplesFor(length: number, size: number, limit: number): number {
  return Math.min(limit, Math.max(1, Math.round(length / size)));
}

/**
 * Scale a part of a picture down.
 *
 * @param size The size that it should have
 * @param room The size of the result, which may be larger
 * @returns Red, green and blue from -128 to 127 for each pixel
 */
export function scalePlanes(
  planes: Planes,
  [left, top, right, bottom]: Box,
  { width, height }: Size,
  room: Size,
): Int8Array {
  const { data, brightness, blue, red, colorStep, convert } = planes;
  const across = planes.width * (right - left);
  const down = planes.height * (bottom - top);
  const columnCount = samplesFor(across, width, MAX_SAMPLES);
  const rowCount = samplesFor(down, height, MAX_SAMPLES);
  const colorColumnCount = samplesFor(across / 2, width, MAX_COLOR_SAMPLES);
  const colorRowCount = samplesFor(down / 2, height, MAX_COLOR_SAMPLES);
  const columns = pick(
    planes.width * left,
    across,
    width,
    columnCount,
    planes.width,
  );
  const rows = pick(planes.height * top, down, height, rowCount, planes.height);
  const colorWidth = Math.ceil(planes.width / 2);
  const colorHeight = Math.ceil(planes.height / 2);
  const colorColumns = pick(
    (planes.width * left) / 2,
    across / 2,
    width,
    colorColumnCount,
    colorWidth,
  ).map((column) => column * colorStep);
  const colorRows = pick(
    (planes.height * top) / 2,
    down / 2,
    height,
    colorRowCount,
    colorHeight,
  );
  const share = convert.brightness / (columnCount * rowCount);
  const black = convert.black * convert.brightness;
  const colorShare = 1 / (colorColumnCount * colorRowCount);
  const sums = new Uint16Array(width);
  const blueSums = new Uint16Array(width);
  const redSums = new Uint16Array(width);
  const count = room.width * room.height * 3;
  // whatever is written here becomes a whole number from 0 to 255 by itself
  const pixels = new Uint8ClampedArray(Math.ceil(count / 4) * 4);

  for (let y = 0; y < height; y++) {
    sums.fill(0);
    blueSums.fill(0);
    redSums.fill(0);

    for (let i = y * rowCount; i < (y + 1) * rowCount; i++) {
      add(sums, data, brightness, rows[i], columns, columnCount);
    }

    for (let i = y * colorRowCount; i < (y + 1) * colorRowCount; i++) {
      const row = colorRows[i];
      add(blueSums, data, blue, row, colorColumns, colorColumnCount);
      add(redSums, data, red, row, colorColumns, colorColumnCount);
    }

    for (let x = 0, to = y * room.width * 3; x < width; x++, to += 3) {
      const light = sums[x] * share - black;
      const u = blueSums[x] * colorShare - 128;
      const v = redSums[x] * colorShare - 128;
      pixels[to] = light + convert.redFromRed * v;
      pixels[to + 1] =
        light + convert.greenFromBlue * u + convert.greenFromRed * v;
      pixels[to + 2] = light + convert.blueFromBlue * u;
    }
  }

  // The model wants -128 to 127. That's the same with the highest bit turned around,
  // which can be done for four numbers at once
  const words = new Uint32Array(pixels.buffer);

  for (let i = 0; i < words.length; i++) {
    words[i] ^= 0x80808080;
  }

  return new Int8Array(pixels.buffer, 0, count);
}

/**
 * Add some pixels of a row to those of the rows before.
 *
 * This is where most of the time goes, and a loop for so few pixels would take twice as
 * long as adding them up at once.
 */
function add(
  sums: Uint16Array,
  data: Uint8Array,
  { offset, stride }: PlaneLayout,
  row: number,
  columns: Int32Array,
  count: number,
): void {
  const start = offset + row * stride;
  const width = sums.length;

  if (count === 1) {
    for (let x = 0; x < width; x++) {
      sums[x] += data[start + columns[x]];
    }
  } else if (count === 2) {
    for (let x = 0, i = 0; x < width; x++, i += 2) {
      sums[x] += data[start + columns[i]] + data[start + columns[i + 1]];
    }
  } else if (count === 3) {
    for (let x = 0, i = 0; x < width; x++, i += 3) {
      sums[x] +=
        data[start + columns[i]] +
        data[start + columns[i + 1]] +
        data[start + columns[i + 2]];
    }
  } else {
    for (let x = 0, i = 0; x < width; x++, i += 4) {
      sums[x] +=
        data[start + columns[i]] +
        data[start + columns[i + 1]] +
        data[start + columns[i + 2]] +
        data[start + columns[i + 3]];
    }
  }
}
