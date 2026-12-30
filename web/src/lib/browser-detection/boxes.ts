/** Left, top, right and bottom, as shares of the picture's width and height. */
export type Box = readonly [number, number, number, number];

export const WHOLE: Box = [0, 0, 1, 1];

export type Detection = {
  label: string;
  score: number;
  box: Box;
};

/** Short enough for messages, and still exact to less than a pixel. */
export function rounded(share: number): number {
  return Math.round(Math.min(1, Math.max(0, share)) * 10_000) / 10_000;
}

export function boxArea([left, top, right, bottom]: Box): number {
  return Math.max(0, right - left) * Math.max(0, bottom - top);
}

export function intersection(a: Box, b: Box): number {
  return (
    Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0])) *
    Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]))
  );
}

export function intersectionOverUnion(a: Box, b: Box): number {
  const shared = intersection(a, b);
  const total = boxArea(a) + boxArea(b) - shared;
  return total > 0 ? shared / total : 0;
}

/** Where a box in a part of a picture is in the whole of it. */
export function outside([left, top, right, bottom]: Box, area: Box): Box {
  const width = area[2] - area[0];
  const height = area[3] - area[1];
  return [
    area[0] + left * width,
    area[1] + top * height,
    area[0] + right * width,
    area[1] + bottom * height,
  ];
}

/** The share of `inner` that is inside of `outer`. */
export function shareInside(inner: Box, outer: Box): number {
  const area = boxArea(inner);
  return area > 0 ? intersection(inner, outer) / area : 0;
}

/**
 * Keep the surest of the detections that cover the same object.
 *
 * Those with different labels count as well, because two labels for one spot are nearly
 * always two opinions about one object.
 *
 * @param maxOverlap How much two objects may overlap, or a function that tells it
 */
export function dropDuplicates(
  detections: Detection[],
  maxOverlap: number | ((a: Detection, b: Detection) => number),
): Detection[] {
  const limitOf =
    typeof maxOverlap === "number" ? () => maxOverlap : maxOverlap;
  const kept: Detection[] = [];

  for (const detection of [...detections].sort((a, b) => b.score - a.score)) {
    if (
      kept.every(
        (other) =>
          intersectionOverUnion(other.box, detection.box) <=
          limitOf(other, detection),
      )
    ) {
      kept.push(detection);
    }
  }

  return kept;
}

/**
 * Leave out boxes around a group, which the light model likes to call the same as
 * what the group consists of.
 */
export function dropGroups(detections: Detection[]): Detection[] {
  return detections.filter(
    (group) =>
      detections.filter(
        (member) =>
          member.label === group.label &&
          // something large in front of small ones would be much surer
          member.score > group.score - 0.1 &&
          boxArea(member.box) < boxArea(group.box) * 0.25 &&
          shareInside(member.box, group.box) > 0.85,
      ).length < 2,
  );
}

/**
 * Leave out boxes around only a part of something, which the light model likes to add
 * to a surer one around all of it.
 */
export function dropParts(detections: Detection[]): Detection[] {
  return detections.filter(
    (part) =>
      !detections.some(
        (whole) => whole.score > part.score && isPartOf(part, whole),
      ),
  );
}

/** Whether a box probably is around a part of what is in the other one. */
function isPartOf(part: Detection, whole: Detection): boolean {
  return (
    whole.label === part.label &&
    boxArea(whole.box) > boxArea(part.box) &&
    shareInside(part.box, whole.box) > 0.85 &&
    // someone standing in front of a crowd's box is not a part of it
    boxArea(part.box) > boxArea(whole.box) * 0.25
  );
}

/**
 * Combine what was found in a large and in a small version of a picture.
 *
 * The large one shows small objects, but objects that fill it are only found in
 * parts. The small one shows those as a whole.
 */
export function combineScales(
  fine: Detection[],
  coarse: Detection[],
  maxOverlap: number,
): Detection[] {
  const wholes = fine.filter(
    (part) =>
      !coarse.some(
        (whole) =>
          boxArea(whole.box) > boxArea(part.box) * 1.3 && isPartOf(part, whole),
      ),
  );

  return dropDuplicates([...wholes, ...coarse], maxOverlap);
}
