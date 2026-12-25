import { isStanding, LINE_COLORS, Size } from "./draw";
import { Kind, kindOf } from "./kinds";
import { STRIDE, Way } from "./way";

/** With more dots than that it would take too long, so they get larger. */
const MAX_DOTS = 1_000_000;
const MAX_SCALE = 2;

/** How well to see a place where a single one went, and one where most of them did. */
const MIN_ALPHA = 0.3;
const MAX_ALPHA = 0.95;

/** From this share of the scale on, the color gets lighter as well, up to this much. */
const GLOW_START = 0.55;
const MAX_GLOW = 0.75;

/** What's less than this is only left from a way that doesn't count any more. */
const NOTHING = 0.01;

/** Somebody who has only stood there is a dot. */
const DOT_RADIUS = 2.5;

/**
 * Counts how many ways lead over each place of the picture. Thousands of lines would
 * just cover each other, but this still tells where most of them went, and where only
 * a single one did.
 */
export class DensityMap {
  private readonly columns: number;
  private readonly rows: number;
  /** How many there were of each kind. The last row and column aren't shown. */
  private readonly layers = new Map<Kind, Float32Array>();
  private readonly ways = new Set<Way>();

  constructor(readonly size: Size) {
    const { width, height } = size;
    const scale = Math.min(
      MAX_SCALE,
      window.devicePixelRatio,
      Math.sqrt(MAX_DOTS / (width * height)),
    );
    this.columns = Math.max(1, Math.round(width * scale));
    this.rows = Math.max(1, Math.round(height * scale));
  }

  /** Change which ways count. Only the difference takes some time. */
  update(ways: Way[]): void {
    const wanted = new Set(ways);

    for (const way of this.ways) {
      if (!wanted.has(way)) {
        this.add(way, -1);
        this.ways.delete(way);
      }
    }

    for (const way of ways) {
      if (!this.ways.has(way)) {
        this.add(way, 1);
        this.ways.add(way);
      }
    }
  }

  private add(way: Way, count: number): void {
    const { points } = way;
    const kind = kindOf(way.object.label);
    const layer =
      this.layers.get(kind) ??
      new Float32Array((this.columns + 1) * (this.rows + 1));
    this.layers.set(kind, layer);
    let x = points[1] * (this.columns - 1);
    let y = points[2] * (this.rows - 1);

    if (isStanding(way)) {
      this.addDot(layer, x, y, count);
      return;
    }

    for (let i = STRIDE; i < points.length; i += STRIDE) {
      const dx = points[i + 1] * (this.columns - 1) - x;
      const dy = points[i + 2] * (this.rows - 1) - y;
      const steps = Math.ceil(Math.max(Math.abs(dx), Math.abs(dy)));

      for (let step = 1; step <= steps; step++) {
        const share = step / steps;
        this.addPlace(layer, x + dx * share, y + dy * share, count);
      }

      x += dx;
      y += dy;
    }
  }

  /** Most places are between four dots, so each of them gets a part of it. */
  private addPlace(layer: Float32Array, x: number, y: number, count: number) {
    const column = Math.floor(x);
    const row = Math.floor(y);
    const right = x - column;
    const down = y - row;
    const at = row * (this.columns + 1) + column;
    layer[at] += count * (1 - right) * (1 - down);
    layer[at + 1] += count * right * (1 - down);
    layer[at + this.columns + 1] += count * (1 - right) * down;
    layer[at + this.columns + 2] += count * right * down;
  }

  private addDot(layer: Float32Array, x: number, y: number, count: number) {
    const top = Math.max(0, Math.ceil(y - DOT_RADIUS));
    const bottom = Math.min(this.rows - 1, Math.floor(y + DOT_RADIUS));
    const left = Math.max(0, Math.ceil(x - DOT_RADIUS));
    const right = Math.min(this.columns - 1, Math.floor(x + DOT_RADIUS));

    for (let row = top; row <= bottom; row++) {
      for (let column = left; column <= right; column++) {
        if (Math.hypot(column - x, row - y) <= DOT_RADIUS) {
          layer[row * (this.columns + 1) + column] += count;
        }
      }
    }
  }

  /** The more ways, the brighter it is, in the color of what there was most. */
  draw(canvas: HTMLCanvasElement): void {
    canvas.width = this.columns;
    canvas.height = this.rows;
    const context = canvas.getContext("2d")!;
    const image = context.createImageData(this.columns, this.rows);
    const layers = [...this.layers].map(([kind, counts]) => ({
      counts,
      color: rgbOf(LINE_COLORS[kind]),
    }));
    const { sums, highest, strongest } = this.sumUp(layers);

    for (let row = 0, at = 0; row < this.rows; row++) {
      for (let column = 0; column < this.columns; column++, at++) {
        const count = sums[at];

        if (count < NOTHING) {
          continue;
        }

        // like loudness, twice as many are always the same step
        const share = Math.log1p(count) / Math.log1p(highest);
        const glow =
          MAX_GLOW *
          Math.max(0, (share - GLOW_START) / Math.max(0.01, 1 - GLOW_START));
        const { color } = layers[strongest[at]];

        for (let i = 0; i < 3; i++) {
          image.data[4 * at + i] = color[i] + (255 - color[i]) * glow;
        }

        image.data[4 * at + 3] =
          255 *
          // the edge of a line
          Math.min(1, count) *
          (MIN_ALPHA + (MAX_ALPHA - MIN_ALPHA) * share);
      }
    }

    context.putImageData(image, 0, 0);
  }

  private sumUp(layers: { counts: Float32Array }[]) {
    const sums = new Float32Array(this.columns * this.rows);
    const strongest = new Uint8Array(sums.length);
    let highest = 1;

    for (let row = 0, at = 0; row < this.rows; row++) {
      for (let column = 0; column < this.columns; column++, at++) {
        let most = 0;

        for (let i = 0; i < layers.length; i++) {
          const count = layers[i].counts[row * (this.columns + 1) + column];
          sums[at] += count;

          if (count > most) {
            most = count;
            strongest[at] = i;
          }
        }

        highest = Math.max(highest, sums[at]);
      }
    }

    return { sums, strongest, highest };
  }
}

function rgbOf(hex: string): number[] {
  return [1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16));
}
