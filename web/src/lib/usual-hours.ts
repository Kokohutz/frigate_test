import { Habit } from "@/hooks/use-habits";

const HOUR = 60;
const DAY = 24 * HOUR;

/** How often something was there during one hour of the day. */
export type UsualHour = {
  /** The hour in UTC. */
  utc: number;
  /** When it starts in local time, in minutes after midnight. */
  start: number;
  /** On how many days it would have been noticed. */
  watched: number;
  /** On how many of them it was there. */
  seen: number;
};

/**
 * Bring the hours into the order in which they come in local time.
 *
 * @param offset How far the local time is ahead of UTC, in minutes. That's not a full
 * hour everywhere, and an hour here starts at half past then
 */
export function hoursOfDay(
  { watched, seen }: Pick<Habit, "watched" | "seen">,
  offset: number,
): UsualHour[] {
  return watched
    .map((days, utc) => ({
      utc,
      start: (utc * HOUR + offset + DAY) % DAY,
      watched: days,
      seen: seen[utc],
    }))
    .sort((a, b) => a.start - b.start);
}

/** How many steps there are between "hardly ever" and "every day". */
export const LEVELS = 4;

/** Tell how usual something is at an hour: 0 is never, null if that isn't known. */
export function levelOf({
  watched,
  seen,
}: Pick<UsualHour, "watched" | "seen">): number | null {
  return watched > 0 ? Math.ceil((seen / watched) * LEVELS) : null;
}

/** Get on how many days somebody could have noticed that something was there. */
export function daysKnown({ watched }: Pick<Habit, "watched">): number {
  return Math.max(0, ...watched);
}
