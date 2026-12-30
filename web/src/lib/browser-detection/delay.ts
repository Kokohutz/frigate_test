/**
 * Finds out how far the live picture is behind what the server says.
 *
 * That may be seconds, or the other way round by a little, depending on how the picture
 * gets here. Whoever walks shows it: only with the right delay, they are where the
 * server has seen them.
 */

/** In milliseconds. Below zero, the live picture is ahead. */
export const MIN_DELAY = -2000;
export const MAX_DELAY = 6000;
const STEP = 250;

/** How much of what was found out before still counts after another comparison. */
const MEMORY = 0.98;
/** How many comparisons it takes, and how well they have to fit, to believe one. */
const MIN_COMPARISONS = 4;
const MIN_FIT = 0.5;

export class DelayGuess {
  /** The delays that are told apart, from the smallest to the largest. */
  static readonly DELAYS: readonly number[] = Array.from(
    { length: (MAX_DELAY - MIN_DELAY) / STEP + 1 },
    (_, i) => MIN_DELAY + i * STEP,
  );

  private readonly fits = DelayGuess.DELAYS.map(() => 0);
  private readonly weights = DelayGuess.DELAYS.map(() => 0);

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
    return DelayGuess.DELAYS[i] + shift * STEP;
  }

  clear(): void {
    this.fits.fill(0);
    this.weights.fill(0);
  }
}
