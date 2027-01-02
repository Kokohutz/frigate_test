/** Chooses a vehicle among those that were found in a picture. */
import { Box, Detection, dropDuplicates } from "@/lib/browser-detection/boxes";
import { hasPlate } from "@/lib/plates";

/** Two boxes that share more than this are the same vehicle, which may be a car or a van. */
const MAX_OVERLAP = 0.5;
/**
 * The middle of the lower edge may be this far from where it should be, in times of the
 * vehicle's size, and that of others has to be farther away.
 */
const MAX_DISTANCE = 0.4;
const CLEARLY_NEARER = 0.5;

/** Where vehicles are, each of them once. */
export function findVehicles(detections: Detection[]): Box[] {
  return dropDuplicates(
    detections.filter(({ label }) => hasPlate(label)),
    MAX_OVERLAP,
  ).map(({ box }) => box);
}

/**
 * Choose the vehicle that is at a place.
 *
 * @param vehicles All of them in the picture
 * @param place Where the middle of its lower edge should be
 * @returns Null if it isn't there, or if it may be another one
 */
export function pickVehicle(
  vehicles: Box[],
  [x, y]: [x: number, y: number],
  { width, height }: { width: number; height: number },
): Box | null {
  const [nearest, second] = vehicles
    .map((box) => {
      const [left, top, right, bottom] = box;
      const away = Math.hypot(
        ((left + right) / 2 - x) * width,
        (bottom - y) * height,
      );
      const size = Math.max((right - left) * width, (bottom - top) * height);
      return { box, distance: away / size };
    })
    .sort((a, b) => a.distance - b.distance);

  return nearest &&
    nearest.distance <= MAX_DISTANCE &&
    (!second || nearest.distance <= CLEARLY_NEARER * second.distance)
    ? nearest.box
    : null;
}
