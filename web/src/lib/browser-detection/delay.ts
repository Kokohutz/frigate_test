/**
 * Finds out how far the live picture is behind what the server says.
 *
 * That may be seconds, or the other way round by a little, depending on how the picture
 * gets here. Whoever walks shows it: only with the right delay, they are where the
 * server has seen them.
 *
 * Some news is older than other, so delays aren't counted from when it gets here, but
 * from when the server says that it was. Its clock may be any time off, but the
 * quickest news tells about how much.
 */

/** In milliseconds, compared to the quickest news. Below zero, the picture is ahead. */
const MIN_DELAY = -2000;
export const MAX_DELAY = 6000;
const STEP = 250;
/** How many delays are told apart. */
const COUNT = (MAX_DELAY - MIN_DELAY) / STEP + 1;

/** How much of what was found out before still counts after another comparison. */
const MEMORY = 0.98;
/** How many comparisons it takes, and how well they have to fit, to believe one. */
const MIN_COMPARISONS = 4;
const MIN_FIT = 0.5;

/** The quickest news is forgotten after one to two times that, as clocks change. */
const NEWS_TIME = 60_000;

export class DelayGuess {
  private fits = new Array<number>(COUNT).fill(0);
  private weights = new Array<number>(COUNT).fill(0);

  /** How old the quickest news was, by the clocks of the server and of this device. */
  private quickest = 0;
  /** The same for the news before a time and since then. */
  private ages = [Infinity, Infinity];
  private startedAt = -Infinity;

  /**
   * Take in how old some news is.
   *
   * @param age For how long it was on its way, by the server's clock when it was sent
   *   and the one of this device when it was here
   * @param now When that was, by the latter
   */
  hear(age: number, now: number): void {
    if (now - this.startedAt > NEWS_TIME) {
      this.ages = [this.ages[1], Infinity];
      this.startedAt = now;
    }

    this.ages[1] = Math.min(this.ages[1], age);
    const steps = Math.floor((Math.min(...this.ages) - this.quickest) / STEP);

    if (steps !== 0) {
      // what's known about a delay stays known
      const move = (values: number[]) =>
        values.map((_, i) => values[i + steps] ?? 0);
      this.quickest += steps * STEP;
      this.fits = move(this.fits);
      this.weights = move(this.weights);
    }
  }

  /** When something was by the server's clock if it says so now. */
  serverTime(now: number): number {
    return now - this.quickest;
  }

  /** The delays to try, from the shortest to the longest, null after the last one. */
  at(i: number): number | null {
    return i < COUNT ? this.quickest + MIN_DELAY + i * STEP : null;
  }

  /**
   * Take in a comparison.
   *
   * @param i Which of the delays it's about
   * @param fit How well somebody who walks was where the server has seen them, from 0
   *   to 1, if this was the delay
   */
  note(i: number, fit: number): void {
    const weight = this.weights[i] * MEMORY + 1;
    this.fits[i] += (fit - this.fits[i]) / weight;
    this.weights[i] = weight;
  }

  /** The delay, or null as long as nobody has walked far enough to tell. */
  get value(): number | null {
    const fits = this.fits.map((fit, i) =>
      this.weights[i] >= MIN_COMPARISONS ? fit : 0,
    );
    const best = Math.max(...fits);

    if (best < MIN_FIT) {
      return null;
    }

    const i = fits.indexOf(best);
    // it's probably between two of them, nearer to the one that fits better
    const [before, after] = [fits[i - 1] ?? 0, fits[i + 1] ?? 0];
    const bend = before - 2 * best + after;
    const shift = bend < 0 ? (0.5 * (before - after)) / bend : 0;
    return this.quickest + MIN_DELAY + (i + shift) * STEP;
  }

  /** From now on, this counts as if it had only just been found out. */
  doubt(): void {
    this.weights = this.weights.map((weight) =>
      Math.min(weight, MIN_COMPARISONS),
    );
  }

  clear(): void {
    this.fits.fill(0);
    this.weights.fill(0);
  }
}
