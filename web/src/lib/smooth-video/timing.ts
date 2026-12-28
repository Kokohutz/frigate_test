/** Decides which moment of a video to show, and what of it is needed. */

/** Any screen shows this many pictures without getting warm. */
export const MAX_RATE = 60;

/** A video that has almost as many itself doesn't get better. */
export const ENOUGH_RATE = 45;

const MEASURED_FRAMES = 12;
const MAX_DRIFT = 0.5;
/** Pictures don't come evenly, so be this much later than needed. */
const RESERVE = 0.2;
/** How much of a drift goes away per second, by playing a little faster or slower. */
const CORRECTION = 2;

export function median(values: number[]): number | null {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted.length > 0 ? sorted[Math.floor(sorted.length / 2)] : null;
}

/**
 * The moment of a video that is on screen.
 *
 * The next picture has to be there before anything between two can be shown, so this
 * is always a little behind the video itself, by an even amount.
 */
export class Playhead {
  /** Times 1 for the usual speed. */
  pace = 1;
  private position: number | null = null;
  private lastTick = 0;
  private newest: { time: number; shownAt: number } | null = null;
  private intervals: number[] = [];

  /** Seconds between two pictures of the video, null as long as nobody knows. */
  get interval(): number | null {
    return median(this.intervals);
  }

  /** How far behind the video the screen is, in seconds of the video. */
  delayFor(workTime: number): number {
    const reserve = 1 + RESERVE;
    return (this.interval ?? 0) * reserve + (workTime / 1000) * this.pace;
  }

  /** @returns Whether the picture follows the last one */
  note(time: number, shownAt: number): boolean {
    const step = this.newest ? time - this.newest.time : 0;
    const isNext = this.newest === null || (step > 0 && step < 1);

    if (!isNext) {
      this.reset();
    } else if (this.newest) {
      this.intervals.push(step);

      if (this.intervals.length > MEASURED_FRAMES) {
        this.intervals.shift();
      }
    }

    this.newest = { time, shownAt };
    return isNext;
  }

  reset(): void {
    this.position = null;
    this.newest = null;
    this.intervals = [];
  }

  /**
   * @param now The same clock that tells when pictures were shown
   * @param workTime Milliseconds until a new picture can be used
   * @returns The moment to show, in seconds from the start of the video
   */
  tick(now: number, workTime: number): number | null {
    const { interval, newest } = this;
    const passed = Math.max(0, (now - this.lastTick) / 1000);
    this.lastTick = now;

    if (!newest || interval === null) {
      return null;
    }

    const target =
      newest.time +
      ((now - newest.shownAt) / 1000) * this.pace -
      this.delayFor(workTime);

    if (
      this.position === null ||
      Math.abs(target - this.position) > Math.max(MAX_DRIFT, 3 * interval)
    ) {
      this.position = target;
    } else {
      const next = this.position + passed * this.pace;
      const correction = (target - next) * Math.min(1, passed * CORRECTION);
      // never backwards, which would be the opposite of smooth
      this.position = Math.max(this.position, next + correction);
    }

    // a video that got stuck has nothing after its newest picture
    this.position = Math.min(this.position, newest.time);
    return this.position;
  }
}
