/** Finds the objects in a recording that somebody watches. */
import axios from "axios";
import { CameraConfig } from "@/types/frigateConfig";
import { rounded } from "./boxes";
import { CloseUpPlan, withCloseUps } from "./closeUps";
import { detectionEngine, DetectionSource } from "./engine";
import { createObjectFilter } from "./filter";
import { Identifier, SavedObject } from "./identify";
import { RecordingFeed, resolutionOf } from "./pictures";
import { Identity, ObjectTracker, TrackedObject } from "./tracker";

export type Recording = {
  camera: CameraConfig;
  /**
   * When the picture at some point of the video was taken, in seconds since 1970, or
   * null as long as that's not known.
   */
  timeOf(videoTime: number): number | null;
};

/** The time, the score, and the left, top, right and bottom of the box. */
export type Sighting = [number, number, number, number, number, number];

/** Looks per second at the usual speed, up to twice as many if it plays faster. */
const RATE = 15;
const PHONE_FACTOR = 0.6;
const MAX_FASTER = 2;

/** Enough to notice that something comes, once there was nothing for a while. */
const QUIET_RATE = 3;
const QUIET_AFTER = 3000;

/** Following an object goes on with answers that are too unsure to start with. */
const MIN_FOLLOWED_SCORE = 0.3;

/**
 * How far the boxes may be behind when the next answer comes, in milliseconds of the
 * recording. With more, they would be beside the objects as often as around them.
 */
const MAX_LAG = 700;
/** They are only shown again if they do better than that. */
const GOOD_LAG = 500;

/** Players skip small gaps on their own, which nobody notices, in seconds. */
const MIN_JUMP = 0.5;

/** How exactly to remember where an object was, in seconds, and for how long. */
const SIGHTING_INTERVAL = 0.4;
const MAX_SIGHTINGS = 400;

type Look = {
  /** What it has found. */
  objects: TrackedObject[];
  /** When the picture was taken, in seconds since 1970. */
  time: number;
  /** When it was shown, by the clock of the recording. */
  at: number;
};

type SavedHere = {
  /** The server's id. */
  id: string;
  label: string;
  /** What it knows about ends with this time. */
  until: number;
};

type Listeners = {
  /** It's known what is in the picture from this time, in seconds since 1970. */
  onLook(time: number): void;
  /** Something else is on screen now, so everything was forgotten. */
  onJump(): void;
  /** Whether it's played too fast for this device to keep up with it. */
  onTooFast(isTooFast: boolean): void;
};

export class RecordedObjects {
  readonly tracker: ObjectTracker;
  private readonly feed: RecordingFeed;
  private readonly identifier = new Identifier();
  private readonly sightings = new Map<TrackedObject["id"], Sighting[]>();
  /** Those that somebody has saved just now, by their id on screen. */
  private readonly savedHere = new Map<TrackedObject["id"], SavedHere>();
  private readonly removeSource: () => void;
  private readonly watching = new AbortController();
  /** Changes with every jump, so that answers from before that don't count. */
  private stretch = 0;
  private lastLook: Look | null = null;
  /** How far the boxes are behind at most, on average. */
  private lag = 0;
  private isTooFast = false;
  private lastBusy = performance.now();
  private wakeTimer: number | undefined;

  constructor(
    readonly element: HTMLVideoElement,
    private readonly recording: Recording,
    private readonly listeners: Listeners,
  ) {
    const { camera, timeOf } = recording;
    const filter = createObjectFilter(camera);
    this.feed = new RecordingFeed(element, detectionEngine.wake);
    this.tracker = new ObjectTracker(filter.limitsOf, this.feed);
    const isPhone = window.matchMedia("(pointer: coarse)").matches;
    const usual = 1000 / (RATE * (isPhone ? PHONE_FACTOR : 1));
    const closeUpPlan = new CloseUpPlan(this.tracker, () =>
      resolutionOf(element),
    );
    let taken = { stretch: 0, at: 0 };

    const source: DetectionSource = {
      kind: "live",
      get interval() {
        const isBusy = performance.now() - lastBusy() < QUIET_AFTER;
        const faster = Math.max(1, element.playbackRate);
        return isBusy
          ? usual / Math.min(MAX_FASTER, faster)
          : 1000 / (QUIET_RATE * faster);
      },
      minScore: MIN_FOLLOWED_SCORE,
      take: () => {
        taken = { stretch: this.stretch, at: this.feed.now() };
        return this.feed.take();
      },
      chooseCloseUps: (model, count) =>
        // a picture that stands still is only looked at once, so take the time for it
        closeUpPlan.choose(model, element.paused ? Infinity : count),
      receive: (detections, _time, _runTime, closeUps) => {
        const { stretch, at } = taken;
        const time = timeOf(at / 1000);

        if (stretch !== this.stretch || time === null) {
          return;
        }

        if (this.lastLook && this.lastLook.at - at > MIN_JUMP * 1000) {
          // the browser hasn't told about the jump yet
          this.forget();
        }

        this.measureLag();
        const coverage = closeUpPlan.coverageOf(closeUps);
        const allowed = withCloseUps(detections, closeUps, coverage).filter(
          filter.allows,
        );
        this.tracker.update(allowed, at, coverage);

        if (element.paused) {
          // there won't be another look at the same picture
          this.tracker.update(allowed, at, coverage);
        }

        if (this.tracker.isFollowing) {
          this.lastBusy = performance.now();
        }

        this.lastLook = { objects: this.tracker.at(at), time, at };
        this.note(this.lastLook);
        this.recognize();
      },
    };
    const lastBusy = () => this.lastBusy;
    this.removeSource = detectionEngine.add(source);

    const { signal } = this.watching;
    let rate = element.playbackRate;
    const onStandstill = () => {
      detectionEngine.wake();
      // it may have come too soon after the one before, and there won't be another one
      window.clearTimeout(this.wakeTimer);
      this.wakeTimer = window.setTimeout(detectionEngine.wake, source.interval);
    };
    element.addEventListener("pause", onStandstill, { signal });
    element.addEventListener("seeked", onStandstill, { signal });
    element.addEventListener(
      "seeking",
      () => {
        if (this.feed.skip() > MIN_JUMP) {
          this.forget();
        }
      },
      { signal },
    );
    element.addEventListener("emptied", this.forget, { signal });
    element.addEventListener(
      "ratechange",
      () => {
        this.setLag((this.lag * element.playbackRate) / rate);
        rate = element.playbackRate;
      },
      { signal },
    );
  }

