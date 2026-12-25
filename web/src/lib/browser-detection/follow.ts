/**
 * Decides which part of a picture to show, so that what matters fills the view.
 *
 * It behaves like someone with a camera on a tripod: a little movement is no reason
 * to turn it, and when it turns, then smoothly and a little ahead of the movement.
 */
import { Box } from "./boxes";
import { TrackedObject } from "./tracker";

type Size = { width: number; height: number };

/** What there is to show and where, in pixels of the page. */
export type Scene = {
  view: Size;
  /** The whole picture before it's magnified, and where in the view it is. */
  picture: Size & { left: number; top: number };
  /** More would only make it blurry. */
  maxScale: number;
};

export type Shot = {
  /** What is in the middle of the view, as shares of the picture. */
  x: number;
  y: number;
  /** How much the picture is magnified. */
  scale: number;
};

/** Something to keep in view. */
export type Subject = Pick<TrackedObject, "id" | "box">;

export const WHOLE_PICTURE: Shot = { x: 0.5, y: 0.5, scale: 1 };

/** Something may look like an object for a moment. */
const MIN_AGE = 700;
/** Someone who sits or stands somewhere doesn't keep the rest out of view forever. */
const MAX_REST = 60_000;

/** The room around objects, as a share of their longer side. */
const MARGIN = 0.4;

/** Magnifying by less than the first isn't worth it, and by less than the second
 * isn't anymore. */
const MIN_SCALE = 1.25;
const MIN_KEPT_SCALE = 1.1;

/** How far objects may be off from the ideal shot before the view changes. */
type Tolerance = {
  /** As a share of the view. */
  offset: number;
  /** As a factor. */
  scale: number;
};
const TOLERANCE: Tolerance = { offset: 0.08, scale: 1.2 };
/** For those who don't like movement, the view jumps, so it should rarely do it. */
const CALM_TOLERANCE: Tolerance = { offset: 0.25, scale: 1.6 };

/** About how many milliseconds the view takes to get where it should be. */
const GLIDE_TIME = 700;
/** This compensates for that, and gives moving objects some room in front. */
const LEAD_TIME = 950;
/** How long it takes to believe in a new speed. */
const SPEED_TIME = 450;

/** Nobody sees a movement that is smaller than this share of the picture. */
const AT_REST = 2e-5;

/** Objects aren't found in every picture, and some come back soon. */
const KEEP_LOST = 2500;

/** Whether an object is a reason to have a closer look. */
export function isWorthFollowing(object: TrackedObject, now: number): boolean {
  return (
    now - object.since >= MIN_AGE &&
    (object.label === "person"
      ? now - object.restingSince < MAX_REST
      : // parked cars are none
        object.hasMoved && !object.isStill)
  );
}

/** How much of the picture is in view, which may be more than all of it. */
function visibleShare(scene: Scene, axis: "x" | "y", scale: number): number {
  const side = axis === "x" ? "width" : "height";
  return scene.view[side] / (scene.picture[side] * scale);
}

/** Don't look past the edges of the picture, unless all of it fits in. */
export function keepInside(shot: Shot, scene: Scene): Shot {
  const limit = (axis: "x" | "y") => {
    const half = visibleShare(scene, axis, shot.scale) / 2;
    return half >= 0.5 ? 0.5 : Math.min(1 - half, Math.max(half, shot[axis]));
  };
  return { x: limit("x"), y: limit("y"), scale: shot.scale };
}

/** The part of the picture that a shot shows. */
export function visibleBox(shot: Shot, scene: Scene): Box {
  const halfWidth = visibleShare(scene, "x", shot.scale) / 2;
  const halfHeight = visibleShare(scene, "y", shot.scale) / 2;

  return [
    Math.max(0, shot.x - halfWidth),
    Math.max(0, shot.y - halfHeight),
    Math.min(1, shot.x + halfWidth),
    Math.min(1, shot.y + halfHeight),
  ];
}

/** How far everything in the view has to move for a shot, besides its scale. */
export function placeOf(
  { x, y, scale }: Shot,
  { view, picture }: Scene,
): { x: number; y: number } {
  return {
    x: view.width / 2 - (picture.left + x * picture.width) * scale,
    y: view.height / 2 - (picture.top + y * picture.height) * scale,
  };
}

/** The opposite of placeOf(). */
export function shotAt(
  place: { x: number; y: number },
  scale: number,
  { view, picture }: Scene,
): Shot {
  return {
    x: ((view.width / 2 - place.x) / scale - picture.left) / picture.width,
    y: ((view.height / 2 - place.y) / scale - picture.top) / picture.height,
    scale,
  };
}

/** The ideal shot of some objects. */
function shotOf(boxes: Box[], scene: Scene): Shot {
  const { view, picture, maxScale } = scene;
  let [left, top, right, bottom] = [1, 1, 0, 0];

  for (const box of boxes) {
    const margin =
      MARGIN *
      Math.max(
        (box[2] - box[0]) * picture.width,
        (box[3] - box[1]) * picture.height,
      );
    left = Math.min(left, box[0] - margin / picture.width);
    top = Math.min(top, box[1] - margin / picture.height);
    right = Math.max(right, box[2] + margin / picture.width);
    bottom = Math.max(bottom, box[3] + margin / picture.height);
  }

  // there's nothing to see behind the edges
  [left, top] = [Math.max(0, left), Math.max(0, top)];
  [right, bottom] = [Math.min(1, right), Math.min(1, bottom)];

  const scale = Math.min(
    maxScale,
    view.width / ((right - left) * picture.width),
    view.height / ((bottom - top) * picture.height),
  );
  return { x: (left + right) / 2, y: (top + bottom) / 2, scale };
}

