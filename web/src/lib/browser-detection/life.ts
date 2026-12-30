/**
 * Tells people from clothes on a rack.
 *
 * Something that hangs or stands there looks the same in every picture. People and
 * animals don't, even while they stay in one place.
 */
import type { Box } from "./boxes";
import type { Doubt, ObjectTracker } from "./tracker";

/** How long to wait before comparing a place with what it looked like. */
const COMPARE_AFTER = 500;
/** Somebody who moves slowly should differ from what was there at first. */
const FORGET_AFTER = 4000;
const MAX_PLACES = 6;

/** So small that the noise of cameras and videos averages out. */
export const WIDTH = 16;
export const HEIGHT = 32;
/** How much brighter or darker a spot has to be, of 255, and which share of them. */
const MIN_DIFFERENCE = 16;
const MIN_CHANGED = 0.1;
/** How often in a row, as something may be in front of it for a moment. */
const MIN_CHANGES = 2;
/**
 * Somebody who walks past would make a coat rack look alive. So nothing is compared
 * where others are, with some space around them. This much has to be left of a place.
 */
const SPACE = 0.15;
const MIN_FREE = 0.5;

/** What a place looked like, spot by spot. */
export type Look = {
  brightness: ArrayLike<number>;
  /** Where nobody else was. */
  isFree: ArrayLike<boolean>;
};

type Memory = {
  time: number;
  box: Box;
  look: Look;
  comparedAt: number;
  /** How often in a row it has looked different. */
  changes: number;
};

/** Tells how bright each spot of a place is, or null if there's no way to do it. */
export type PlaceReader<Picture> = (
  picture: Picture,
  place: Box,
) => ArrayLike<number> | null;

/** Which spots of a place aren't covered by others, row by row. */
export function freeSpots(
  [left, top, right, bottom]: Box,
  others: Box[],
): boolean[] {
  return Array.from({ length: WIDTH * HEIGHT }, (_, i) => {
    const x = left + (((i % WIDTH) + 0.5) / WIDTH) * (right - left);
    const y = top + ((Math.floor(i / WIDTH) + 0.5) / HEIGHT) * (bottom - top);

    return !others.some((other) => {
      const dx = (other[2] - other[0]) * SPACE;
      const dy = (other[3] - other[1]) * SPACE;
      return (
        x > other[0] - dx &&
        x < other[2] + dx &&
        y > other[1] - dy &&
        y < other[3] + dy
      );
    });
  });
}

/** Whether something has changed, other than the light. */
export function differs(before: Look, after: Look): boolean {
  const differences = Array.from(
    before.brightness,
    (value, i) => after.brightness[i] - value,
  ).filter((_, i) => before.isFree[i] && after.isFree[i]);

  if (differences.length < MIN_FREE * WIDTH * HEIGHT) {
    return false;
  }

  const light = Float32Array.from(differences).sort()[differences.length >> 1];
  return (
    differences.filter((value) => Math.abs(value - light) > MIN_DIFFERENCE)
      .length >=
    MIN_CHANGED * differences.length
  );
}

/** Watches the places of what might not be alive. */
export class LifeWatch<Picture> {
  private readonly memories = new Map<Doubt["key"], Memory>();

  constructor(
    private readonly tracker: ObjectTracker,
    private readonly read: PlaceReader<Picture>,
  ) {}

  /** Compare a picture with earlier ones, which only takes time if there are doubts. */
  look(picture: Picture, time: number = this.tracker.now()): void {
    const doubts = this.tracker.doubts().slice(0, MAX_PLACES);

    for (const key of this.memories.keys()) {
      if (!doubts.some((doubt) => doubt.key === key)) {
        this.memories.delete(key);
      }
    }

    for (const doubt of doubts) {
      const memory = this.memories.get(doubt.key);

      // what wasn't found just now might be hidden by something else
      if (doubt.isFound && !memory) {
        this.remember(picture, time, doubt);
      } else if (
        doubt.isFound &&
        memory &&
        time - memory.comparedAt >= COMPARE_AFTER
      ) {
        this.compare(picture, time, doubt, memory);
      }
    }
  }

  private compare(
    picture: Picture,
    time: number,
    doubt: Doubt,
    memory: Memory,
  ): void {
    const look = this.lookAt(picture, memory.box, doubt.others);
    memory.comparedAt = time;

    if (look && differs(memory.look, look)) {
      memory.changes += 1;

      if (memory.changes >= MIN_CHANGES) {
        this.memories.delete(doubt.key);
        this.tracker.noteLife(doubt.key, time);
      }

      return;
    }

    memory.changes = 0;

    if (time - memory.time > FORGET_AFTER) {
      this.remember(picture, time, doubt);
    }
  }

  private remember(
    picture: Picture,
    time: number,
    { key, box, others }: Doubt,
  ): void {
    const look = this.lookAt(picture, box, others);

    if (look) {
      this.memories.set(key, { time, box, look, comparedAt: time, changes: 0 });
    }
  }

  private lookAt(picture: Picture, place: Box, others: Box[]): Look | null {
    const brightness = this.read(picture, place);
    return brightness && { brightness, isFree: freeSpots(place, others) };
  }
}

/** Reads places of a live picture. */
export function createPlaceReader(): PlaceReader<VideoFrame | ImageBitmap> {
  let context: OffscreenCanvasRenderingContext2D | null = null;

  return (picture, [left, top, right, bottom]) => {
    context ??= new OffscreenCanvas(WIDTH, HEIGHT).getContext("2d", {
      willReadFrequently: true,
    });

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
    const { data } = context.getImageData(0, 0, WIDTH, HEIGHT);
    return Float32Array.from(
      { length: WIDTH * HEIGHT },
      (_, i) =>
        data[i * 4] * 0.3 + data[i * 4 + 1] * 0.59 + data[i * 4 + 2] * 0.11,
    );
  };
}