  /** Tell what the server has saved around the time that's on screen. */
  setSaved(saved: SavedObject[]): void {
    this.identifier.setSaved(saved);
    // while it's paused, there won't be another look
    this.recognize();
  }

  /**
   * Let the server save an object, with what it has done so far. What it does from now
   * on follows as soon as something else is on screen.
   */
  async save({ id, label }: TrackedObject): Promise<void> {
    const { stretch } = this;
    const until = this.sightings.get(id)!.at(-1)![0];
    const savedId = await this.send(id, label);

    // otherwise, it's off the screen by now
    if (stretch === this.stretch) {
      this.savedHere.set(id, { id: savedId, label, until });
      this.recognize();
    }
  }

  close(): void {
    this.sendRest();
    this.stretch++;
    window.clearTimeout(this.wakeTimer);
    this.watching.abort();
    this.removeSource();
    this.feed.close();
  }

  private readonly forget = () => {
    this.sendRest();
    this.stretch++;
    this.feed.skip();
    this.lastLook = null;
    this.tracker.clear();
    this.identifier.clear();
    this.sightings.clear();
    this.savedHere.clear();
    this.listeners.onJump();
  };

  private measureLag(): void {
    if (this.lastLook && !this.element.paused) {
      // nobody has seen any boxes while the page was hidden
      const lag = Math.min(2 * MAX_LAG, this.feed.now() - this.lastLook.at);
      this.setLag(this.lag + (lag - this.lag) * 0.3);
    }
  }

  private setLag(lag: number): void {
    this.lag = lag;
    const isTooFast =
      this.element.playbackRate > 1 &&
      lag > (this.isTooFast ? GOOD_LAG : MAX_LAG);

    if (isTooFast !== this.isTooFast) {
      this.isTooFast = isTooFast;
      this.listeners.onTooFast(isTooFast);
    }
  }

  /** @param savedId The server's id, if it's saved already */
  private async send(
    id: TrackedObject["id"],
    label: string,
    savedId?: string,
  ): Promise<string> {
    const { data } = await axios.post<{ id: string }>(
      `${this.recording.camera.name}/objects`,
      { label, sightings: this.sightings.get(id), id: savedId },
    );
    return data.id;
  }

  private sendRest(): void {
    for (const [id, saved] of this.savedHere) {
      if (this.sightings.get(id)!.at(-1)![0] > saved.until) {
        // it's saved already, just not all of it
        this.send(id, saved.label, saved.id).catch(() => undefined);
      }
    }
  }

  /** Remember who was where, in case that somebody wants to save it. */
  private note({ objects, time }: Look): void {
    for (const { id, score, box } of objects) {
      const sightings = this.sightings.get(id) ?? [];
      const last = sightings.at(-1);

      if (!last || time - last[0] >= SIGHTING_INTERVAL) {
        const [left, top, right, bottom] = box.map(rounded);
        sightings.push([time, rounded(score), left, top, right, bottom]);
      }

      this.sightings.set(
        id,
        sightings.length > MAX_SIGHTINGS
          ? sightings.filter((_, i) => i % 2 === 0)
          : sightings,
      );
    }
  }

  /** Tell the tracker which ones the server knows. */
  private recognize(): void {
    if (!this.lastLook) {
      return;
    }

    const { objects, time, at } = this.lastLook;
    const identities = new Map<TrackedObject["id"], Identity>();

    for (const [id, saved] of this.identifier.identify(objects, time)) {
      identities.set(id, {
        id: saved.id,
        name: saved.name,
        since: at - (time - saved.start_time) * 1000,
      });
    }

    for (const [id, saved] of this.savedHere) {
      // that's certain, unlike everything else
      if (identities.get(id)?.id !== saved.id) {
        identities.set(id, { id: saved.id, name: null });
      }
    }

    this.tracker.identify(identities);
    this.listeners.onLook(time);
  }
}
