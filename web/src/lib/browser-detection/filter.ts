/** Which objects count on a camera, by the same rules as on the server. */
import { CameraConfig } from "@/types/frigateConfig";
import { Box, Detection } from "./boxes";
import { ScoreLimits } from "./tracker";

type Point = [number, number];
type Masks = CameraConfig["objects"]["mask"];

export type ObjectFilter = {
  /** Whether an object of this kind, size, shape and place counts at all. */
  allows(detection: Detection): boolean;
  limitsOf(label: string): ScoreLimits;
};

const DEFAULT_LIMITS = { min_score: 0.5, threshold: 0.7 };

/**
 * The server zooms in on what moves. A look at the whole picture is a little less
 * sure about the same objects.
 */
const WHOLE_PICTURE_DISCOUNT = 0.05;

function toPolygon(coordinates: string): Point[] {
  const values = coordinates.split(",").map(Number);
  const points: Point[] = [];

  for (let i = 0; i + 1 < values.length; i += 2) {
    points.push([values[i], values[i + 1]]);
  }

  return points;
}

function toPolygons(masks: Masks | undefined): Point[][] {
  return Object.values(masks ?? {})
    .filter((mask) => mask?.enabled && mask.coordinates)
    .flatMap(({ coordinates }) => coordinates)
    .map(toPolygon);
}

export function isInside([x, y]: Point, polygon: Point[]): boolean {
  let inside = false;

  polygon.forEach(([x1, y1], i) => {
    const [x2, y2] = polygon[(i || polygon.length) - 1];

    if (y1 > y !== y2 > y && x < ((x2 - x1) * (y - y1)) / (y2 - y1) + x1) {
      inside = !inside;
    }
  });

  return inside;
}

/** How far around its foot a mistake gets ignored, in widths and heights. */
const FOOT_REACH = [0.3, 0.1] as const;
/** The box of something that's far away trembles by more than that. */
const MIN_FOOT_REACH = 0.012;

/**
 * The mask that hides something, as the server and this device look only at the middle
 * of its lower edge. That leaves the rest of the place free for real objects.
 */
export function maskAtFootOf([left, top, right, bottom]: Box): string {
  const x = (left + right) / 2;
  const dx = Math.max(MIN_FOOT_REACH, (right - left) * FOOT_REACH[0]);
  const dy = Math.max(MIN_FOOT_REACH, (bottom - top) * FOOT_REACH[1]);
  const inPicture = (value: number) => Math.min(1, Math.max(0, value));

  return [
    [x - dx, bottom - dy],
    [x + dx, bottom - dy],
    [x + dx, bottom + dy],
    [x - dx, bottom + dy],
  ]
    .flat()
    .map((value) => inPicture(value).toFixed(3))
    .join(",");
}

export function createObjectFilter({
  detect,
  objects,
}: Pick<CameraConfig, "detect" | "objects">): ObjectFilter {
  const tracked = new Set(objects.track);
  const sharedMasks = toPolygons(objects.mask);
  const masks = new Map(
    objects.track.map((label) => [
      label,
      [...sharedMasks, ...toPolygons(objects.filters?.[label]?.mask)],
    ]),
  );

  return {
    allows({ label, box: [left, top, right, bottom] }) {
      if (!tracked.has(label)) {
        return false;
      }

      const width = (right - left) * detect.width;
      const height = (bottom - top) * detect.height;
      const area = width * height;
      const ratio = width / Math.max(1, height);
      const filter = objects.filters?.[label];

      if (
        filter &&
        (area < filter.min_area ||
          area > filter.max_area ||
          ratio < filter.min_ratio ||
          ratio > filter.max_ratio)
      ) {
        return false;
      }

      // where an object stands is what matters
      const foot: Point = [(left + right) / 2, Math.min(bottom, 0.9999)];
      return !masks.get(label)!.some((mask) => isInside(foot, mask));
    },

    limitsOf(label) {
      const { min_score: minScore, threshold } =
        objects.filters?.[label] ?? DEFAULT_LIMITS;

      return {
        minScore,
        threshold: Math.max(minScore, threshold - WHOLE_PICTURE_DISCOUNT),
      };
    },
  };
}
