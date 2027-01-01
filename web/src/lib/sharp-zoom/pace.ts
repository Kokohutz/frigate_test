/** Decides how much a device can do for each picture, by how long it has taken so far. */

export type Way =
  /** A network makes the picture larger first. */
  | "smart"
  /** Only the edges are sharpened. */
  | "simple";

export type Work = {
  /** How many pixels of the picture are in view. */
  pixels: number;
  /** How many pixels of the screen they cover. */
  drawnPixels: number;
};

export type Load = {
  /** Time until the next picture, in milliseconds. */
  interval: number;
  /** The GPU also makes the video smooth. */
  isSmooth: boolean;
  /** How many pictures are drawn sharper at the same time. */
  count: number;
};

/** How much of the time until the next picture all of them together may take. */
const MAX_SHARE = 0.5;
/** The same while the GPU also calculates pictures in between, which takes most of it. */
const MAX_SHARE_BESIDE_SMOOTH = 0.2;

/** How many times something is tried before it counts as too slow. */
const MIN_TRIES = 5;
const MAX_TRIES = 10;

/** When to try again, in milliseconds. It's twice as long each time. */
const FIRST_WAIT = 60_000;

/** Learns how long something takes, depending on how much there is to do. */
class Speed {
  private costs: number[] = [];
  private wait = FIRST_WAIT;
  private retryAt: number | null = null;

  /** @param cost Time for each pixel */
  note(cost: number): void {
    this.costs = [...this.costs, cost].slice(-MAX_TRIES);
  }

  /** @param maxCost Time there is for each pixel */
  isEnough(maxCost: number, now: number): boolean {
    // it takes longer while the GPU is busy with something else, but never shorter
    if (this.costs.length < MIN_TRIES || Math.min(...this.costs) <= maxCost) {
      this.retryAt = null;
      return true;
    }

    this.retryAt ??= now + this.wait;

    if (now < this.retryAt) {
      return false;
    }

    this.costs = [];
    this.retryAt = null;
    this.wait *= 2;
    return true;
  }
}

export class Pace {
  private readonly smart = new Speed();
  private readonly simple = new Speed();

  /** @param time How long it took, in milliseconds */
  note(way: Way, { pixels, drawnPixels }: Work, time: number): void {
    if (way === "smart") {
      this.smart.note(time / pixels);
    } else {
      this.simple.note(time / drawnPixels);
    }
  }

  /** @returns Null if this device can't even keep up with the simple way */
  choose(
    { pixels, drawnPixels }: Work,
    { interval, isSmooth, count }: Load,
    now: number,
  ): Way | null {
    const share = isSmooth ? MAX_SHARE_BESIDE_SMOOTH : MAX_SHARE;
    const time = (share * interval) / count;

    if (this.smart.isEnough(time / pixels, now)) {
      return "smart";
    }

    return this.simple.isEnough(time / drawnPixels, now) ? "simple" : null;
  }
}