/** A value that glides to where it should be, without ever swinging. */
class Glide {
  speed = 0;

  constructor(public value: number) {}

  move(goal: number, elapsed: number): void {
    const pull = 2 / GLIDE_TIME;
    const offset = this.value - goal;
    const change = (this.speed + pull * offset) * elapsed;
    const rest = Math.exp(-pull * elapsed);
    this.value = goal + (offset + change) * rest;
    this.speed = (this.speed - pull * change) * rest;

    if (
      Math.abs(this.value - goal) < AT_REST &&
      Math.abs(this.speed) * GLIDE_TIME < AT_REST
    ) {
      this.value = goal;
      this.speed = 0;
    }
  }
}

export class CameraOperator {
  /** Where the objects were last, and when. */
  private readonly boxes = new Map<number, { box: Box; time: number }>();
  /** What to show, apart from the lead. */
  private aim: Shot;
  private aimSpeed = { x: 0, y: 0 };
  private readonly x: Glide;
  private readonly y: Glide;
  /** The inverse of the scale. This way, the edges of the view go straight from
   * one place to the other, so that nothing in both of them is lost in between. */
  private readonly span: Glide;
  private lastTime: number | null = null;

  /**
   * @param start What is shown now
   * @param isCalm Jump from one shot to the next instead of moving there
   */
  constructor(
    start: Shot = WHOLE_PICTURE,
    private readonly isCalm: boolean = false,
  ) {
    this.aim = start;
    this.x = new Glide(start.x);
    this.y = new Glide(start.y);
    this.span = new Glide(1 / start.scale);
  }

  /**
   * What to show at a moment.
   *
   * @param subjects What to keep in view
   * @param keepLost How long to wait for something that isn't found anymore
   */
  next(
    subjects: Subject[],
    scene: Scene,
    now: number,
    keepLost: number = KEEP_LOST,
  ): Shot {
    const elapsed = Math.min(1000, now - (this.lastTime ?? now));
    this.lastTime = now;

    for (const { id, box } of subjects) {
      this.boxes.set(id, { box, time: now });
    }

    for (const [id, { time }] of this.boxes) {
      if (now - time > keepLost) {
        this.boxes.delete(id);
      }
    }

    const before = this.aim;
    this.aim = keepInside(this.chooseAim(scene), scene);

    if (this.isCalm) {
      return this.aim;
    }

    this.measureSpeed(before, elapsed);
    const goal = keepInside(
      {
        x: this.aim.x + this.aimSpeed.x * LEAD_TIME,
        y: this.aim.y + this.aimSpeed.y * LEAD_TIME,
        scale: this.aim.scale,
      },
      scene,
    );
    this.x.move(goal.x, elapsed);
    this.y.move(goal.y, elapsed);
    this.span.move(1 / goal.scale, elapsed);

    return keepInside(
      { x: this.x.value, y: this.y.value, scale: 1 / this.span.value },
      scene,
    );
  }

  private chooseAim(scene: Scene): Shot {
    const { aim } = this;

    if (this.boxes.size === 0) {
      return WHOLE_PICTURE;
    }

    const ideal = keepInside(
      shotOf(
        [...this.boxes.values()].map(({ box }) => box),
        scene,
      ),
      scene,
    );

    if (aim.scale < MIN_KEPT_SCALE) {
      return ideal.scale >= MIN_SCALE ? ideal : WHOLE_PICTURE;
    }

    if (ideal.scale < MIN_KEPT_SCALE) {
      return WHOLE_PICTURE;
    }

    const tolerance = this.isCalm ? CALM_TOLERANCE : TOLERANCE;
    const growth = ideal.scale / aim.scale;
    const offset = (axis: "x" | "y") =>
      (ideal[axis] - aim[axis]) / visibleShare(scene, axis, aim.scale);

    if (this.isCalm) {
      const isGood =
        Math.max(growth, 1 / growth) <= tolerance.scale &&
        Math.abs(offset("x")) <= tolerance.offset &&
        Math.abs(offset("y")) <= tolerance.offset;
      return isGood ? aim : ideal;
    }

    // go just as far as it takes, so that a steady movement gives a steady view
    const scale =
      growth > tolerance.scale
        ? ideal.scale / tolerance.scale
        : growth < 1 / tolerance.scale
          ? ideal.scale * tolerance.scale
          : aim.scale;
    const place = (axis: "x" | "y") => {
      const excess = Math.max(0, Math.abs(offset(axis)) - tolerance.offset);
      return (
        aim[axis] +
        Math.sign(offset(axis)) * excess * visibleShare(scene, axis, scale)
      );
    };
    return { x: place("x"), y: place("y"), scale };
  }

  private measureSpeed(before: Shot, elapsed: number): void {
    if (elapsed <= 0) {
      return;
    }

    // a change to another shot is no movement
    const isSameShot =
      before.scale >= MIN_KEPT_SCALE && this.aim.scale >= MIN_KEPT_SCALE;
    const trust = 1 - Math.exp(-elapsed / SPEED_TIME);

    for (const axis of ["x", "y"] as const) {
      const speed = isSameShot ? (this.aim[axis] - before[axis]) / elapsed : 0;
      this.aimSpeed[axis] += (speed - this.aimSpeed[axis]) * trust;

      if (speed === 0 && Math.abs(this.aimSpeed[axis]) * LEAD_TIME < AT_REST) {
        this.aimSpeed[axis] = 0;
      }
    }
  }
}
