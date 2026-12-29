/** Turns the pictures of a video into a smooth one, on a canvas. */
import {
  destroyMotion,
  Motion,
  MotionFinder,
  MotionFinders,
  SmoothError,
} from "./model";
import { Painter } from "./painter";
import { Change, destroyFrame, Frame, FrameStore, sizeOf } from "./pictures";
import { SmoothProgress } from "./protocol";
import { ENOUGH_RATE, MAX_RATE, median, Playhead } from "./timing";

type Picture = {
  content: VideoFrame | ImageBitmap;
  time: number;
};

/** A picture of the video, and how it came out of the one before. */
type Step = { frame: Frame; change: Change; motion: Motion | null };

/** The part of the time between two pictures that the GPU may spend on them. */
const MAX_SHARE = 0.7;
const MEASURED_LOOKS = 8;
/** Pictures that wait for the GPU. With more, it would never catch up. */
const MAX_WAITING = 2;
/** Screens aren't exact, so a picture may also come a little early. */
const MIN_PAUSE = 1000 / MAX_RATE - 2;

export class Smoother {
  private readonly playhead = new Playhead();
  private readonly sampler: GPUSampler;
  private readonly painter: Painter;
  private finder: MotionFinder | null = null;
  private store: FrameStore | null = null;
  private isUpright = false;
  private waiting: Picture[] = [];
  private isBusy = false;
  /** Goes up whenever the video goes on somewhere else. */
  private stretch = 0;
  private steps: Step[] = [];
  private spareMotions: Motion[] = [];
  private lookTimes: number[] = [];
  private drawn: number[] = [];
  private lastDrawn = "";
  private lastDraw = 0;
  private isShowing = false;

  constructor(
    private readonly finders: MotionFinders,
    canvas: OffscreenCanvas,
    private readonly maxWidth: number,
    private readonly events: {
      onShowing: (isShowing: boolean) => void;
      onFailure: (error: unknown) => void;
    },
  ) {
    this.sampler = finders.gpu.createSampler({
      minFilter: "linear",
      magFilter: "linear",
    });
    this.painter = new Painter(finders.gpu, canvas, this.sampler);
  }

  set pace(pace: number) {
    this.playhead.pace = pace;
  }

  add(content: VideoFrame | ImageBitmap, time: number, shownAt: number): void {
    if (!this.playhead.note(time, shownAt)) {
      this.forget();
      this.playhead.note(time, shownAt);
    }

    this.waiting.push({ content, time });

    while (this.waiting.length > MAX_WAITING) {
      this.waiting.shift()!.content.close();
    }

    void this.work();
  }

  reset(): void {
    this.playhead.reset();
    this.forget();
  }

  /** Draw what belongs on the screen now. */
  tick(now: number): void {
    if (now - this.lastDraw < MIN_PAUSE) {
      return;
    }

    const position = this.playhead.tick(now, median(this.lookTimes) ?? 0);

    if (position === null) {
      return;
    }

    // what's before the picture that's shown isn't needed any more
    while (this.steps.length > 1 && this.steps[1].frame.time <= position) {
      this.release(this.steps.shift()!);
    }

    const [from, to] = this.steps;

    // the video itself is fine until there's something before the moment to show
    if (!from || from.frame.time > position) {
      return;
    }

    const time = to
      ? (position - from.frame.time) / (to.frame.time - from.frame.time)
      : 0;
    const isBetween = to?.change === "motion" && to.motion !== null;
    const key = `${from.frame.time} ${isBetween ? time : ""}`;

    if (key === this.lastDrawn) {
      return;
    }

    if (isBetween) {
      this.painter.drawBetween(
        from.frame.texture,
        to.frame.texture,
        to.motion!,
        time,
      );
    } else {
      this.painter.drawPicture(from.frame.texture);
    }

    this.lastDrawn = key;
    this.lastDraw = now;
    this.drawn.push(now);
    this.show(true);
  }

