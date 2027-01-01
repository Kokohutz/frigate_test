/** Collects what can be heard live, and tells when the server has to know it. */

/** How likely each sound is, and when it started and ended, in milliseconds. */
export type Sounds = Record<
  string,
  [likelihood: number, start: number, end: number]
>;

/** While a sound goes on, it's enough if the server hears that so many milliseconds later. */
export const REPEAT = 5000;

export class SoundNews {
  /** What the server doesn't know yet. */
  private news: Sounds = {};
  private readonly toldAt = new Map<string, number>();

  /**
   * Take in what could be heard, which may also be nothing.
   *
   * @param now When that was, in milliseconds
   * @returns What to tell the server now, or null if that can wait
   */
  note(heard: Sounds, now: number): Sounds | null {
    for (const [label, [likelihood, start, end]] of Object.entries(heard)) {
      const known = this.news[label] ?? [0, start, end];
      this.news[label] = [
        Math.max(known[0], likelihood),
        Math.min(known[1], start),
        Math.max(known[2], end),
      ];
    }

    const isDue = Object.keys(this.news).some(
      (label) => now - (this.toldAt.get(label) ?? -Infinity) >= REPEAT,
    );
    return isDue ? this.take(now) : null;
  }

  /** Get everything that the server doesn't know yet. */
  take(now: number): Sounds | null {
    const { news } = this;
    const labels = Object.keys(news);
    labels.forEach((label) => this.toldAt.set(label, now));
    this.news = {};
    return labels.length > 0 ? news : null;
  }
}
