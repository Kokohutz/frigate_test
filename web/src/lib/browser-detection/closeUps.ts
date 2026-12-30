/**
 * Decides which parts of a picture to look at more closely.
 *
 * A model sees every picture in the same small size, in which people far away are only
 * a few pixels high. It finds nearly all of them if it also looks at the quarters of a
 * large picture, one after the other.
 */
import { Box, combineScales, Detection, shareInside } from "./boxes";
import { Size } from "./sizes";
import type { ObjectTracker } from "./tracker";

/** What a model was shown besides the whole picture. */
export type CloseUp = {
  area: Box;
  /** With boxes in that area. */
  detections: Detection[];
};

/** Which small objects an answer can be about. */
export type Coverage = {
  areas: Box[];
  /** What is lower than this share of the picture is easily missed without a close-up. */
  smallHeight: number;
};

/** The model is certain about people of this many pixels. */
const CERTAIN_HEIGHT = 56;

/** Close-ups are worth it if the model sees the picture this many times smaller. */
const MIN_REDUCTION = 1.2;
/** From here on, quarters would still be too large. */
const LARGE_REDUCTION = 4.2;

/** How much neighbors share, so that whoever stands on the border is in one of them. */
const OVERLAP = 0.15;
/** Whoever is this close to the border of an area is probably cut off by it. */
const BORDER = 0.006;

/** How much more often to look where somebody is than where nobody was. */
const FOLLOWED_WEIGHT = 4;
/** For those that nobody has looked at yet. */
const FOREVER = 1e9;

/** How sure the model has to be of something small without a close-up. */
const MIN_SMALL_SCORE = 0.5;

/** Two boxes with more in common than this are about the same object. */
const MAX_OVERLAP = 0.5;

function divide(count: number): Box[] {
  const side = 1 / (count - (count - 1) * OVERLAP);
  const starts = Array.from(
    { length: count },
    (_, i) => i * side * (1 - OVERLAP),
  );

  return starts.flatMap((top) =>
    starts.map<Box>((left) => [left, top, left + side, top + side]),
  );
}

const QUARTERS = divide(2);
const NINTHS = divide(3);

/** Whether one of the areas has all of an object that's visible. */
export function isShownBy(box: Box, areas: Box[]): boolean {
  const [left, top, right, bottom] = box;
  const visible: Box = [
    Math.max(0, left),
    Math.max(0, top),
    Math.min(1, right),
    Math.min(1, bottom),
  ];
  return areas.some((area) => shareInside(visible, area) > 0.95);
}

/** Takes turns with the parts of the pictures that somebody follows objects in. */
export class CloseUpPlan {
  private readonly lastLooks = new Map<Box, number>();
  private smallHeight = 0;

  /** @param sizeOf Tells the size of the current picture */
  constructor(
    private readonly tracker: ObjectTracker,
    private readonly sizeOf: () => Size,
  ) {}

  /**
   * Which parts are next.
   *
   * @param model What the whole picture is scaled to
   * @param count How many there's time for
   * @param now From performance.now()
   */
  choose(model: Size, count: number, now = performance.now()): Box[] {
    const picture = this.sizeOf();
    const reduction = Math.max(
      picture.width / model.width,
      picture.height / model.height,
    );

    if (reduction < MIN_REDUCTION) {
      this.smallHeight = 0;
      return [];
    }

    this.smallHeight = (CERTAIN_HEIGHT * reduction) / picture.height;
    const small = this.tracker
      .found()
      .filter(({ box: [, top, , bottom] }) => bottom - top < this.smallHeight);
    const areas = (reduction < LARGE_REDUCTION ? QUARTERS : NINTHS)
      .map((area) => {
        const isFollowed = small.some(({ box }) => isShownBy(box, [area]));
        const wait = now - (this.lastLooks.get(area) ?? -FOREVER);
        return { area, urgency: wait * (isFollowed ? FOLLOWED_WEIGHT : 1) };
      })
      .sort((a, b) => b.urgency - a.urgency)
      .slice(0, count)
      .map(({ area }) => area);

    areas.forEach((area) => this.lastLooks.set(area, now));
    return areas;
  }

  /** What the last answer can be about, null if close-ups make no difference. */
  coverageOf(closeUps: CloseUp[]): Coverage | null {
    return this.smallHeight > 0
      ? {
          areas: closeUps.map(({ area }) => area),
          smallHeight: this.smallHeight,
        }
      : null;
  }
}

function isCutOff([left, top, right, bottom]: Box, area: Box): boolean {
  return (
    (left < BORDER && area[0] > 0) ||
    (top < BORDER && area[1] > 0) ||
    (right > 1 - BORDER && area[2] < 1 - BORDER) ||
    (bottom > 1 - BORDER && area[3] < 1 - BORDER)
  );
}

function outside([left, top, right, bottom]: Box, area: Box): Box {
  const width = area[2] - area[0];
  const height = area[3] - area[1];
  return [
    area[0] + left * width,
    area[1] + top * height,
    area[0] + right * width,
    area[1] + bottom * height,
  ];
}

/**
 * Put together what was found in the whole picture and in parts of it.
 *
 * Close-ups show best where small objects are, so guesses from the whole picture don't
 * count there. Elsewhere, only the better ones do.
 *
 * @param coverage What the close-ups can tell about, null if they make no difference
 */
export function withCloseUps(
  whole: Detection[],
  closeUps: CloseUp[],
  coverage: Coverage | null,
): Detection[] {
  if (!coverage) {
    return whole;
  }

  const close = closeUps.flatMap(({ area, detections }) =>
    detections
      .filter(({ box }) => !isCutOff(box, area))
      .map((detection) => ({
        ...detection,
        box: outside(detection.box, area),
      })),
  );
  const reliable = whole.filter(
    ({ score, box }) =>
      box[3] - box[1] >= coverage.smallHeight ||
      (score >= MIN_SMALL_SCORE && !isShownBy(box, coverage.areas)),
  );

  return combineScales(close, reliable, MAX_OVERLAP);
}
