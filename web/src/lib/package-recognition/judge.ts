/** Tells how much parts of pictures look like a package or a bag. */
import { cutOut, Place, Planes } from "./changes";
import type { PictureModel } from "./protocol";

/** How curves between pixels are bent, like OpenCV does it. */
const BEND = -0.75;

/** What the model says about a picture, in numbers. */
export type Describe = (picture: Float32Array) => Promise<Float32Array>;

/** Read the numbers of a word, which are stored as whole ones. */
function unpack(word: string): Float32Array {
  const numbers = Int8Array.from(atob(word), (char) => char.charCodeAt(0));
  const length = Math.hypot(...numbers);
  return Float32Array.from(numbers, (value) => value / length);
}

/** Tell how much something fits to one of several words, as a logarithm. */
function addUp(scores: number[]): number {
  const best = Math.max(...scores);
  return (
    best +
    Math.log(scores.reduce((sum, score) => sum + Math.exp(score - best), 0))
  );
}

/** How certain it is that something fits to packages, and not to something else. */
export function findCertainty(packages: number[], others: number[]): number {
  return 1 / (1 + Math.exp(addUp(others) - addUp(packages)));
}

/** Which four pixels make up each new one, and how much each of them counts. */
function findCurve(from: number, to: number): [at: number, weight: number][][] {
  const near = (x: number) => (BEND + 2) * x ** 3 - (BEND + 3) * x ** 2 + 1;
  const far = (x: number) => BEND * (x ** 3 - 5 * x ** 2 + 8 * x - 4);

  return Array.from({ length: to }, (_, i) => {
    const middle = ((i + 0.5) * from) / to - 0.5;
    const first = Math.floor(middle);
    const part = middle - first;
    return [far(1 + part), near(part), near(1 - part), far(2 - part)].map(
      (weight, k) => [Math.max(0, Math.min(from - 1, first - 1 + k)), weight],
    );
  });
}

/** Turn a square into what the model wants. */
export function getReady(square: Planes, side: number): Float32Array {
  const { width, data } = square;
  const curve = findCurve(width, side);
  const ready = new Float32Array(3 * side * side);
  const rows = new Float32Array(width * side);

  for (let color = 0; color < 3; color++) {
    const start = color * width * width;

    for (let y = 0; y < width; y++) {
      for (let x = 0; x < side; x++) {
        let sum = 0;

        for (const [at, weight] of curve[x]) {
          sum += weight * data[start + y * width + at];
        }

        rows[y * side + x] = sum;
      }
    }

    for (let y = 0; y < side; y++) {
      for (let x = 0; x < side; x++) {
        let sum = 0;

        for (const [at, weight] of curve[y]) {
          sum += weight * rows[at * side + x];
        }

        ready[(color * side + y) * side + x] =
          Math.max(0, Math.min(255, Math.round(sum))) / 127.5 - 1;
      }
    }
  }

  return ready;
}

export class Judge {
  private readonly packages: Float32Array[];
  private readonly others: Float32Array[];
  private readonly side: number;
  private readonly scale: number;

  constructor(
    { side, scale, packages }: Omit<PictureModel, "file" | "kind">,
    private readonly describe: Describe,
  ) {
    this.side = side;
    this.scale = scale;
    this.packages = packages.numbers.map(unpack);
    this.others = packages.numbers_of_others.map(unpack);
  }

  /** Tell how certain it is that there's a package at a place, from 0 to 1. */
  async judge(picture: Planes, place: Place): Promise<number> {
    const numbers = await this.describe(
      getReady(cutOut(picture, place), this.side),
    );
    const compare = (words: Float32Array[]) =>
      words.map(
        (word) =>
          this.scale *
          word.reduce((sum, value, i) => sum + value * numbers[i], 0),
      );
    return findCertainty(compare(this.packages), compare(this.others));
  }
}
