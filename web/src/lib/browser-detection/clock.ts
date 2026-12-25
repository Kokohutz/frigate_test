/** Tells what time it is in a picture. */
export interface Clock {
  /** In milliseconds. Only the difference between two times means something. */
  now(): number;
  /** How many times faster than usual the time goes by, 0 while it stands still. */
  readonly pace: number;
}

/** In a live picture, it's the same as everywhere else. */
export const LIVE_CLOCK: Clock = { now: () => performance.now(), pace: 1 };
