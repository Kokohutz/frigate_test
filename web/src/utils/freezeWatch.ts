/** Seconds of video that are enough to go on with. */
const ENOUGH = 0.75;

/** What the clock of a video moves at least between two checks, in seconds. */
const MIN_PROGRESS = 0.05;

/** The clock may take a moment to start. */
const MIN_STILL_CHECKS = 2;

/** If a jump doesn't help, the next one has to wait, and each one twice as long. */
const MIN_REST = 1000;
const MAX_REST = 30_000;

/** After playing for so long, everything is fine again. */
const RECOVERED_AFTER = 10_000;

/** How often to check, in milliseconds. */
export const FREEZE_CHECK_INTERVAL = 250;

/** What should be left after the jump, in seconds, so that the next gap won't hurt. */
export const FREEZE_RESERVE = 0.5;

/**
 * Notices when a live video stands still although there's more of it.
 *
 * The clock of a video stops when its pictures run out for a moment. Sometimes,
 * Chromium then takes each new picture for a late one and drops it, so that the
 * clock never starts again. A jump gets it out of that.
 */
export class FreezeWatch {
  private lastTime = 0;
  private stillChecks = 0;
  private playingSince = 0;
  private rest = MIN_REST;
  private restsUntil = 0;

  /**
   * @param time Where the video is, in seconds
   * @param end Up to where it could be played, in seconds
   * @param now In milliseconds
   * @returns Whether it has to jump ahead
   */
  check(time: number, end: number, now: number): boolean {
    const isPlaying = Math.abs(time - this.lastTime) > MIN_PROGRESS;
    this.lastTime = time;

    if (isPlaying) {
      this.stillChecks = 0;

      if (now - this.playingSince >= RECOVERED_AFTER) {
        this.rest = MIN_REST;
      }

      return false;
    }

    this.playingSince = now;
    this.stillChecks++;

    if (
      // it hasn't started yet
      time === 0 ||
      this.stillChecks < MIN_STILL_CHECKS ||
      end - time < ENOUGH ||
      now < this.restsUntil
    ) {
      return false;
    }

    this.stillChecks = 0;
    this.restsUntil = now + this.rest;
    this.rest = Math.min(this.rest * 2, MAX_REST);
    return true;
  }
}
