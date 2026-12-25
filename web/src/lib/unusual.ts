/** What stands out, as it hardly ever happens in front of a camera. */
import { ReviewFilter, ReviewSegment } from "@/types/review";

/** Why something stands out, the clearest reason first. */
export const UNUSUAL_REASONS = ["kind", "time", "place", "stay"] as const;

export type UnusualReason = (typeof UNUSUAL_REASONS)[number];

/** What the server has found unusual about an object. */
export type Unusual = {
  reason: UnusualReason;
  /** When that became clear, in seconds since 1970. */
  time: number;
  /** With how many days it was compared. */
  days: number;
  /** On how many of them there was another, null for a stay. */
  seen: number | null;
  /** For a stay, how long nearly all others are there at most, in seconds. */
  usual?: number | null;
};

/** The same for one of the objects in a review item. */
export type UnusualObject = Unusual & { id: string; label: string };

/** Get the clearest reason why one of several things stands out. */
export function reasonOf(
  things: { unusual: UnusualReason | null }[],
): UnusualReason | undefined {
  return UNUSUAL_REASONS.find((reason) =>
    things.some(({ unusual }) => unusual === reason),
  );
}

/** What somebody has called normal, by the ids. */
type Normal = Pick<ReadonlySet<string>, "has"> | undefined;

/** Get what's unusual about a review item, the clearest reason first. */
export function unusualIn(
  { data }: ReviewSegment,
  normal: Normal,
): UnusualObject[] {
  return unusualOf(data.unusual ?? [], normal);
}

/**
 * Leave out what's normal, and bring the others in order, the clearest reason first.
 *
 * @param normal Until that's known, nothing is unusual, so nothing disappears again
 */
export function unusualOf(
  objects: UnusualObject[],
  normal: Normal,
): UnusualObject[] {
  if (!normal) {
    return [];
  }

  return objects
    .filter(({ id }) => !normal.has(id))
    .sort(
      (a, b) =>
        UNUSUAL_REASONS.indexOf(a.reason) - UNUSUAL_REASONS.indexOf(b.reason),
    );
}

/** Whether a review item is one of those that were asked for, if it's new. */
export function isWanted(
  { camera, data }: ReviewSegment,
  { cameras, labels, zones, after }: ReviewFilter,
): boolean {
  return (
    // a day that's over doesn't get new ones
    after === undefined &&
    (!cameras || cameras.includes(camera)) &&
    (!zones || zones.some((zone) => data.zones.includes(zone))) &&
    (!labels ||
      labels.some(
        (label) =>
          data.audio.includes(label) ||
          data.objects.includes(label) ||
          data.objects.includes(`${label}-verified`),
      ))
  );
}