  progress(now: number): SmoothProgress {
    const { interval, pace } = this.playhead;
    this.drawn = this.drawn.filter((time) => now - time <= 1000);
    const lookTime = median(this.lookTimes);
    return {
      ownRate: interval ? Math.round(pace / interval) : 0,
      rate: this.drawn.length,
      lookTime,
      delay: this.playhead.delayFor(lookTime ?? 0) * 1000,
      isMoving: this.steps.some(({ change }) => change === "motion"),
    };
  }

  private forget(): void {
    this.stretch++;
    this.waiting.forEach(({ content }) => content.close());
    this.waiting = [];
    this.clear();
  }

  /** Drop what can't be shown any more. */
  private clear(): void {
    this.steps.forEach((step) => this.release(step));
    this.steps = [];
    this.lastDrawn = "";
    this.show(false);
  }

  private show(isShowing: boolean): void {
    if (this.isShowing !== isShowing) {
      this.isShowing = isShowing;
      this.events.onShowing(isShowing);
    }
  }

  private release({ frame, motion }: Step): void {
    const { finder } = this;

    // it may be from before the size has changed
    if (finder && frame.planes.size === finder.planesSize) {
      this.store!.release(frame);
    } else {
      destroyFrame(frame);
    }

    if (motion) {
      if (motion.flow.width === finder?.width) {
        this.spareMotions.push(motion);
      } else {
        destroyMotion(motion);
      }
    }
  }

  /** Take care of all pictures that wait, one after the other. */
  private async work(): Promise<void> {
    if (this.isBusy) {
      return;
    }

    this.isBusy = true;

    try {
      for (let next = this.waiting.shift(); next; next = this.waiting.shift()) {
        await this.process(next);
      }
    } catch (error) {
      this.events.onFailure(error);
    } finally {
      this.isBusy = false;
    }
  }

  private async process({ content, time }: Picture): Promise<void> {
    const { stretch } = this;
    const { width, height } = sizeOf(content);

    if (!this.finder || this.isUpright !== height > width) {
      this.isUpright = height > width;
      await this.use(await this.finders.findFast(this.isUpright));
    }

    const store = this.store!;
    const frame = await store.add(content, time);
    const former = this.steps[this.steps.length - 1]?.frame;
    let change: Change = "cut";
    let motion: Motion | null = null;

    if (former && this.stretch === stretch) {
      const isEnough =
        this.playhead.pace / (this.playhead.interval ?? 1) >= ENOUGH_RATE;
      change = isEnough ? "none" : await store.findChange(former, frame);

      if (change === "motion" && this.stretch === stretch) {
        motion = this.spareMotions.pop() ?? this.finder!.createMotion();
        this.measure(
          await this.finder!.find(former.planes, frame.planes, motion),
        );
      }
    }

    const step = { frame, change, motion };

    if (this.stretch === stretch) {
      this.steps.push(step);
    } else {
      this.release(step);
    }

    await this.slowDown();
  }

  private measure(lookTime: number): void {
    this.lookTimes.push(lookTime);

    if (this.lookTimes.length > MEASURED_LOOKS) {
      this.lookTimes.shift();
    }
  }

  /** Go on with less detail, or give up, if this device can't keep up. */
  private async slowDown(): Promise<void> {
    const { interval, pace } = this.playhead;
    const time = median(this.lookTimes)!;

    if (
      this.lookTimes.length < MEASURED_LOOKS ||
      interval === null ||
      time <= ((interval * 1000) / pace) * MAX_SHARE ||
      this.finders.acceptsAnySpeed
    ) {
      return;
    }

    const finder = await this.finders.findFast(this.isUpright, this.finder);

    if (!finder) {
      throw new SmoothError(
        "too-slow",
        `The GPU needs ${Math.round(time)} ms for a picture`,
      );
    }

    await this.use(finder);
  }

  private async use(finder: MotionFinder | null): Promise<void> {
    const former = this.finder;
    this.clear();
    this.store?.close();
    this.spareMotions.forEach(destroyMotion);
    this.spareMotions = [];
    this.lookTimes = [];
    this.finder = finder!;
    this.store = new FrameStore(
      this.finders.gpu,
      this.sampler,
      finder!.width,
      finder!.height,
      this.maxWidth,
    );
    await former?.close();
  }
}
