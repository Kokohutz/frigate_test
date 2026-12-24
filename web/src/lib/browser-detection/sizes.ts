/** Decides in which sizes the CPU looks at a picture. */
import { Detection } from "./boxes";
import { SIDE_STEP } from "./decode";

/**
 * The longest sides to look at a picture in, from cheap to thorough.
 *
 * One size isn't enough: objects that fill the picture are only recognized in a
 * small version of it, and those far away only in a large one.
 */
const LEVELS = [[320], [640, 320], [960, 320], [960, 480]];

/**
 * How closely the server expects recordings to be looked at, which decides about the
 * parts that it wants to have looked at separately.
 */
const THOROUGH_LEVEL = [640, 320];

const MIN_SIDE = 96;

/**
 * The server's pictures are small and come in dozens of sizes. A black border makes
 * those a few, which doesn't matter to the model.
 */
const SMALL_PICTURE = 320;
const ROOM_STEP = 64;
const MIN_ROOM = 128;

export type Size = { width: number; height: number };

function scaled({ width, height }: Size, longSide: number): Size {
  // there's nothing to see in a picture that is larger than the original
  const scale = Math.min(1, longSide / Math.max(width, height));
  const round = (side: number) =>
    Math.max(MIN_SIDE, Math.round((side * scale) / SIDE_STEP) * SIDE_STEP);

  return { width: round(width), height: round(height) };
}

/** The size of the model's input for a picture. */
export function roomFor(picture: Size): Size {
  if (Math.max(picture.width, picture.height) > SMALL_PICTURE) {
    return picture;
  }

  const round = (side: number) =>
    Math.max(MIN_ROOM, Math.ceil(side / ROOM_STEP) * ROOM_STEP);

  return { width: round(picture.width), height: round(picture.height) };
}

/** Translate boxes in the model's input to boxes in the picture. */
export function withoutBorder(
  detections: Detection[],
  room: Size,
  picture: Size,
): Detection[] {
  const x = room.width / picture.width;
  const y = room.height / picture.height;

  return detections
    .filter(({ box: [left, top] }) => left * x < 1 && top * y < 1)
    .map(({ box: [left, top, right, bottom], ...detection }) => ({
      ...detection,
      box: [left * x, top * y, Math.min(1, right * x), Math.min(1, bottom * y)],
    }));
}

/**
 * The most thorough way to look at a picture within a time limit.
 *
 * @param pace Milliseconds per pixel
 * @param budget Milliseconds, null if there's time for a thorough look
 */
export function chooseSizes(
  picture: Size,
  pace: number,
  budget: number | null,
): Size[] {
  let best: Size[] = [];

  for (const level of budget === null ? [THOROUGH_LEVEL] : LEVELS) {
    const sizes = level
      .map((longSide) => scaled(picture, longSide))
      .filter(
        (size, i, all) =>
          i === 0 ||
          size.width !== all[i - 1].width ||
          size.height !== all[i - 1].height,
      );
    const pixels = sizes.reduce(
      (sum, size) => sum + size.width * size.height,
      0,
    );

    if (best.length === 0 || pixels * pace <= (budget ?? 0)) {
      best = sizes;
    }
  }

  return best;
}
