/** Finds the license plate of a vehicle in the pixels around it, and reads it. */
import { Pixels, Rectangle, scale } from "@/lib/people-recognition/pixels";

/** What the models answer. */
export type PlateReaders = {
  finder: { width: number; height: number };
  reader: { width: number; height: number; margin: number };
  /**
   * @param picture All red values from 0 to 1, then all green ones, and all blue ones
   * @returns How sure each find is, and where it is: center, width and height, as shares
   */
  find(picture: Float32Array): Promise<{
    scores: Float32Array;
    boxes: Float32Array;
  }>;
  /**
   * @param picture Red, green and blue of each pixel
   * @returns How likely each character is at each place, from 0 to 1
   */
  read(picture: Uint8Array): Promise<Float32Array>;
};

/** The finder gets to see this much around a vehicle, as a share of its size. */
const MARGIN = 0.03;
const MIN_SCORE = 0.3;
/** Nothing can be read on those that are narrower, in pixels. */
const MIN_PLATE_WIDTH = 30;

function isIn({ left, top, width, height }: Rectangle, x: number, y: number) {
  return x >= left && x <= left + width && y >= top && y <= top + height;
}

/**
 * Tell whether a plate belongs to a vehicle. Where several are behind each other, it can
 * only be that of the closest one, whose wheels are the farthest down.
 */
export function belongsTo(
  plate: Rectangle,
  vehicle: Rectangle,
  everything: Rectangle[],
): boolean {
  const x = plate.left + plate.width / 2;
  const y = plate.top + plate.height / 2;
  const bottom = vehicle.top + vehicle.height;

  return (
    isIn(vehicle, x, y) &&
    everything.every(
      (other) => !isIn(other, x, y) || other.top + other.height <= bottom,
    )
  );
}

function enlarge(
  { left, top, width, height }: Rectangle,
  margin: number,
): Rectangle {
  return {
    left: left - width * margin,
    top: top - height * margin,
    width: width * (1 + 2 * margin),
    height: height * (1 + 2 * margin),
  };
}

/** The part of a rectangle that is in a picture. */
function clip(
  { left, top, width, height }: Rectangle,
  picture: { width: number; height: number },
): Rectangle {
  const x = Math.max(0, left);
  const y = Math.max(0, top);
  return {
    left: x,
    top: y,
    width: Math.min(picture.width, left + width) - x,
    height: Math.min(picture.height, top + height) - y,
  };
}

/** Which part of a picture has to be seen to read the plate of a vehicle. */
export function findVehicleArea(
  vehicle: Rectangle,
  picture: { width: number; height: number },
): Rectangle {
  return clip(enlarge(vehicle, MARGIN), picture);
}

/**
 * Find the plate of a vehicle.
 *
 * @param pixels Only the area around it
 * @param vehicle Where it is in there
 * @param everything Where vehicles are in there, whether that includes this one or not
 */
async function findPlate(
  pixels: Pixels,
  vehicle: Rectangle,
  everything: Rectangle[],
  { finder, find }: PlateReaders,
): Promise<Rectangle | null> {
  const whole = { left: 0, top: 0, width: pixels.width, height: pixels.height };
  const picture = scale(pixels, whole, finder.width, finder.height);
  const { scores, boxes } = await find(picture.map((value) => value / 255));
  let best: { score: number; place: Rectangle } | null = null;

  scores.forEach((score, i) => {
    if (score < Math.max(MIN_SCORE, best?.score ?? 0)) {
      return;
    }

    const [x, y, width, height] = boxes.subarray(4 * i, 4 * i + 4);
    const place = clip(
      {
        left: (x - width / 2) * pixels.width,
        top: (y - height / 2) * pixels.height,
        width: width * pixels.width,
        height: height * pixels.height,
      },
      pixels,
    );

    if (belongsTo(place, vehicle, everything)) {
      best = { score, place };
    }
  });

  return (best as { place: Rectangle } | null)?.place ?? null;
}

/**
 * Read the plate of a vehicle.
 *
 * @param enlarged How many of these pixels there are for one of the camera
 * @returns Null if it has none that can be seen, or if that's too small. What is read
 *   includes a little around the plate
 */
export async function readPlate(
  pixels: Pixels,
  vehicle: Rectangle,
  everything: Rectangle[],
  models: PlateReaders,
  enlarged = 1,
): Promise<{ shares: Uint8Array; width: number; area: Rectangle } | null> {
  const plate = await findPlate(pixels, vehicle, everything, models);

  if (!plate || plate.width / enlarged < MIN_PLATE_WIDTH) {
    return null;
  }

  const { width, height, margin } = models.reader;
  const area = clip(enlarge(plate, margin), pixels);
  const colors = scale(pixels, area, width, height);
  const size = width * height;
  const picture = Uint8Array.from({ length: 3 * size }, (_, i) =>
    Math.round(colors[(i % 3) * size + Math.floor(i / 3)]),
  );
  const shares = await models.read(picture);

  return {
    shares: Uint8Array.from(shares, (share) => Math.round(share * 255)),
    width: plate.width / enlarged,
    area,
  };
}
