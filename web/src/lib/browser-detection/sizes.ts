/** Decides in which sizes the CPU looks at a picture. */
import { combineScales, Detection } from "./boxes";
import { MAX_OVERLAP, SIDE_STEP } from "./decode";

/**
 * The longest sides to look at a picture in, from cheap to thorough.
 *
 * One size isn't enough: objects that fill the picture are only recognized in a
 * small version of it, and those far away only in a large one.
 */
const LEVELS = [[320], [480], [640, 320], [960, 320], [960, 480]];

/**
 * How closely the server expects recordings to be looked at, which decides about the
 * parts that it wants to have looked at separately.
 */
const THOROUGH_LEVEL = [640, 320];

/**
 * The model was made for pictures of 320 pixels. In larger ones, it's wrong about most
 * objects that are larger than this, so they are left to the next smaller size.
 */
const MAX_OBJECT_SIDE = 240;

/**
 * What is smaller than this is left to the larger size. In the next smaller one, it's so
 * tiny that a traffic cone looks like a person.
 */
const MIN_OBJECT_SIDE = 140;

const MIN_SIDE = 96;

/** The model finds more of those far away if a close-up is enlarged, up to this size. */
const MAX_ENLARGED = 2;

/**
 * The server's pictures are small and come in dozens of sizes. A black border makes
 * those a few, which doesn't matter to the model.
 */
const SMALL_PICTURE = 320;
const ROOM_STEP = 64;
const MIN_ROOM = 128;

export type Size = { width: number; height: number };

function scaled(
  { width, height }: Size,
  longSide: number,
  maxScale: number,
): Size {
  const scale = Math.min(maxScale, longSide / Math.max(width, height));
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
 * @param isCloseUp It's only a part of a picture, in which everything may be small
 */
export function chooseSizes(
  picture: Size,
  pace: number,
  budget: number | null,
  isCloseUp = false,
): Size[] {
  // there's nothing more to see in a whole picture that is larger than the original
  const maxScale = isCloseUp ? MAX_ENLARGED : 1;
  let best: Size[] = [];

  for (const level of budget === null ? [THOROUGH_LEVEL] : LEVELS) {
    const sizes = level
      .map((longSide) => scaled(picture, longSide, maxScale))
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

/**
 * Combine what was found in one picture.
 *
 * @param found For each of the sizes, which go from large to small
 */
export function combineSizes(found: Detection[][], sizes: Size[]): Detection[] {
  const longSide = ({ box }: Detection, { width, height }: Size) =>
    Math.max((box[2] - box[0]) * width, (box[3] - box[1]) * height);

  return found
    .map((detections, i) =>
      detections.filter(
        (detection) =>
          (i === 0 || longSide(detection, sizes[i - 1]) >= MIN_OBJECT_SIDE) &&
          (i === sizes.length - 1 ||
            longSide(detection, sizes[i]) <= MAX_OBJECT_SIDE),
      ),
    )
    .reduce((fine, coarse) => combineScales(fine, coarse, MAX_OVERLAP));
}
