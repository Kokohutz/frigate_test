/**
 * Decides which parts of a picture to look at more closely.
 *
 * A model sees every picture in the same small size, in which people far away are only
 * a few pixels high. It finds nearly all of them if it also looks at the quarters of a
 * large picture, one after the other.
 */
import {
  Box,
  combineScales,
  Detection,
  outside,
  shareInside,
  WHOLE,
} from "./boxes";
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

/** A close-up of what's in view goes a little further, which shows who stands there. */
const VIEW_MARGIN = 0.1;
/**
 * It shows at least this share of a small picture. What is enlarged by more has nothing
 * more to see in it, and the model needs the surroundings to tell what things are.
 */
const MIN_VIEW_SHARE = 0.5;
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

/** How many times smaller than it is the model sees a picture, or a part of it. */
function reductionOf(
  picture: Size,
  model: Size,
  [left, top, right, bottom]: Box = WHOLE,
): number {
  return Math.max(
    ((right - left) * picture.width) / model.width,
    ((bottom - top) * picture.height) / model.height,
  );
}

/** The part of the picture to look at for what is in view. */
function around(view: Box, picture: Size, model: Size): Box {
  const widen = (start: number, end: number, needed: number) => {
    const length = Math.min(
      1,
      Math.max(
        (end - start) * (1 + 2 * VIEW_MARGIN),
        Math.min(MIN_VIEW_SHARE, needed),
      ),
    );
    const first = (start + end - length) / 2;
    const inside = Math.min(1 - length, Math.max(0, first));
    return [inside, inside + length];
  };

  const [left, right] = widen(view[0], view[2], model.width / picture.width);
  const [top, bottom] = widen(view[1], view[3], model.height / picture.height);
  return [left, top, right, bottom];
}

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

  /**
   * @param sizeOf Tells the size of the current picture
   * @param viewOf Tells which part of it somebody has moved in on, null if they haven't
   */
  constructor(
    private readonly tracker: ObjectTracker,
    private readonly sizeOf: () => Size,
    private readonly viewOf: () => Box | null = () => null,
  ) {}

  /**
   * What to look at for somebody who has moved in on a part of the picture.
   *
   * @param model What the whole picture is scaled to
   * @returns Null if they haven't, or if that wouldn't show more than the whole picture
   */
  partInView(model: Size): Box | null {
    const view = this.viewOf();
    const picture = this.sizeOf();

    if (!view || picture.width === 0) {
      return null;
    }

    const part = around(view, picture, model);
    const gain =
      reductionOf(picture, model) / reductionOf(picture, model, part);
    return gain >= MIN_REDUCTION ? part : null;
  }

  /**
   * Which parts are next.
   *
   * @param model What the whole picture is scaled to
   * @param count How many there's time for
   * @param now From performance.now()
   */
  choose(model: Size, count: number, now = performance.now()): Box[] {
    const picture = this.sizeOf();
    const reduction = reductionOf(picture, model);
    const part = this.partInView(model);
    const inView = part && count > 0 ? [part] : [];

    const isReduced = reduction >= MIN_REDUCTION;
    // otherwise, the whole picture shows all there is to see
    this.smallHeight =
      isReduced || part
        ? (CERTAIN_HEIGHT * Math.max(1, reduction)) / picture.height
        : 0;

    if (!isReduced) {
      return inView;
    }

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
      .slice(0, count - inView.length)
      .map(({ area }) => area);

    areas.forEach((area) => this.lastLooks.set(area, now));
    return [...inView, ...areas];
  }

  /**
   * What the last answer can be about, null if close-ups make no difference.
   *
   * @param isPartial Whether there are only those close-ups
   */
  coverageOf(closeUps: CloseUp[], isPartial = false): Coverage | null {
    const areas = closeUps.map(({ area }) => area);

    if (isPartial) {
      // it tells nothing about anybody else, however large they are
      return { areas, smallHeight: Infinity };
    }

    return this.smallHeight > 0
      ? { areas, smallHeight: this.smallHeight }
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
