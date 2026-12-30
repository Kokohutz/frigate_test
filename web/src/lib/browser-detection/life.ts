/**
 * Tells people from clothes on a rack.
 *
 * Something that hangs or stands there looks the same in every picture. People and
 * animals don't, even while they stay in one place.
 */
import { Box, shareInside } from "./boxes";
import type { ObjectTracker, Doubt } from "./tracker";

/** How long to wait before comparing a place with what it looked like. */
const COMPARE_AFTER = 500;
/** Somebody who moves slowly should differ from what was there at first. */
const FORGET_AFTER = 4000;
const MAX_PLACES = 6;

/** So small that the noise of cameras and videos averages out. */
const WIDTH = 16;
const HEIGHT = 32;
/** How much brighter or darker a spot has to be, of 255, and how many of them. */
const MIN_DIFFERENCE = 16;
const MIN_SPOTS = 0.1 * WIDTH * HEIGHT;
/** Somebody who walks past would make a coat rack look alive. */
const MAX_COVERED = 0.02;

type Memory = { time: number; box: Box; look: Float32Array };

function brightnessOf({ data }: ImageData): Float32Array {
  return Float32Array.from(
    { length: data.length / 4 },
    (_, i) =>
      data[i * 4] * 0.3 + data[i * 4 + 1] * 0.59 + data[i * 4 + 2] * 0.11,
  );
}

/** Whether something has changed, other than the light. */
export function differs(before: Float32Array, after: Float32Array): boolean {
  const differences = after.map((value, i) => value - before[i]);
  const light = Float32Array.from(differences).sort()[differences.length >> 1];
  return (
    differences.filter((value) => Math.abs(value - light) > MIN_DIFFERENCE)
      .length >= MIN_SPOTS
  );
}

/** Watches the places of what might not be alive. */
export class LifeWatch {
  private readonly memories = new Map<Doubt["key"], Memory>();
  private context: OffscreenCanvasRenderingContext2D | null = null;

  constructor(private readonly tracker: ObjectTracker) {}

  /** Compare a picture with earlier ones, which only takes time if there are doubts. */
  look(
    picture: VideoFrame | ImageBitmap,
    time: number = this.tracker.now(),
  ): void {
    const doubts = this.tracker.doubts().slice(0, MAX_PLACES);

    for (const key of this.memories.keys()) {
      if (!doubts.some((doubt) => doubt.key === key)) {
        this.memories.delete(key);
      }
    }

    for (const { key, box, others } of doubts) {
      const memory = this.memories.get(key);

      if (memory && time - memory.time < COMPARE_AFTER) {
        continue;
      }

      const place = memory?.box ?? box;

      if (others.some((other) => shareInside(place, other) > MAX_COVERED)) {
        this.memories.delete(key);
        continue;
      }

      const look = this.read(picture, place);

      if (!look) {
        return;
      }

      if (memory && differs(memory.look, look)) {
        this.memories.delete(key);
        this.tracker.noteLife(key, time);
      } else if (!memory || time - memory.time > FORGET_AFTER) {
        this.memories.set(key, { time, box, look });
      }
    }
  }

  private read(
    picture: VideoFrame | ImageBitmap,
    [left, top, right, bottom]: Box,
  ): Float32Array | null {
    this.context ??= new OffscreenCanvas(WIDTH, HEIGHT).getContext("2d", {
      willReadFrequently: true,
    });
    const { context } = this;

    if (!context) {
      return null;
    }

    const [width, height] =
      "displayWidth" in picture
        ? [picture.displayWidth, picture.displayHeight]
        : [picture.width, picture.height];
    const x = Math.max(0, left) * width;
    const y = Math.max(0, top) * height;
    context.imageSmoothingQuality = "medium";
    context.drawImage(
      picture,
      x,
      y,
      Math.max(1, Math.min(1, right) * width - x),
      Math.max(1, Math.min(1, bottom) * height - y),
      0,
      0,
      WIDTH,
      HEIGHT,
    );
    return brightnessOf(context.getImageData(0, 0, WIDTH, HEIGHT));
  }
}
